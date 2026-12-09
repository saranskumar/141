from array import array
from sys import byteorder
from threading import RLock
from time import perf_counter

SAMPLE_RATE = 16000
CHUNK_BYTES = SAMPLE_RATE * 2
MAX_AUDIO_BYTES = CHUNK_BYTES * 30


class Recognition:
    def __init__(self, whistle):
        self.pcm = bytearray()
        self.samples = []
        self.finishing = False
        self.stream = whistle.stream(self.chunks(), language="en")
        self.segments = []
        self.received = 0
        self.processing_ms = 0
        self.partial = ""
        self.lock = RLock()

    def chunks(self):
        while not self.finishing:
            yield self.samples

    def advance(self):
        started = perf_counter()
        result = next(self.stream)
        self.processing_ms += (perf_counter() - started) * 1000
        if result.get("text"):
            self.segments.append(result["text"].strip())
        self.partial = " ".join([*self.segments, result.get("pending", "")]).strip()

    def feed(self, count):
        values = array("h", self.pcm[:count])
        del self.pcm[:count]
        if byteorder != "little":
            values.byteswap()
        self.samples = [value / 32768 for value in values]
        self.advance()

    def append(self, pcm):
        with self.lock:
            self.received += len(pcm)
            self.pcm.extend(pcm)
            if len(self.pcm) >= CHUNK_BYTES:
                self.feed(CHUNK_BYTES)
            return self.partial

    def finish(self):
        with self.lock:
            try:
                if self.pcm:
                    self.feed(len(self.pcm))
                if self.received:
                    self.finishing = True
                    self.advance()
                return " ".join(self.segments), round(self.processing_ms)
            finally:
                self.close()

    def close(self):
        with self.lock:
            self.stream.close()
