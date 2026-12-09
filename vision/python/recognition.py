"""Offline Whisper Small English (Q5_1) speech recognition via whisper.cpp."""

from array import array
from math import log10, sqrt
from sys import byteorder
from threading import RLock
from time import perf_counter

import numpy as np

from speech import RUNTIME

SAMPLE_RATE = 16000
CHUNK_BYTES = SAMPLE_RATE * 2
MAX_AUDIO_BYTES = CHUNK_BYTES * 30
MODEL_PATH = RUNTIME / "models" / "ggml-small.en-q5_1.bin"
TRAILING_PAD_SAMPLES = int(SAMPLE_RATE * 0.16)
VAD_RMS_THRESHOLD = 450.0
VAD_MIN_SPEECH_MS = 450
VAD_SILENCE_END_MS = 1200


def load_whisper_model():
    """Load ggml-small.en-q5_1.bin once and keep it resident in memory."""
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(
            f"Whisper Small English Q5_1 model missing at {MODEL_PATH}."
        )
    from pywhispercpp.model import Model

    return Model(
        str(MODEL_PATH),
        params_sampling_strategy=1,
        beam_search={"beam_size": 5, "patience": -1.0},
        language="en",
        n_threads=4,
        no_context=True,
        single_segment=False,
        print_progress=False,
        print_realtime=False,
        redirect_whispercpp_logs_to=None,
    )


def analyze_pcm(pcm_bytes):
    """Inspect 16 kHz mono Int16 PCM for amplitude, clipping, and DC offset."""
    if not pcm_bytes:
        return {
            "duration_ms": 0,
            "rms_dbfs": -96.0,
            "peak_dbfs": -96.0,
            "clipped_samples": 0,
            "clipping_pct": 0.0,
            "dc_offset": 0.0,
            "warning": "No audio received.",
        }
    values = array("h")
    values.frombytes(pcm_bytes)
    if byteorder != "little":
        values.byteswap()
    arr = np.asarray(values, dtype=np.float32)
    count = len(arr)
    duration_ms = round(count * 1000 / SAMPLE_RATE)
    dc_offset = float(np.mean(arr))
    centered = arr - dc_offset
    rms = float(np.sqrt(np.mean(centered * centered)))
    peak = float(np.max(np.abs(arr)))
    clipped = int(np.sum(np.abs(arr) >= 32760))
    clipping_pct = round(100.0 * clipped / max(1, count), 2)
    rms_dbfs = round(20.0 * log10(max(rms, 1.0) / 32768.0), 1)
    peak_dbfs = round(20.0 * log10(max(peak, 1.0) / 32768.0), 1)
    warning = ""
    if clipping_pct >= 1.0:
        warning = f"Audio clipping detected ({clipping_pct}% of samples)."
    elif duration_ms >= 400 and rms_dbfs < -45.0:
        warning = "Microphone input is very quiet."
    return {
        "duration_ms": duration_ms,
        "rms_dbfs": rms_dbfs,
        "peak_dbfs": peak_dbfs,
        "clipped_samples": clipped,
        "clipping_pct": clipping_pct,
        "dc_offset": round(dc_offset, 1),
        "warning": warning,
    }


class Recognition:
    """Utterance-buffered Whisper Small English Q5_1 recognizer with audio diagnostics."""

    def __init__(self, model, auto_vad=False):
        self.model = model
        self.auto_vad = auto_vad
        self.pcm = bytearray()
        self.received = 0
        self.speech_started = False
        self.speech_ms = 0
        self.silence_ms = 0
        self.should_auto_finish = False
        self.closed = False
        self.lock = RLock()

    def append(self, pcm):
        with self.lock:
            if self.closed:
                return ""
            self.received += len(pcm)
            self.pcm.extend(pcm)
            frame_ms = round((len(pcm) // 2) * 1000 / SAMPLE_RATE)
            values = array("h")
            values.frombytes(pcm)
            if byteorder != "little":
                values.byteswap()
            if values:
                rms = sqrt(sum(v * v for v in values) / len(values))
                if rms >= VAD_RMS_THRESHOLD:
                    self.speech_started = True
                    self.speech_ms += frame_ms
                    self.silence_ms = 0
                elif self.speech_started:
                    self.silence_ms += frame_ms
                    if (
                        self.auto_vad
                        and self.speech_ms >= VAD_MIN_SPEECH_MS
                        and self.silence_ms >= VAD_SILENCE_END_MS
                    ):
                        self.should_auto_finish = True
            return "Listening (speech detected)…" if self.speech_started else "Listening…"

    def finish(self):
        with self.lock:
            try:
                raw = bytes(self.pcm)
                diagnostics = analyze_pcm(raw)
                if len(raw) < int(SAMPLE_RATE * 2 * 0.15) or diagnostics["rms_dbfs"] < -55.0:
                    return "", 0, diagnostics
                values = array("h")
                values.frombytes(raw)
                if byteorder != "little":
                    values.byteswap()
                samples = np.asarray(values, dtype=np.float32) / 32768.0
                if TRAILING_PAD_SAMPLES > 0:
                    samples = np.concatenate(
                        (samples, np.zeros(TRAILING_PAD_SAMPLES, dtype=np.float32))
                    )
                started = perf_counter()
                segments = self.model.transcribe(samples)
                elapsed_ms = round((perf_counter() - started) * 1000)
                text = " ".join(seg.text.strip() for seg in segments if seg.text).strip()
                return text, elapsed_ms, diagnostics
            finally:
                self.close()

    def close(self):
        with self.lock:
            self.closed = True
            self.pcm.clear()
