"""x86 child process. Run the actual PIME service using its request/reply API."""
import ctypes
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace


def start():
    root = Path(__file__).resolve().parents[1] / ".ime-runtime"
    local = root / "profile"
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        os.environ[key] = str(local)
    os.chdir(root)
    base = root / "python"
    sys.path.insert(0, str(base))
    from serviceManager import TextServiceManager
    manager = TextServiceManager()
    manager.load(str(base))
    info = json.loads((base / "input_methods/mix_translation/ime.json").read_text("utf-8"))
    service = manager.createService(SimpleNamespace(isWindows8Above=True), info["guid"])
    from input_methods.rime.librime import rime
    # The portable parent binds and revalidates the Notepad control. No desktop
    # access is granted to this worker. In-process tests also have no write path.
    service.current_target = lambda: "local-pipe"
    service.handleRequest({"method": "onActivate", "isKeyboardOpen": True})
    schema = ctypes.create_string_buffer(128)
    if not rime.get_current_schema(service.session_id, schema, len(schema)) or schema.value != b"pinyin_simp":
        raise RuntimeError("Required pinyin_simp schema not loaded")
    return service, dict(schema=schema.value.decode(), rime=rime.get_version().decode(),
                         service=type(service).__name__, bits=ctypes.sizeof(ctypes.c_void_p) * 8)


def dispatch(service, vk):
    states = [0] * 256
    if vk in (0x76, 0x77, 0x79):
        states[17] = states[18] = 128
    char = {0x20: 32, 0xBC: 44, 0xBE: 46, 0xDE: 39, 0xBD: 45, 0xBB: 61}.get(vk, 0)
    if 65 <= vk <= 90:
        char = vk + 32
    elif 48 <= vk <= 57:
        char = vk
    packet = dict(keyCode=vk, charCode=char, repeatCount=1, scanCode=0,
                  isExtended=False, keyStates=states)
    commits = []
    message = ""
    for phase in ("KeyDown", "KeyUp"):
        states[vk] = 128 if phase == "KeyDown" else 0
        if service.handleRequest(dict(packet, method="filter" + phase)).get("return"):
            reply = service.handleRequest(dict(packet, method="on" + phase))
            if reply.get("commitString"):
                commits.append(reply["commitString"])
            if reply.get("showMessage"):
                message = reply["showMessage"]["message"]
    if len(commits) > 1:
        raise RuntimeError("Multiple commits from one key")
    return dict(mode=service.translation_mode, draft=service.draft.text,
                preview=service.draft.preview, version=service.draft.version,
                spelling=service.spelling, candidates=service.candidateList if service.showCandidates else [],
                commit=commits[0] if commits else "", message=message)


def main():
    # Keep any Python diagnostics from upstream out of the protocol.
    out = sys.stdout
    sys.stdout = open(os.devnull, "w")
    service, metadata = start()
    print(json.dumps(metadata), file=out, flush=True)
    try:
        for line in sys.stdin:
            data = json.loads(line)
            if data == "reset":
                service.handleRequest({"method": "onDeactivate"})
                service.handleRequest({"method": "onActivate", "isKeyboardOpen": True})
                result = {"reset": True}
            elif type(data) is int and 1 <= data <= 255:
                result = dispatch(service, data)
            else:
                raise ValueError("Invalid local key request")
            print(json.dumps(result), file=out, flush=True)
    finally:
        service.handleRequest({"method": "onDeactivate"})


if __name__ == "__main__":
    main()
