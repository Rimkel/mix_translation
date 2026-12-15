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
    # Do not modify any existing user dictionary or preference file.
    for name, patch in (
        ("default", "  schema_list:\n    - schema: pinyin_simp\n"),
        ("pinyin_simp", '  "translator/enable_user_dict": false\n'),
    ):
        with suppress(FileExistsError):
            with (directory / f"{name}.custom.yaml").open("x", encoding="utf-8") as out:
                out.write("patch:\n" + patch)

    sys.path.insert(0, str(BASE))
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
                serve(manager, sys.stdin, output)
    except Exception:
        print("Mix Translation PIME backend unavailable.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
