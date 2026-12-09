"""Modular prompt and compact context builder for Qwen3.5-0.8B."""

import json
import re
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"


def _read(name):
    return (PROMPTS_DIR / name).read_text(encoding="utf-8").strip()


class PromptBuilder:
    def __init__(self):
        self.core = _read("core.txt")
        self.modes = {
            "assistant": _read("assistant.txt"),
            "communication": _read("communication.txt"),
            "awareness": _read("awareness.txt"),
            "clarification": _read("clarification.txt"),
        }
        self.tools = _read("tools.txt")
        self.examples = json.loads(_read("examples.json"))

    def build_system_prompt(self, mode, include_tools=False, clarifying=False):
        parts = [self.core]
        mode_key = "clarification" if (mode == "communication" and clarifying) else mode
        if mode_key in self.modes:
            parts.append(self.modes[mode_key])
        if include_tools and mode == "assistant":
            parts.append(self.tools)
        if mode == "communication":
            exs = self.examples.get("communication", [])[:4]
            lines = ["Examples:"]
            for ex in exs:
                lines.append(f"{ex['input']!r} -> {json.dumps(ex['output'], separators=(',', ':'))}")
            parts.append("\n".join(lines))
        return "\n\n".join(parts)

    @staticmethod
    def build_context(mode, transcript, objects=None, distance_mm=None,
                      motion=None, recent=None, pending_clarification="",
                      previous_draft="", available_tools=None):
        ctx = {"mode": mode, "transcript": transcript}
        if objects:
            ctx["objects"] = [
                {"label": o.label, "position": o.position, "confidence": round(o.confidence, 2)}
                for o in objects[:5]
            ]
        if distance_mm is not None:
            ctx["distance_mm"] = distance_mm
            ctx["distance_valid"] = True
        if motion is not None:
            moving, fall = motion
            ctx["moving"] = bool(moving)
            ctx["fall_detected"] = bool(fall)
        if pending_clarification:
            ctx["pending_clarification"] = pending_clarification
        if previous_draft:
            ctx["previous_draft"] = previous_draft
        if recent:
            ctx["recent_context"] = list(recent)[-3:]
        if available_tools:
            ctx["available_tools"] = list(available_tools)
        return json.dumps(ctx, separators=(",", ":"))


def parse_lys_json(raw_text, fallback_text=""):
    """Extract and validate structured LYS JSON output from Qwen with safe fallback."""
    cleaned = raw_text.strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            action = str(data.get("action", "")).strip().lower()
            message = str(data.get("message", "")).strip()
            if action in {"propose", "clarify", "retry"} and message:
                return {
                    "action": action,
                    "message": message[:200],
                    "requires_confirmation": action == "propose",
                }
        except (ValueError, TypeError):
            pass
    # Deterministic fallback: never expose raw JSON or unparsed thinking
    text = re.sub(r"[`{}\"]", "", cleaned).strip()
    if text and len(text) <= 180:
        return {"action": "propose", "message": text, "requires_confirmation": True}
    if fallback_text:
        return {"action": "propose", "message": fallback_text[:180], "requires_confirmation": True}
    return {"action": "retry", "message": "Could you repeat that?", "requires_confirmation": False}
