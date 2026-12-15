import json
import math
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from chat_capture.region import (build_region, fit_image_rect, load_region,
                                  save_region, selection_to_pixels, validate_region)


OUTPUT = {"device_idx": 0, "output_idx": 1, "width": 1600, "height": 900,
          "output_name": "显示器二", "captured_at": "2026-10-31T10:00:00+08:00"}
SELECTION = {"left": 100, "top": 50, "width": 600, "height": 300}


class RegionTests(unittest.TestCase):
    def setUp(self):
        self.root = (Path(__file__).resolve().parents[1] / ".tmp").resolve()
        self.directory = self.root / f"region-test-{uuid4().hex}"
        self.directory.mkdir(parents=True)

    def tearDown(self):
        resolved = self.directory.resolve()
        self.assertTrue(resolved.is_relative_to(self.root))
        shutil.rmtree(resolved)

    def test_roundtrip_utf8_and_non_ascii_output_identity(self):
        config = build_region(SELECTION, OUTPUT)
        path = self.directory / "选区.json"
        save_region(path, config)
        self.assertFalse(path.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(load_region(path, OUTPUT), config)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["output_name"], "显示器二")
        self.assertEqual(config["coordinate_space"], "output_pixels")
        self.assertEqual(config["output_width"], 1600)

    def test_existing_config_is_not_overwritten_without_explicit_option(self):
        config = build_region(SELECTION, OUTPUT)
        path = self.directory / "region.json"
        path.write_bytes(b"existing user configuration")
        with self.assertRaises(FileExistsError):
            save_region(path, config)
        self.assertEqual(path.read_bytes(), b"existing user configuration")
        self.assertEqual(list(self.directory.iterdir()), [path])
        save_region(path, config, overwrite=True)
        self.assertEqual(load_region(path), config)

    def test_failed_commit_leaves_existing_data_and_no_temp_files(self):
        config = build_region(SELECTION, OUTPUT)
        path = self.directory / "region.json"
        path.write_bytes(b"keep")
        with patch("chat_capture.region.os.replace", side_effect=OSError("unavailable")):
            with self.assertRaises(OSError):
                save_region(path, config, overwrite=True)
        self.assertEqual(path.read_bytes(), b"keep")
        self.assertEqual(list(self.directory.iterdir()), [path])

    def test_rejects_invalid_config_and_never_creates_destination(self):
        config = build_region(SELECTION, OUTPUT)
        invalid = [
            {**config, "left": -1}, {**config, "width": 0},
            {**config, "width": math.inf}, {**config, "height": True},
            {**config, "device_idx": False}, {**config, "top": 1.5},
            {**config, "left": 1500, "width": 200},
            {**config, "created_at": "2026-10-31T10:00:00"},
            {**config, "coordinate_space": "desktop_pixels"},
            {**config, "backend": "other"}, {**config, "config_version": 1},
        ]
        for index, candidate in enumerate(invalid):
            with self.subTest(candidate=candidate):
                path = self.directory / f"bad-{index}.json"
                with self.assertRaises(ValueError):
                    save_region(path, candidate)
                self.assertFalse(path.exists())

    def test_output_identity_resolution_and_indices_are_checked(self):
        config = build_region(SELECTION, OUTPUT)
        for changed in ({**OUTPUT, "width": 1920}, {**OUTPUT, "height": 1080},
                        {**OUTPUT, "output_idx": 0}, {**OUTPUT, "device_idx": 1},
                        {**OUTPUT, "output_name": "other"}, {k: v for k, v in OUTPUT.items() if k != "output_name"}):
            with self.subTest(changed=changed):
                with self.assertRaises(ValueError):
                    validate_region(config, changed)

    def test_no_output_name_is_supported_but_geometry_remains_required(self):
        info = {k: v for k, v in OUTPUT.items() if k != "output_name"}
        config = build_region(SELECTION, info)
        self.assertNotIn("output_name", config)
        self.assertEqual(validate_region(config, info), config)

    def test_letterbox_mapping_and_reversed_drag(self):
        self.assertEqual(fit_image_rect((800, 400), (400, 400)), (0, 100, 400, 200))
        expected = {"left": 100, "top": 50, "width": 300, "height": 200}
        self.assertEqual(selection_to_pixels((50, 125), (200, 225), (800, 400), (400, 400)), expected)
        self.assertEqual(selection_to_pixels((200, 225), (50, 125), (800, 400), (400, 400)), expected)

    def test_drag_is_clamped_to_physical_image_pixels(self):
        self.assertEqual(selection_to_pixels((-100, -50), (600, 500), (800, 400), (400, 400)),
                         {"left": 0, "top": 0, "width": 800, "height": 400})
        self.assertIsNone(selection_to_pixels((0, 0), (400, 50), (800, 400), (400, 400)))

    def test_scaled_or_high_dpi_canvas_does_not_change_physical_selection(self):
        expected = {"left": 100, "top": 50, "width": 600, "height": 300}
        for canvas, start, end in (((800, 450), (50, 25), (350, 175)),
                                    ((1600, 900), (100, 50), (700, 350)),
                                    ((400, 225), (25, 12.5), (175, 87.5))):
            self.assertEqual(selection_to_pixels(start, end, (1600, 900), canvas), expected)

    def test_empty_and_nonfinite_drags_are_rejected(self):
        self.assertIsNone(selection_to_pixels((100, 100), (100, 100), (800, 400), (400, 400)))
        with self.assertRaises(ValueError):
            selection_to_pixels((0, math.nan), (100, 100), (800, 400), (400, 400))
        with self.assertRaises(ValueError):
            fit_image_rect((800, 400), (0, 400))


if __name__ == "__main__":
    unittest.main()
