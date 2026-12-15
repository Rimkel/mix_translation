"""Sampling decisions do not stand in for real OCR or screen capture tests."""
import unittest
from unittest.mock import Mock

import numpy as np

from chat_capture.change import ChangeDetector
from chat_capture.sampling import SamplingGate


def frame(value=0):
    return np.full((64, 64, 3), value, np.uint8)


class SamplingGateTests(unittest.TestCase):
    def test_initial_decision_is_not_acknowledgement(self):
        gate = SamplingGate()
        self.assertEqual(gate.decide(frame(), 0)["reason"], "initial")
        self.assertEqual(gate.decide(frame(), 1)["reason"], "initial")
        self.assertEqual(gate.stats["acked"], 0)
        gate.ack(frame(), 1)
        self.assertFalse(gate.decide(frame(), 1.1)["process"])
        self.assertEqual(gate.stats["initial"], 2)

    def test_unchanged_grabs_do_not_postpone_periodic_refresh(self):
        gate = SamplingGate(refresh_seconds=2)
        gate.ack(frame(), 0)
        for now in (0.5, 1.0, 1.5, 1.9):
            self.assertEqual(gate.decide(frame(), now)["reason"], "unchanged")
        result = gate.decide(frame(), 2)
        self.assertTrue(result["process"])
        self.assertEqual(result["reason"], "periodic_refresh")
        self.assertEqual(result["reference_age_seconds"], 2)
        self.assertEqual(gate.decide(frame(), 2.1)["reason"], "periodic_refresh")

    def test_ack_after_export_resets_refresh_clock(self):
        gate = SamplingGate(refresh_seconds=2)
        gate.ack(frame(), 0)
        self.assertTrue(gate.decide(frame(), 2)["process"])
        gate.ack(frame(), 3)
        self.assertFalse(gate.decide(frame(), 4.9)["process"])
        self.assertEqual(gate.decide(frame(), 5)["reason"], "periodic_refresh")

    def test_small_noise_accumulates_against_last_acked_not_last_seen(self):
        gate = SamplingGate(refresh_seconds=100)
        gate.ack(frame(), 0)
        self.assertFalse(gate.decide(frame(9), 1)["process"])
        result = gate.decide(frame(18), 2)
        self.assertTrue(result["process"])
        self.assertEqual(result["reason"], "global_change")
        self.assertEqual(gate.stats["changed"], 1)

    def test_below_threshold_text_edit_is_revisited_periodically(self):
        gate = SamplingGate(refresh_seconds=1)
        baseline = frame()
        after = baseline.copy()
        after[20:24, 20:24] = 17
        gate.ack(baseline, 0)
        self.assertFalse(gate.decide(after, 0.3)["process"])
        result = gate.decide(after, 1)
        self.assertEqual(result["reason"], "periodic_refresh")
        self.assertFalse(result["comparison"]["changed"])

    def test_minimum_interval_precedes_expensive_detection(self):
        detector = Mock(wraps=ChangeDetector())
        gate = SamplingGate(detector, refresh_seconds=2, min_interval=0.5)
        gate.ack(frame(), 0)
        result = gate.decide(frame(255), 0.49)
        self.assertFalse(result["process"])
        self.assertEqual(result["reason"], "rate_limit")
        self.assertIsNone(result["comparison"])
        detector.compare.assert_not_called()
        self.assertTrue(gate.decide(frame(255), 0.5)["process"])
        self.assertEqual(detector.compare.call_count, 1)

    def test_periodic_refresh_obeys_interval_and_accepts_equal_boundaries(self):
        gate = SamplingGate(refresh_seconds=1, min_interval=1)
        gate.ack(frame(), 0)
        self.assertEqual(gate.decide(frame(), 0.999)["reason"], "rate_limit")
        self.assertEqual(gate.decide(frame(), 1)["reason"], "periodic_refresh")

    def test_ack_owns_copy_even_if_source_reuses_its_array(self):
        source = frame()
        gate = SamplingGate()
        gate.ack(source, 0)
        source[:] = 255
        self.assertTrue(gate.decide(source, 1)["process"])
        self.assertFalse(np.shares_memory(source, gate._baseline))
        self.assertFalse(gate._baseline.flags.writeable)

    def test_shape_change_is_explicit(self):
        gate = SamplingGate()
        gate.ack(frame(), 0)
        result = gate.decide(np.zeros((32, 128, 3), np.uint8), 1)
        self.assertTrue(result["process"])
        self.assertEqual(result["reason"], "shape_changed")
        self.assertTrue(result["comparison"]["shape_changed"])

    def test_failed_or_unacked_frame_does_not_replace_reference(self):
        gate = SamplingGate(refresh_seconds=100)
        gate.ack(frame(), 0)
        self.assertTrue(gate.decide(frame(255), 1)["process"])
        self.assertFalse(gate.decide(frame(), 2)["process"])
        self.assertEqual(gate.stats["acked"], 1)

    def test_time_must_be_finite_nondecreasing_and_allow_equal_values(self):
        gate = SamplingGate()
        gate.decide(frame(), 1)
        gate.ack(frame(), 1)
        for value in (0.9, float("nan"), float("inf"), -1, True, "2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                gate.decide(frame(), value)
        with self.assertRaises(ValueError):
            gate.ack(frame(), 0.9)
        self.assertFalse(gate.decide(frame(), 1)["process"])

    def test_invalid_options_are_rejected(self):
        for options in ({"refresh_seconds": 0}, {"refresh_seconds": float("inf")},
                        {"refresh_seconds": True}, {"min_interval": -1},
                        {"min_interval": float("nan")}, {"min_interval": 3, "refresh_seconds": 2}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                SamplingGate(**options)

    def test_invalid_frame_does_not_commit_clock_or_statistics(self):
        gate = SamplingGate()
        gate.ack(frame(), 0)
        with self.assertRaises(ValueError):
            gate.decide(np.zeros((10, 10, 4), np.uint8), 20)
        self.assertEqual(gate.stats["considered"], 0)
        self.assertFalse(gate.decide(frame(), 1)["process"])
        with self.assertRaises(ValueError):
            gate.ack(np.zeros((10, 10, 3), np.float32), 20)
        self.assertFalse(gate.decide(frame(), 1.5)["process"])

    def test_decision_statistics_distinguish_every_route(self):
        gate = SamplingGate(refresh_seconds=2, min_interval=0.5)
        gate.decide(frame(), 0)
        gate.ack(frame(), 0)
        gate.decide(frame(255), 0.25)
        gate.decide(frame(), 0.5)
        gate.decide(frame(255), 1)
        gate.ack(frame(255), 1)
        gate.decide(frame(255), 3)
        self.assertEqual(gate.stats, {"considered": 5, "initial": 1, "changed": 1,
                                      "periodic": 1, "unchanged_skipped": 1,
                                      "rate_limited": 1, "acked": 2})


if __name__ == "__main__":
    unittest.main()
