"""Mock backend edge cases; these tests do not verify desktop access."""
import contextlib
import io
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from chat_capture.screen import DXcamSource, ScreenCaptureError, list_outputs


class ScreenTests(unittest.TestCase):
    def camera(self):
        descriptor = SimpleNamespace(devicename="DISPLAY-test", resolution=(100, 80),
                                     attached_to_desktop=True, rotation_angle=0, update_desc=Mock())
        return SimpleNamespace(width=100, height=80, is_released=False, is_capturing=False,
                               _output=descriptor, grab=Mock(return_value=np.zeros((80, 100, 3), dtype=np.uint8)),
                               release=Mock())

    def source(self, camera):
        module = SimpleNamespace(create=Mock(return_value=camera))
        with patch("chat_capture.screen._import_dxcam", return_value=module):
            source = DXcamSource()
        return source, module

    def test_copied_bgr_static_frames_and_release(self):
        camera = self.camera()
        source, module = self.source(camera)
        with source:
            frame = source.grab()
            self.assertEqual(frame.shape, (80, 100, 3))
            self.assertFalse(np.shares_memory(frame, camera.grab.return_value))
            source.grab()
            camera.grab.assert_called_with(region=None, copy=True, new_frame_only=False)
            module.create.assert_called_once_with(device_idx=0, output_idx=0, output_color="BGR",
                                                   processor_backend="cv2", backend="dxgi")
        source.close()
        camera.release.assert_called_once()

    def test_initial_frame_can_be_temporarily_unavailable(self):
        camera = self.camera()
        camera.grab.return_value = None
        source, _ = self.source(camera)
        self.assertIsNone(source.grab())
        camera.release.assert_not_called()
        source.close()

    def test_cropped_output_coordinates(self):
        camera = self.camera()
        camera.grab.return_value = np.zeros((20, 30, 3), dtype=np.uint8)
        with self.source(camera)[0] as source:
            self.assertEqual(source.grab({"left": 10, "top": 5, "width": 30, "height": 20}).shape, (20, 30, 3))
            camera.grab.assert_called_once_with(region=(10, 5, 40, 25), copy=True, new_frame_only=False)

    def test_bad_regions_do_not_call_camera(self):
        camera = self.camera()
        with self.source(camera)[0] as source:
            for region in ({"left": -1, "top": 0, "width": 10, "height": 10},
                           {"left": 95, "top": 0, "width": 10, "height": 10},
                           {"left": True, "top": 0, "width": 10, "height": 10},
                           {"left": 0, "top": 0, "width": 10, "height": 10, "output_width": 99},
                           {"left": 0, "top": 0, "width": 10, "height": 10, "output_name": "OTHER"}):
                with self.subTest(region=region), self.assertRaises(ValueError):
                    source.grab(region)
            camera.grab.assert_not_called()

    def test_resolution_or_connection_change_closes_instead_of_wrong_crop(self):
        for change in ("resolution", "attached_to_desktop", "devicename", "rotation_angle"):
            camera = self.camera()
            source, _ = self.source(camera)
            setattr(camera._output, change, {"resolution": (120, 80), "attached_to_desktop": False,
                                           "devicename": "OTHER", "rotation_angle": 180}[change])
            with self.subTest(change=change), self.assertRaises(ScreenCaptureError):
                source.grab()
            camera.release.assert_called_once()

    def test_invalid_frame_array_is_not_treated_as_success(self):
        for frame in (np.zeros((80, 100, 4), dtype=np.uint8), np.zeros((80, 100, 3), dtype=float),
                      np.zeros((40, 50, 3), dtype=np.uint8), "not an image"):
            camera = self.camera()
            camera.grab.return_value = frame
            source, _ = self.source(camera)
            with self.subTest(frame_type=type(frame)), self.assertRaises(ScreenCaptureError):
                source.grab()
            camera.release.assert_called_once()

    def test_initialization_failure_releases_owned_camera(self):
        camera = self.camera()
        camera.width = 0
        with patch("chat_capture.screen._import_dxcam", return_value=SimpleNamespace(create=Mock(return_value=camera))):
            with self.assertRaises(ScreenCaptureError):
                DXcamSource()
        camera.release.assert_called_once()

    def test_grab_failure_releases_and_keeps_stdout_clean(self):
        camera = self.camera()
        def fail(**kwargs):
            print("backend diagnostic")
            raise OSError("access denied")
        camera.grab.side_effect = fail
        source, _ = self.source(camera)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(ScreenCaptureError):
                source.grab()
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("backend diagnostic", stderr.getvalue())
        camera.release.assert_called_once()

    def test_closed_source_rejects_grab(self):
        camera = self.camera()
        source, _ = self.source(camera)
        source.close()
        with self.assertRaises(ScreenCaptureError):
            source.grab()

    def test_invalid_indexes_do_not_import_backend(self):
        with patch("chat_capture.screen._import_dxcam") as importer:
            for value in (-1, True, 1.5):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    DXcamSource(output_idx=value)
            importer.assert_not_called()

    def test_public_output_enumeration_and_optional_name(self):
        module = SimpleNamespace(output_info=lambda: "Device[0] Output[0]: Res:(100, 80) Rot:0 Primary:True\n")
        setattr(module, "__factory", SimpleNamespace(outputs=[[SimpleNamespace(devicename="DISPLAY-test")]]))
        with patch("chat_capture.screen._import_dxcam", return_value=module):
            self.assertEqual(list_outputs(), [{"backend": "dxcam", "device_idx": 0, "output_idx": 0,
                "width": 100, "height": 80, "rotation": 0, "primary": True, "output_name": "DISPLAY-test"}])


if __name__ == "__main__":
    unittest.main()
