import logging
import re
from dataclasses import dataclass
from functools import cached_property
from threading import Lock
from time import perf_counter

from context import POSITIONS, answer, interpret
from prompt_builder import parse_lys_json


LOG = logging.getLogger(__name__)
PHRASES = {
    "water": "I would like some water, please.",
    "food": "I would like something to eat, please.",
    "help": "I need some help, please.",
    "restroom": "I need to use the restroom, please.",
}


def communication_draft(text, objects, previous):
    cleaned = re.sub(r"^(?:(?:um|uh|erm)[,\s]+)+", "", text.strip(), flags=re.I).strip(" .,")
    normalized = cleaned.casefold()
    if normalized in {"another one", "same again", "same please"}:
        return previous or ""
    if re.fullmatch(r"(?:i )?(?:need|want|would like|can i have) (?:that|this)(?: one)?(?: please)?", normalized):
        labels = {item.label for item in objects or []}
        if len(labels) == 1:
            return f"Could you pass me the {labels.pop()}, please?"
        return ""
    aliases = {"bathroom": "restroom", "toilet": "restroom", "drink of water": "water"}
    short = normalized.removesuffix(" please")
    if short in PHRASES or short in aliases:
        return PHRASES[aliases.get(short, short)]
    fragment = re.fullmatch(r"(?:i )?(need|want)\s+(.{1,130}?)\s*(?:,?\s+please)?", cleaned, flags=re.I)
    if fragment:
        verb = "need" if fragment[1].lower() == "need" else "would like"
        return f"I {verb} {fragment[2].strip(' ,.!?')}, please."
    return cleaned[:160]


def tool(name, description, **arguments):
    return {"name": name, "description": description, "parameters": {
        "type": "object", "properties": arguments, "required": list(arguments),
        "additionalProperties": False,
    }}


TOOLS = [
    tool("current_detections", "List the currently visible objects, optionally only in front, on the left, or on the right.",
         position={"enum": ["any", "center", "left", "right"]}),
    tool("describe_scene", "Describe the camera scene, or answer a question about colors, attributes, and spatial relationships.",
         question={"type": "string", "description": "The visual question in the user's words."}),
    tool("read_visible_text", "Read visible writing, print, signs or labels in the camera image."),
    tool("locate_object", "Find the position of a specified visible object, or answer whether it is visible.",
         object_name={"type": "string"}),
    tool("distance_measurement", "Report the latest physical distance measured by the distance sensor."),
    tool("motion_status", "Report motion or possible fall status reported by the motion sensor."),
    tool("communication_assistance", "Draft a first-person request when a speech fragment asks for water, food, help or the restroom.",
         need={"enum": list(PHRASES)}),
    tool("speak_response", "Draft the exact words the user explicitly asked to say aloud.",
         text={"type": "string", "description": "Copy the user's requested wording verbatim."}),
]


@dataclass
class Response:
    text: str = ""
    confirmation: str = ""
    clarification: str = ""
    vision: dict | None = None
    llm_ms: int | None = None


def strings(value):
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [item for child in value for item in strings(child)]
    if isinstance(value, dict):
        return [item for child in value.values() for item in strings(child)]
    return []


