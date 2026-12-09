import asyncio
import json
from time import monotonic
from urllib.parse import urlsplit

from starlette.websockets import WebSocket, WebSocketDisconnect

from context import Announcements, BoardResources, answer, describe, interpret
from recognition import MAX_AUDIO_BYTES, Recognition, load_model
from speech import Priority, SpeechQueue, Utterance


def setting(value, minimum, maximum, default):
    return max(minimum, min(maximum, value)) if type(value) is int else default


class AudioService:
    def __init__(self, vision):
        self.vision = vision
        self.model_lock = asyncio.Lock()
        self.model = None
        self.clients = 0

    async def recognizer(self):
        async with self.model_lock:
            if self.model is None:
                self.model = await asyncio.to_thread(load_model)
        return await asyncio.to_thread(Recognition, self.model)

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
        text, milliseconds = await asyncio.to_thread(self.recognizer.finish)
        self.recognizer = None
        await self.send("final", text=text, ms=milliseconds)
        command, target = interpret(text)
        if text:
            if command in {"stop", "repeat"}:
                await self.control({"type": command})
            else:
                await self.speak(answer(command, target, self.service.vision.stable(self.confidence)))
        self.queue.set_listening(False)

    async def control(self, message):
        kind = message.get("type")
        if kind == "listen":
            if self.recognizer is not None:
                return
            if self.queue.playing or monotonic() - self.last_playback < 0.35:
                await self.send("listen_error", message="Please wait for playback to finish or press Stop.")
                return
            self.queue.set_listening(True)
            try:
                self.recognizer = await self.service.recognizer()
            except (ImportError, OSError, RuntimeError, ValueError):
                self.queue.set_listening(False)
                await self.send("listen_error", message="Vosk could not load. Check the UNO Q audio setup.")
                return
            self.partial = ""
            await self.send("listening")
        elif kind == "finish":
            await self.finish_listening()
        elif kind == "cancel_listen":
            self.recognizer = None
            self.queue.set_listening(False)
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
                self.recognizer = None
                self.queue.set_listening(False)
                continue
            text = await asyncio.to_thread(self.recognizer.append, pcm)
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
