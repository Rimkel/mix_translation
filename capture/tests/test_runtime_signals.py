"""Graceful SIGINT behavior; no real desktop/source required."""
import signal
import unittest

from chat_capture.live import GracefulStop, TimingSummary


class RuntimeTests(unittest.TestCase):
    def test_sigint_requests_stop_and_restores_previous_handler(self):
        previous = signal.getsignal(signal.SIGINT)
        stop = GracefulStop()
        with stop.signals():
            signal.raise_signal(signal.SIGINT)
            self.assertTrue(stop.requested)
            self.assertEqual(stop.reason, "ctrl_c")
            stop.request("other")
            self.assertEqual(stop.reason, "ctrl_c")
        self.assertEqual(signal.getsignal(signal.SIGINT), previous)

    def test_long_session_timing_summary_keeps_correct_aggregates(self):
        summary = TimingSummary()
        for value in range(10000):
            summary.add({"capture_ms": float(value % 10), "ocr_ms": 2.0})
        result = summary.summary()
        self.assertEqual(result["capture_ms"], {"sum": 45000.0, "max": 9.0, "mean": 4.5})
        self.assertEqual(result["ocr_ms"]["sum"], 20000.0)
        self.assertEqual(len(summary.values), 2)


if __name__ == "__main__":
    unittest.main()
