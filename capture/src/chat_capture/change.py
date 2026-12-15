"""Full-resolution image change evidence for deciding when to repeat OCR.

The caller owns the reference and advances it only after OCR and event export.
Comparing with the last grabbed frame instead can miss slowly accumulating
changes. This detector never hashes text, masks regions, or downsamples glyphs.
It cannot distinguish animation, a moving cursor, or transparency noise from
new text; periodic OCR is still needed for below-threshold changes.
"""
from __future__ import annotations

import math
from numbers import Integral, Real

import cv2
import numpy as np


def _integer(value, name, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, Integral) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in [{minimum},{maximum}]")
    return int(value)


def _ratio(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or not 0 < value <= 1:
        raise ValueError(f"{name} must be finite and in (0,1]")
    return float(value)


def _image(value, name):
    if (not isinstance(value, np.ndarray) or value.dtype != np.uint8
            or value.ndim != 3 or value.shape[2] != 3 or min(value.shape[:2]) <= 0):
        raise ValueError(f"{name} must be a nonempty uint8 BGR image")
    return value


class ChangeDetector:
    """Conservative pixel/tile evidence without mutating or keeping frames.

    A pixel differs when any BGR channel changes by at least pixel_threshold.
    Two or more differing pixels trigger OCR if either the global changed ratio
    or one tile's changed ratio reaches its threshold. Four half-tile-offset
    grids retain small text edits even across tile corners. Partial edge tiles
    use their real areas, not the zero-padded allocation's area.

    mean_delta is the average maximum-channel difference, in raw 0..255 units.
    Initial/shape-change comparisons have no corresponding pixel differences;
    their numeric metrics are zero and the reason explicitly requests OCR.
    """

    def __init__(self, pixel_threshold=18, change_ratio=0.001, tile_size=16, tile_ratio=0.03):
        self.pixel_threshold = _integer(pixel_threshold, "pixel_threshold", 1, 255)
        self.change_ratio = _ratio(change_ratio, "change_ratio")
        self.tile_size = _integer(tile_size, "tile_size", 4, 256)
        self.tile_ratio = _ratio(tile_ratio, "tile_ratio")

    def compare(self, image_bgr, reference_bgr):
        image = _image(image_bgr, "image_bgr")
        result = {"changed": True, "reason": "initial", "changed_pixels": 0,
                  "changed_ratio": 0.0, "max_tile_ratio": 0.0, "mean_delta": 0.0,
                  "shape_changed": False}
        if reference_bgr is None:
            return result
        reference = _image(reference_bgr, "reference_bgr")
        if image.shape != reference.shape:
            result.update(reason="shape_changed", shape_changed=True)
            return result

        # OpenCV's uint8 absdiff avoids subtraction wraparound. Native split/max
        # also retains color-only edits that a grayscale conversion can erase.
        channels = cv2.split(cv2.absdiff(image, reference))
        delta = cv2.max(cv2.max(channels[0], channels[1]), channels[2])
        changed = delta >= self.pixel_threshold
        pixels = int(np.count_nonzero(changed))
        fraction = pixels / changed.size
        tile_fraction = 0.0
        if pixels:
            height, width = changed.shape
            tile = self.tile_size
            # A fixed four vectorized passes, rather than one Python operation
            # per tile. Offsetting both axes prevents a small glyph edit from
            # being diluted among four neighboring tile corners.
            for offset_y in (0, tile//2):
                for offset_x in (0, tile//2):
                    rows, cols = (height+offset_y+tile-1)//tile, (width+offset_x+tile-1)//tile
                    pad_h, pad_w = rows*tile-height-offset_y, cols*tile-width-offset_x
                    padded = np.pad(changed, ((offset_y, pad_h), (offset_x, pad_w)), constant_values=False)
                    counts = padded.reshape(rows, tile, cols, tile).sum(axis=(1, 3), dtype=np.int64)
                    heights = np.diff(np.clip(np.arange(rows+1)*tile-offset_y, 0, height))
                    widths = np.diff(np.clip(np.arange(cols+1)*tile-offset_x, 0, width))
                    fraction_in_tiles = float(np.max(counts / (heights[:, None]*widths[None, :])))
                    tile_fraction = max(tile_fraction, fraction_in_tiles)

        global_change = pixels >= 2 and fraction >= self.change_ratio
        local_change = pixels >= 2 and tile_fraction >= self.tile_ratio
        result.update(
            changed=bool(global_change or local_change),
            reason="global_change" if global_change else "local_change" if local_change else "unchanged",
            changed_pixels=pixels, changed_ratio=float(fraction), max_tile_ratio=tile_fraction,
            mean_delta=float(delta.mean(dtype=np.float64)),
        )
        return result
