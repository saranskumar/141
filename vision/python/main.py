import io
from threading import Lock
from time import perf_counter

from arduino.app_bricks.object_detection import ObjectDetection
from arduino.app_bricks.web_ui import WebUI
from arduino.app_utils import App
from fastapi import HTTPException, Request
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from audio import AudioService
from context import VisionContext


MAX_FRAME_BYTES = 256 * 1024
MAX_FRAME_EDGE = 640
detector = ObjectDetection()
inference_lock = Lock()
ui = WebUI()
vision = VisionContext()
audio = AudioService(vision)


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
        results = detector.detect(bytes(frame), image_type="jpeg", confidence=0.5)
        inference_ms = round((perf_counter() - start) * 1000)
        if results is not None:
            vision.update(results["detection"], width)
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
App.run()
