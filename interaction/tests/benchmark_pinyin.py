"""Offline x86 PIME RPC latency. No desktop, network, installed profile or real keys.

Build once with interaction/native_ime.ps1 Build, then run this file with
interaction/.venv/Scripts/python.exe -B. Reports per-key round-trip latency
(including JSON, pipe I/O, the Rime filter/edit callbacks and key release).
"""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
from threading import Timer
from time import perf_counter_ns
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".ime-runtime"
WARMUP = 10
SAMPLES = 200


def stage(folder):
    manifest = json.loads((CACHE / "mix-manifest.json").read_text("utf-8"))
    for name, digest in manifest.items():
        if not name.startswith("python/") or ".." in Path(name).parts or ":" in name:
            continue
        source = CACHE / name
        if name in ("python/server.py", "python/mix_start.py"):
            source = ROOT / "ime/native" / Path(name).name
        destination = folder / name
        if not destination.resolve().is_relative_to(folder):
            raise RuntimeError("Invalid package path")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        with destination.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise RuntimeError("Rebuild the native package before benchmarking")
    return folder / "python"


def worker(folder):
    if sys.maxsize != 2**31 - 1:
        raise RuntimeError("Expected x86 embedded Python")
    sys.path.insert(0, str(folder))
    import server
    output = sys.stdout
    with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
        manager = server.configure(folder.parent / "profile")
        from input_methods.mix_translation import mix_control
        from input_methods.mix_translation.focus import InputTarget
        from input_methods.mix_translation.translation_ime import TranslationTextService

        # Synthetic foreground identity only. Everything else goes through the
        # production server, JSON decoder, native plugin and actual Rime DLL.
        TranslationTextService.current_target = lambda self: InputTarget(12, 34, 56, True)
        attempts = []

        def forbidden(*args, **kwargs):
            attempts.append(True)
            raise AssertionError("Unexpected manager call")

        mix_control.prepare = mix_control.request = forbidden
        server.serve(manager, sys.stdin, output)
        if attempts:
            raise AssertionError("Ordinary input contacted the manager")


def measure(process, guid):
    cid = str(uuid4())
    sequence = 0

    def rpc(method, **fields):
        nonlocal sequence
        sequence += 1
        row = json.dumps(dict(method=method, seqNum=sequence, **fields), separators=(",", ":"))
        process.stdin.write((cid + "|" + row + "\n").encode("ascii"))
        process.stdin.flush()
        prefix, returned, data = process.stdout.readline(131072).decode("ascii").split("|", 2)
        reply = json.loads(data)
        if (prefix != "PIME_MSG" or cid != returned or reply["seqNum"] != sequence
                or reply["success"] is not True):
            raise RuntimeError("PIME RPC failed")
        return reply

    rpc("init", id=guid, isWindows8Above=True, isMetroApp=False, isUiLess=False, isConsole=False)
    rpc("onActivate", isKeyboardOpen=True)
    durations, selection = [], []
    for trial in range(WARMUP + SAMPLES):
        if trial == WARMUP:
            start = sequence
        commits = []
        for vk in b"NIHAO ":
            states = [0] * 256
            key = dict(keyCode=vk, charCode=vk if vk == 32 else vk + 32, keyStates=states,
                       repeatCount=1, scanCode=0, isExtended=False)
            begin = perf_counter_ns()
            for direction, mask in (("Down", 128), ("Up", 0)):
                states[vk] = mask
                if rpc("filterKey" + direction, **key)["return"]:
                    reply = rpc("onKey" + direction, **key)
                    if reply.get("commitString"):
                        commits.append(reply["commitString"])
            took = (perf_counter_ns() - begin) / 1e6
            if trial >= WARMUP:
                durations.append(took)
                if vk == 32:
                    selection.append(took)
        if commits != ["你好"]:
            raise RuntimeError("Expected one confirmed Chinese word")
    count = sequence - start
    rpc("onDeactivate")
    rpc("close")
    process.stdin.close()
    if process.wait(10):
        raise RuntimeError("PIME benchmark worker failed")

    def stats(values):
        values.sort()
        return dict(mean=round(statistics.fmean(values), 3),
                    **{"p" + str(p): round(values[ceil(p * len(values) / 100) - 1], 3)
                       for p in (50, 95, 99)})

    return dict(bits=32, synthetic_focus=True, warmup=WARMUP, trials=SAMPLES,
                key_count=len(durations), rpc_count=count, all_keys_ms=stats(durations),
                selection_key_ms=stats(selection), manager_requests=0)


def benchmark():
    root = ROOT / ".test-tmp"
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pinyin-", dir=root) as folder:
        package = stage(Path(folder))
        manifest = package / "input_methods/mix_translation/ime.json"
        guid = json.loads(manifest.read_text("utf-8"))["guid"]
        command = [str(package / "python3/python.exe"), "-I", "-B", "-X", "utf8",
                   str(Path(__file__).resolve()), "--worker", str(package)]
        env = dict(os.environ)
        env.pop("DEEPSEEK_API_KEY", None)
        with subprocess.Popen(command, cwd=package, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as child:
            guard = Timer(75, child.kill)
            guard.start()
            try:
                print(json.dumps(measure(child, guid), indent=2))
            finally:
                guard.cancel()
                if child.poll() is None:
                    child.kill()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(Path(sys.argv[2]))
    else:
        benchmark()
