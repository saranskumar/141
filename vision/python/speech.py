import asyncio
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
    USER = 2
    ANNOUNCEMENT = 3


@dataclass(frozen=True)
class Utterance:
    text: str
    priority: Priority
    speed: int
    volume: int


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


async def synthesize(item: Utterance) -> tuple[bytes, int]:
    executable, env = speech_engine()
    if not executable:
        raise RuntimeError("eSpeak NG is missing. Run the audio setup on UNO Q.")
    started = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        wav = Path(directory) / "speech.wav"
        process = await asyncio.create_subprocess_exec(
            executable, "-v", "en-us", "-s", str(item.speed), "-a", str(item.volume),
            "-w", str(wav), "--stdin", env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(item.text.encode()), 8)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode or not wav.is_file():
            raise RuntimeError(stderr.decode(errors="replace").strip() or "eSpeak NG failed.")
        return wav.read_bytes(), round((perf_counter() - started) * 1000)


class SpeechQueue:
    capacity = 6

    def __init__(self, send, send_audio):
        self.send = send
        self.send_audio = send_audio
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
        self.finished.set()
        self.wake.set()

    def acknowledge(self, sequence):
        if sequence == self.sequence:
            self.finished.set()

    async def run(self):
        while True:
            if not self.pending or self.listening:
                self.wake.clear()
                await self.wake.wait()
                continue
            self.active = self.pending.pop(0)
            generation = self.generation
            try:
                wav, elapsed = await synthesize(self.active)
            except (OSError, TimeoutError, RuntimeError) as error:
                await self.send("error", message=f"Speech synthesis failed. {error}")
                self.active = None
                continue
            while self.listening and generation == self.generation:
                self.wake.clear()
                await self.wake.wait()
            if generation == self.generation:
                self.sequence += 1
                self.finished.clear()
                self.playing = True
                try:
                    await self.send_audio(self.active.text, elapsed, self.sequence, wav)
                    self.previous = self.active.text
                    try:
                        await asyncio.wait_for(self.finished.wait(), 45)
                    except TimeoutError:
                        await self.send("stop_audio")
                finally:
                    self.playing = False
            self.active = None
