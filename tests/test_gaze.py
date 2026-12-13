from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lockin.gaze import (
    Classifier, Gaze, Measurement, Quality, State, interpolate, load_calibration,
    robust_sample, save_calibration,
)


POINTS = {
    "center": Gaze(0, 0, 0, 0),
    "top_left": Gaze(-4, -4, -0.1, -0.045),
    "top_right": Gaze(4, -4, 0.1, -0.045),
    "bottom_left": Gaze(-4, 5, -0.1, 0.04),
    "bottom_right": Gaze(4, 5, 0.1, 0.04),
    "keyboard": Gaze(0, 20, 0, 0.04),
    "notebook": Gaze(8, 27, 0.1, 0.06),
    "left": Gaze(-21, 2, -0.30, 0.01),
    "right": Gaze(21, 2, 0.30, 0.01),
    "above": Gaze(0, -22, 0, -0.13),
}


class GazeTests(unittest.TestCase):
    def test_seven_productive_anchors_and_screen_interpolation(self):
        for key in tuple(POINTS)[:7]:
            with self.subTest(position=key):
                classifier = Classifier(POINTS)
                self.assertIs(classifier.classify(Measurement(Quality.TRACKED, POINTS[key]), 0), State.FOCUSED)
        classifier = Classifier(POINTS)
        inside_screen = interpolate(POINTS["top_left"], POINTS["top_right"], 0.25)
        self.assertIs(classifier.classify(Measurement(Quality.TRACKED, inside_screen), 0), State.FOCUSED)

    def test_sideways_and_above_are_distracted(self):
        for key in ("left", "right", "above"):
            with self.subTest(position=key):
                self.assertIs(Classifier(POINTS).classify(Measurement(Quality.TRACKED, POINTS[key]), 0), State.DISTRACTED)

    def test_iris_changes_classification_with_fixed_head_pose(self):
        points = POINTS | {"right": Gaze(0, 0, 0.42, 0)}
        classifier = Classifier(points)
        self.assertIs(classifier.classify(Measurement(Quality.TRACKED, points["center"]), 0), State.FOCUSED)
        self.assertIs(classifier.classify(Measurement(Quality.TRACKED, points["right"]), 1), State.DISTRACTED)

    def test_ambiguous_dark_blink_and_no_face(self):
        classifier = Classifier(POINTS)
        middle = interpolate(POINTS["top_left"], POINTS["left"], 0.48)
        self.assertIs(classifier.classify(Measurement(Quality.TRACKED, middle), 0), State.UNCERTAIN)
        for quality in (Quality.DARK, Quality.EYES, Quality.POSE):
            self.assertIs(classifier.classify(Measurement(quality), 1), State.UNCERTAIN)
        self.assertIs(classifier.classify(Measurement(Quality.ABSENT), 2), State.AWAY)

    def test_smoothing_suppresses_sudden_spikes(self):
        classifier = Classifier(POINTS)
        classifier.classify(Measurement(Quality.TRACKED, POINTS["center"]), 0)
        self.assertIs(classifier.classify(Measurement(Quality.TRACKED, POINTS["right"]), 0.06), State.UNCERTAIN)
        for i in range(2, 12):
            state = classifier.classify(Measurement(Quality.TRACKED, POINTS["right"]), i * 0.06)
        self.assertIs(state, State.DISTRACTED)

    def test_calibration_round_trip_and_median_resists_outlier(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "calibration.json"
            self.assertEqual(load_calibration(path), {})
            save_calibration(path, POINTS)
            self.assertEqual(load_calibration(path), POINTS)
        data = [POINTS["center"]] * 8 + [POINTS["left"]]
        self.assertEqual(robust_sample(data), POINTS["center"])


if __name__ == "__main__":
    unittest.main()
