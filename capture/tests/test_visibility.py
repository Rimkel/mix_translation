"""No desktop, network or OCR model required for visibility regression tests."""
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from chat_capture.adaptive import AdaptiveLiveFrames
from chat_capture.api import CaptureSession
from chat_capture.cli import main, select_region
from chat_capture.live import LiveFrames
from chat_capture.models import OCRBox
from chat_capture.region import build_region, validate_region
from chat_capture.visibility import (BLOCKED, VisibleCapture, Window, _transparent_overlay,
                                     visible_target, windows_on_output)


INFO = {"device_idx": 0, "output_idx": 0, "width": 800, "height": 400}
CROP = build_region(dict(left=10, top=30, width=600, height=200), INFO)
GAME = Window(123, 234, (-5, 0, 820, 440))
OTHER = Window(345, 456, (80, 72, 90, 75))
PINNED = dict(CROP, target_window={"hwnd": GAME.hwnd, "pid": GAME.pid})


def source(probes, frames):
    cursor = MagicMock()
    cursor.__enter__.return_value = cursor
    cursor.info = INFO
    cursor.window_snapshot.side_effect = probes
    cursor.grab.side_effect = frames
    return cursor


def pixels(value):
    return np.full((200, 600, 3), value, dtype=np.uint8)


class VisibilityTests(unittest.TestCase):
    def test_fully_transparent_and_click_through_layers_are_not_targets(self):
        layered, transparent, no_activate = 0x80000, 0x20, 0x8000000

        def attributes(hwnd, color, alpha, flags):
            if hwnd == 3:
                return False  # Per-pixel transparency, no constant alpha.
            alpha._obj.value = 0 if hwnd == 1 else 255
            flags._obj.value = 2
            return True

        for style, hwnd, ignored in (
            (layered, 1, True),
            (layered | transparent, 3, True),
            (no_activate | transparent, 3, True),
            (no_activate, 2, False),
            (layered | no_activate, 2, False),
            (layered, 3, False),
            (transparent, 3, False),
            (0, 1, False),
        ):
            with self.subTest(style=style, hwnd=hwnd):
                user = SimpleNamespace(GetWindowLongW=lambda h, key: style,
                                       GetLayeredWindowAttributes=attributes)
                self.assertEqual(_transparent_overlay(user, hwnd), ignored)

    def test_native_inventory_maps_secondary_output_and_skips_hidden_windows(self):
        # Mock Win32 calls, including out-parameters, without enumerating the desktop.
        def enum(visit, param):
            return all(visit(hwnd, param) for hwnd in range(1, 7))

        def attributes(hwnd, attr, ptr, size):
            if attr == 14:
                ptr._obj.value = hwnd == 3
            elif attr == 8:
                if hwnd == 4:  # No DWM frame, falls back to GetWindowRect.
                    return -1
                r = ptr._obj
                r.left, r.top, r.right, r.bottom = -1920, 100, -1120, 500
            return 0

        def pid(hwnd, ptr):
            ptr._obj.value = 234
            return hwnd != 5  # Window closed between inventory and inspection.

        user = SimpleNamespace(EnumWindows=enum, IsWindowVisible=lambda h: h != 1,
                               GetWindowLongW=lambda h, key: 0,
                               IsIconic=lambda h: h == 2, GetWindowRect=lambda h, rect: False,
                               GetWindowThreadProcessId=pid)
        dwm = SimpleNamespace(DwmGetWindowAttribute=attributes)
        with patch("chat_capture.visibility._win32", return_value=(user, dwm, lambda f: f)):
            self.assertEqual(list(windows_on_output((-1920, 100))), [Window(6, 234, (0, 0, 800, 400))])

    def test_partial_cover_blocks_even_off_center_but_touching_edge_is_safe(self):
        adjacent = Window(456, 789, (610, 30, 780, 180))
        self.assertEqual(visible_target([adjacent, GAME, OTHER], CROP), PINNED["target_window"])
        self.assertIsNone(visible_target([OTHER, GAME], CROP))
        self.assertIsNone(visible_target([], CROP))
        self.assertIsNone(visible_target([Window(123, 234, (11, 10, 700, 300))], CROP))

    def test_target_is_validated(self):
        self.assertEqual(validate_region(PINNED), PINNED)
        for bad in (None, {"hwnd": 2}, {"hwnd": True, "pid": 1}, {"hwnd": 2, "pid": -1}):
            with self.subTest(target=bad), self.assertRaises(ValueError):
                validate_region(dict(CROP, target_window=bad))

    def test_selector_pins_the_pre_dialog_window(self):
        try:
            from chat_capture import selector
        except ImportError:
            self.skipTest("optional PySide6 selector dependencies are not installed")
        device = source([[GAME]], [pixels(1)])

        def pick(*args):
            device.window_snapshot.assert_called_once_with()
            return dict(CROP)

        options = Namespace(output=Path("unused.json"), overwrite=True, device_idx=0, output_idx=0)
        with patch("chat_capture.screen.DXcamSource", return_value=device), \
                patch.object(selector, "choose_region", side_effect=pick), \
                patch("chat_capture.region.save_region") as save, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            select_region(options)
        save.assert_called_once_with(options.output, PINNED, overwrite=True)

    def test_managed_picker_never_persists_the_region(self):
        try:
            from chat_capture import selector
        except ImportError:
            self.skipTest("optional PySide6 selector dependencies are not installed")
        for chosen in (CROP, None):
            device = source([[GAME]], [pixels(1)])
            options = Namespace(managed=True, device_idx=0, output_idx=0)
            output = io.StringIO()
            with (self.subTest(accepted=bool(chosen)), patch("chat_capture.managed.watch_picker"),
                  patch("chat_capture.screen.DXcamSource", return_value=device),
                  patch.object(selector, "choose_region", return_value=dict(chosen) if chosen else None),
                  patch("chat_capture.region.save_region") as save, redirect_stdout(output),
                  redirect_stderr(io.StringIO())):
                self.assertEqual(select_region(options), 0)
            save.assert_not_called()
            self.assertEqual(json.loads(output.getvalue()) if chosen else output.getvalue(),
                             PINNED if chosen else "")

    def test_managed_capture_refuses_unpinned_regions_and_any_developer_output(self):
        with (patch("chat_capture.screen.DXcamSource") as camera,
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            for flag in ("--save-frames", "--output", "--trace", "--metrics", "--post-url", "--region"):
                self.assertEqual(main(["live", "--managed", flag, "unused"]), 1)
            with patch("chat_capture.managed._owner_pipe",
                       return_value=io.BytesIO(json.dumps(CROP).encode() + b"\n")):
                self.assertEqual(main(["live", "--managed"]), 1)
            camera.assert_not_called()

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in RapidOCR on a local sample")
    def test_managed_live_with_real_ocr_and_in_memory_image(self):
        from chat_capture.ocr import read_image
        image = read_image(Path(__file__).resolve().parents[1] / "samples/frame_001.png")
        height, width = image.shape[:2]
        info = dict(INFO, height=height, width=width)
        region = build_region(dict(left=0, top=0, width=width, height=height), info)
        region["target_window"] = PINNED["target_window"]
        game = Window(GAME.hwnd, GAME.pid, (0, 0, width, height))
        device = source([[game], [game]], [image])
        device.info = info
        reader, writer = os.pipe()
        output, log = io.StringIO(), io.StringIO()
        with os.fdopen(writer, "wb", buffering=0) as send:
            send.write(json.dumps(region).encode() + b"\n")
            with (patch("chat_capture.managed._owner_pipe", return_value=os.fdopen(reader, "rb", buffering=0)),
                  patch("chat_capture.screen.DXcamSource", return_value=device),
                  redirect_stdout(output), redirect_stderr(log)):
                self.assertEqual(main(["live", "--managed", "--max-frames", "1", "--session-id", "smart-test"]),
                                 0, log.getvalue())
        self.assertIn("MIX_CAPTURE:capturing", log.getvalue())
        events = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertGreater(len(events), 1)
        self.assertIn("Alice: Meet at the north gate.", [e["payload"]["raw_text"] for e in events])
        self.assertTrue(all(e["session_id"] == "smart-test" for e in events))

    def test_old_region_binds_once_and_never_leaks_handle_in_event_metadata(self):
        replaced = Window(GAME.hwnd, GAME.pid+1, GAME.bounds)
        stale = source([[GAME], [replaced], [], [Window(345, 456, GAME.bounds)]], [])
        with redirect_stderr(io.StringIO()):
            guard = VisibleCapture(stale, CROP, {})
            for _ in range(3):
                self.assertIs(guard.grab(), BLOCKED)
        stale.grab.assert_not_called()
        with self.assertRaisesRegex(ValueError, "select the region again"):
            VisibleCapture(source([[OTHER, GAME]], []), CROP, {})
        self.assertNotIn("target_window", VisibleCapture(stale, PINNED, {}).metadata("test")["region"])

    def test_pre_and_post_grab_guard_and_cache_never_reuse_covered_pixels(self):
        # One valid read, a cached fallback, obstruction mid-grab, settle,
        # then no fresh pixels, and finally the clean restored frame.
        device = source([[GAME]]*5 + [[OTHER, GAME]] + [[GAME]]*5,
                        [pixels(1), None, pixels(2), None, pixels(3)])
        guard = VisibleCapture(device, PINNED, {})
        with redirect_stderr(io.StringIO()):
            guard.grab()[:] = 123
            self.assertTrue(np.all(guard.grab() == 1))
            self.assertTrue(guard.metadata("test")["reused_visible_frame"])
            self.assertIs(guard.grab(), BLOCKED)
            self.assertIs(guard.grab(), BLOCKED)
            self.assertIsNone(guard.grab())
            self.assertTrue(np.all(guard.grab() == 3))
        for call in device.grab.call_args_list:
            self.assertTrue(call.kwargs["new_frame_only"])
        self.assertEqual(guard.metadata("test")["visibility_epoch"], 1)
        self.assertNotIn("reused_visible_frame", guard.metadata("test"))

    def test_pause_beyond_timeout_honors_duration_without_grabbing(self):
        device = source([[]]*8, [])
        options = Namespace(region=PINNED, max_frames=1, capture_timeout=.05, duration=.99,
                            save_frames=None, fps=2)
        now = [0.0]

        def wait(delay):
            now[0] += delay

        stream = LiveFrames(options, source_factory=lambda **kwargs: device,
                            clock=lambda: now[0], wait=wait)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(list(stream), [])
        device.grab.assert_not_called()
        self.assertEqual(stream.summary["stop_reason"], "duration")
        self.assertEqual(stream.summary["visibility"]["interruptions"], 1)
        self.assertEqual(stream.summary["visibility"]["resumes"], 0)

    def test_paused_frames_do_not_count_toward_timeout_or_archive_in_either_mode(self):
        for cls, name in ((LiveFrames, "live"), (AdaptiveLiveFrames, "adaptive")):
            with self.subTest(stream=name):
                device = source([[OTHER, GAME], [GAME], [GAME], [GAME]], [pixels(4)])
                args = Namespace(region=PINNED, max_frames=1, capture_timeout=.05, duration=2,
                                 save_frames="unused", fps=10)
                stream = cls(args, source_factory=lambda **kwargs: device)
                err = io.StringIO()
                with patch(f"chat_capture.{name}.FrameArchive") as archive, redirect_stderr(err):
                    delivered = []
                    for frame in stream:
                        delivered.append(frame)
                        if hasattr(stream, "ack"):
                            stream.ack(frame)
                self.assertEqual(len(delivered), 1)
                self.assertEqual(delivered[0]["capture"]["visibility_epoch"], 1)
                self.assertEqual(stream.summary["visibility"], {"interruptions": 1, "paused_polls": 1, "resumes": 1})
                self.assertEqual(stream.summary["empty_polls"], 0)
                self.assertEqual(device.grab.call_count, 1)
                self.assertEqual(archive.return_value.append.call_count, 1)
                self.assertNotIn("target_window", archive.call_args.args[1])
                self.assertIn("capture paused", err.getvalue())
                self.assertIn("capture resumed", err.getvalue())

    def test_first_processed_frame_after_long_pause_aligns_old_rows_once(self):
        before = [OCRBox("Mia: dinner", (4, 30, 180, 50), .98),
                  OCRBox("Yuki: おやすみ", (4, 60, 180, 80), .98)]
        after = [*before, OCRBox("New: Hello", (4, 90, 180, 110), .95)]
        with CaptureSession() as session:
            def read(rows, minute, epoch):
                return session.process_boxes(rows, f"2026-12-16T10:0{minute}:00+08:00", source="ocr",
                                             metadata={"capture": {"region": CROP, "visibility_epoch": epoch}})
            self.assertEqual(len(read(before, 0, 0).events), 2)
            # Epoch 1 may have been overwritten in the single-slot pending buffer.
            resumed = read(after, 1, 2)
            self.assertEqual([e["payload"]["raw_text"] for e in resumed.events], ["New: Hello"])
            self.assertEqual(len(read(after, 2, 2).events), 3)
