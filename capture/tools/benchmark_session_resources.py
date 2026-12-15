"""Windows OCR on/off benchmark. Replays synthetic scroll frames, never opens DXGI."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import mean
import subprocess
import sys
from time import perf_counter, process_time, sleep

CAPTURE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CAPTURE / "src"), str(CAPTURE.parent)]
SHAPE = (284, 734, 3)
PERIOD = .5
COUNT = 20


class Memory(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("page_faults", wt.DWORD)] + [
        (key, ct.c_size_t) for key in (
            "peak_ws", "working_set", "peak_paged", "paged", "peak_nonpaged",
            "nonpaged", "pagefile", "peak_pagefile", "private")]


def metrics():
    mem = Memory()
    mem.cb = ct.sizeof(mem)
    if not ct.windll.psapi.GetProcessMemoryInfo(wt.HANDLE(-1), ct.byref(mem), mem.cb):
        raise ct.WinError()
    return [process_time(), mem.working_set, mem.private]


def worker():
    import numpy as np
    from chat_capture.api import CaptureConfig, CaptureSession
    from chat_capture.sampling import SamplingGate
    from chat_capture.stdio import diagnostic_stdout

    gate = SamplingGate(min_interval=.1)
    channel = sys.stdout
    with diagnostic_stdout(), CaptureSession(CaptureConfig(ocr_mode="balanced")) as session:
        while raw := sys.stdin.buffer.read(np.prod(SHAPE).item()):
            image = np.frombuffer(raw, dtype=np.uint8).reshape(SHAPE)
            inferred = False
            decision = gate.decide(image, perf_counter())
            while decision["reason"] == "rate_limit":
                sleep(.01)
                decision = gate.decide(image, perf_counter())
            if decision["process"]:
                result = session.process_frame(image)
                inferred = not result.ocr_reused
                gate.ack(image, perf_counter(), confirm=session.confirmation_pending)
            print(json.dumps([*metrics(), int(inferred)]), file=channel, flush=True)


def submit(child, pixels):
    child.stdin.write(pixels)
    child.stdin.flush()
    return json.loads(child.stdout.readline())


def measure(images, child=None, initial=None):
    times, resident, private = [], [], []
    inferences = 0
    initial = initial or [0, 0, 0, 0]
    started, base = perf_counter(), process_time()
    for index, image in enumerate(images):
        # Perform the same frame copy in all three phases. The worker receives
        # synthetic BGR bytes only. No text or image files are created.
        raw = image.tobytes()
        cpu, rss, commit, inferred = submit(child, raw) if child else [0, 0, 0, 0]
        inferences += inferred
        deadline = started + PERIOD * (index + 1)
        sleep(max(0, deadline - perf_counter()))
        own_cpu, own_rss, own_commit = metrics()
        times.append(perf_counter() - started)
        resident.append((own_rss + rss) / 2**20)
        private.append((own_commit + commit) / 2**20)
    cpu_seconds = own_cpu - base + cpu - initial[0]
    return {
        "samples": len(times), "seconds": round(times[-1], 3),
        "max_lateness_ms": round(max(t - PERIOD * i for i, t in enumerate(times, 1)) * 1000, 2),
        "inferences": inferences, "cpu_seconds": round(cpu_seconds, 4),
        "cpu_percent_one_core": round(100 * cpu_seconds / times[-1], 2),
        "cpu_percent_machine": round(100 * cpu_seconds / times[-1] / os.cpu_count(), 3),
        "working_set_mean_mib": round(mean(resident), 2), "working_set_max_mib": round(max(resident), 2),
        "private_mean_mib": round(mean(private), 2),
    }


def benchmark():
    from chat_capture.ocr import read_image
    from integration.ocr_bundle import MODELS
    import importlib.util

    # Fail offline if the bundled base weights are absent rather than allowing
    # a dependency to fetch a model during a performance run.
    models = Path(importlib.util.find_spec("rapidocr").origin).parent / "models"
    for name, expected in MODELS.items():
        if not name.startswith("korean_") and sha256((models / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError("Unexpected OCR model")
    images = [read_image(CAPTURE / f"samples/scroll-video/frame_{i:03d}.png") for i in range(COUNT)]
    if any(frame.shape != SHAPE or frame.dtype.name != "uint8" for frame in images):
        raise RuntimeError("Wrong sample layout")
    images[0].tobytes()  # Prime the shared fixture driver before measuring it.
    report = {"logical_processors": os.cpu_count(), "sample_ms": PERIOD * 1000, "off": measure(images)}
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    env.pop("MIX_SELF_AUTHORS", None)
    launch = perf_counter()
    with subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, creationflags=subprocess.CREATE_NO_WINDOW) as child:
        try:
            initial = submit(child, images[-1].tobytes())
            report["first_frame_ms"] = round(1000 * (perf_counter() - launch), 1)
            report["on"] = measure(images, child, initial)
            stop = perf_counter()
            child.stdin.close()
            if child.wait(timeout=10):
                raise RuntimeError("OCR worker failed to close")
            report["stop_ms"] = round(1000 * (perf_counter() - stop), 1)
            report["worker_exit_code"] = child.returncode
        finally:
            if child.poll() is None:
                child.kill()
    report["after_stop"] = measure(images)
    return report


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        worker()
    else:
        print(json.dumps(benchmark(), indent=2, allow_nan=False))
