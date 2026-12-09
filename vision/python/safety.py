from collections import deque
from math import cos, hypot, pi
from statistics import median
from threading import Lock
from time import monotonic


MAX_AGE = 3.0
FALL_ANGLE_COS = cos(pi / 4)


class FallDetector:
    def __init__(self):
        self.last_sample = None
        self.gravity = None
        self.impact = None
        self.still_since = None
        self.recovery = None
        self.fall = False

    def sample(self, now, axes, gyro):
        if self.last_sample is not None and now - self.last_sample > 0.45:
            self.__init__()
        self.last_sample = now
        magnitude = hypot(*axes) / 1000
        still = 0.84 <= magnitude <= 1.16 and gyro <= 15
        direction = tuple(axis / (magnitude * 1000) for axis in axes) if still else None

        if self.fall:
            if still:
                self.recovery = None
            elif self.recovery is None:
                self.recovery = now
            elif now - self.recovery >= 1:
                self.fall = False
                self.recovery = None
                self.gravity = None
            return not still, self.fall

        if self.impact is not None:
            if now - self.impact > 6:
                self.impact = None
                self.still_since = None
            else:
                changed = direction is not None and sum(a * b for a, b in zip(self.gravity, direction)) < FALL_ANGLE_COS
                if not changed:
                    self.still_since = None
                elif self.still_since is None:
                    self.still_since = now
                elif now - self.still_since >= 2:
                    self.fall = True
                    self.impact = None
                return not still, self.fall

        if magnitude >= 2.5 and self.gravity is not None:
            self.impact = now
        elif direction is not None:
            self.gravity = direction
        return not still, False


class SensorContext:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.lock = Lock()
        self.readings = {}
        self.distances = deque(maxlen=5)
        self.last_distance = None
        self.pending_level = None
        self.pending_count = 0
        self.fall_detector = FallDetector()

    def register(self, bridge):
        bridge.provide("report_141_distance_mm", self.distance)
        bridge.provide("report_141_motion", self.motion)
        bridge.provide("report_141_tof", self.tof)
        bridge.provide("report_141_imu", self.imu)

    def reset_distance(self):
        self.distances.clear()
        self.readings.pop("distance", None)
        self.last_distance = None
        self.pending_level = None
        self.pending_count = 0

    def tof(self, millimeters, valid):
        if type(valid) is not bool:
            return False
        if not valid:
            with self.lock:
                self.reset_distance()
            return True
        return self.distance(millimeters)

    def distance(self, millimeters):
        if type(millimeters) is not int or not 0 < millimeters <= 10000:
            return False
        with self.lock:
            now = self.clock()
            if self.last_distance is not None and now - self.last_distance > MAX_AGE:
                self.reset_distance()
            self.last_distance = now
            self.distances.append(millimeters)
            if len(self.distances) < 3:
                return True
            value = round(median(self.distances))
            previous = self.readings.get("distance")
            level = previous[2] if previous else None
            critical = 360 if level == "critical" else 300
            warning = 660 if level in {"critical", "proximity"} else 600
            candidate = "critical" if value < critical else "proximity" if value < warning else None
            if candidate != self.pending_level:
                self.pending_level, self.pending_count = candidate, 0
            self.pending_count += 1
            if self.pending_count >= 2:
                level = candidate
            self.update("distance", value, level, now)
        return True

    def motion(self, moving, possible_fall):
        if type(moving) is not bool or type(possible_fall) is not bool:
            return False
        with self.lock:
            self.update("motion", (moving, possible_fall), "fall" if possible_fall else None, self.clock())
        return True

    def imu(self, ax_mg, ay_mg, az_mg, gyro_dps):
        values = (ax_mg, ay_mg, az_mg, gyro_dps)
        if any(type(value) not in (int, float) or not -16000 <= value <= 16000 for value in values):
            return False
        if not 0 <= gyro_dps <= 4000:
            return False
        with self.lock:
            now = self.clock()
            moving, fall = self.fall_detector.sample(now, values[:3], gyro_dps)
            self.update("motion", (moving, fall), "fall" if fall else None, now)
        return True

    def update(self, kind, value, level, now):
        old = self.readings.get(kind)
        event = old[3] if old and old[2] == level and now - old[0] <= MAX_AGE else now
        self.readings[kind] = now, value, level, event

    def get(self, kind):
        with self.lock:
            reading = self.readings.get(kind)
            return reading[1] if reading and self.clock() - reading[0] <= MAX_AGE else None

    def active_alerts(self):
        with self.lock:
            now = self.clock()
            return {level: event for timestamp, _, level, event in self.readings.values()
                    if level and now - timestamp <= MAX_AGE}
