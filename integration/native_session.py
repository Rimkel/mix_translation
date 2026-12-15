"""Publish one local Java session to this user's native input method."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unicodedata import category
from uuid import UUID, uuid4


def _binding(service, session_id, native_language, model):
    url = service.url
    match = isinstance(url, str) and re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", url)
    if not match or int(match[1]) > 65535:
        raise ValueError("The input method requires the local Java HTTP service")
    instance = getattr(service, "instance_id", None)
    if instance is None:
        instance = (getattr(service, "ready", None) or {}).get("instance_id")
    # Mirror ime/pime/java_preview.binding so a published binding is usable.
    if (model not in ("mock", "deepseek")
            or not isinstance(instance, str) or str(UUID(instance)) != instance
            or not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256
            or any(category(ch).startswith("C") for ch in session_id)
            or not isinstance(native_language, str)
            or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", native_language)
            or native_language.lower().split("-")[0] == "und"):
        raise ValueError("Invalid Java session for the input method")
    # Never serialize the whole readiness file, environment or launcher options.
    value = dict(url=url, instance_id=instance, session_id=session_id,
                 native_language=native_language, model=model)
    data = (json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    if len(data) > 4096:
        raise ValueError("Native input method session exceeds 4096 bytes")
    return data


def _claim(file):
    # Lock the stable sidecar, never the JSON inode that os.replace swaps.
    # Closing the descriptor, including on a crash, releases this process's lock.
    try:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (PermissionError, BlockingIOError) as exc:
        raise RuntimeError("Another launcher already owns the native input method session") from exc


def _probe_installed():
    """Run only in the timeout-limited child. No keystrokes, drafts or credentials."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "interaction/ime/native"))
    import machine
    import mix_start

    machine.check_owner()
    mix_start.ensure_launcher(machine.ROOT)
    return mix_start.probe(machine.ROOT, session=True)


def native_status(service, session_id, native_language, model):
    """Check the running IME's binding, without blocking indefinitely on its pipe."""
    if os.name != "nt":
        return "unavailable"
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--probe"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=8, creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    actual = result.stdout.strip()
    if actual == b"outdated":
        return "outdated"
    # Match server.session_fingerprint. Compare to the service owned by this
    # launcher, never to a second read of a possibly redirected profile file.
    binding = json.loads(_binding(service, session_id, native_language, model))
    identity = [int(binding["url"].rsplit(":", 1)[1]), binding["instance_id"],
                session_id, native_language, model]
    encoded = json.dumps(identity, ensure_ascii=True, separators=(",", ":"))
    expected = sha256(encoded.encode("ascii")).hexdigest().encode("ascii")
    return "ready" if actual == expected else "unavailable"


@contextmanager
def _session_page(folder):
    """Reserve a per-login mapping shared by packaged and ordinary Windows processes."""
    if os.name != "nt":
        yield None
        return
    from multiprocessing.shared_memory import SharedMemory
    # Match java_preview.binding. Never resolve() through MSIX AppData redirection.
    profile = os.path.normcase(os.path.normpath(folder)).encode("utf-8")
    name = "Local\\MixTranslationIME.Session.v1." + sha256(profile).hexdigest()
    try:
        page = SharedMemory(name=name, create=True, size=4096)
    except FileExistsError as exc:
        raise RuntimeError("Another launcher already owns the native input method session") from exc
    try:
        yield page
    finally:
        # Windows releases the mapping when the last handle closes. Revoke the
        # record first in case a simultaneous reader still holds a view.
        page.buf[0] = 0
        page.close()


@contextmanager
def native_session(service, session_id, native_language, model, *, enabled=False):
    """Lease the IME binding until this launcher stops. Disabled by default."""
    if not enabled:
        yield None
        return
    data = _binding(service, session_id, native_language, model)
    profile = Path(os.environ.get("LOCALAPPDATA", ""))
    if not profile.is_absolute():
        raise RuntimeError("Native input mode requires an absolute LOCALAPPDATA path")
    folder = profile / "MixTranslationIME"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "java-session.json"
    # Keep the file and its lease for pre-mapping IME installations.
    with (folder / "java-session.lock").open("a+b") as lease, _session_page(folder) as page:
        _claim(lease)
        # Any prior JSON without a lease was left behind by a stopped launcher.
        temp = folder / f".java-session-{uuid4().hex}.tmp"
        try:
            with temp.open("xb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        try:
            if page is not None:
                # Publish the opening brace last. A partially filled page is invalid.
                page.buf[1:len(data)] = data[1:]
                page.buf[0] = data[0]
            yield path
        finally:
            # Keep the lease until cleanup is done. Preserve externally replaced
            # bindings even if another publisher does not implement this lock.
            try:
                if path.read_bytes() == data:
                    path.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    if sys.argv[1:] != ["--probe"] or os.name != "nt":
        raise SystemExit(2)
    print(_probe_installed() or "unavailable")
