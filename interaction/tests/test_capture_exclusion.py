from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect
from desktop_interaction.capture_exclusion import CaptureExclusion, map_capture_region
from desktop_interaction.display_mapping import NativeMonitor


def screen(name="\\\\.\\DISPLAY2", rect=QRect(-1920, 0, 1920, 1080), ratio=2):
    return SimpleNamespace(name=lambda: name, geometry=lambda: rect, devicePixelRatio=lambda: ratio)


class CaptureExclusionTests(unittest.TestCase):
    def setUp(self):
        self.native_patch = patch("desktop_interaction.capture_exclusion.native_monitors", return_value=[])
        self.native_patch.start()
        self.addCleanup(self.native_patch.stop)
        self.region = {"config_version": "1", "backend": "dxcam", "coordinate_space": "output_pixels",
            "output_name": "\\\\.\\DISPLAY2", "output_width": 3840, "output_height": 2160,
            "left": 101, "top": 201, "width": 301, "height": 401}

    def test_scaled_roi_accounts_for_screen_origin_and_rounds_outward(self):
        self.assertEqual(map_capture_region(self.region, [screen()]), QRect(-1870, 100, 151, 201))

    def test_never_guesses_output_by_index_or_resolution(self):
        for screens in ([screen("DISPLAY1")], [screen(), screen()], [screen(ratio=1)]):
            with self.assertRaises(ValueError):
                map_capture_region(self.region, screens)

    def test_missing_identity_or_bad_bounds_fail(self):
        for change in ({"output_name": None}, {"width": 9000}, {"left": True}):
            with self.assertRaises(ValueError):
                map_capture_region({**self.region, **change}, [screen()])

    def test_invalid_mapping_blocks_all_current_screens_and_notifies_once(self):
        notices = []
        exclusion = CaptureExclusion(None, notices.append)
        exclusion.config = self.region
        screens = [screen("DISPLAY1")]
        for _ in range(2):
            self.assertEqual(exclusion.regions(screens), [screens[0].geometry()])
        self.assertEqual(len(notices), 1)

    def test_friendly_name_maps_through_native_device_and_scaled_geometry(self):
        region = {**self.region, "output_name": "\\\\.\\DISPLAY1"}
        friendly = screen("G27M7Pro", QRect(0, 0, 2194, 1234), 1.75)
        native = NativeMonitor("\\\\.\\DISPLAY1", 0, 0, 3840, 2160)
        self.assertEqual(map_capture_region(region, [friendly], [native]), QRect(57, 114, 173, 230))

    def test_equal_resolution_displays_are_disambiguated_by_native_origin_and_dpr(self):
        screens = [screen("Same model", QRect(0, 0, 2194, 1234), 1.75),
                   screen("Same model", QRect(3840, 0, 2560, 1440), 1.5)]
        monitors = [NativeMonitor("DISPLAY1", 0, 0, 3840, 2160),
                    NativeMonitor("DISPLAY2", 3840, 0, 3840, 2160)]
        self.assertEqual(map_capture_region(self.region, screens, monitors), QRect(3907, 134, 201, 268))

    def test_matching_resolution_without_matching_origin_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "geometry"):
            map_capture_region(self.region, [screen("Friendly", QRect(2194, 0, 2560, 1440), 1.5)],
                               [NativeMonitor("DISPLAY2", 3840, 0, 3840, 2160)])

    def test_unknown_device_never_uses_unique_size_as_identity(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            map_capture_region(self.region, [screen("Friendly", QRect(0, 0, 1920, 1080), 2)],
                               [NativeMonitor("DISPLAY1", 0, 0, 3840, 2160)])

    def test_ambiguous_qt_or_native_geometry_is_rejected(self):
        friendly = screen("Friendly", QRect(0, 0, 1920, 1080), 2)
        native = NativeMonitor("DISPLAY2", 0, 0, 3840, 2160)
        for screens, monitors in (([friendly, friendly], [native]),
                ([friendly], [native, NativeMonitor("DISPLAY3", 0, 0, 3840, 2160)]),
                ([friendly], [native, native])):
            with self.subTest(screens=screens, monitors=monitors), self.assertRaises(ValueError):
                map_capture_region(self.region, screens, monitors)

    def test_native_mapping_rejects_saved_resolution_change_and_contradicting_device_label(self):
        for region, friendly, native in (
                ({**self.region, "output_width": 3839}, screen("Friendly", QRect(0, 0, 1920, 1080), 2),
                 [NativeMonitor("DISPLAY2", 0, 0, 3840, 2160)]),
                (self.region, screen("DISPLAY1", QRect(3840, 0, 1920, 1080), 2),
                 [NativeMonitor("DISPLAY1", 0, 0, 3840, 2160), NativeMonitor("DISPLAY2", 3840, 0, 3840, 2160)])):
            with self.subTest(region=region), self.assertRaises(ValueError):
                map_capture_region(region, [friendly], native)

    def test_missing_native_api_preserves_direct_name_path_but_not_friendly_guess(self):
        with patch("desktop_interaction.capture_exclusion.native_monitors", side_effect=ValueError("unavailable")):
            self.assertEqual(map_capture_region(self.region, [screen()]), QRect(-1870, 100, 151, 201))
            with self.assertRaisesRegex(ValueError, "unavailable"):
                map_capture_region(self.region, [screen("Friendly")])

    def test_failed_mapping_can_recover_and_clears_diagnostic_reason(self):
        notices = []
        exclusion = CaptureExclusion(None, notices.append)
        exclusion.config = self.region
        friendly = screen("Friendly", QRect(0, 0, 1920, 1080), 2)
        self.assertEqual(exclusion.regions([friendly]), [friendly.geometry()])
        self.assertIsNotNone(exclusion.failure_reason)
        with patch("desktop_interaction.capture_exclusion.native_monitors",
                   return_value=[NativeMonitor("DISPLAY2", 0, 0, 3840, 2160)]):
            self.assertEqual(exclusion.regions([friendly]), [QRect(50, 100, 151, 201)])
        self.assertIsNone(exclusion.failure_reason)
