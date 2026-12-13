"""Local face landmark extraction and phone detection."""

from pathlib import Path

import cv2
import numpy as np

from .gaze import Gaze, Measurement, Quality

FACE_IDS = (1, 152, 33, 263, 61, 291)
FACE_MODEL = np.array([
    (0, 0, 0), (0, 65, 13), (-43, -32, 26),
    (43, -32, 26), (-28, 28, 23), (28, 28, 23),
], dtype=np.float64)
# Outer corners, upper/lower lids, and the refined iris centre for each eye.
EYE_IDS = ((33, 133, 159, 145, 468), (362, 263, 386, 374, 473))


class FaceTracker:
    def __init__(self):
        from mediapipe import solutions

        self.mesh = solutions.face_mesh.FaceMesh(
            max_num_faces=1, refine_landmarks=True,
            min_detection_confidence=0.6, min_tracking_confidence=0.6,
        )

    def close(self) -> None:
        self.mesh.close()

    def measure(self, frame: np.ndarray) -> Measurement:
        height, width = frame.shape[:2]
        if width > 480:
            frame = cv2.resize(frame, (480, round(height * 480 / width)), interpolation=cv2.INTER_AREA)
        height, width = frame.shape[:2]
        light = cv2.cvtColor(frame[::6, ::6], cv2.COLOR_BGR2GRAY)
        if np.mean(light) < 32 or np.percentile(light, 90) - np.percentile(light, 10) < 14:
            return Measurement(Quality.DARK)

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False
        result = self.mesh.process(rgb)
        if not result.multi_face_landmarks:
            return Measurement(Quality.ABSENT)
        landmarks = result.multi_face_landmarks[0].landmark
        if len(landmarks) < 478:
            return Measurement(Quality.EYES)
        points = np.array([(point.x * width, point.y * height) for point in landmarks], dtype=np.float64)
        if not np.all(np.isfinite(points)):
            return Measurement(Quality.POSE)
        iris = [eye_offset(points[list(ids)], width, height) for ids in EYE_IDS]
        if any(eye is None for eye in iris):
            return Measurement(Quality.EYES)
        if abs(iris[0][0] - iris[1][0]) > 0.24 or abs(iris[0][1] - iris[1][1]) > 0.15:
            return Measurement(Quality.EYES)

        pose = head_pose(points[list(FACE_IDS)], width, height)
        if pose is None:
            return Measurement(Quality.POSE)
        iris_x, iris_y = np.mean(iris, axis=0)
        return Measurement(Quality.TRACKED, Gaze(*pose, float(iris_x), float(iris_y)))


def eye_offset(eye: np.ndarray, width: int, height: int) -> tuple[float, float] | None:
    left, right, upper, lower, iris = eye
    span = float(np.linalg.norm(right - left))
    if span < 11 or not (0 <= iris[0] < width and 0 <= iris[1] < height):
        return None
    horizontal = (right - left) / span
    vertical = np.array((-horizontal[1], horizontal[0]))
    opening = float((lower - upper) @ vertical) / span
    if not 0.12 <= opening <= 0.67:
        return None
    x = float((iris - (left + right) / 2) @ horizontal) / span
    y = float((iris - (upper + lower) / 2) @ vertical) / span
    if abs(x) > 0.51 or abs(y) > opening * 0.70:
        return None
    return x, y


def head_pose(points: np.ndarray, width: int, height: int) -> tuple[float, float] | None:
    focal = width * 1.15
    camera = np.array(((focal, 0, width / 2), (0, focal, height / 2), (0, 0, 1)), dtype=np.float64)
    distortion = np.zeros((4, 1), dtype=np.float64)
    ok, rotation, translation = cv2.solvePnP(FACE_MODEL, points, camera, distortion, flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok or translation[2, 0] <= 0:
        return None
    projected, _ = cv2.projectPoints(FACE_MODEL, rotation, translation, camera, distortion)
    error = np.mean(np.linalg.norm(projected.reshape(-1, 2) - points, axis=1))
    face_width = np.linalg.norm(points[2] - points[3])
    if error > max(4, face_width * 0.14):
        return None
    matrix, _ = cv2.Rodrigues(rotation)
    x, y, z = -matrix[:, 2]
    yaw = float(np.degrees(np.arctan2(x, -z)))
    pitch = float(np.degrees(np.arctan2(y, -z)))
    if abs(yaw) > 72 or abs(pitch) > 68:
        return None
    return yaw, pitch


class PhoneDetector:
    SIZE = 640
    CLASS = 67  # COCO cell phone class, indexed from zero.

    def __init__(self, model: Path, confidence: float):
        self.net = cv2.dnn.readNetFromONNX(str(model))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        self.confidence = confidence

    def score(self, frame: np.ndarray) -> float:
        height, width = frame.shape[:2]
        factor = self.SIZE / max(height, width)
        resized_w, resized_h = round(width * factor), round(height * factor)
        scaled = cv2.resize(frame, (resized_w, resized_h), interpolation=cv2.INTER_LINEAR)
        x, y = (self.SIZE - resized_w) // 2, (self.SIZE - resized_h) // 2
        canvas = np.full((self.SIZE, self.SIZE, 3), 114, dtype=np.uint8)
        canvas[y:y + resized_h, x:x + resized_w] = scaled
        self.net.setInput(cv2.dnn.blobFromImage(canvas, 1 / 255, swapRB=True))
        result = self.net.forward()
        if result.ndim != 3 or result.shape[-1] != 85:
            raise ValueError(f"Unexpected YOLO model output shape {result.shape}. Reinstall the supplied model.")
        rows = result[0]
        candidates = rows[rows[:, 4] >= self.confidence]
        if not len(candidates):
            return 0.0
        classes = candidates[:, 5:]
        phone = np.argmax(classes, axis=1) == self.CLASS
        # A single qualified box suffices, so overlapping boxes need no NMS.
        scores = candidates[phone, 4] * classes[phone, self.CLASS]
        return float(scores.max(initial=0))
