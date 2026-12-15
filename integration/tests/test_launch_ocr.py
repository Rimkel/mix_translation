"""Verify launcher forwarding without opening a display or contacting a model."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from integration import launch


class LauncherOCRTests(unittest.TestCase):
    def test_mixed_ime_status_is_verified_and_failed_probe_does_not_block_overlay(self):
        for status in (None, "ready", "outdated", "unavailable", "lease-conflict"):
            with (self.subTest(status=status), redirect_stdout(StringIO()),
                  patch.dict(os.environ, {"DEEPSEEK_API_KEY": "hidden", "MIX_IME_STATUS": "stale"}),
                  patch.object(launch, "python_for", return_value="python"),
                  patch.object(launch, "JavaService") as java,
                  patch.object(launch, "native_session") as lease,
                  patch.object(launch, "native_status", return_value=status) as probe,
                  patch.object(Path, "exists", return_value=False), patch.object(Path, "mkdir"),
                  patch.object(Path, "write_text") as write,
                  patch.object(launch.subprocess, "Popen") as ui):
                service = java.return_value.__enter__.return_value
                service.url = "http://127.0.0.1:12345"
                service.process.poll.return_value = None
                ui.return_value.poll.return_value = ui.return_value.returncode = 0
                if status == "lease-conflict":
                    lease.return_value.__enter__.side_effect = RuntimeError("already owns")
                flags = ["--source", "none", "--ui", "overlay"]
                if status:
                    flags.append("--native-ime")
                self.assertEqual(launch.main(flags), 0)
                expected = "unavailable" if status == "lease-conflict" else status
                self.assertEqual(json.loads(write.call_args_list[0].args[0])["native_ime_status"], expected)
                env = ui.call_args.kwargs["env"]
                self.assertEqual(env.get("MIX_IME_STATUS"), expected)
                self.assertNotIn("DEEPSEEK_API_KEY", env)
                self.assertEqual(probe.called, status not in (None, "lease-conflict"))

    def test_simulator_runs_only_the_local_player_without_a_session_or_credentials(self):
        for flags in ([], ["--source", "simulator"], ["--ui", "simulator"],
                      ["--source", "simulator", "--model", "deepseek", "--native-ime", "--timings"]):
            with (self.subTest(flags=flags), redirect_stdout(StringIO()) as output,
                  patch.dict(os.environ, {"DEEPSEEK_API_KEY": "not-needed"}),
                  patch.object(launch, "python_for", return_value="capture-python") as python_for,
                  patch.object(launch.subprocess, "run") as run, patch.object(Path, "mkdir") as mkdir,
                  patch.object(launch, "JavaService") as java, patch.object(launch, "native_session") as ime,
                  patch.object(launch, "run_bridge") as bridge, patch.object(launch, "capture_command") as capture):
                run.return_value.returncode = 0
                self.assertEqual(launch.main(flags), 0)
                python_for.assert_called_once_with("capture")
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0],
                                 ["capture-python", str(launch.ROOT / "capture/tools/chat_simulator.py")])
                self.assertNotIn("DEEPSEEK_API_KEY", run.call_args.kwargs["env"])
                self.assertIn("--source live", output.getvalue())
                for unused in (java, ime, bridge, mkdir, capture):
                    unused.assert_not_called()

    def test_legacy_simulator_invocation_needs_no_key_and_propagates_exit_status(self):
        with (patch.dict(os.environ, {}, clear=True), redirect_stdout(StringIO()),
              patch.object(launch, "python_for", return_value="python"),
              patch.object(launch.subprocess, "run") as run):
            run.return_value.returncode = 3
            self.assertEqual(launch.main(["--model", "deepseek"]), 3)

    def test_separate_live_session_still_selects_region_and_supports_mix(self):
        args = launch.parse_options(["--source", "live", "--model", "deepseek", "--native-ime",
                                     "--ocr-languages", "base,ko"])
        self.assertTrue(args.native_ime)
        with (patch.object(launch.subprocess, "run") as select, patch.object(Path, "is_file", return_value=True)):
            select.return_value.returncode = 0
            command = launch.capture_command(args, "python", Path("run"))
            self.assertIn("select-region", select.call_args.args[0])
            self.assertIn(str(Path("run/capture-region.json").resolve()), command)
            self.assertIn("base,ko", command)
            self.assertIn("live", command)

    def test_live_uses_display_only_and_headless_demo_remains_available(self):
        args = launch.parse_options(["--source", "live", "--region", "area.json"])
        cmd = launch.ui_command(args, "python", "http://127.0.0.1:8746", Path("run"))
        self.assertIn("desktop_interaction.feed_window", cmd)
        self.assertIn("--capture-region-file", cmd)
        self.assertNotIn("--initial-draft", cmd)
        self.assertNotIn("--backend-url", cmd)
        self.assertEqual(launch.parse_options(["--ui", "none"]).source, "demo")

    def test_invalid_simulator_options_fail_before_launch(self):
        with redirect_stderr(StringIO()):
            for flags in (["--ui", "host"], ["--ui", "none"],
                          ["--region", "area.json"], ["--manifest", "replay.json"],
                          ["--ocr-mode", "balanced"], ["--ocr-languages", "base,ko"]):
                with self.assertRaises(SystemExit):
                    launch.parse_options(["--source", "simulator", *flags])

    def test_ocr_options_only_reach_real_capture(self):
        parsed = launch.parser()
        directory = Path("run")
        for mode, extra in (("live", ["--region", "region.json"]), ("replay", ["--manifest", "test.json"])):
            args = parsed.parse_args(["--source", mode, *extra, "--session", "test", "--ocr-mode", "balanced",
                                      "--ocr-languages", "base,ko", "--timings"])
            cmd = launch.capture_command(args, "unused", directory)
            self.assertEqual(cmd[cmd.index("--ocr-mode")+1], "balanced")
            self.assertEqual(cmd[cmd.index("--ocr-languages")+1], "base,ko")
            self.assertEqual(cmd[cmd.index("--metrics")+1], str(directory / "ocr-metrics.jsonl"))
        args = parsed.parse_args(["--source", "demo", "--session", "test"])
        self.assertNotIn("--ocr-mode", launch.capture_command(args, "unused", directory))

    def test_cancel_does_not_start_capture_or_service(self):
        args = launch.parser().parse_args(["--source", "live"])
        with (patch.object(launch.subprocess, "run") as select, patch.object(Path, "is_file", return_value=False)):
            select.return_value.returncode = 0
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                launch.capture_command(args, "unused", Path("run"))

    def test_invalid_ocr_options_are_rejected_before_selection(self):
        with redirect_stderr(StringIO()), patch.object(launch, "capture_command") as command:
            for args in (["--source", "live", "--ocr-languages", "bad"],
                         ["--source", "demo", "--ocr-mode", "balanced"]):
                with self.assertRaises(SystemExit):
                    launch.main(args)
            command.assert_not_called()
