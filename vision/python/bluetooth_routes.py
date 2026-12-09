"""FastAPI routes for BlueZ Bluetooth management and multi-device audio diagnostics."""

from fastapi import HTTPException, Request

from audio_output import bt_call, play_pipewire_wav
from speech import Priority, Utterance, synthesize


def install(ui, output_manager):
    async def bt_status() -> dict:
        st = await output_manager.status()
        st["routing"] = {
            "requested_mode": st.get("config", {}).get("output_mode", "phone"),
            "actual_destinations": output_manager.last_actual,
            "last_bt_latency_ms": output_manager.last_bt_latency_ms,
            "last_error": output_manager.last_error,
            "last_notice": output_manager.last_fallback_notice,
        }
        return st

    async def bt_action(request: Request, cmd: str) -> dict:
        ctype = request.headers.get("content-type", "")
        body = await request.json() if ctype.startswith("application/json") else {}
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected JSON object.")
        body["cmd"] = cmd
        res = await bt_call(body)
        if not res.get("ok"):
            raise HTTPException(400, res.get("error", "Bluetooth action failed."))
        return res

    async def bt_power(request: Request) -> dict:
        return await bt_action(request, "power")

    async def bt_scan(request: Request) -> dict:
        return await bt_action(request, "scan")

    async def bt_pair(request: Request) -> dict:
        return await bt_action(request, "pair")

    async def bt_trust(request: Request) -> dict:
        return await bt_action(request, "trust")

    async def bt_connect(request: Request) -> dict:
        return await bt_action(request, "connect")

    async def bt_disconnect(request: Request) -> dict:
        return await bt_action(request, "disconnect")

    async def bt_forget(request: Request) -> dict:
        return await bt_action(request, "forget")

    async def bt_config(request: Request) -> dict:
        return await bt_action(request, "set_config")

    async def bt_reconnect(request: Request) -> dict:
        return await bt_action(request, "reconnect_now")

    async def audio_test(request: Request) -> dict:
        body = await request.json()
        test_type = str(body.get("test", "bluetooth"))
        st = await output_manager.status()
        bt_sink = st.get("bt_sink_active", "") if st.get("ok") else ""
        cfg = st.get("config", {}) if st.get("ok") else {}
        bt_vol = int(cfg.get("bt_volume", 80))

        if test_type == "reconnect":
            res = await bt_call({"cmd": "reconnect_now"})
            return {"ok": res.get("ok", False), "test": "reconnect", "detail": res}

        if test_type == "fallback":
            dests, notice = output_manager.resolve_destinations(
                {**cfg, "output_mode": "bluetooth"}, "", Priority.USER, private=False
            )
            priv_dests, priv_notice = output_manager.resolve_destinations(
                {**cfg, "output_mode": "bluetooth"}, "", Priority.USER, private=True
            )
            return {
                "ok": True,
                "test": "fallback",
                "normal_destinations": dests,
                "normal_notice": notice,
                "private_destinations": priv_dests,
                "private_notice": priv_notice,
            }

        wav, synth_ms = await synthesize(Utterance("141 audio routing test.", Priority.USER, 160, 85))
        if test_type == "bluetooth":
            if not bt_sink:
                return {"ok": False, "test": "bluetooth", "error": "No Bluetooth audio sink connected."}
            res = await play_pipewire_wav(wav, bt_sink, bt_vol)
            return {"ok": res["ok"], "test": "bluetooth", "synth_ms": synth_ms, **res}

        return {"ok": True, "test": test_type, "synth_ms": synth_ms, "bt_sink": bt_sink}

    ui.app.add_api_route("/api/bluetooth/status", bt_status, methods=["GET"])
    ui.app.add_api_route("/api/bluetooth/power", bt_power, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/scan", bt_scan, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/pair", bt_pair, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/trust", bt_trust, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/connect", bt_connect, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/disconnect", bt_disconnect, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/forget", bt_forget, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/config", bt_config, methods=["POST"])
    ui.app.add_api_route("/api/bluetooth/reconnect", bt_reconnect, methods=["POST"])
    ui.app.add_api_route("/api/audio/test", audio_test, methods=["POST"])
