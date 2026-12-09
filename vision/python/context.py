import re
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic


FRESH_SECONDS = 3
ANNOUNCEMENT_COOLDOWN = 10
POSITIONS = {"left": "on your left", "center": "in front of you", "right": "on your right"}


@dataclass(frozen=True)
class Detection:
    label: str
    position: str
    confidence: float


class VisionContext:
    def __init__(self):
        self.lock = Lock()
        self.previous = (0, {})
        self.current = (0, {})
        self.frame = (0, None)

    def update(self, detections, width, frame=None):
        objects = {}
        for item in detections:
            left, _, right, _ = item["bounding_box_xyxy"]
            center = (left + right) / (2 * width)
            position = "left" if center < 1 / 3 else "right" if center >= 2 / 3 else "center"
            key = (item["class_name"], position)
            objects[key] = max(objects.get(key, 0), float(item["confidence"]))
        with self.lock:
            now = monotonic()
            self.previous, self.current = self.current, (now, objects)
            if frame is not None:
                self.frame = now, frame

    def latest_frame(self):
        with self.lock:
            timestamp, frame = self.frame
        return frame if monotonic() - timestamp <= FRESH_SECONDS else None

    def stable(self, threshold):
        with self.lock:
            previous_time, previous = self.previous
            current_time, current = self.current
        if monotonic() - current_time > FRESH_SECONDS:
            return None
        if current_time - previous_time > FRESH_SECONDS:
            return []
        return [Detection(label, position, score) for (label, position), score in current.items()
                if min(score, previous.get((label, position), 0)) >= threshold]


def describe(objects):
    items = []
    for item in objects[:4]:
        article = "an" if item.label[:1] in "aeiou" else "a"
        items.append(f"{article} {item.label} {POSITIONS[item.position]}")
    if len(items) == 1:
        return f"There is {items[0]}."
    return f"I can see {', '.join(items[:-1])} and {items[-1]}."


class Announcements:
    def __init__(self):
        self.announced = set()
        self.last_spoken = {}

    def candidates(self, objects):
        now = monotonic()
        self.last_spoken = {label: until for label, until in self.last_spoken.items() if until > now}
        self.announced.intersection_update(item.label for item in objects)
        unique = {}
        for item in sorted(objects, key=lambda item: item.confidence, reverse=True):
            if item.label not in self.announced and item.label not in self.last_spoken:
                unique.setdefault(item.label, item)
        return list(unique.values())[:4]

    def accepted(self, objects):
        until = monotonic() + ANNOUNCEMENT_COOLDOWN
        for item in objects:
            self.announced.add(item.label)
            self.last_spoken[item.label] = until


def interpret(text):
    command = " ".join(re.findall(r"[a-z]+", text.lower()))
    if command in {"stop speaking", "stop talking", "stop"}:
        return "stop", None
    if command in {"repeat", "repeat that", "say that again"}:
        return "repeat", None
    if command in {"what can you see", "what do you see"}:
        return "describe", None
    if command in {"what is in front of me", "what s in front of me"}:
        return "position", "center"
    match = re.fullmatch(r"what (?:is|s) on (?:my|the) (left|right)", command)
    if match:
        return "position", match[1]
    match = re.fullmatch(r"is there (?:a|an) (person|bottle)", command)
    if match:
        return "find", match[1]
    return "unknown", None


def answer(command, target, objects):
    if command == "unknown":
        return "Try asking what I can see, what's on your left or right, or whether there is a person or a bottle."
    if objects is None:
        return "I don't have a recent camera view. Start the camera and try again."
    if command == "position":
        objects = [item for item in objects if item.position == target]
        if not objects:
            return f"I can't reliably identify anything {POSITIONS[target]} right now."
    if command == "find":
        objects = [item for item in objects if item.label == target]
        if not objects:
            return f"I can't reliably identify a {target} right now."
    return describe(objects) if objects else "I can't reliably identify any objects in the camera view right now."


class BoardResources:
    def __init__(self):
        self.previous = self.cpu_times()

    @staticmethod
    def cpu_times():
        with Path("/proc/stat").open() as stats:
            times = [int(value) for value in stats.readline().split()[1:9]]
        return sum(times), sum(times[3:5])

    def read(self):
        total, idle = self.cpu_times()
        previous_total, previous_idle = self.previous
        self.previous = total, idle
        memory = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            field, _, value = line.partition(":")
            if field in {"MemTotal", "MemAvailable"}:
                memory[field] = int(value.split()[0])
        elapsed = max(1, total - previous_total)
        return {
            "cpu_percent": round(100 * (1 - (idle - previous_idle) / elapsed), 1),
            "ram_used_mib": (memory["MemTotal"] - memory["MemAvailable"]) // 1024,
            "ram_total_mib": memory["MemTotal"] // 1024,
        }
