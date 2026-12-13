"""Calibration, smoothing and classification independent of the camera and GUI."""

from dataclasses import dataclass
from enum import Enum
import json
import math
from pathlib import Path
from statistics import median

from .config import atomic_text


class State(str, Enum):
    FOCUSED = "Focused"
    DISTRACTED = "Looking away"
    PHONE = "Phone detected"
    AWAY = "Away"
    UNCERTAIN = "Tracking uncertain"


class Quality(Enum):
    TRACKED = "Tracked"
    ABSENT = "No face detected"
    DARK = "Lighting is too dim"
    EYES = "Eyes are obscured or blinking"
    POSE = "Face angle is hard to read"


@dataclass(frozen=True)
class Gaze:
    yaw: float
    pitch: float
    iris_x: float
    iris_y: float

    def values(self) -> tuple[float, float, float, float]:
        return self.yaw, self.pitch, self.iris_x, self.iris_y


@dataclass(frozen=True)
class Measurement:
    quality: Quality
    gaze: Gaze | None = None


CALIBRATION_STEPS = (
    ("center", "Screen centre", "Look at the centre of your laptop screen."),
    ("top_left", "Upper left", "Look at the top-left corner of your laptop screen."),
    ("top_right", "Upper right", "Look at the top-right corner of your laptop screen."),
    ("bottom_left", "Lower left", "Look at the bottom-left corner of your laptop screen."),
    ("bottom_right", "Lower right", "Look at the bottom-right corner of your laptop screen."),
    ("keyboard", "Keyboard", "Look at the part of your keyboard you normally watch while typing."),
    ("notebook", "Notebook", "Look at the middle of your notebook in its usual study position."),
    ("left", "Look left", "Look clearly to your left, beyond the edge of your screen."),
    ("right", "Look right", "Look clearly to your right, beyond the edge of your screen."),
    ("above", "Above the screen", "Look at a distant point above the laptop."),
)
PRODUCTIVE = tuple(key for key, _, _ in CALIBRATION_STEPS[:7])
DISTRACTED = tuple(key for key, _, _ in CALIBRATION_STEPS[7:])
SCALES = (12.0, 10.0, 0.10, 0.055)


def distance(a: Gaze, b: Gaze) -> float:
    return math.sqrt(sum(((x - y) / scale) ** 2 for x, y, scale in zip(a.values(), b.values(), SCALES)))


def interpolate(a: Gaze, b: Gaze, t: float) -> Gaze:
    return Gaze(*(x + (y - x) * t for x, y in zip(a.values(), b.values())))


def robust_sample(samples: list[Gaze]) -> Gaze:
    centre = Gaze(*(median(axis) for axis in zip(*(sample.values() for sample in samples))))
    if median(distance(centre, sample) for sample in samples) > 0.65:
        raise ValueError("Hold your gaze steady for another sample.")
    return centre


def save_calibration(path: Path, points: dict[str, Gaze]) -> None:
    atomic_text(path, json.dumps({"version": 1, "positions": {k: v.values() for k, v in points.items()}}, indent=2))


def load_calibration(path: Path) -> dict[str, Gaze]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("positions"), dict):
        raise ValueError("The calibration file is invalid. Please recalibrate.")
    positions = payload["positions"]
    if set(positions) != set(PRODUCTIVE + DISTRACTED):
        raise ValueError("The calibration is incomplete. Please recalibrate.")
    for values in positions.values():
        if not isinstance(values, list) or len(values) != 4 or not all(
            type(value) in (float, int) and abs(value) <= 180 and math.isfinite(value) for value in values
        ):
            raise ValueError("The calibration contains invalid measurements. Please recalibrate.")
    return {key: Gaze(*values) for key, values in positions.items()}


class Classifier:
    def __init__(self, points: dict[str, Gaze]):
        self.points = points.copy()
        self.productive = [points[key] for key in PRODUCTIVE]
        self.distracted = [points[key] for key in DISTRACTED]
        self.smoothed: Gaze | None = None
        self.last_good: float | None = None
        # Fill the screen envelope between the measured corners.
        for row in range(5):
            left = interpolate(points["top_left"], points["bottom_left"], row / 4)
            right = interpolate(points["top_right"], points["bottom_right"], row / 4)
            self.productive.extend(interpolate(left, right, col / 4) for col in range(5))
        bottom = interpolate(points["bottom_left"], points["bottom_right"], 0.5)
        for target in ("keyboard", "notebook"):
            self.productive.extend(interpolate(bottom, points[target], step / 4) for step in range(1, 4))
        # Allow confident looks farther in each calibrated distraction direction.
        for target in DISTRACTED:
            offscreen = points[target]
            edge = min(self.productive, key=lambda point: distance(point, offscreen))
            if distance(edge, offscreen) > 1.2:
                self.distracted.extend(interpolate(edge, offscreen, scale) for scale in (1.4, 1.8))

    def classify(self, measurement: Measurement, now: float) -> State:
        if measurement.quality is Quality.ABSENT:
            self.smoothed = None
            return State.AWAY
        if measurement.gaze is None or measurement.quality is not Quality.TRACKED:
            return State.UNCERTAIN

        gaze = measurement.gaze
        if self.smoothed is None or self.last_good is None or now - self.last_good > 0.5:
            self.smoothed = gaze
        else:
            weight = 1.0 - math.exp(-max(0.0, now - self.last_good) / 0.14)
            self.smoothed = interpolate(self.smoothed, gaze, weight)
        self.last_good = now

        # A strong raw/smoothed disagreement usually means the head is moving.
        if distance(gaze, self.smoothed) > 1.35:
            return State.UNCERTAIN
        productive = min(distance(self.smoothed, point) for point in self.productive)
        distracted = min(distance(self.smoothed, point) for point in self.distracted)
        if productive <= 1.55 and productive + 0.30 < distracted:
            return State.FOCUSED
        if distracted <= 3.0 and productive > 1.2 and distracted + 0.50 < productive:
            return State.DISTRACTED
        return State.UNCERTAIN
