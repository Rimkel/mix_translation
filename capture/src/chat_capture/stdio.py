"""Thread-local diagnostic stdout; never swap process stdout in a worker."""
from contextlib import contextmanager, redirect_stdout
from threading import local
import sys


class _RoutedStdout:
    def __init__(self, original):
        self.original = original
        self.context = local()

    def write(self, value):
        target = sys.stderr if getattr(self.context, "diagnostic", 0) else self.original
        return target.write(value)

    def flush(self):
        target = sys.stderr if getattr(self.context, "diagnostic", 0) else self.original
        return target.flush()

    def __getattr__(self, name):
        return getattr(self.original, name)


@contextmanager
def stdout_routing():
    """Install once before starting a producer, restore only after it joins."""
    if isinstance(sys.stdout, _RoutedStdout):
        yield
        return
    original = sys.stdout
    routed = _RoutedStdout(original)
    sys.stdout = routed
    try:
        yield
    finally:
        if sys.stdout is routed:
            sys.stdout = original


@contextmanager
def diagnostic_stdout():
    current = sys.stdout
    if isinstance(current, _RoutedStdout):
        previous = getattr(current.context, "diagnostic", 0)
        current.context.diagnostic = previous+1
        try:
            yield
        finally:
            current.context.diagnostic = previous
    else:
        # Legacy sequential commands have no competing capture thread.
        with redirect_stdout(sys.stderr):
            yield
