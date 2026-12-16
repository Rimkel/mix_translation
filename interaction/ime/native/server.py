"""PIMELauncher v2 backend, installed beside serviceManager.py in python/.

Each launcher connection gets a distinct PIME text service and Rime session.
Only the reply to a key edit session may include a commit or showMessage.
No request, error payload, draft or keystroke is written to a diagnostic log.
"""
import argparse
from contextlib import contextmanager, redirect_stderr, redirect_stdout, suppress
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from uuid import UUID


GUID = "{7DE9EAF7-E317-4D6D-933E-54485B7441D4}"
BASE = Path(__file__).resolve().parent
FLAGS = ("isWindows8Above", "isMetroApp", "isUiLess", "isConsole")
EDIT_METHODS = ("onKeyDown", "onKeyUp")


def session_fingerprint():
    """Confirm the actual backend's view without echoing the local endpoint."""
    from input_methods.mix_translation.java_preview import binding
    session = binding()
    if session is None:
        return None
    # Session is (port, instance_id, session_id, native_language, model).
    encoded = json.dumps(list(session), ensure_ascii=True, separators=(",", ":"))
    return sha256(encoded.encode("ascii")).hexdigest()


def _ui_prefs(profile):
    """Read persisted UI/input preferences safely without breaking startup."""
    candidate_count, user_dict = 7, True
    try:
        with (profile / "settings.json").open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) <= 8192:
            data = json.loads(raw)
            if isinstance(data, dict):
                if type(data.get("candidate_count")) is int and data["candidate_count"] in (5, 7, 9):
                    candidate_count = data["candidate_count"]
                if isinstance(data.get("user_dict"), bool):
                    user_dict = data["user_dict"]
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return candidate_count, user_dict


def _write_managed_yaml(path, template, value):
    """Create or refresh Mix-managed Rime YAML without overwriting custom user edits."""
    template = "# mix-managed\n" + template
    content = template.format(value)
    legacy = {
        "default.custom.yaml": "patch:\n  schema_list:\n    - schema: pinyin_simp\n",
        "pinyin_simp.custom.yaml": 'patch:\n  "translator/enable_user_dict": false\n',
    }
    variants = ("true", "false") if path.name == "pinyin_simp.custom.yaml" else (5, 7, 9)
    temporary = None
    try:
        if path.exists():
            existing = path.read_text(encoding="utf-8")
            if existing == content:
                return False
            # A user may have extended the generated file but kept its header.
            if existing != legacy.get(path.name) and existing not in {template.format(v) for v in variants}:
                return False
        with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        temporary.replace(path)
        return True
    except (OSError, UnicodeError):
        return False
    finally:
        if temporary:
            with suppress(OSError):
                temporary.unlink()


def _incomplete_schema(directory):
    """Check only Rime's compiled files. Never touch source patches or userdb."""
    incomplete = False
    for name in ("default.yaml", "pinyin_simp.schema.yaml", "pinyin_simp.table.bin", "pinyin_simp.prism.bin"):
        path = directory / name
        try:
            if path.stat().st_size:
                continue
            # Rime 1.2.9 tries to memory-map even a zero-length cache during
            # maintenance. Only discard empty binaries left by interrupted builds.
            if name.endswith(".bin"):
                path.unlink()
        except OSError:
            pass
        incomplete = True
    return incomplete


def configure(profile):
    os.environ.pop("DEEPSEEK_API_KEY", None)
    # Rime reads APPDATA during its first import. Only change this child's env.
    if profile is None:
        profile = Path(os.environ["LOCALAPPDATA"]) / "MixTranslationIME"
    if not profile.is_absolute():
        raise ValueError("An absolute profile path is required")
    directory = profile / "PIME/Rime"
    directory.mkdir(exist_ok=True, parents=True)
    for name in ("APPDATA", "LOCALAPPDATA", "TMP", "TEMP"):
        os.environ[name] = str(profile)
    os.environ["GLOG_minloglevel"] = "3"
    os.environ["GLOG_logtostderr"] = "1"
    candidate_count, user_dict = _ui_prefs(profile)
    # Configure horizontal multi-candidate layout & local user frequency learning.
    changed = False
    for name, template, value in (
        ("default", (
            "patch:\n"
            "  schema_list:\n"
            "    - schema: pinyin_simp\n"
            "  menu/page_size: {}\n"
        ), candidate_count),
        ("PIME", (
            "patch:\n"
            "  style/horizontal: true\n"
            "  style/candidate_per_row: {}\n"
            '  style/font_face: "Microsoft YaHei UI"\n'
            "  style/font_point: 13\n"
            "  style/candidate_use_cursor: true\n"
        ), candidate_count),
        ("pinyin_simp", (
            "patch:\n"
            '  "translator/enable_user_dict": {}\n'
        ), "true" if user_dict else "false"),
    ):
        changed |= _write_managed_yaml(directory / f"{name}.custom.yaml", template, value)

    sys.path.insert(0, str(BASE))
    if os.name == "nt":
        # The pinned Windows librime 1.2.9 opens narrow filesystem paths
        # using the system ANSI code page. Its wrapper defaults to Python's
        # UTF-8 filesystem encoding, creating a second, garbled profile.
        # Change only the path codec, before rime_ime initializes the DLL.
        from input_methods.rime import librime
        for folder in (directory, BASE / "input_methods/rime/data"):
            if str(folder).encode("mbcs").decode("mbcs") != str(folder):
                raise ValueError("Rime path cannot round-trip in the Windows code page")
        librime.ENC = "mbcs"
    if _incomplete_schema(directory) or changed:
        # PIME assumes a deployed profile as soon as *any* .bin exists.
        # Force maintenance before creating a session, keeping valid dictionaries
        # available if an upgrade is interrupted. Importing rime_ime initializes Rime.
        from input_methods.rime.rime_ime import rime
        if rime.start_maintenance(True):
            rime.join_maintenance_thread()
        rime.deploy_config_file(b"PIME.yaml", b"config_version")
    from input_methods.mix_translation.mix_control import follow
    follow(profile)
    from serviceManager import TextServiceManager
    manager = TextServiceManager()
    manager.load(str(BASE))
    service = manager.services[GUID.lower()]
    if (service.moduleName != "input_methods.mix_translation.translation_ime"
            or service.serviceName != "TranslationTextService"):
        raise RuntimeError("Wrong text service")
    return manager


