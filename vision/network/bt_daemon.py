#!/usr/bin/env python3
"""Host-side BlueZ D-Bus + PipeWire manager for 141 on Arduino UNO Q."""

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

BLUEZ_SERVICE = "org.bluez"
OM_IFACE = "org.freedesktop.DBus.ObjectManager"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
BATTERY_IFACE = "org.bluez.Battery1"

DEFAULT_CONFIG = {
    "preferred_address": "",
    "auto_reconnect": True,
    "output_mode": "phone",
    "phone_volume": 85,
    "bt_volume": 80,
    "fallback_mode": "phone",
    "private_fallback": False,
    "safety_fallback": True,
}
MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def run_cmd(args, timeout=4):
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        return res.returncode == 0, res.stdout.strip(), res.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "", str(exc)


def list_pipewire_sinks():
    ok, out, _ = run_cmd(["pw-cli", "list-objects", "Node"])
    if not ok:
        return []
    sinks = []
    cur = {}
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("id "):
            if cur.get("media_class") == "Audio/Sink" and cur.get("name"):
                sinks.append(cur)
            cur = {"id": s.split()[1].rstrip(","), "name": "", "description": "", "media_class": ""}
        elif "=" in s and cur:
            k, _, v = s.partition("=")
            k = k.strip()
            v = v.strip().strip('"')
            if k == "node.name":
                cur["name"] = v
            elif k == "node.description":
                cur["description"] = v
            elif k == "media.class":
                cur["media_class"] = v
    if cur.get("media_class") == "Audio/Sink" and cur.get("name"):
        sinks.append(cur)
    return sinks


def apply_bt_sink_volume(volume_pct):
    vol = max(0.0, min(1.0, int(volume_pct) / 100.0))
    for sink in list_pipewire_sinks():
        if sink["name"].startswith("bluez_output."):
            run_cmd(["wpctl", "set-volume", str(sink["id"]), f"{vol:.2f}"])
            return True
    return False


