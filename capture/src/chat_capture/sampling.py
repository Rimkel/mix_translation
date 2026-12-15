"""OCR sampling decisions against the last successfully exported frame.

decide never commits a frame. The pipeline calls ack only after OCR, tracking,
and event export have completed. Skipped frames therefore do not hide gradual
change or postpone periodic refresh. Only one immutable reference is retained.
"""
from __future__ import annotations

import math
from numbers import Real

import numpy as np

from .change import ChangeDetector


def _seconds(value, name, minimum=0.0, positive=False):
    if (isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value)
            or value < minimum or (positive and value <= minimum)):
        qualifier = "positive" if positive else "nonnegative"
        raise ValueError(f"{name} must be finite and {qualifier}")
    return float(value)


def _frame(image):
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
            or image.ndim != 3 or image.shape[2] != 3 or min(image.shape[:2]) <= 0):
        raise ValueError("image must be a nonempty uint8 BGR frame")
    return image


class SamplingGate:
    """Decide whether the latest captured pixels warrant another OCR pass.

    refresh_seconds forces an OCR pass even if the detector misses a subtle
    edit. min_interval bounds OCR frequency and is checked before pixel work.
    The maximum interval assumes fresh captured frames keep arriving; neither
    this gate nor periodic refresh can recover overwritten transient content.
    """

    def __init__(self, detector=None, refresh_seconds=2.0, min_interval=0.0):
        self.refresh_seconds = _seconds(refresh_seconds, "refresh_seconds", positive=True)
        self.min_interval = _seconds(min_interval, "min_interval")
        if self.min_interval > self.refresh_seconds:
            raise ValueError("min_interval must not exceed refresh_seconds")
        self.detector = detector if detector is not None else ChangeDetector()
        self._baseline = None
        self._last_ack = None
        self._last_time = None
        self._confirm = False
        self.stats = dict.fromkeys(("considered", "initial", "changed", "periodic",
                                   "unchanged_skipped", "rate_limited", "acked"), 0)

    def _time(self, now):
        now = _seconds(now, "now")
        if self._last_time is not None and now < self._last_time:
            raise ValueError("sampling time must be nondecreasing across decide/ack")
        return now

    def decide(self, image, now):
        """Return a decision without changing the last acknowledged baseline."""
        image = _frame(image)
        now = self._time(now)
        elapsed = None if self._last_ack is None else now-self._last_ack
        comparison = None
        if elapsed is not None and elapsed < self.min_interval:
            process, reason, counter = False, "rate_limit", "rate_limited"
        else:
            comparison = self.detector.compare(image, self._baseline)
            if self._baseline is None:
                process, reason, counter = True, "initial", "initial"
            elif comparison["changed"]:
                process, reason, counter = True, comparison["reason"], "changed"
            elif self._confirm:
                process, reason, counter = True, "confirmation", "confirmation"
            elif elapsed >= self.refresh_seconds:
                process, reason, counter = True, "periodic_refresh", "periodic"
            else:
                process, reason, counter = False, "unchanged", "unchanged_skipped"
        self._last_time = now
        self.stats["considered"] += 1
        self.stats[counter] = self.stats.get(counter, 0) + 1
        return {"process": process, "reason": reason, "comparison": comparison,
                "reference_age_seconds": elapsed}

    def ack(self, image, now, *, confirm=False):
        """Commit owned pixels only after their recognized events are exported."""
        image = _frame(image)
        now = self._time(now)
        reference = np.array(image, copy=True, order="C")
        reference.setflags(write=False)
        self._baseline, self._last_ack, self._last_time = reference, now, now
        self._confirm = confirm
        self.stats["acked"] += 1
