import asyncio
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from time import perf_counter


RUNTIME = Path(__file__).resolve().parents[1] / "runtime"


class Priority(IntEnum):
    FALL = 0
    PROXIMITY = 1
    WARNING = 2
    USER = 3
    ANNOUNCEMENT = 4


@dataclass(frozen=True)
class Utterance:
    text: str
    priority: Priority
    speed: int
    volume: int
    private: bool = False


def speech_engine():
    env = os.environ.copy()
    bundled = RUNTIME / "espeak" / "usr"
    executable = bundled / "bin" / "espeak-ng"
    if executable.is_file():
        env["LD_LIBRARY_PATH"] = str(bundled / "lib" / "aarch64-linux-gnu")
        data = next(bundled.glob("lib/*/espeak-ng-data"), bundled / "share" / "espeak-ng-data")
        env["ESPEAK_DATA_PATH"] = str(data.parent)
        return str(executable), env
    return shutil.which("espeak-ng"), env


async def generate(command, text, env=None, timeout=8):
    process = await asyncio.create_subprocess_exec(
        *command, env=env, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate((text + "\n").encode()), timeout)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
    if process.returncode:
        raise RuntimeError(stderr.decode(errors="replace").strip() or "Voice process failed.")


async def synthesize(item: Utterance) -> tuple[bytes, int]:
    piper = RUNTIME / "piper"
    voice = piper / "en_GB-jenny_dioco-medium.onnx"
    program = piper / "venv" / "bin" / "piper"
    executable, env = speech_engine()
    started = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        wav = Path(directory) / "speech.wav"
        if item.priority > Priority.WARNING and program.is_file() and voice.is_file():
            try:
                await generate([str(program), "-m", str(voice), "-f", str(wav),
                                "--length-scale", str(160 / item.speed), "--volume", str(item.volume / 100)],
                               item.text, timeout=18)
                if wav.stat().st_size > 44:
                    return wav.read_bytes(), round((perf_counter() - started) * 1000)
            except (OSError, RuntimeError, TimeoutError):
                logging.getLogger(__name__).warning("Piper unavailable for this utterance. Using eSpeak NG.")
        if not executable:
            raise RuntimeError("eSpeak NG is missing. Run the audio setup on UNO Q.")
        await generate([executable, "-v", "en-us", "-s", str(item.speed), "-a", str(item.volume),
                        "-w", str(wav), "--stdin"], item.text, env)
        return wav.read_bytes(), round((perf_counter() - started) * 1000)


class SpeechQueue:
    capacity = 6

    def __init__(self, send, send_audio, output_manager=None):
        self.send = send
        self.send_audio = send_audio
        self.output_manager = output_manager
        self.pending = []
        self.wake = asyncio.Event()
        self.finished = asyncio.Event()
        self.active = None
        self.playing = False
        self.listening = False
        self.muted = False
        self.previous = ""
        self.sequence = 0
        self.generation = 0
        self.synthesis = None
        self.interrupting = False

    def enqueue(self, item: Utterance) -> bool:
        if self.muted or (item.priority == Priority.ANNOUNCEMENT and (
            item == self.active or item in self.pending
        )):
            return False
        self.pending.append(item)
        self.pending.sort(key=lambda speech: speech.priority)
        if len(self.pending) > self.capacity:
            dropped = self.pending.pop()
            if dropped is item:
                return False
        self.wake.set()
        return True

    def set_listening(self, listening: bool):
        self.listening = listening
        self.wake.set()

    def stop(self):
        self.generation += 1
        self.pending.clear()
        if self.synthesis:
            self.synthesis.cancel()
        self.finished.set()
        self.wake.set()

    async def urgent(self, item):
        if self.muted:
            return
        if self.active and self.active.priority > item.priority:
            self.interrupting = True
            self.generation += 1
            if self.synthesis:
                self.synthesis.cancel()
            try:
                await self.send("stop_audio")
            finally:
                self.interrupting = False
                self.finished.set()
                self.wake.set()
        self.enqueue(item)

    def acknowledge(self, sequence):
        if sequence == self.sequence:
            self.finished.set()

    async def run(self):
        while True:
            if not self.pending or self.interrupting or (self.listening and self.pending[0].priority > Priority.WARNING):
                self.wake.clear()
                await self.wake.wait()
                continue
            self.active = self.pending.pop(0)
            generation = self.generation
            try:
                self.synthesis = asyncio.create_task(synthesize(self.active))
                wav, elapsed = await self.synthesis
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                self.active = None
                continue
            except (OSError, TimeoutError, RuntimeError) as error:
                await self.send("error", message=f"Speech synthesis failed. {error}")
                self.active = None
                continue
            finally:
                self.synthesis = None
            while self.listening and generation == self.generation and self.active.priority > Priority.WARNING:
                self.wake.clear()
                await self.wake.wait()
            if generation == self.generation:
                self.sequence += 1
                self.finished.clear()
                self.playing = True
                try:
                    if self.output_manager is not None:
                        wait_phone = await self.output_manager.distribute(
                            wav, self.active.text, elapsed, self.sequence,
                            self.active.priority, self.send_audio, self.send,
                            private=self.active.private,
                        )
                    else:
                        await self.send_audio(self.active.text, elapsed, self.sequence, wav)
                        wait_phone = True
                    self.previous = self.active.text
                    if wait_phone:
                        try:
                            await asyncio.wait_for(self.finished.wait(), 45)
                        except TimeoutError:
                            await self.send("stop_audio")
                finally:
                    self.playing = False
            self.active = None
