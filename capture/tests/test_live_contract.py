"""Live command failures must not touch a screen or contaminate JSONL stdout."""
import subprocess
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "run.py"
ABSENT_REGION = ROOT / "samples/this-region-does-not-exist.json"


def invoke(*args):
    return subprocess.run([sys.executable, str(RUN), *map(str, args)],
                          capture_output=True, encoding="utf-8", timeout=10)


class LiveCLIContractTests(unittest.TestCase):
    def test_live_requires_a_saved_region(self):
        result = invoke("live")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("--region", result.stderr)

    def test_invalid_limits_fail_with_clean_machine_output(self):
        # A missing region also ensures this test cannot accidentally capture
        # someone else's desktop if limit validation changes in the future.
        for flag, value in (("--fps", "0"), ("--fps", "nan"), ("--fps", "-1"),
                            ("--duration", "-1"), ("--duration", "nan"),
                            ("--max-frames", "-1"), ("--capture-timeout", "0"),
                            ("--capture-timeout", "nan")):
            with self.subTest(flag=flag, value=value):
                result = invoke("live", "--region", ABSENT_REGION, flag, value)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("capture error:", result.stderr)

    def test_missing_saved_region_fails_without_fake_observations(self):
        result = invoke("live", "--region", ABSENT_REGION, "--max-frames", "1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("capture error:", result.stderr)


if __name__ == "__main__":
    unittest.main()
