import contextlib
import io
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from desktop_interaction.backend import append_jsonl, read_jsonl
from desktop_interaction.jsonl_tool import main
from desktop_interaction.protocol import new_event, text_sha256


def request(identifier, version=1):
    text = "  精确原文  "
    return new_event("draft.requested", "demo-001", identifier, {
        "draft_id": "draft-1", "draft_version": version, "original_text": text,
        "original_text_sha256": text_sha256(text), "native_language": "zh-CN",
        "context_cutoff": None, "explicit_target": None,
    })


class JsonlToolTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.directory.mkdir(parents=True)
        self.requests = self.directory / "requests.jsonl"
        self.output = self.directory / "inbox.jsonl"
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        self.out_context = contextlib.redirect_stdout(self.stdout)
        self.err_context = contextlib.redirect_stderr(self.stderr)
        self.out_context.__enter__()
        self.err_context.__enter__()

    def tearDown(self):
        self.err_context.__exit__(None, None, None)
        self.out_context.__exit__(None, None, None)
        for child in self.directory.iterdir():
            child.unlink()
        self.directory.rmdir()

    def propose_args(self, *more):
        return ["propose", "--requests", str(self.requests), "--output", str(self.output),
                "--translation", "Hello, everyone!", *more]

    def test_validate_reports_success_or_invalid_file_without_writing(self):
        append_jsonl(self.requests, request("current"))
        self.assertEqual(main(["validate", str(self.requests)]), 0)
        self.assertIn("1 events", self.stdout.getvalue())
        self.requests.write_bytes(b"\xef\xbb\xbf{}\n")
        self.assertEqual(main(["validate", str(self.requests)]), 2)
        self.assertIn("BOM", self.stderr.getvalue())
        self.assertFalse(self.output.exists())

    def test_propose_selects_latest_and_preserves_all_local_request_associations(self):
        append_jsonl(self.requests, request("old"))
        current = request("current", 2)
        append_jsonl(self.requests, current)
        self.assertEqual(main(self.propose_args()), 0)
        proposal = read_jsonl(self.output)[0]
        self.assertEqual(proposal["request_id"], current["request_id"])
        self.assertEqual(proposal["session_id"], current["session_id"])
        for key in ("draft_id", "draft_version", "original_text_sha256"):
            self.assertEqual(proposal["payload"][key], current["payload"][key])
        self.assertEqual(proposal["payload"]["translated_text"], "Hello, everyone!")
        self.assertEqual(len(read_jsonl(self.requests)), 2)

    def test_wait_occurs_before_reading_latest_request(self):
        append_jsonl(self.requests, request("before-wait"))
        def create_request_after_delay(seconds):
            self.assertEqual(seconds, 5)
            append_jsonl(self.requests, request("after-wait", 2))
        with patch("desktop_interaction.jsonl_tool.time.sleep", side_effect=create_request_after_delay) as sleep:
            self.assertEqual(main(self.propose_args("--wait", "5")), 0)
        sleep.assert_called_once_with(5)
        self.assertEqual(read_jsonl(self.output)[0]["request_id"], "after-wait")

    def test_propose_appends_and_never_rebinds_old_output(self):
        append_jsonl(self.requests, request("first"))
        self.assertEqual(main(self.propose_args()), 0)
        append_jsonl(self.requests, request("second", 2))
        self.assertEqual(main(self.propose_args()), 0)
        self.assertEqual([event["request_id"] for event in read_jsonl(self.output)], ["first", "second"])

    def test_invalid_wait_missing_request_and_same_output_are_rejected(self):
        self.requests.write_bytes(b"")
        for extra in ((), ("--wait", "-1"), ("--wait", "nan"), ("--wait", "inf")):
            with self.subTest(extra=extra):
                self.assertEqual(main(self.propose_args(*extra)), 2)
                self.assertFalse(self.output.exists())
        append_jsonl(self.requests, request("current"))
        before = self.requests.read_bytes()
        self.assertEqual(main(["propose", "--requests", str(self.requests), "--output", str(self.requests),
                               "--translation", "Hello"]), 2)
        self.assertEqual(self.requests.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