class BlueZManager:
    def __init__(self, sock_path: Path, config_path: Path):
        self.sock_path = sock_path
        self.config_path = config_path
        self.lock = threading.RLock()
        self.events = deque(maxlen=40)
        self.config = self._load_config()
        self.manual_disconnect = False
        self.reconnect_attempts = 0
        self.next_reconnect_at = 0.0
        self.scan_timer = None
        self.bus = dbus.SystemBus()
        self.om = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, "/"), OM_IFACE)
        self.bus.add_signal_receiver(
            self._on_props_changed,
            dbus_interface=PROPS_IFACE,
            signal_name="PropertiesChanged",
            path_keyword="path",
        )
        self.add_event("service_started", "BlueZ + PipeWire manager started")

    def _load_config(self):
        cfg = dict(DEFAULT_CONFIG)
        if self.config_path.is_file():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                for k in DEFAULT_CONFIG:
                    if k in loaded:
                        cfg[k] = loaded[k]
            except (OSError, ValueError):
                pass
        return cfg

    def _save_config(self):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(self.config, indent=2), encoding="utf-8")

    def add_event(self, kind, detail, address=""):
        with self.lock:
            self.events.appendleft({
                "time": now_iso(),
                "type": kind,
                "detail": detail,
                "address": address,
            })

    def _objects(self):
        return self.om.GetManagedObjects()

    def _adapter(self):
        for path, ifaces in self._objects().items():
            if ADAPTER_IFACE in ifaces:
                return path, ifaces[ADAPTER_IFACE]
        return None, None

    def _device_path(self, address):
        if not MAC_RE.match(address or ""):
            raise ValueError("Invalid Bluetooth MAC address.")
        target = address.upper()
        for path, ifaces in self._objects().items():
            dev = ifaces.get(DEVICE_IFACE)
            if dev and str(dev.get("Address", "")).upper() == target:
                return path, dev
        raise KeyError(f"Bluetooth device {address} not found.")

    def _on_props_changed(self, interface, changed, invalidated, path=None):
        if interface != DEVICE_IFACE or "Connected" not in changed:
            return
        try:
            obj = self.bus.get_object(BLUEZ_SERVICE, path)
            props = dbus.Interface(obj, PROPS_IFACE).GetAll(DEVICE_IFACE)
        except dbus.DBusException:
            return
        addr = str(props.get("Address", ""))
        name = str(props.get("Name") or props.get("Alias") or addr)
        connected = bool(changed["Connected"])
        with self.lock:
            pref = self.config.get("preferred_address", "").upper()
            if connected:
                self.reconnect_attempts = 0
                self.next_reconnect_at = 0.0
                self.manual_disconnect = False
                self.add_event("connected", f"Connected to {name}", addr)
                threading.Thread(target=self._on_bt_connected, daemon=True).start()
            else:
                self.add_event("disconnected", f"Disconnected from {name}", addr)
                if addr.upper() == pref and self.config.get("auto_reconnect") and not self.manual_disconnect:
                    self.reconnect_attempts = 0
                    self.next_reconnect_at = time.monotonic() + 5.0

    def _on_bt_connected(self):
        time.sleep(1.2)
        with self.lock:
            vol = self.config.get("bt_volume", 80)
        apply_bt_sink_volume(vol)

    def tick_reconnect(self):
        with self.lock:
            pref = self.config.get("preferred_address", "").upper()
            if not pref or not self.config.get("auto_reconnect") or self.manual_disconnect:
                return True
            if self.reconnect_attempts >= 10:
                return True
            now = time.monotonic()
            if self.next_reconnect_at == 0.0 or now < self.next_reconnect_at:
                return True
        try:
            _, adapter = self._adapter()
            if not adapter or not bool(adapter.get("Powered")):
                return True
            path, dev = self._device_path(pref)
            if bool(dev.get("Connected")):
                with self.lock:
                    self.reconnect_attempts = 0
                    self.next_reconnect_at = 0.0
                return True
            if not bool(dev.get("Paired")):
                return True
            with self.lock:
                self.reconnect_attempts += 1
                attempt = self.reconnect_attempts
                delay = min(60, 5 * (2 ** min(4, attempt - 1)))
                self.next_reconnect_at = time.monotonic() + delay
                self.add_event("reconnect_attempt", f"Auto-reconnect attempt {attempt}", pref)
            threading.Thread(target=self._try_connect_async, args=(path, pref), daemon=True).start()
        except (KeyError, ValueError, dbus.DBusException):
            pass
        return True

    def _try_connect_async(self, path, addr):
        try:
            dev_iface = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), DEVICE_IFACE)
            dev_iface.Connect(timeout=10)
        except dbus.DBusException as exc:
            self.add_event("reconnect_failed", f"Reconnect failed: {exc.get_dbus_name()}", addr)

    def get_status(self):
        adapter_path, adapter = self._adapter()
        sinks = list_pipewire_sinks()
        bt_sinks = [s for s in sinks if s["name"].startswith("bluez_output.")]
        ok_bluez, bluez_state, _ = run_cmd(["systemctl", "is-active", "bluetooth"])
        ok_pw, _, _ = run_cmd(["pw-cli", "info", "0"])
        devices = []
        pref = self.config.get("preferred_address", "").upper()
        for path, ifaces in self._objects().items():
            dev = ifaces.get(DEVICE_IFACE)
            if not dev:
                continue
            addr = str(dev.get("Address", ""))
            uuids = [str(u).lower() for u in dev.get("UUIDs", [])]
            has_audio = any(u.startswith(("0000110b", "0000110e", "0000111e", "0000111f")) for u in uuids)
            bat = ifaces.get(BATTERY_IFACE)
            battery_pct = int(bat["Percentage"]) if bat and "Percentage" in bat else None
            connected = bool(dev.get("Connected", False))
            devices.append({
                "address": addr,
                "name": str(dev.get("Name") or dev.get("Alias") or addr),
                "paired": bool(dev.get("Paired", False)),
                "trusted": bool(dev.get("Trusted", False)),
                "connected": connected,
                "rssi": int(dev["RSSI"]) if "RSSI" in dev else None,
                "battery": battery_pct,
                "audio_capable": has_audio or not uuids,
                "is_preferred": addr.upper() == pref and bool(pref),
                "profile": "A2DP Sink" if (connected and bt_sinks) else ("Connected" if connected else "Disconnected"),
            })
        devices.sort(key=lambda d: (not d["connected"], not d["is_preferred"], not d["paired"], d["name"].lower()))
        return {
            "ok": True,
            "adapter": {
                "available": adapter is not None,
                "path": str(adapter_path or ""),
                "address": str(adapter.get("Address", "")) if adapter else "",
                "name": str(adapter.get("Name", "")) if adapter else "",
                "powered": bool(adapter.get("Powered", False)) if adapter else False,
                "discovering": bool(adapter.get("Discovering", False)) if adapter else False,
            },
            "services": {
                "bluez": bluez_state if ok_bluez else "inactive",
                "pipewire": "active" if ok_pw else "unavailable",
            },
            "sinks": sinks,
            "bt_sink_active": bt_sinks[0]["name"] if bt_sinks else "",
            "devices": devices,
            "config": dict(self.config),
            "events": list(self.events),
        }

    def handle(self, req):
        cmd = req.get("cmd", "")
        if cmd == "status":
            return self.get_status()
        if cmd == "power":
            path, _ = self._adapter()
            if not path:
                return {"ok": False, "error": "No Bluetooth adapter found."}
            enabled = bool(req.get("enabled"))
            props = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), PROPS_IFACE)
            props.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(enabled))
            self.add_event("power", f"Bluetooth {'enabled' if enabled else 'disabled'}")
            return {"ok": True, "powered": enabled}
        if cmd == "scan":
            path, adapter = self._adapter()
            if not path or not bool(adapter.get("Powered")):
                return {"ok": False, "error": "Enable Bluetooth before scanning."}
            adp = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), ADAPTER_IFACE)
            seconds = max(3, min(15, int(req.get("seconds", 8))))
            try:
                adp.StartDiscovery()
            except dbus.DBusException as exc:
                if "InProgress" not in str(exc):
                    return {"ok": False, "error": str(exc)}
            self.add_event("scan_started", f"Scanning for {seconds}s")
            if self.scan_timer:
                self.scan_timer.cancel()
            self.scan_timer = threading.Timer(seconds, self._stop_discovery, args=(path,))
            self.scan_timer.daemon = True
            self.scan_timer.start()
            return {"ok": True, "scanning": True}
        if cmd == "pair":
            addr = req.get("address", "")
            path, dev = self._device_path(addr)
            dev_iface = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), DEVICE_IFACE)
            if not bool(dev.get("Paired")):
                dev_iface.Pair(timeout=20)
            props = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), PROPS_IFACE)
            props.Set(DEVICE_IFACE, "Trusted", dbus.Boolean(True))
            if req.get("connect", True):
                with self.lock:
                    self.manual_disconnect = False
                dev_iface.Connect(timeout=15)
            with self.lock:
                self.config["preferred_address"] = addr.upper()
                self._save_config()
            self.add_event("paired", f"Paired and trusted {addr}", addr)
            return {"ok": True}
        if cmd == "trust":
            addr = req.get("address", "")
            path, _ = self._device_path(addr)
            props = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), PROPS_IFACE)
            props.Set(DEVICE_IFACE, "Trusted", dbus.Boolean(bool(req.get("trusted", True))))
            return {"ok": True}
        if cmd == "connect":
            addr = req.get("address", "")
            path, _ = self._device_path(addr)
            with self.lock:
                self.manual_disconnect = False
                self.reconnect_attempts = 0
                self.next_reconnect_at = 0.0
            dev_iface = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), DEVICE_IFACE)
            dev_iface.Connect(timeout=15)
            with self.lock:
                if not self.config.get("preferred_address"):
                    self.config["preferred_address"] = addr.upper()
                    self._save_config()
            return {"ok": True}
        if cmd == "disconnect":
            addr = req.get("address", "")
            path, _ = self._device_path(addr)
            with self.lock:
                self.manual_disconnect = True
                self.next_reconnect_at = 0.0
            dev_iface = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), DEVICE_IFACE)
            dev_iface.Disconnect()
            return {"ok": True}
        if cmd == "forget":
            addr = req.get("address", "")
            path, _ = self._device_path(addr)
            adp_path, _ = self._adapter()
            adp = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, adp_path), ADAPTER_IFACE)
            adp.RemoveDevice(path)
            with self.lock:
                if self.config.get("preferred_address", "").upper() == addr.upper():
                    self.config["preferred_address"] = ""
                    self._save_config()
            self.add_event("forgotten", f"Removed {addr}", addr)
            return {"ok": True}
        if cmd == "set_config":
            with self.lock:
                for k in DEFAULT_CONFIG:
                    if k in req:
                        if k == "preferred_address" and req[k] and not MAC_RE.match(str(req[k])):
                            continue
                        self.config[k] = req[k].upper() if k == "preferred_address" else req[k]
                self._save_config()
                if "bt_volume" in req:
                    apply_bt_sink_volume(self.config["bt_volume"])
            return {"ok": True, "config": dict(self.config)}
        if cmd == "reconnect_now":
            with self.lock:
                self.manual_disconnect = False
                self.reconnect_attempts = 0
                self.next_reconnect_at = time.monotonic()
            self.tick_reconnect()
            return {"ok": True}
        return {"ok": False, "error": f"Unknown command: {cmd}"}

    def _stop_discovery(self, path):
        try:
            adp = dbus.Interface(self.bus.get_object(BLUEZ_SERVICE, path), ADAPTER_IFACE)
            adp.StopDiscovery()
            self.add_event("scan_stopped", "Scan completed")
        except dbus.DBusException:
            pass


def serve_socket(manager: BlueZManager):
    sock_path = manager.sock_path
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    if sock_path.exists():
        sock_path.unlink()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    os.chmod(sock_path, 0o666)
    srv.listen(8)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle_client, args=(conn, manager), daemon=True).start()


def handle_client(conn, manager):
    try:
        data = b""
        while b"\n" not in data and len(data) < 65536:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        req = json.loads(data.decode("utf-8").strip() or "{}")
        resp = manager.handle(req)
    except Exception as exc:
        resp = {"ok": False, "error": str(exc)}
    try:
        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
    finally:
        conn.close()


def main():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    sock_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/home/arduino/ArduinoApps/141-vision/runtime/bt/bt.sock")
    cfg_path = Path.home() / ".local" / "share" / "141-bt" / "config.json"
    manager = BlueZManager(sock_path, cfg_path)
    threading.Thread(target=serve_socket, args=(manager,), daemon=True).start()
    GLib.timeout_add_seconds(3, manager.tick_reconnect)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
