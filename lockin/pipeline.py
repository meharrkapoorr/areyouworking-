"""Bounded, threaded webcam, gaze and phone processing."""

from collections import deque
from dataclasses import dataclass
from pathlib import Path
import sys
from threading import Condition, Event, Thread
from time import monotonic

import cv2
import numpy as np

from .config import Settings
from .gaze import Measurement
from .vision import FaceTracker, PhoneDetector

PHONE_INTERVAL = 0.29
FRAME_MAX_AGE = 0.45


@dataclass(frozen=True)
class Frame:
    stamp: float
    image: np.ndarray


@dataclass(frozen=True)
class Sample:
    stamp: float
    measurement: Measurement


@dataclass(frozen=True)
class Output:
    preview: Frame | None
    gaze: Sample | None
    phone: list[tuple[float, bool]]
    error: str | None
    ready: bool


class Pipeline:
    def __init__(self, settings: Settings, model: Path | None):
        self.settings, self.model = settings, model
        self.halt = Event()
        self.changed = Condition()
        self.latest: Frame | None = None
        self.gaze: Sample | None = None
        self.phone: deque[tuple[float, bool]] = deque(maxlen=24)
        self.error: str | None = None
        self.ready = False
        self.threads: list[Thread] = []

    def start(self) -> None:
        cv2.setNumThreads(2)
        workers = [("Camera", self._camera), ("Face tracking", self._gaze)]
        if self.model:
            workers.append(("Phone detection", self._phone))
        for name, work in workers:
            thread = Thread(target=self._run, args=(name, work), name=name, daemon=True)
            self.threads.append(thread)
            thread.start()

    def _run(self, name, task) -> None:
        try:
            task()
        except Exception as error:
            with self.changed:
                if self.error is None and not self.halt.is_set():
                    self.error = f"{name}: {error}"
            self.stop()

    def stop(self) -> None:
        self.halt.set()
        with self.changed:
            self.latest = None
            self.changed.notify_all()

    def finished(self) -> bool:
        return all(not thread.is_alive() for thread in self.threads)

    def drain(self, preview: bool) -> Output:
        with self.changed:
            result = Output(self.latest if preview else None, self.gaze, list(self.phone), self.error, self.ready)
            self.phone.clear()
            return result

    def _frame_after(self, stamp: float) -> Frame | None:
        with self.changed:
            self.changed.wait_for(lambda: self.halt.is_set() or (self.latest is not None and self.latest.stamp > stamp))
            return None if self.halt.is_set() else self.latest

    def _camera(self) -> None:
        backend = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
        camera = cv2.VideoCapture(0, backend)
        try:
            if not camera.isOpened():
                raise RuntimeError("Cannot open the default webcam. Check camera permission and close other camera apps.")
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            interval = 1.0 / self.settings.camera_fps
            last_good = monotonic()
            while not self.halt.is_set():
                read_start = monotonic()
                ok, image = camera.read()
                stamp = monotonic()
                if ok and image is not None and image.size:
                    last_good = stamp
                    with self.changed:
                        if not self.halt.is_set():
                            self.latest = Frame(stamp, image)
                            self.ready = True
                            self.changed.notify_all()
                elif stamp - last_good > 3.0:
                    raise RuntimeError("The webcam stopped delivering video. Reconnect it, then start monitoring again.")
                self.halt.wait(max(0.0, interval - (monotonic() - read_start)))
        finally:
            camera.release()

    def _gaze(self) -> None:
        tracker = FaceTracker()
        try:
            seen = -1.0
            while (frame := self._frame_after(seen)) is not None:
                seen = frame.stamp
                if monotonic() - seen > FRAME_MAX_AGE:
                    continue
                measure = tracker.measure(frame.image)
                with self.changed:
                    self.gaze = Sample(frame.stamp, measure)
        finally:
            tracker.close()

    def _phone(self) -> None:
        detector = PhoneDetector(self.model, self.settings.phone_confidence)
        seen = -1.0
        while (frame := self._frame_after(seen)) is not None:
            started = monotonic()
            seen = frame.stamp
            if started - seen > FRAME_MAX_AGE:
                continue
            score = detector.score(frame.image)
            with self.changed:
                self.phone.append((seen, score >= self.settings.phone_confidence))
            self.halt.wait(max(0.0, PHONE_INTERVAL - (monotonic() - started)))
