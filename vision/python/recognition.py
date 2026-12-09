import json
from time import perf_counter

from speech import RUNTIME


SAMPLE_RATE = 16000
MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * 30
MODEL_PATH = RUNTIME / "models" / "vosk-model-small-en-us-0.15"


def load_model():
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    return Model(str(MODEL_PATH))


class Recognition:
    def __init__(self, model):
        from vosk import KaldiRecognizer

        self.engine = KaldiRecognizer(model, SAMPLE_RATE)
        self.segments = []
        self.received = 0
        self.processing_ms = 0

    def append(self, pcm):
        self.received += len(pcm)
        started = perf_counter()
        if self.engine.AcceptWaveform(pcm):
            self._save_result(self.engine.Result())
            partial = ""
        else:
            partial = json.loads(self.engine.PartialResult())["partial"]
        self.processing_ms += (perf_counter() - started) * 1000
        return " ".join([*self.segments, partial]).strip()

    def finish(self):
        started = perf_counter()
        self._save_result(self.engine.FinalResult())
        self.processing_ms += (perf_counter() - started) * 1000
        return " ".join(self.segments), round(self.processing_ms)

    def _save_result(self, result):
        text = json.loads(result)["text"]
        if text:
            self.segments.append(text)
