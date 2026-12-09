import io
import logging
from threading import Lock
from time import perf_counter

from arduino.app_bricks.object_detection import ObjectDetection
from arduino.app_bricks.web_ui import WebUI
from arduino.app_utils import App, Bridge
from fastapi import HTTPException, Request
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from audio import AudioService
from audio_output import AudioOutputManager
from bluetooth_routes import install as install_bluetooth
from diagnostics import install as install_diagnostics
from assistant import Assistant
from cactus_runtime import CactusRuntime
from context import VisionContext
from qwen_runtime import QwenRuntime
from safety import SensorContext
from telegram_notifier import TelegramNotifier


MAX_FRAME_BYTES = 256 * 1024
MAX_FRAME_EDGE = 640
detector = ObjectDetection()
inference_lock = Lock()
ui = WebUI()
vision = VisionContext()
runtime = CactusRuntime()
sensors = SensorContext()
assistant = Assistant(runtime, vision, sensors)
qwen = QwenRuntime()
output_manager = AudioOutputManager()
audio = AudioService(vision, runtime, assistant, sensors, qwen, output_manager=output_manager)
telegram = TelegramNotifier(sensors=sensors, bridge=Bridge)

try:
    sensors.register(Bridge)
    telegram.register(Bridge)
except (OSError, RuntimeError, ValueError) as error:
    logging.warning("Arduino Bridge sensor callbacks unavailable: %s", error)

telegram.start()


def detect(frame: bytearray) -> dict:
    try:
        with Image.open(io.BytesIO(frame)) as image:
            if image.format != "JPEG":
                raise HTTPException(415, "Send a JPEG frame.")
            if max(image.size) > MAX_FRAME_EDGE:
                raise HTTPException(413, "Frame dimensions exceed 640 pixels.")
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Could not read the JPEG frame.") from error

    if not inference_lock.acquire(blocking=False):
        raise HTTPException(429, "UNO Q is still processing a frame.")
    try:
        start = perf_counter()
        jpeg = bytes(frame)
        results = detector.detect(jpeg, image_type="jpeg", confidence=0.5)
        inference_ms = round((perf_counter() - start) * 1000)
        if results is not None:
            vision.update(results["detection"], width, jpeg)
    finally:
        inference_lock.release()

    if results is None:
        raise HTTPException(503, "UNO Q did not return a detection result.")
    return {
        "width": width,
        "height": height,
        "inference_ms": inference_ms,
        "detections": results["detection"],
    }


async def detect_frame(request: Request) -> dict:
    if request.headers.get("content-type") != "image/jpeg":
        raise HTTPException(415, "Send a JPEG frame.")
    frame = bytearray()
    async for chunk in request.stream():
        if len(frame) + len(chunk) > MAX_FRAME_BYTES:
            raise HTTPException(413, "JPEG exceeds 256 KB.")
        frame.extend(chunk)
    return await run_in_threadpool(detect, frame)


ui.expose_api("POST", "/api/detect", detect_frame)
ui.app.add_api_websocket_route("/ws/audio", audio.connect)
install_diagnostics(ui, audio, assistant, vision, sensors, qwen)
install_bluetooth(ui, output_manager)
App.run()
