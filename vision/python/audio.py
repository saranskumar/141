import asyncio
from collections import deque
import json
import re
from time import monotonic, perf_counter
from urllib.parse import urlsplit

from starlette.websockets import WebSocket, WebSocketDisconnect

from assistant import PHRASES
from context import Announcements, BoardResources, describe, interpret
from prompt_builder import PromptBuilder
from recognition import MAX_AUDIO_BYTES, Recognition, load_whisper_model
from speech import Priority, SpeechQueue, Utterance


SAFETY_MESSAGES = {
    "fall": (Priority.FALL, "Possible fall detected. Are you okay?"),
    "critical": (Priority.PROXIMITY, "Caution. The distance sensor reports a very close obstacle."),
    "proximity": (Priority.WARNING, "Caution. The distance sensor reports an obstacle nearby."),
}
MODES = {"assistant", "communication", "awareness"}


def setting(value, minimum, maximum, default):
    return max(minimum, min(maximum, value)) if type(value) is int else default


class AudioService:
    def __init__(self, vision, runtime, assistant, sensors, qwen, output_manager=None):
        self.vision = vision
        self.runtime = runtime
        self.assistant = assistant
        self.sensors = sensors
        self.qwen = qwen
        self.output_manager = output_manager
        self.prompts = PromptBuilder()
        self.whisper_lock = asyncio.Lock()
        self.whisper_model = None
        self.microphone_lock = asyncio.Lock()
        self.clients = 0

    async def recognizer(self, auto_vad=False):
        await self.microphone_lock.acquire()
        try:
            async with self.whisper_lock:
                if self.whisper_model is None:
                    self.whisper_model = await asyncio.to_thread(load_whisper_model)
            return await asyncio.to_thread(lambda: Recognition(self.whisper_model, auto_vad=auto_vad))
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
        self.queue = SpeechQueue(self.send, self.send_audio, output_manager=service.output_manager)
        self.announcements = Announcements()
        self.recognizer = None
        self.partial = ""
        self.last_playback = 0
        self.auto = False
        self.auto_vad = False
        self.speed = 160
        self.volume = 85
        self.confidence = 60
        self.draft = ""
        self.draft_id = 0
        self.previous_draft = ""
        self.pending_clarification = ""
        self.last_raw_transcript = ""
        self.history = deque(maxlen=4)
        self.mode = "assistant"
        self.assistant_model = "qwen"
        self.alerts_seen = {}
        self.alert_text = ""

    async def send(self, kind, **fields):
        async with self.send_lock:
            await self.websocket.send_json({"type": kind, **fields})

    async def send_audio(self, text, milliseconds, sequence, wav):
        async with self.send_lock:
            await self.websocket.send_json({"type": "speech", "text": text,
                                            "ms": milliseconds, "sequence": sequence})
            await self.websocket.send_bytes(wav)

    def utterance(self, text, priority, private=False):
        return Utterance(text, priority, self.speed, self.volume, private=private)

    async def speak(self, text, private=False):
        await self.send("response", text=text)
        if not self.queue.muted and not self.queue.enqueue(self.utterance(text, Priority.USER, private=private)):
            await self.send("error", message="Speech queue is full. Try again in a moment.")

    async def finish_listening(self):
        if self.recognizer is None:
            return
        try:
            text, milliseconds, diagnostics = await asyncio.to_thread(self.recognizer.finish)
            # Display raw transcription immediately before any LLM processing.
            await self.send("final", text=text, ms=milliseconds, diagnostics=diagnostics)
        except (OSError, RuntimeError, ValueError) as error:
            await self.send("listen_error", message=f"Whisper could not finish the transcript. {error}")
            return
        finally:
            await self.release_microphone()
        if text:
            self.last_raw_transcript = text
            await self.ask(text, stt_ms=milliseconds)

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

    async def ask(self, text, include_image=False, stt_ms=0):
        started = perf_counter()
        self.last_raw_transcript = text
        command, _ = interpret(text)
        if command in {"stop", "repeat"}:
            await self.control({"type": command})
            return
        if self.draft and self.mode != "communication":
            decision = text.lower().strip(" .!?")
            if decision in {"confirm", "yes speak it", "no", "discard", "cancel"}:
                await self.choose_draft(decision in {"confirm", "yes speak it"})
                return
            await self.choose_draft(False)

        if self.mode == "communication":
            await self.handle_communication(text, stt_ms, started)
            return

        if self.assistant_model == "qwen":
            visual_or_sensor = any(word in text.lower() for word in (
                "scene", "camera", "see", "visible", "read text", "ocr", "color",
                "colour", "where is", "distance", "how far", "fall", "motion",
            ))
            words = set(re.findall(r"[a-z]+", text.lower()))
            communication = (len(words) <= 4 and bool(words.intersection(PHRASES))
                             or re.match(r"^(?:please\s+)?(?:say|speak)\b", text, re.I))
            if not communication and (include_image or not visual_or_sensor):
                await self.ask_qwen(text, include_image, stt_ms=stt_ms)
                return

        result = await asyncio.to_thread(self.service.assistant.respond, text, self.confidence, self.mode, self.previous_draft)
        if result.vision is not None:
            await self.send("vision_details", result=result.vision)
        if result.confirmation:
            self.draft = result.confirmation
            self.draft_id += 1
            await self.send("confirmation", text=self.draft, draft_id=self.draft_id)
        elif result.text:
            self.history.append({"user": text, "assistant": result.text})
            await self.send("latency_total", total_ms=round((perf_counter() - started) * 1000) + stt_ms)
            await self.speak(result.text)

    async def handle_communication(self, text, stt_ms, started):
        if self.draft:
            decision = text.lower().strip(" .!?")
            if decision in {"confirm", "yes speak it", "yes"}:
                await self.choose_draft(True)
                return
            if decision in {"no", "discard", "cancel", "reject"}:
                await self.choose_draft(False)
                return
        result = await asyncio.to_thread(
            self.service.assistant.reconstruct_communication,
            self.service.qwen,
            self.service.prompts,
            text,
            self.confidence,
            list(self.history),
            self.pending_clarification,
            self.previous_draft,
        )
        llm_ms = result.llm_ms or 0
        total_ms = round((perf_counter() - started) * 1000) + stt_ms
        await self.send("llm_done", text=result.confirmation or result.clarification or result.text,
                        ttft_ms=None, tokens_per_second=None, total_ms=llm_ms, output_tokens=None)
        await self.send("latency_total", total_ms=total_ms)
        if result.confirmation:
            was_clarifying = bool(self.pending_clarification)
            self.pending_clarification = ""
            self.draft = result.confirmation
            self.draft_id += 1
            if was_clarifying:
                await self.send("clarification", text="")
            await self.send("confirmation", text=self.draft, draft_id=self.draft_id)
        elif result.clarification:
            self.pending_clarification = f"User said '{text}'; assistant asked '{result.clarification}'"
            await self.send("confirmation", text="")
            await self.send("clarification", text=result.clarification)
            await self.speak(result.clarification)
        elif result.text:
            await self.send("clarification", text="")
            await self.speak(result.text)

    async def ask_qwen(self, text, include_image=False, stt_ms=0):
        frame = self.service.vision.latest_frame() if include_image else None
        if include_image and frame is None:
            await self.send("error", message="Start the camera before asking Mirage about an image.")
            return
        if include_image:
            result = await asyncio.to_thread(self.service.assistant.describe, frame, text)
            if result.vision is not None:
                await self.send("vision_details", result=result.vision)
            if result.text:
                await self.speak(result.text)
            return

        stable = self.service.vision.stable(self.confidence)
        distance = self.service.sensors.get("distance")
        motion = self.service.sensors.get("motion")
        system_prompt = self.service.prompts.build_system_prompt(self.mode, include_tools=False)
        context_prompt = self.service.prompts.build_context(
            self.mode,
            text,
            objects=stable,
            distance_mm=distance,
            motion=motion,
            recent=list(self.history),
        )

        started = perf_counter()
        loop = asyncio.get_running_loop()
        chunks = asyncio.Queue()

        def generate():
            try:
                for chunk in self.service.qwen.stream(context_prompt, system_prompt=system_prompt):
                    loop.call_soon_threadsafe(chunks.put_nowait, ("chunk", chunk, perf_counter()))
                loop.call_soon_threadsafe(chunks.put_nowait, ("done", None, perf_counter()))
            except Exception as error:
                loop.call_soon_threadsafe(chunks.put_nowait, ("error", str(error), perf_counter()))

        task = asyncio.create_task(asyncio.to_thread(generate))
        first = None
        parts = []
        await self.send("llm_start", model="qwen")
        while True:
            kind, value, timestamp = await chunks.get()
            if kind == "chunk":
                if value:
                    first = timestamp if first is None else first
                    parts.append(value)
                    await self.send("llm_chunk", text=value)
            else:
                break
        await task
        if kind == "error":
            await self.send("error", message=f"Qwen on UNO Q failed: {value}")
            return
        response = "".join(parts).strip()
        tokens = await asyncio.to_thread(self.service.qwen.count_tokens, response)
        elapsed = timestamp - started
        ttft = first - started if first is not None else None
        generation = timestamp - first if first is not None else None
        llm_ms = round(elapsed * 1000)
        self.history.append({"user": text, "assistant": response})
        await self.send("llm_done", text=response,
                        ttft_ms=round(ttft * 1000) if ttft is not None else None,
                        tokens_per_second=round((tokens - 1) / generation, 1)
                        if tokens and tokens > 1 and generation and generation > 0 else None,
                        total_ms=llm_ms, output_tokens=tokens)
        await self.send("latency_total", total_ms=llm_ms + stt_ms)
        if response and not self.queue.muted:
            self.queue.enqueue(self.utterance(response, Priority.USER))

    async def choose_draft(self, approved, edited_text=None):
        draft, self.draft = self.draft, ""
        self.pending_clarification = ""
        await self.send("confirmation", text="")
        await self.send("clarification", text="")
        final_text = edited_text.strip()[:240] if isinstance(edited_text, str) and edited_text.strip() else draft
        if approved and final_text:
            self.previous_draft = final_text
            self.history.append({"user": self.last_raw_transcript, "spoken": final_text})
            await self.speak(final_text, private=True)

    async def control(self, message):
        kind = message.get("type")
        if kind == "listen":
            if self.recognizer is not None:
                return
            if self.queue.playing or monotonic() - self.last_playback < 0.5:
                await self.send("listen_error", message="Please wait for playback to finish or press Stop.")
                return
            if self.service.microphone_lock.locked():
                await self.send("listen_error", message="Whisper is listening in another session.")
                return
            self.queue.set_listening(True)
            try:
                self.recognizer = await self.service.recognizer(auto_vad=self.auto_vad)
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                self.queue.set_listening(False)
                await self.send("listen_error", message=f"Whisper Small Q5_1 could not load. {error}")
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
                await self.ask(text.strip(), message.get("include_image") is True)
        elif kind == "confirm":
            if message.get("draft_id", self.draft_id) == self.draft_id:
                await self.choose_draft(message.get("approved") is True, message.get("edited_text"))
        elif kind == "regenerate":
            if self.last_raw_transcript and self.mode == "communication":
                self.draft = ""
                await self.handle_communication(self.last_raw_transcript, 0, perf_counter())
        elif kind == "settings":
            req_mode = message.get("mode")
            new_mode = req_mode if req_mode in MODES else "assistant"
            if new_mode != self.mode:
                self.pending_clarification = ""
                self.draft = ""
            self.mode = new_mode
            self.assistant_model = "cactus" if message.get("assistant_model") == "cactus" else "qwen"
            self.auto = self.mode == "awareness" and message.get("auto") is True
            self.auto_vad = message.get("auto_vad") is True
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
            recognizer = self.recognizer
            if not pcm or recognizer is None or self.queue.playing:
                continue
            if len(pcm) > 3200 or len(pcm) % 2:
                await self.send("listen_error", message="Invalid PCM16 microphone frame.")
                await self.release_microphone()
                continue
            try:
                text = await asyncio.to_thread(recognizer.append, pcm)
            except (OSError, RuntimeError, ValueError) as error:
                await self.send("listen_error", message=f"Whisper could not process that audio. {error}")
                await self.release_microphone()
                continue
            if recognizer is not self.recognizer:
                continue
            if text != self.partial:
                self.partial = text
                await self.send("partial", text=text)
            if recognizer.should_auto_finish or recognizer.received >= MAX_AUDIO_BYTES:
                await self.finish_listening()

    async def monitor(self):
        resources = BoardResources()
        next_metrics = 0
        while True:
            now = monotonic()
            if now >= next_metrics:
                tof_ok = self.service.sensors.get("distance") is not None
                imu_ok = self.service.sensors.get("motion") is not None
                await self.send(
                    "resources",
                    **resources.read(),
                    sensors={"tof": tof_ok, "imu": imu_ok},
                    whisper_loaded=self.service.whisper_model is not None,
                )
                next_metrics = now + 3
            active = self.service.sensors.active_alerts()
            current_alert = next((text for kind, (_, text) in SAFETY_MESSAGES.items() if kind in active), "")
            if current_alert != self.alert_text:
                self.alert_text = current_alert
                await self.send("safety_alert", text=current_alert)
            for kind, (priority, text) in SAFETY_MESSAGES.items():
                if kind in active and active[kind] != self.alerts_seen.get(kind):
                    self.alerts_seen[kind] = active[kind]
                    if self.recognizer is not None and not self.queue.muted:
                        await self.send("listen_error", message="Microphone paused for a safety announcement.")
                        await self.queue.urgent(self.utterance(text, priority))
                        await self.release_microphone()
                    else:
                        await self.queue.urgent(self.utterance(text, priority))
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