def check_schema(service):
    from input_methods.rime.librime import rime
    name = ctypes.create_string_buffer(128)
    if (not service.session_id or not rime.get_current_schema(service.session_id, name, len(name))
            or name.value != b"pinyin_simp"):
        raise RuntimeError("Expected pinyin_simp")
    return dict(schema=name.value.decode(), rime=rime.get_version().decode(),
                service=type(service).__name__, bits=ctypes.sizeof(ctypes.c_void_p) * 8)


@contextmanager
def sessions(manager):
    clients = {}

    def close(cid):
        service = clients.pop(cid, None)
        if service and service.isActivated:
            # A disconnect can follow a malformed request or broken session.
            with suppress(Exception):
                service.handleRequest({"method": "onDeactivate"})

    def dispatch(cid, packet):
        seq = 0
        try:
            msg = json.loads(packet)
            if type(msg.get("seqNum", 0)) is not int:
                raise ValueError("Invalid sequence")
            seq = msg.get("seqNum", 0)
            method = msg["method"]
            if method == "close":
                close(cid)
                return dict(success=True, method="close", seqNum=seq)
            if method == "init":
                close(cid)
                # VersionHelpers.h may return BOOL (serialized as 0/1) while
                # libIME's native flags are C++ bool. Accept both forms.
                if msg["id"].upper() != GUID or any(
                    type(msg[k]) not in (int, bool) or msg[k] not in (0, 1) for k in FLAGS
                ):
                    raise ValueError("Invalid profile")
                client = SimpleNamespace(guid=GUID, **{k: bool(msg[k]) for k in FLAGS})
                clients[cid] = manager.createService(client, GUID)
                reply = dict(success=clients[cid] is not None, seqNum=seq)
                if msg.get("mixSessionProbe") is True:
                    reply.update(mixSessionVersion=1, mixSessionDigest=session_fingerprint())
                return reply

            service = clients[cid]
            if method != "onActivate" and not service.isActivated:
                raise ValueError("Inactive text service")
            if method == "onActivate" and service.isActivated:
                # Windows can activate a profile before deactivating the old one.
                service.handleRequest({"method": "onDeactivate"})
            # The stock Rime settings menu includes external tools and URLs.
            # The dedicated profile only needs the language/shape toggles.
            if method == "onMenu":
                return {"success": True, "seqNum": seq, "return": []}
            if method == "onCommand" and msg["id"] not in (1, 2, 3):
                return {"success": True, "seqNum": seq, "return": False}
            reply = service.handleRequest(msg)
            if method == "onActivate":
                check_schema(service)
            if reply.get("showCandidates") is False:
                # PIME updates (and can create) its native window before it
                # handles a hide, even for an empty list. Send only the hide.
                reply.pop("candidateList", None)
                reply.pop("candidateCursor", None)
            if method not in EDIT_METHODS:
                # The frontend has no EditSession in filters/notifications.
                reply.pop("showMessage", None)
                reply.pop("commitString", None)
            return reply
        except Exception:
            # Drop all pending state for this connection, never the other IMEs.
            close(cid)
            return dict(success=False, seqNum=seq)

    try:
        yield dispatch
    finally:
        for cid in list(clients):
            close(cid)


def serve(manager, source, output):
    with sessions(manager) as dispatch:
        for line in source:
            cid, separator, packet = line.partition("|")
            if not separator or len(cid) != 36:
                continue
            try:
                if str(UUID(cid)) != cid.lower():
                    continue
            except ValueError:
                continue
            reply = dispatch(cid, packet)
            payload = json.dumps(reply, ensure_ascii=True, separators=(",", ":"))
            print(f"PIME_MSG|{cid}|{payload}", file=output, flush=True)


def main():
    parser = argparse.ArgumentParser(description="Mix Translation PIME backend")
    parser.add_argument("--profile", type=Path, help="Isolated profile for testing")
    parser.add_argument("--warmup", action="store_true", help="Deploy the dictionary and exit")
    args = parser.parse_args()
    output = sys.stdout
    try:
        # Upstream modules sometimes print diagnostics. Keep the RPC stream clean.
        with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
            manager = configure(args.profile)
            if args.warmup:
                client = SimpleNamespace(guid=GUID, isWindows8Above=True,
                                         isMetroApp=False, isUiLess=False, isConsole=False)
                service = manager.createService(client, GUID)
                service.handleRequest({"method": "onActivate", "isKeyboardOpen": True})
                metadata = check_schema(service)
                service.handleRequest({"method": "onDeactivate"})
                print(json.dumps(metadata), file=output, flush=True)
            else:
                if args.profile is None:
                    # Start the hidden renderer before the first TSF client
                    # activates. Keep dictionary deployment and probes headless.
                    with suppress(Exception):
                        from input_methods.mix_translation.mix_control import snapshot
                        if snapshot().get("custom_hud", True):
                            from input_methods.mix_translation.candidate_window import get_hud
                            get_hud().prepare()
                serve(manager, sys.stdin, output)
    except Exception:
        print("Mix Translation PIME backend unavailable.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
