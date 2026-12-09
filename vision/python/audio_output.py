"""Bluetooth client and centralized multi-device audio output manager."""

import asyncio
import json
import os
import socket
import tempfile
from pathlib import Path
from time import perf_counter

from speech import Priority, RUNTIME

BT_SOCK = RUNTIME / "bt" / "bt.sock"


def _bt_call_sync(payload, timeout=22.0):
    if not BT_SOCK.exists():
        return {"ok": False, "error": "Bluetooth daemon is not running (run setup-bt.sh)."}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(BT_SOCK))
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        chunks = []
        while True:
            data = sock.recv(8192)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
        return json.loads(b"".join(chunks).decode("utf-8").strip() or "{}")
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        sock.close()


async def bt_call(payload, timeout=22.0):
    return await asyncio.to_thread(_bt_call_sync, payload, timeout)


async def play_pipewire_wav(wav_bytes, sink_name, volume_pct=80):
    """Play WAV bytes directly to a PipeWire sink using pw-play."""
    if not sink_name:
        return {"ok": False, "ms": 0, "error": "No Bluetooth PipeWire sink active."}
    vol = max(0.0, min(1.0, int(volume_pct) / 100.0))
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
    started = perf_counter()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav_bytes)
        tmp_path = tmp.name
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "pw-play",
            "--target",
            sink_name,
            "--volume",
            f"{vol:.2f}",
            tmp_path,
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=45.0)
        elapsed_ms = round((perf_counter() - started) * 1000)
        if proc.returncode != 0:
            err = stderr.decode(errors="replace").strip() or f"pw-play exited {proc.returncode}"
            return {"ok": False, "ms": elapsed_ms, "error": err}
        return {"ok": True, "ms": elapsed_ms, "error": ""}
    except (OSError, TimeoutError) as exc:
        if proc and proc.returncode is None:
            proc.kill()
            await proc.wait()
        return {"ok": False, "ms": round((perf_counter() - started) * 1000), "error": str(exc)}
    finally:
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except OSError:
            pass


class AudioOutputManager:
    """Routes single-synthesized TTS WAVs to Phone, Bluetooth TWS, or Both."""

    def __init__(self):
        self.bt_process = None
        self.last_bt_latency_ms = None
        self.last_error = ""
        self.last_actual = []
        self.last_fallback_notice = ""

    async def status(self):
        return await bt_call({"cmd": "status"}, timeout=4.0)

    def resolve_destinations(self, config, bt_sink_active, priority, private=False):
        mode = config.get("output_mode", "phone")
        fallback = config.get("fallback_mode", "phone")
        private_fb = bool(config.get("private_fallback", False))
        safety_fb = bool(config.get("safety_fallback", True))
        has_bt = bool(bt_sink_active)
        notice = ""

        if mode == "phone":
            return ["phone"], notice
        if mode == "both":
            if has_bt:
                return ["phone", "bluetooth"], notice
            return ["phone"], "Bluetooth disconnected; playing on phone speaker only."
        # mode == "bluetooth"
        if has_bt:
            return ["bluetooth"], notice
        if priority <= Priority.PROXIMITY:
            if safety_fb:
                return ["phone"], "Bluetooth unavailable; safety alert routed to phone speaker."
            return [], "Bluetooth unavailable; safety alert held (safety fallback disabled)."
        if private and not private_fb:
            return [], "Bluetooth disconnected; private speech held (enable private fallback to play on phone)."
        if fallback == "phone":
            return ["phone"], "Bluetooth disconnected; fell back to phone speaker."
        if fallback == "wait":
            return [], "Waiting for Bluetooth earbuds to reconnect."
        return [], "Bluetooth disconnected; notify only."

    async def distribute(self, wav_bytes, text, synth_ms, sequence, priority,
                         send_phone_audio, send_event, private=False):
        st = await self.status()
        cfg = st.get("config", {}) if st.get("ok") else {}
        bt_sink = st.get("bt_sink_active", "") if st.get("ok") else ""
        requested = cfg.get("output_mode", "phone")
        bt_vol = int(cfg.get("bt_volume", 80))

        dests, notice = self.resolve_destinations(cfg, bt_sink, priority, private=private)
        self.last_actual = dests
        self.last_fallback_notice = notice
        await send_event(
            "audio_routing",
            requested_mode=requested,
            actual_destinations=dests,
            bt_sink=bt_sink,
            notice=notice,
        )
        if not dests:
            self.last_error = notice
            await send_event("error", message=notice)
            return False

        tasks = []
        if "phone" in dests:
            tasks.append(send_phone_audio(text, synth_ms, sequence, wav_bytes))
        if "bluetooth" in dests:
            tasks.append(self._play_bt(wav_bytes, bt_sink, bt_vol, send_event))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for res in results:
            if isinstance(res, Exception):
                self.last_error = str(res)
        return "phone" in dests

    async def _play_bt(self, wav_bytes, bt_sink, bt_vol, send_event):
        res = await play_pipewire_wav(wav_bytes, bt_sink, bt_vol)
        self.last_bt_latency_ms = res["ms"]
        if not res["ok"]:
            self.last_error = res["error"]
            await send_event("error", message=f"Bluetooth playback failed: {res['error']}")
        else:
            self.last_error = ""
            await send_event("bt_playback", ms=res["ms"], sink=bt_sink)
