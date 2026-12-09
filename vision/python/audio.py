import asyncio
import json
from time import monotonic
from urllib.parse import urlsplit

from starlette.websockets import WebSocket, WebSocketDisconnect

from context import Announcements, BoardResources, describe, interpret
from recognition import MAX_AUDIO_BYTES, Recognition
from speech import Priority, SpeechQueue, Utterance


def setting(value, minimum, maximum, default):
    return max(minimum, min(maximum, value)) if type(value) is int else default


class AudioService:
    def __init__(self, vision, runtime, assistant, sensors):
        self.vision = vision
        self.runtime = runtime
        self.assistant = assistant
        self.sensors = sensors
        self.microphone_lock = asyncio.Lock()
        self.clients = 0

    async def recognizer(self):
        await self.microphone_lock.acquire()
        try:
            return await asyncio.to_thread(lambda: Recognition(self.runtime.whistle))
        except BaseException:
            self.microphone_lock.release()
            raise

    async def connect(self, websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            await websocket.close(1008)
            return
        if self.clients >= 3:
            await websocket.close(1013)
            return
        self.clients += 1
        try:
            await websocket.accept()
            await AudioSession(websocket, self).run()
        except WebSocketDisconnect:
            pass
        finally:
            self.clients -= 1


class AudioSession:
    def __init__(self, websocket, service):
        self.websocket = websocket
        self.service = service
        self.send_lock = asyncio.Lock()
        self.queue = SpeechQueue(self.send, self.send_audio)
        self.announcements = Announcements()
        self.recognizer = None
        self.partial = ""
        self.last_playback = 0
        self.auto = False
        self.speed = 160
        self.volume = 85
        self.confidence = 60
        self.draft = ""
        self.alerts_seen = {}

    async def send(self, kind, **fields):
        async with self.send_lock:
            await self.websocket.send_json({"type": kind, **fields})

    async def send_audio(self, text, milliseconds, sequence, wav):
        async with self.send_lock:
            await self.websocket.send_json({"type": "speech", "text": text,
                                            "ms": milliseconds, "sequence": sequence})
            await self.websocket.send_bytes(wav)

    def utterance(self, text, priority):
        return Utterance(text, priority, self.speed, self.volume)

    async def speak(self, text):
        await self.send("response", text=text)
        if not self.queue.muted and not self.queue.enqueue(self.utterance(text, Priority.USER)):
            await self.send("error", message="Speech queue is full. Try again in a moment.")

    async def finish_listening(self):
        if self.recognizer is None:
            return
        try:
            text, milliseconds = await asyncio.to_thread(self.recognizer.finish)
            await self.send("final", text=text, ms=milliseconds)
        except (OSError, RuntimeError, ValueError) as error:
            await self.send("listen_error", message=f"Whistle could not finish the transcript. {error}")
            return
        finally:
            await self.release_microphone()
        if text:
            await self.ask(text)

    async def release_microphone(self):
        recognizer, self.recognizer = self.recognizer, None
        if recognizer is not None:
            try:
                await asyncio.to_thread(recognizer.close)
            except RuntimeError as error:
                if "cannot schedule new futures after shutdown" not in str(error):
                    raise
                recognizer.close()
            finally:
                self.service.microphone_lock.release()
        self.queue.set_listening(False)

    async def ask(self, text):
        command, _ = interpret(text)
        if command in {"stop", "repeat"}:
            await self.control({"type": command})
            return
        if self.draft:
            decision = text.lower().strip(" .!?")
            if decision in {"yes", "confirm", "yes speak it", "no", "discard", "cancel"}:
                await self.choose_draft(decision in {"yes", "confirm", "yes speak it"})
                return
            await self.choose_draft(False)
        result = await asyncio.to_thread(self.service.assistant.respond, text, self.confidence)
        if result.vision is not None:
            await self.send("vision_details", result=result.vision)
        if result.confirmation:
            self.draft = result.confirmation
            await self.send("confirmation", text=self.draft)
        elif result.text:
            await self.speak(result.text)

    async def choose_draft(self, approved):
        draft, self.draft = self.draft, ""
        await self.send("confirmation", text="")
        if approved and draft:
            await self.speak(draft)

    async def control(self, message):
        kind = message.get("type")
        if kind == "listen":
            if self.recognizer is not None:
                return
            if self.queue.playing or monotonic() - self.last_playback < 0.35:
                await self.send("listen_error", message="Please wait for playback to finish or press Stop.")
                return
            if self.service.microphone_lock.locked():
                await self.send("listen_error", message="Whistle is listening in another session.")
                return
            self.queue.set_listening(True)
            try:
                self.recognizer = await self.service.recognizer()
            except (ImportError, OSError, RuntimeError, ValueError):
                self.queue.set_listening(False)
                await self.send("listen_error", message="Whistle could not load. Check the local Cactus files on UNO Q.")
                return
            self.partial = ""
            await self.send("listening")
        elif kind == "finish":
            await self.finish_listening()
        elif kind == "cancel_listen":
            await self.release_microphone()
        elif kind == "ask":
            text = message.get("text")
            if isinstance(text, str) and 0 < len(text.strip()) <= 240:
                await self.ask(text.strip())
        elif kind == "confirm":
            await self.choose_draft(message.get("approved") is True)
        elif kind == "settings":
            self.auto = message.get("auto") is True
            self.speed = setting(message.get("speed"), 100, 260, 160)
            self.volume = setting(message.get("volume"), 0, 100, 85)
            self.confidence = setting(message.get("confidence"), 50, 95, 60)
            self.queue.muted = message.get("muted") is True
            if not self.auto:
                self.queue.pending[:] = [item for item in self.queue.pending if item.priority != Priority.ANNOUNCEMENT]
            if self.queue.muted:
                self.queue.stop()
                await self.send("stop_audio")
        elif kind == "speak":
            text = message.get("text")
            if isinstance(text, str) and 0 < len(text.strip()) <= 240:
                await self.speak(text.strip())
            else:
                await self.send("error", message="Enter between 1 and 240 characters.")
        elif kind == "repeat":
            if self.queue.previous:
                await self.speak(self.queue.previous)
            else:
                await self.send("response", text="There is no previous speech to repeat.")
        elif kind == "stop":
            self.queue.stop()
            await self.send("stop_audio")
        elif kind == "played" and message.get("sequence") == self.queue.sequence:
            self.last_playback = monotonic()
            self.queue.acknowledge(message["sequence"])

    async def receive(self):
        while True:
            message = await self.websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("text") is not None:
                if len(message["text"]) > 4096:
                    return
                try:
                    control = json.loads(message["text"])
                except ValueError:
                    continue
                if isinstance(control, dict):
                    await self.control(control)
                continue
            pcm = message.get("bytes")
            if not pcm or self.recognizer is None or self.queue.playing:
                continue
            if len(pcm) > 3200 or len(pcm) % 2:
                await self.send("listen_error", message="Invalid PCM16 microphone frame.")
                await self.release_microphone()
                continue
            try:
                text = await asyncio.to_thread(self.recognizer.append, pcm)
            except (OSError, RuntimeError, ValueError) as error:
                await self.send("listen_error", message=f"Whistle could not process that audio. {error}")
                await self.release_microphone()
                continue
            if text != self.partial:
                self.partial = text
                await self.send("partial", text=text)
            if self.recognizer.received >= MAX_AUDIO_BYTES:
                await self.finish_listening()

    async def monitor(self):
        resources = BoardResources()
        next_metrics = 0
        while True:
            now = monotonic()
            if now >= next_metrics:
                await self.send("resources", **resources.read())
                next_metrics = now + 3
            for kind, timestamp in self.service.sensors.active_alerts().items():
                if timestamp != self.alerts_seen.get(kind):
                    self.alerts_seen[kind] = timestamp
                    text, priority = ("Possible fall detected. Are you okay?", Priority.FALL) if kind == "motion" else (
                        "Caution. The distance sensor reports a very close obstacle.", Priority.PROXIMITY)
                    await self.send("safety_alert", text=text)
                    self.queue.enqueue(self.utterance(text, priority))
            if self.auto and not self.queue.muted:
                objects = self.service.vision.stable(self.confidence) or []
                new = self.announcements.candidates(objects)
                if new and self.queue.enqueue(self.utterance(describe(new), Priority.ANNOUNCEMENT)):
                    self.announcements.accepted(new)
            await asyncio.sleep(0.35)

    async def run(self):
        await self.send("ready")
        tasks = [asyncio.create_task(function()) for function in (self.receive, self.queue.run, self.monitor)]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.release_microphone()