class Assistant:
    def __init__(self, runtime, vision, sensors):
        self.runtime = runtime
        self.vision = vision
        self.sensors = sensors
        self.lock = Lock()

    @cached_property
    def router(self):
        return self.runtime.agent(TOOLS)

    def respond(self, text, confidence, mode="awareness", previous=""):
        with self.lock:
            if mode == "communication":
                draft = communication_draft(text, self.vision.stable(confidence), previous)
                return Response(confirmation=draft) if draft else Response("Please name the item or tell me what you want to say.")
            return self.route(text, confidence)

    def reconstruct_communication(self, qwen, prompt_builder, text, confidence,
                                  recent=None, pending_clarification="", previous_draft=""):
        """LYS-inspired speech reconstruction using local Qwen3.5-0.8B and live context."""
        stable = self.vision.stable(confidence)
        distance = self.sensors.get("distance")
        motion = self.sensors.get("motion")
        system_prompt = prompt_builder.build_system_prompt(
            "communication", clarifying=bool(pending_clarification)
        )
        context_json = prompt_builder.build_context(
            "communication",
            text,
            objects=stable,
            distance_mm=distance if any(w in text.lower() for w in ("far", "close", "near", "distance")) else None,
            motion=motion if any(w in text.lower() for w in ("fall", "hurt", "pain", "help")) else None,
            recent=recent if (pending_clarification or previous_draft) else None,
            pending_clarification=pending_clarification,
            previous_draft=previous_draft,
        )
        fallback = communication_draft(text, stable, previous_draft)
        started = perf_counter()
        try:
            raw = qwen.complete(system_prompt, context_json, max_tokens=96, temperature=0.2)
            llm_ms = round((perf_counter() - started) * 1000)
            parsed = parse_lys_json(raw, fallback_text=fallback)
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            LOG.warning("Qwen LYS reconstruction failed: %s", error)
            llm_ms = round((perf_counter() - started) * 1000)
            if fallback:
                parsed = {"action": "propose", "message": fallback, "requires_confirmation": True}
            else:
                parsed = {"action": "retry", "message": "Could you repeat that?", "requires_confirmation": False}
        action = parsed["action"]
        if action == "propose":
            return Response(confirmation=parsed["message"], llm_ms=llm_ms)
        if action == "clarify":
            return Response(clarification=parsed["message"], llm_ms=llm_ms)
        return Response(text=parsed["message"], llm_ms=llm_ms)

    def route(self, text, confidence):
        # Hold the camera frame from request time while the model routes the question.
        frame = self.vision.latest_frame()
        stable = self.vision.stable(confidence)
        command, target = interpret(text)
        normalized = text.lower().strip()
        # Route explicit camera and sensor requests directly so a model cannot substitute an unrelated tool.
        if command in {"describe", "position"}:
            return Response(answer(command, target, stable))
        if command == "find":
            return self.dispatch("locate_object", {"object_name": target}, text, frame, stable)
        where = re.fullmatch(r"where (?:is|are) (?:the |a |an )?([a-z][a-z -]{0,35})[?.!]*", normalized)
        if where:
            return self.dispatch("locate_object", {"object_name": where[1].strip()}, text, frame, stable)
        if re.search(r"\b(?:read|ocr)\b.*\b(?:text|label|sign|writing|camera)\b", normalized):
            return self.dispatch("read_visible_text", {}, text, frame, stable)
        if re.search(r"\b(?:describe|what is|what's)\b.*\bscene\b|\b(?:what|which) colou?r\b", normalized):
            return self.dispatch("describe_scene", {}, text, frame, stable)
        if re.search(r"\b(?:how far|distance)\b", normalized):
            return self.dispatch("distance_measurement", {}, text, frame, stable)
        if re.search(r"\b(?:motion|fall)\s+(?:sensor|status)\b", normalized):
            return self.dispatch("motion_status", {}, text, frame, stable)
        try:
            result = self.router.complete(text, max_new_tokens=128)
            for call in result.get("function_calls", []):
                response = self.dispatch(call["name"], call["arguments"], text, frame, stable)
                if response is not None:
                    return response
        except (ImportError, OSError, RuntimeError, TypeError, ValueError) as error:
            LOG.warning("Cactus assistant request failed: %s", error)

        if command != "unknown":
            return Response(answer(command, target, stable))
        # A short ambiguous phrase can propose a draft, but cannot trigger speech.
        words = set(re.findall(r"[a-z]+", text.lower()))
        needs = words.intersection(PHRASES)
        if len(words) <= 4 and len(needs) == 1:
            return Response(confirmation=PHRASES[needs.pop()])
        return Response("I couldn't match that request. Try asking about the scene, visible text, or an object's location.")

    def dispatch(self, name, args, text, frame, stable):
        if name == "current_detections":
            position = args.get("position", "any")
            if position not in {*POSITIONS, "any"}:
                return None
            return Response(answer("describe" if position == "any" else "position", position, stable))
        if name in {"describe_scene", "read_visible_text"}:
            return self.describe(frame, text, read_text=name == "read_visible_text")
        if name == "locate_object":
            label = str(args.get("object_name", "")).lower().strip()[:40]
            if not label:
                return None
            matches = [item for item in stable or [] if item.label == label]
            if matches:
                return Response(answer("find", label, matches))
            return self.describe(frame, text, target=label)
        if name == "distance_measurement":
            distance = self.sensors.get("distance")
            return Response("No recent distance sensor reading is available." if distance is None
                            else f"The distance sensor reports {distance / 10:g} centimeters.")
        if name == "motion_status":
            motion = self.sensors.get("motion")
            if motion is None:
                return Response("No recent motion or fall sensor reading is available.")
            moving, fall = motion
            return Response("The motion sensor reports a possible fall." if fall else
                            "The motion sensor reports movement." if moving else
                            "The motion sensor reports no movement.")
        if name == "communication_assistance":
            need = args.get("need")
            phrase = PHRASES.get(need) if need in re.findall(r"[a-z]+", text.lower()) else None
            if phrase:
                return Response(confirmation=phrase)
        if name == "speak_response":
            phrase = str(args.get("text", "")).strip()[:160]
            if (phrase and phrase.casefold() in text.casefold()
                    and re.match(r"^(?:please\s+)?(?:say|speak)\b", text, re.I)):
                return Response(confirmation=phrase)
        return None

    def describe(self, frame, question, *, read_text=False, target=None):
        if frame is None:
            return Response("I don't have a recent camera image. Start the camera and try again.")
        options = {"sections": ["text"], "text_conf": 0.22} if read_text else {
            "sections": ["scene", "objects", "relations"], "max_objects": 8,
        }
        try:
            result = self.runtime.mirage.describe(frame, language="en", max_tokens=256, **options)
        except (ImportError, OSError, RuntimeError, TypeError, ValueError) as error:
            LOG.warning("Mirage request failed: %s", error)
            return Response("Mirage couldn't analyze this image.")
        if read_text:
            lines = [line.get("string", "") for line in result.get("text", []) if isinstance(line, dict)]
            visible = " ".join(line for line in lines if any(character.isalnum() for character in line))
            return Response(f"I read {visible}." if visible else "I couldn't read any visible text.", vision=result)

        objects = result.get("objects", [])
        named = {obj.get("id"): obj.get("name", "") for obj in objects}
        if target:
            objects = [obj for obj in objects if target in obj.get("name", "").lower()]
            if not objects:
                return Response(f"I couldn't reliably locate {target} in this camera view.", vision=result)
        else:
            words = set(re.findall(r"[a-z]+", question.lower())) - {"a", "the", "it", "in", "on", "to"}
            relevant = [obj for obj in objects if words.intersection(obj.get("name", "").lower().split())]
            objects = relevant or objects
        details = []
        for obj in objects[:4]:
            name = obj.get("name") or "unidentified object"
            box = obj.get("bbox")
            if isinstance(box, list) and len(box) == 4:
                center = (box[0] + box[2]) / 2
                position = "left" if center < 333 else "right" if center >= 667 else "center"
                name += f" {POSITIONS[position]}"
            attributes = strings(obj.get("attributes", obj.get("properties")))[:3]
            details.append(f"{name} ({', '.join(attributes)})" if attributes else name)
        scene = ". ".join(strings(result.get("scene"))[:3])
        relations = self.relations(result.get("relations", []), named)
        parts = [scene, "I see " + ", ".join(details) if details else "", relations]
        spoken = ". ".join(part.strip(" .") for part in parts if part)
        return Response((spoken[:345].rstrip(" .") + ".") if spoken else
                        "I couldn't reliably describe this view.", vision=result)

    @staticmethod
    def relations(records, names):
        lines = []
        for record in records[:3]:
            if isinstance(record, str):
                lines.append(record)
                continue
            if not isinstance(record, dict):
                continue
            subject = record.get("subject", record.get("from"))
            target = record.get("object", record.get("to"))
            relation = record.get("relation", record.get("predicate"))
            if relation and isinstance(subject, (int, str)) and isinstance(target, (int, str)):
                if subject in names and target in names:
                    lines.append(f"{names[subject]} is {relation} {names[target]}")
        return ". ".join(lines)
