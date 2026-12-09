"""Telegram bot notifications and remote MCU commands for 141 on Arduino UNO Q."""

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from os import environ

from speech import RUNTIME


LOG = logging.getLogger(__name__)
CONFIG_PATH = RUNTIME / "telegram.json"
POLL_INTERVAL = 2.0


def load_telegram_config():
    """Load Telegram bot token and chat ID from env vars or runtime/telegram.json."""
    token = environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat_id:
        return token, chat_id
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            token = token or str(data.get("bot_token", "")).strip()
            chat_id = chat_id or str(data.get("chat_id", "")).strip()
        except (OSError, ValueError, TypeError) as error:
            LOG.warning("Could not read %s: %s", CONFIG_PATH, error)
    return token, chat_id


def format_distance(dist_mm) -> str:
    try:
        dist_int = int(dist_mm)
    except (TypeError, ValueError):
        return "N/A"
    return "N/A" if dist_int < 0 or dist_int >= 8000 else f"{dist_int} mm"


def format_status_reply(raw_status: str) -> str:
    parts = raw_status.split("|")
    if len(parts) != 7:
        return f"Raw device status: {raw_status}"
    imu_ok, tof_ok, dist_mm, motor_on, accel_g, tilt_deg, state = parts
    return (
        "Assistive Device Status (Arduino UNO Q)\n"
        f"IMU: {'OK' if imu_ok == '1' else 'ERR'} (|a|={accel_g} g, tilt={tilt_deg} deg)\n"
        f"ToF: {'OK' if tof_ok == '1' else 'ERR'} (distance={format_distance(dist_mm)})\n"
        f"Vibration Motor: {'ON' if motor_on == '1' else 'OFF'}\n"
        f"Fall state: {state}"
    )


class TelegramNotifier:
    """Background Telegram poller and Arduino Bridge fall-alert notifier."""

    def __init__(self, sensors=None, bridge=None):
        self.sensors = sensors
        self.bridge = bridge
        self.token, self.chat_id = load_telegram_config()
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.token else ""
        self.last_update_id = 0
        self.sent_startup = False
        self._stop = threading.Event()
        self._thread = None

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def send_telegram(self, text: str) -> bool:
        if not self.enabled:
            return False
        try:
            data = urllib.parse.urlencode({
                "chat_id": self.chat_id,
                "text": text,
            }).encode("utf-8")
            req = urllib.request.Request(f"{self.base_url}/sendMessage", data=data, method="POST")
            with urllib.request.urlopen(req, timeout=8) as resp:
                return resp.status == 200
        except Exception as exc:
            LOG.warning("[TG ERROR] send failed: %s", exc)
            return False

    @staticmethod
    def linux_started() -> bool:
        return True

    def on_fall_alert(self, impact_g: float, tilt_deg: float, dist_mm: int) -> None:
        if self.sensors is not None:
            self.sensors.motion(False, True)
        msg = (
            "FALL ALERT DETECTED! (Arduino UNO Q)\n"
            f"Peak impact: {float(impact_g):.2f} g\n"
            f"Tilt change: {float(tilt_deg):.1f} deg\n"
            f"Front ToF distance: {format_distance(dist_mm)}"
        )
        LOG.info("[FALL] Sending Telegram alert -> %r", msg)
        threading.Thread(target=self.send_telegram, args=(msg,), daemon=True).start()

    def register(self, bridge) -> None:
        self.bridge = bridge
        bridge.provide("linux_started", self.linux_started)
        bridge.provide("on_fall_alert", self.on_fall_alert)

    def _call_bridge(self, method: str):
        if self.bridge is None:
            raise RuntimeError("Arduino Bridge is not connected.")
        return self.bridge.call(method).result()

    def poll_commands(self) -> None:
        if not self.enabled:
            return
        url = f"{self.base_url}/getUpdates?limit=5&timeout=0&offset={self.last_update_id + 1}"
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return

        if not payload.get("ok"):
            return

        for update in payload.get("result", []):
            uid = int(update.get("update_id", 0))
            if uid > self.last_update_id:
                self.last_update_id = uid

            msg = update.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id", ""))
            text = (msg.get("text") or "").strip().lower()

            if chat_id != str(self.chat_id):
                continue

            if text == "/ping":
                self.send_telegram("Arduino UNO Q Telegram bot is online!")
            elif text == "/status":
                try:
                    raw = self._call_bridge("get_status")
                    self.send_telegram(format_status_reply(str(raw)))
                except Exception as exc:
                    self.send_telegram(f"Could not read MCU status: {exc}")
            elif text == "/calibrate":
                try:
                    res = self._call_bridge("recalibrate_imu")
                    self.send_telegram(str(res))
                except Exception as exc:
                    self.send_telegram(f"Calibration failed: {exc}")
            elif text == "/test":
                self.on_fall_alert(3.15, 78.0, 420)

    def _run(self) -> None:
        last_poll_time = 0.0
        while not self._stop.is_set():
            if not self.sent_startup:
                self.sent_startup = self.send_telegram(
                    "Arduino UNO Q Assistive Device Online! (/status, /calibrate, /test)"
                )
            now = time.time()
            if now - last_poll_time >= POLL_INTERVAL:
                last_poll_time = now
                self.poll_commands()
            self._stop.wait(0.2)

    def start(self) -> None:
        if not self.enabled:
            LOG.info("Telegram notifications disabled (set TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID or %s).", CONFIG_PATH)
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="telegram-notifier", daemon=True)
        self._thread.start()
