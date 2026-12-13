from dataclasses import replace
import unittest

from lockin.attention import Attention, PhoneGate
from lockin.config import Settings
from lockin.gaze import State


class AttentionTests(unittest.TestCase):
    def setUp(self):
        self.attention = Attention(Settings())
        self.now = 0.0

    def hold(self, state, seconds, **phone):
        reading = self.attention.update(self.now, state, **phone)
        for _ in range(round(seconds * 10)):
            self.now += 0.1
            reading = self.attention.update(self.now, state, **phone)
        return reading

    def test_gaze_must_exceed_fifteen_seconds(self):
        exact = self.hold(State.DISTRACTED, 15)
        self.assertAlmostEqual(exact.distraction_seconds, 15)
        self.assertIsNone(exact.alert)
        alert = self.hold(State.DISTRACTED, 0.1)
        self.assertEqual(alert.alert, "Looking away")
        self.assertEqual(alert.totals.distractions, 1)

    def test_productive_glance_resets_gaze_timer(self):
        self.hold(State.DISTRACTED, 11)
        self.assertEqual(self.hold(State.FOCUSED, 0.2).distraction_seconds, 0)
        self.assertIsNone(self.hold(State.DISTRACTED, 11).alert)

    def test_short_tracking_gap_pauses_and_long_gap_resets(self):
        self.hold(State.DISTRACTED, 10)
        uncertain = self.hold(State.UNCERTAIN, 0.2)
        self.assertAlmostEqual(uncertain.distraction_seconds, 10)
        self.assertAlmostEqual(self.hold(State.DISTRACTED, 1).distraction_seconds, 11)
        uncertain = self.hold(State.UNCERTAIN, 1)
        self.assertEqual(uncertain.distraction_seconds, 0)
        self.assertIsNone(self.hold(State.DISTRACTED, 11).alert)

    def test_phone_overrides_focus_and_counts_once_per_presence(self):
        self.hold(State.FOCUSED, 1)
        reading = self.hold(State.FOCUSED, 5, phone=True, pending=True, phone_seconds=2.0)
        self.assertIs(reading.state, State.PHONE)
        self.assertEqual(reading.alert, "Phone detected")
        self.assertEqual((reading.totals.distractions, reading.totals.phones), (1, 1))
        self.hold(State.FOCUSED, 1)
        reading = self.hold(State.FOCUSED, 1, phone=True)
        self.assertEqual((reading.totals.distractions, reading.totals.phones), (1, 2))

    def test_recovery_requires_three_continuous_seconds_and_resets_mute(self):
        self.hold(State.FOCUSED, 0.1, phone=True)
        self.attention.silence()
        reading = self.hold(State.FOCUSED, 2.9)
        self.assertTrue(reading.muted)
        self.assertEqual(reading.alert, "Phone detected")
        self.hold(State.UNCERTAIN, 0.1)
        self.assertIsNotNone(self.hold(State.FOCUSED, 2.9).alert)
        recovered = self.hold(State.FOCUSED, 0.1)
        self.assertIsNone(recovered.alert)
        self.assertFalse(recovered.muted)

    def test_pending_or_stale_phone_blocks_recovery(self):
        self.hold(State.FOCUSED, 0.3, phone=True)
        self.assertIsNotNone(self.hold(State.FOCUSED, 4, pending=True).alert)
        self.assertIsNotNone(self.hold(State.FOCUSED, 4, phone_fresh=False).alert)
        self.assertIsNone(self.hold(State.FOCUSED, 3).alert)

    def test_away_is_optional(self):
        reading = self.hold(State.AWAY, 16)
        self.assertIsNone(reading.alert)
        self.assertAlmostEqual(reading.totals.away, 16)
        self.attention.settings = replace(Settings(), away_alerts=True)
        self.assertEqual(self.hold(State.AWAY, 16).alert, "Away from desk")

    def test_break_and_long_sample_gaps(self):
        self.hold(State.DISTRACTED, 12)
        self.now += 7
        reading = self.hold(State.DISTRACTED, 0)
        self.assertEqual(reading.distraction_seconds, 0)
        self.assertGreater(reading.totals.uncertain, 6)
        self.attention.pause(self.now)
        self.now += 200
        self.assertAlmostEqual(self.hold(State.FOCUSED, 5).totals.study, 24)

    def test_uninterrupted_focus_duration(self):
        self.hold(State.FOCUSED, 10)
        self.hold(State.UNCERTAIN, 0.2)
        reading = self.hold(State.FOCUSED, 5)
        self.assertAlmostEqual(reading.totals.longest_focus, 15)
        self.hold(State.UNCERTAIN, 0.6)
        reading = self.hold(State.FOCUSED, 3)
        self.assertEqual(reading.totals.focus_periods, 2)
        self.assertAlmostEqual(reading.totals.longest_focus, 15)
        self.assertAlmostEqual(reading.totals.focused, 18)


class PhoneGateTests(unittest.TestCase):
    def test_two_seconds_requires_distinct_fresh_positive_samples(self):
        gate = PhoneGate(2.0)
        for i in range(10):
            gate.observe(i / 5, True)
        self.assertEqual(gate.status(1.8), (False, True, 1.8))
        self.assertFalse(gate.status(2.0)[0])
        gate.observe(2.0, True)
        self.assertEqual(gate.status(2.0), (True, True, 2.0))

    def test_one_miss_is_tolerated_two_misses_reset(self):
        gate = PhoneGate(2.0)
        for index in range(11):
            gate.observe(index / 5, index != 4)
        self.assertTrue(gate.status(2.0)[0])
        gate.observe(2.2, False)
        self.assertTrue(gate.status(2.2)[0])
        gate.observe(2.4, False)
        self.assertEqual(gate.status(2.4), (False, False, 0.0))

    def test_single_detection_does_not_survive_stale_data(self):
        gate = PhoneGate(2.0)
        gate.observe(1.0, True)
        gate.observe(1.0, True)
        self.assertFalse(gate.status(1.2)[0])
        self.assertEqual(gate.status(2.1), (False, False, 0.0))
        gate.observe(5.0, True)
        self.assertFalse(gate.status(5.0)[0])


if __name__ == "__main__":
    unittest.main()
