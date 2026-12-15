"""Concurrent diagnostics cannot redirect machine-readable JSONL output."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import sys
from threading import Event, Thread
import unittest

from chat_capture.protocol import write_jsonl
from chat_capture.stdio import diagnostic_stdout, stdout_routing


class StdioTests(unittest.TestCase):
    def test_worker_diagnostics_and_main_jsonl_use_separate_streams(self):
        output, errors = io.StringIO(), io.StringIO()
        diagnostic_entered, main_written = Event(), Event()
        failures = []

        def worker():
            try:
                with diagnostic_stdout():
                    print("capture worker entered")
                    diagnostic_entered.set()
                    if not main_written.wait(3):
                        raise AssertionError("main writer timed out")
                    print("capture worker released")
            except BaseException as exc:
                failures.append(exc)

        original = sys.stdout
        with redirect_stdout(output), redirect_stderr(errors):
            # Same binding as the CLI: open stdout before the producer starts.
            bound_machine_output = sys.stdout
            with stdout_routing():
                thread = Thread(target=worker, name="synthetic-stdio-worker")
                thread.start()
                try:
                    self.assertTrue(diagnostic_entered.wait(3))
                    write_jsonl(bound_machine_output, {"text": "你好", "n": 1})
                    write_jsonl(sys.stdout, {"text": "second", "n": 2})
                finally:
                    main_written.set()
                    thread.join(3)
                self.assertFalse(thread.is_alive())
            self.assertIs(sys.stdout, bound_machine_output)
        self.assertIs(sys.stdout, original)
        self.assertEqual(failures, [])
        self.assertEqual([json.loads(s) for s in output.getvalue().splitlines()],
                         [{"text": "你好", "n": 1}, {"text": "second", "n": 2}])
        self.assertEqual(errors.getvalue().splitlines(),
                         ["capture worker entered", "capture worker released"])

    def test_nested_main_diagnostic_context_does_not_reset_worker_context(self):
        output, errors = io.StringIO(), io.StringIO()
        worker_inside, main_left = Event(), Event()
        failures = []

        def worker():
            try:
                with diagnostic_stdout():
                    worker_inside.set()
                    if not main_left.wait(3):
                        raise AssertionError("nested diagnostic test timed out")
                    print("worker remains diagnostic")
            except BaseException as exc:
                failures.append(exc)

        with redirect_stdout(output), redirect_stderr(errors), stdout_routing():
            thread = Thread(target=worker, name="synthetic-nested-stdio-worker")
            thread.start()
            try:
                self.assertTrue(worker_inside.wait(3))
                with diagnostic_stdout():
                    print("main OCR diagnostic")
                    with diagnostic_stdout():
                        print("nested OCR diagnostic")
                write_jsonl(sys.stdout, {"event": "main event"})
            finally:
                main_left.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(json.loads(output.getvalue()), {"event": "main event"})
        self.assertEqual(errors.getvalue().splitlines(), ["main OCR diagnostic", "nested OCR diagnostic",
                                                        "worker remains diagnostic"])

    def test_diagnostic_exception_restores_main_machine_stream(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors), stdout_routing():
            with self.assertRaisesRegex(RuntimeError, "synthetic OCR error"):
                with diagnostic_stdout():
                    print("before failure")
                    raise RuntimeError("synthetic OCR error")
            write_jsonl(sys.stdout, {"after": "failure"})
        self.assertEqual(json.loads(output.getvalue()), {"after": "failure"})
        self.assertEqual(errors.getvalue(), "before failure\n")

    def test_sequential_fallback_restores_stdout(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            original = sys.stdout
            with diagnostic_stdout():
                print("legacy sequential diagnostic")
            self.assertIs(sys.stdout, original)
            write_jsonl(sys.stdout, {"event": "sequential"})
        self.assertEqual(json.loads(output.getvalue()), {"event": "sequential"})
        self.assertEqual(errors.getvalue(), "legacy sequential diagnostic\n")


if __name__ == "__main__":
    unittest.main()
