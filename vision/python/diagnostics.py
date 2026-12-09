"""Bounded, independent diagnostics for locally hosted 141 components."""

import io
import json
import shutil
import socket
import wave
from dataclasses import asdict
from pathlib import Path
from threading import Lock
from time import perf_counter

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response, StreamingResponse
from PIL import Image
from speech import Priority, Utterance, synthesize

from recognition import MAX_AUDIO_BYTES, MODEL_PATH

SYSTEM_PROMPTS = {
    "general": "Give a brief, direct answer.",
    "environment": "Answer from the provided observations. State when evidence is missing.",
    "speech": "Rewrite the fragment clearly without adding details.",
}


def install(ui, audio, assistant, vision, sensors, qwen):
    test_lock = Lock()

    def telemetry():
        temperatures = []
        for path in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
            try:
                temperatures.append(int(path.read_text()) / 1000)
            except (OSError, ValueError):
                continue
        return {
            "hostname": socket.gethostname(),
            "uptime_s": float(Path("/proc/uptime").read_text().split()[0]),
            "storage_free_bytes": shutil.disk_usage("/app").free,
            "thermal_zones_c": temperatures,
            "websocket_clients": audio.clients,
            "whisper_installed": MODEL_PATH.is_file(),
            "whisper_loaded": audio.whisper_model is not None,
            "diagnostic_busy": test_lock.locked(),
            "microphone_busy": audio.microphone_lock.locked(),
            "distance_mm": sensors.get("distance"),
            "motion_and_fall": sensors.get("motion"),
            "alerts": list(sensors.active_alerts()),
        }

    async def status():
        return await run_in_threadpool(telemetry)

    async def body(request, limit):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                raise HTTPException(413, "Diagnostic input exceeds the size limit.")
            data.extend(chunk)
        return bytes(data)

    async def whisper(request: Request):
        data = await body(request, MAX_AUDIO_BYTES + 4096)
        try:
            with wave.open(io.BytesIO(data), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                    raise ValueError
                if not 0 < wav.getnframes() <= MAX_AUDIO_BYTES // 2:
                    raise ValueError
                pcm = wav.readframes(wav.getnframes())
        except (ValueError, EOFError, wave.Error) as error:
            raise HTTPException(422, "Use mono 16 kHz PCM16 WAV, up to 30 seconds.") from error
        if not MODEL_PATH.is_file():
            raise HTTPException(503, "Whisper model file is unavailable.")
        if audio.microphone_lock.locked():
            raise HTTPException(409, "Finish the current microphone session first.")
        recognition = await audio.recognizer()
        try:
            for offset in range(0, len(pcm), 3200):
                recognition.append(pcm[offset:offset + 3200])
            text, ms, signal = await run_in_threadpool(recognition.finish)
            return {"text": text, "processing_ms": ms, "sample_rate": 16000, **signal}
        finally:
            recognition.close()
            audio.microphone_lock.release()

    async def run(kind: str, request: Request):
        data = await body(request, 256 * 1024)
        if kind == "tts":
            phrase = data.decode(errors="replace").strip()[:240]
            if not phrase:
                raise HTTPException(422, "Enter text to synthesize.")
            wav, ms = await synthesize(Utterance(phrase, Priority.USER, 160, 85))
            return Response(wav, media_type="audio/wav", headers={"X-Synthesis-Ms": str(ms)})
        if kind == "qwen":
            try:
                inputs = json.loads(data)
                prompt = inputs["text"][:240]
                context = inputs.get("context", "")[:600]
                system = SYSTEM_PROMPTS[inputs.get("preset", "general")]
            except (KeyError, TypeError, ValueError) as error:
                raise HTTPException(422, "Supply a prompt and a supported preset.") from error
            def stream():
                start = perf_counter()
                first = None
                parts = []
                try:
                    for chunk in qwen.stream(f"{context}\n\n{prompt}" if context else prompt, system_prompt=system):
                        first = first or perf_counter()
                        parts.append(chunk)
                        yield json.dumps({"chunk": chunk}) + "\n"
                    elapsed = perf_counter() - start
                    output = "".join(parts)
                    tokens = qwen.count_tokens(output)
                    yield json.dumps({"output": output, "output_tokens": tokens,
                                      "first_token_ms": round((first - start) * 1000) if first else None,
                                      "processing_ms": round(elapsed * 1000),
                                      "tokens_per_second": round((tokens - 1) / (elapsed - (first - start)), 2)
                                      if tokens and tokens > 1 and first and elapsed > first - start else None}) + "\n"
                except Exception as error:
                    yield json.dumps({"error": str(error)}) + "\n"
            return StreamingResponse(stream(), media_type="application/x-ndjson")

        def execute():
            with test_lock:
                start = perf_counter()
                if kind in {"mirage", "ocr"}:
                    frame = data or vision.latest_frame()
                    if not frame:
                        raise HTTPException(409, "Start the camera or upload a JPEG.")
                    try:
                        with Image.open(io.BytesIO(frame)) as image:
                            if image.format != "JPEG" or max(image.size) > 640:
                                raise ValueError
                            image.verify()
                    except (ValueError, OSError, Image.DecompressionBombError) as error:
                        raise HTTPException(422, "Use a JPEG with a maximum edge of 640 pixels.") from error
                    result = assistant.describe(frame, "Describe the scene", read_text=kind == "ocr")
                    if result.vision is None:
                        raise HTTPException(503, result.text)
                    result = asdict(result)
                elif kind == "lys":
                    result = asdict(assistant.reconstruct_communication(
                        qwen, audio.prompts, data.decode()[:240], 60, [], "", ""))
                elif kind == "needle":
                    from assistant import TOOLS
                    with assistant.lock:
                        raw = assistant.router.complete(data.decode()[:240], max_new_tokens=128)
                        allowed = {tool["name"]: tool for tool in TOOLS}
                        calls = []
                        for call in raw.get("function_calls", []):
                            name, args = call.get("name"), call.get("arguments")
                            spec = allowed.get(name)
                            valid = bool(spec and isinstance(args, dict) and
                                         set(args) == set(spec["parameters"]["properties"]) and
                                         all(isinstance(value, str) for value in args.values()))
                            response = (assistant.dispatch(name, args, data.decode()[:240],
                                                           vision.latest_frame(), vision.stable(60))
                                        if valid else None)
                            calls.append({"tool": name, "arguments": args, "valid": valid,
                                          "output": asdict(response) if response else None})
                        result = {"calls": calls, "raw": raw}
                else:
                    raise HTTPException(404, "Unknown diagnostic.")
                return {"result": result, "processing_ms": round((perf_counter() - start) * 1000)}
        return await run_in_threadpool(execute)

    ui.app.add_api_route("/api/diagnostics/status", status, methods=["GET"])
    ui.app.add_api_route("/api/diagnostics/whisper", whisper, methods=["POST"])
    ui.app.add_api_route("/api/diagnostics/{kind}", run, methods=["POST"])
