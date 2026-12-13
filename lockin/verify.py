"""Run a camera-free check of the installed model and runtime."""

import cv2
import mediapipe
import numpy as np
from PySide6.QtCore import qVersion
from PySide6.QtMultimedia import QSoundEffect  # Load the Qt multimedia bindings.

from .assets import MODEL
from .gaze import Quality
from .vision import FaceTracker, PhoneDetector


def main() -> None:
    cv2.setNumThreads(2)
    tracker = FaceTracker()
    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    textured = blank.copy()
    textured[:, :320] = 100
    try:
        if tracker.measure(textured).quality is not Quality.ABSENT:
            raise RuntimeError("Face tracking returned an unexpected result for a test frame.")
    finally:
        tracker.close()
    detector = PhoneDetector(MODEL, 0.60)
    if detector.score(blank) >= 0.60:
        raise RuntimeError("The phone detector produced a positive result on a blank test frame.")
    print(
        f"Verified OpenCV {cv2.__version__}, MediaPipe {mediapipe.__version__}, "
        f"Qt {qVersion()} ({QSoundEffect.__name__}), and YOLOv5n."
    )


if __name__ == "__main__":
    main()
