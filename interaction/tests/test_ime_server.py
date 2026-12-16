"""PIMELauncher framing and isolation. No hooks, GUI or machine registration."""
import importlib.util
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "ime/native/server.py"
RUNTIME = ROOT / ".ime-runtime/python"
PYTHON = RUNTIME / "python3/python.exe"
spec = importlib.util.spec_from_file_location("mix_pime_server", SERVER)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

A, B = str(uuid4()), str(uuid4())
INIT = dict(method="init", id=server.GUID.lower(), isWindows8Above=True,
            isMetroApp=False, isUiLess=False, isConsole=False)
ACTIVATE = dict(method="onActivate", isKeyboardOpen=True)


def wire(cid, seq, **message):
    return cid + "|" + json.dumps(dict(message, seqNum=seq)) + "\n"


def decode(line):
    prefix, cid, data = line.split("|", 2)
    assert prefix == "PIME_MSG"
    return cid, json.loads(data)


class Service:
    isActivated = False

    def handleRequest(self, msg):
        method = msg["method"]
        if method == "onActivate":
            self.isActivated = True
        elif method == "onDeactivate":
            self.isActivated = False
        elif method == "onKeyDown":
            if msg.get("bad"):
                raise ValueError("private keystroke")
            return dict(success=True, seqNum=msg["seqNum"], commitString=msg["selection"])
        elif method == "filterKeyDown":
            return {"success": True, "seqNum": msg["seqNum"], "return": True,
                    "showMessage": {"message": "filter"}, "commitString": "unexpected"}
        return dict(success=True, seqNum=msg["seqNum"])


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(server, "check_schema", lambda service: None)
    services = []

    def create(client, guid):
        assert client.guid == guid == server.GUID
        services.append(Service())
        return services[-1]

    return SimpleNamespace(createService=create, services=services)


def test_malformed_input_does_not_cross_sessions_or_expose_diagnostics(manager, capsys):
    source = StringIO(
        "malformed|private keystroke\n" + "?" * 36 + "|{}\n"
        + wire(A, 1, **INIT) + wire(A, 2, **ACTIVATE)
        + wire(B, 1, **INIT) + wire(B, 2, **ACTIVATE)
        + wire(A, 3, method="onKeyDown", bad=True)
        + wire(A, 4, method="onKeyDown", selection="stale")
        + wire(B, 3, method="filterKeyDown")
        + wire(B, 4, method="onKeyDown", selection="你|好")
        + wire(B, 5, method="close")
        + wire(B, 6, method="onKeyDown", selection="stale")
    )
    output = StringIO()
    server.serve(manager, source, output)
    lines = [decode(line) for line in output.getvalue().splitlines()]
    assert [cid for cid, reply in lines] == [A, A, B, B, A, A, B, B, B, B]
    assert [reply["seqNum"] for cid, reply in lines] == [1, 2, 1, 2, 3, 4, 3, 4, 5, 6]
    assert [reply["success"] for cid, reply in lines] == [True] * 4 + [False] * 2 + [True] * 3 + [False]
    assert lines[6][1] == {"success": True, "seqNum": 3, "return": True}
    assert [r["commitString"] for _, r in lines if "commitString" in r] == ["你|好"]
    assert "private" not in output.getvalue() and capsys.readouterr() == ("", "")
    assert len(manager.services) == 2 and not any(s.isActivated for s in manager.services)


def test_unexpected_guid_or_invalid_client_flags_never_create_service(manager):
    with server.sessions(manager) as dispatch:
        for init in (dict(INIT, id=str(uuid4())), dict(INIT, isConsole="false"), {}):
            assert not dispatch(A, json.dumps(init))["success"]
        assert not dispatch(A, "invalid!")["success"]
    assert manager.services == []


def test_win32_boolean_flags_may_be_serialized_as_integers(manager):
    with server.sessions(manager) as dispatch:
        assert dispatch(A, json.dumps(dict(INIT, isWindows8Above=1, isConsole=0)))["success"]
        assert not dispatch(B, json.dumps(dict(INIT, isWindows8Above=2)))["success"]


def test_ordinary_clients_never_receive_probe_fields(manager, monkeypatch):
    monkeypatch.setattr(server, "session_fingerprint", lambda: "digest")
    with server.sessions(manager) as dispatch:
        assert dispatch(A, json.dumps(INIT)) == {"success": True, "seqNum": 0}
        probe = dispatch(B, json.dumps(dict(INIT, mixSessionProbe=True)))
        assert probe == {"success": True, "seqNum": 0, "mixSessionVersion": 1,
                         "mixSessionDigest": "digest"}


def test_backend_probe_returns_only_fingerprint_of_actual_session(embedded):
    from hashlib import sha256
    package, args = embedded
    marker = Path(args[-1]) / "java-session.json"
    identity = [12345, str(uuid4()), "private-会话", "zh-CN", "mock"]
    fingerprint = sha256(json.dumps(identity, separators=(",", ":")).encode("ascii")).hexdigest()
    source = wire(A, 1, **INIT, mixSessionProbe=True)

    def check(expected):
        result = subprocess.run(args, cwd=package, input=source, capture_output=True,
                                encoding="utf-8", timeout=15, check=True)
        assert decode(result.stdout) == (A, {"success": True, "seqNum": 1, "mixSessionVersion": 1,
                                            "mixSessionDigest": expected})

    check(None)
    marker.write_text(json.dumps(dict(url="http://127.0.0.1:12345", instance_id=identity[1],
                                      session_id=identity[2], native_language="zh-CN", model="mock")), "utf-8")
    try:
        check(fingerprint)
    finally:
        marker.unlink()


def test_close_on_eof_and_repeated_init_discards_old_client(manager):
    with server.sessions(manager) as dispatch:
        for seq in [1, 3]:
            assert dispatch(A, json.dumps(dict(INIT, seqNum=seq)))["success"]
            assert dispatch(A, json.dumps(dict(ACTIVATE, seqNum=seq + 1)))["success"]
            assert manager.services[-1].isActivated
        assert not manager.services[0].isActivated
    assert not manager.services[1].isActivated


@pytest.mark.parametrize("show,words", [(False, []), (False, ["你"]), (True, ["你"])])
def test_hide_never_constructs_native_candidate_window_but_fallback_keeps_list(manager, show, words):
    with server.sessions(manager) as dispatch:
        assert dispatch(A, json.dumps(dict(INIT, seqNum=1)))["success"]
        assert dispatch(A, json.dumps(dict(ACTIVATE, seqNum=2)))["success"]
        manager.services[0].handleRequest = lambda msg: dict(
            success=True, showCandidates=show, candidateList=words, candidateCursor=0,
            compositionString="ni", showMessage={"message": ""})
        reply = dispatch(A, json.dumps(dict(method="onKeyDown", seqNum=3)))
        assert reply["showCandidates"] is show
        assert reply["compositionString"] == "ni" and reply["showMessage"] == {"message": ""}
        if show:
            assert reply["candidateList"] == words and reply["candidateCursor"] == 0
        else:
            assert "candidateList" not in reply and "candidateCursor" not in reply


@pytest.fixture(scope="module")
def embedded():
    if sys.platform != "win32" or not PYTHON.is_file():
        pytest.skip("Run ime/prepare.py on Windows for the PIME x86 test")
    # Inherit the workspace ACL, including the restricted Windows test account.
    # Exercise both data-directory arguments on Simplified Chinese and
    # UTF-8 Windows. Other locales still exercise spaces in paths.
    prefix = "中文 " if "中文".encode("mbcs", "replace").decode("mbcs") == "中文" else ""
    temp = ROOT / ".test-tmp" / (prefix + str(uuid4()))
    if not temp.resolve().is_relative_to(ROOT):
        raise ValueError("Invalid temporary directory")
    temp.mkdir(parents=True)
    try:
        # A fresh copy of the minimum backend layout, never the user's AppData.
        package = temp / "native python"
        profile = temp / "profile"
        package.mkdir()
        for name in ("serviceManager.py", "textService.py", "keycodes.py"):
            shutil.copyfile(RUNTIME / name, package / name)
        for name in ("input_methods/rime", "opencc"):
            shutil.copytree(RUNTIME / name, package / name)
        plugin = package / "input_methods/mix_translation"
        shutil.copytree(ROOT / "ime/pime", plugin)
        for name in ("ime_draft.py", "protocol.py"):
            shutil.copyfile(ROOT / "src/desktop_interaction" / name, plugin / name)
        shutil.copyfile(SERVER, package / "server.py")
        args = [str(PYTHON), "-B", "-X", "utf8", "server.py", "--profile", str(profile)]
        warm = subprocess.run([*args, "--warmup"], cwd=package, capture_output=True,
                              encoding="utf-8", timeout=45, check=True)
        metadata = json.loads(warm.stdout)
        assert metadata["schema"] == "pinyin_simp" and metadata["bits"] == 32
        assert metadata["service"] == "TranslationTextService" and metadata["rime"]
        assert (profile / "PIME/Rime/pinyin_simp.table.bin").is_file()
        assert set(temp.iterdir()) == {package, profile}
        yield package, args
    finally:
        if temp.resolve() == temp:
            shutil.rmtree(temp)


def test_real_embedded_server_starts_with_private_profile_and_responds_to_launcher(embedded):
    package, args = embedded
    source = (wire(A, 1, **INIT) + wire(A, 2, **ACTIVATE)
              + wire(A, 3, method="onDeactivate") + wire(A, 4, method="close")
              + wire(B, 1, **dict(INIT, id=str(uuid4()))))
    result = subprocess.run(args, cwd=package, input=source, capture_output=True,
                            encoding="utf-8", timeout=15, check=True)
    rows = [decode(line) for line in result.stdout.splitlines()]
    assert [(cid, r["seqNum"], r["success"]) for cid, r in rows] == [
        (A, 1, True), (A, 2, True), (A, 3, True), (A, 4, True), (B, 1, False),
    ]
    assert all("commitString" not in r for _, r in rows)


def test_real_server_requests_keyboard_only_on_first_closed_activation(embedded):
    package, args = embedded
    closed = dict(ACTIVATE, isKeyboardOpen=False)
    packets = [
        INIT, closed, dict(method="onKeyboardStatusChanged", opened=True),
        dict(method="onKeyboardStatusChanged", opened=False),
        dict(method="onDeactivate"), closed, dict(method="onDeactivate"),
    ]
    source = "".join(wire(A, seq, **msg) for seq, msg in enumerate(packets, 1))
    result = subprocess.run(args, cwd=package, input=source, capture_output=True,
                            encoding="utf-8", timeout=15, check=True)
    rows = [decode(line) for line in result.stdout.splitlines()]
    assert [(cid, r["seqNum"], r["success"]) for cid, r in rows] == [
        (A, seq, True) for seq in range(1, len(packets) + 1)]
    assert [(r["seqNum"], r["openKeyboard"]) for _, r in rows if "openKeyboard" in r] == [(2, True)]
    assert all("commitString" not in r and not r.get("compositionString") for _, r in rows)


def test_real_mode_button_uses_mix_on_activation_and_after_each_toggle(embedded):
    package, args = embedded
    mode = "windows-mode-icon"
    messages = [
        INIT, ACTIVATE, dict(method="onCommand", id=1, type=0),
        dict(method="onCommand", id=3, type=0), dict(method="onCommand", id=1, type=0),
        dict(method="onCommand", id=3, type=0), dict(method="onKeyboardStatusChanged", opened=False),
        dict(method="onKeyboardStatusChanged", opened=True),
        dict(method="onDeactivate"), ACTIVATE,
    ]
    source = "".join(wire(A, seq, **msg) for seq, msg in enumerate(messages, 1))
    result = subprocess.run(args, cwd=package, input=source, capture_output=True,
                            encoding="utf-8", timeout=15, check=True)
    rows = [decode(line)[1] for line in result.stdout.splitlines()]
    assert len(rows) == len(messages) and all(row["success"] for row in rows)
    added = {button["id"]: button for button in rows[1]["addButton"]}
    assert added[mode]["commandId"] == 1 and added[mode]["tooltip"] == "切换中英文"
    states = ("chi_half", "eng_half", "eng_full", "chi_full", "chi_half")
    for i, state in enumerate(states, 1):
        changed = {button["id"]: button for button in rows[i]["changeButton"]}
        if i == 1:
            assert added[mode]["icon"] == changed[mode]["icon"]
        path = Path(changed[mode]["icon"])
        assert path.parent == package / "input_methods/mix_translation" and path.is_file()
        assert path.name in (f"mode_{state}_capson.ico", f"mode_{state}_capsoff.ico")
        assert Path(changed["switch-lang"]["icon"]).name == f"mode_{state[:3]}_half_capsoff.ico"
        assert Path(changed["switch-shape"]["icon"]).parent == package / "input_methods/rime/icons"
    assert rows[6]["changeButton"] == [dict(id=mode, enable=False)]
    reopened = [b for b in rows[7]["changeButton"] if b["id"] == mode]
    assert reopened[0]["enable"] and reopened[0]["icon"] == reopened[-1]["icon"]
    assert Path(reopened[0]["icon"]).name.startswith("mode_chi_half_caps")
    reactivated = next(b for b in rows[-1]["addButton"] if b["id"] == mode)
    assert reactivated["icon"] == reopened[0]["icon"]


def test_real_rime_with_synthetic_tsf_controls(embedded):
    package, _ = embedded
    runner = ROOT / "verification/e/probe_pinyin.py"
    result = subprocess.run([str(PYTHON), "-B", "-X", "utf8", str(runner),
                             str(package.parent / "chat-profile"), str(package)],
                            capture_output=True, encoding="utf-8", timeout=45, check=True)
    data = json.loads(result.stdout)
    assert data["synthetic_focus"] and not data["editor_write_attempted"]
    assert {r["client"] for r in data["clients"]} == {
        "qq.exe", "weixin.exe", "msedge.exe", "chrome.exe", "Codex.exe", "unregistered.exe"}
    assert len(data["clients"]) == 7
    for row in data["clients"]:
        assert row["commits"] == ["你好", "你", "Let's play together after dinner."]
        assert row["focus_round_trip_blocked"] and row["forced_end_blocked"] and row["duplicate_blocked"]


def test_real_server_two_clients_with_fake_targets_never_share_previews(embedded):
    # Only this temporary test subprocess substitutes a fixed current_target.
    # All key packets are data passed into the server, never sent to Windows.
    package, args = embedded
    runner = package / "fake_focus.py"
    runner.write_text("""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import server
configure = server.configure
def configure_test(profile):
    manager = configure(profile)
    from input_methods.mix_translation.translation_ime import TranslationTextService
    from input_methods.mix_translation.focus import InputTarget
    TranslationTextService.current_target = lambda self: InputTarget(12, 34, 56, True)
    TranslationTextService._offline_fixture = True  # Only in this isolated test subprocess.
    return manager
server.configure = configure_test
raise SystemExit(server.main())
""", encoding="utf-8")
    packets = []
    seq = {A: 0, B: 0}

    def send(cid, **msg):
        seq[cid] += 1
        packets.append(wire(cid, seq[cid], **msg))
        return len(packets) - 1

    def press(cid, vk, ctrl=False, alt=False):
        states = [0] * 256
        states[17], states[18] = 128 * ctrl, 128 * alt
        char = vk + 32 if 65 <= vk <= 90 else 32 if vk == 32 else 0
        key = dict(keyCode=vk, charCode=char, repeatCount=1, scanCode=0,
                   keyStates=states, isExtended=False)
        states[vk] = 128
        send(cid, method="filterKeyDown", **key)
        index = send(cid, method="onKeyDown", **key)
        states[vk] = 0
        send(cid, method="filterKeyUp", **key)
        if ctrl or (cid == A and translation):
            send(cid, method="onKeyUp", **key)
        return index

    for cid in (A, B):
        send(cid, **INIT)
        send(cid, **ACTIVATE)
    translation = False
    for key in b"NIHAO":
        ordinary = press(A, key)
    chinese = press(A, 32)
    translation = True
    press(A, 118, ctrl=True)
    for key in b"FAN":
        spelling = press(A, key)
    press(A, 32)
    preview = press(A, 119, ctrl=True)
    other = press(B, 121, ctrl=True, alt=True)
    confirmation = press(A, 121, ctrl=True)
    extra_alt = press(A, 121, ctrl=True, alt=True)
    command = [str(runner) if a == "server.py" else a for a in args]
    result = subprocess.run(command, cwd=package, input="".join(packets),
                            capture_output=True, encoding="utf-8", timeout=15, check=True)
    replies = [decode(line)[1] for line in result.stdout.splitlines()]
    assert len(packets) == len(replies) and all(r["success"] for r in replies)
    for i, packet in enumerate(packets):
        if json.loads(packet.split("|", 1)[1])["method"] == "filterKeyDown":
            assert replies[i]["return"] is (i not in (other - 1, extra_alt - 1))
    assert replies[ordinary]["candidateList"][0] == "你好"
    assert replies[spelling]["candidateList"][0].startswith("饭")
    assert "fan" in replies[spelling]["candidateList"][0]
    assert replies[spelling]["showMessage"]["message"] == "" and replies[spelling]["hideMessage"]
    assert not any(r.get("compositionString") for r in replies[chinese + 1:])
    english = "Let's play together after dinner."
    assert english in replies[preview]["showMessage"]["message"]
    assert not replies[preview]["showCandidates"] and not replies[confirmation]["showCandidates"]
    assert [(i, r["commitString"]) for i, r in enumerate(replies) if r.get("commitString")] == [
        (chinese, "你好"), (confirmation, english),
    ]
    assert len(replies[ordinary]["candidateList"]) == 7
    assert (package.parent / "profile/PIME/Rime/pinyin_simp.userdb").exists()


JAVA_PROBE = """
import sys
from pathlib import Path
from types import SimpleNamespace
import time
sys.path.insert(0, str(Path(__file__).parent))
import server
manager = server.configure(Path(sys.argv[1]))
from input_methods.mix_translation.focus import InputTarget
from input_methods.mix_translation import preview_window, focus
from threading import Event
displayed = Event()
rendered = []
def display(message, editor, stopped, active, shown, duration):
    if duration == 4:
        return  # Preference notification, not a proposal.
    assert active()
    rendered.append(message)
    shown()
    displayed.set()
    stopped.wait(5)
preview_window.show_preview = display
ime = manager.createService(SimpleNamespace(guid=server.GUID, isWindows8Above=True,
                            isConsole=False, isUiLess=False), server.GUID)
ime.current_target = focus.current_target = lambda: InputTarget(12, 34, 56, True)
ime.handleRequest(dict(method="onActivate", isKeyboardOpen=True))
commits = []
def press(code, ctrl=False):
    down = {}  # Unbound shortcuts pass directly to the host.
    keys = [0] * 256
    keys[17] = 128 if ctrl else 0
    char = code + 32 if 65 <= code <= 90 else 47 if code == 0xBF else code if code <= 57 else 0
    packet = dict(keyCode=code, charCode=char, repeatCount=1, scanCode=0,
                  keyStates=keys, isExtended=False)
    for direction, value in (("Down", 128), ("Up", 0)):
        keys[code] = value
        if ime.handleRequest(dict(packet, method="filterKey" + direction))["return"]:
            reply = ime.handleRequest(dict(packet, method="onKey" + direction))
            if reply.get("commitString"):
                commits.append(reply["commitString"])
            assert not reply.get("compositionString")
            if direction == "Down":
                down = reply
    return down
"""


def test_embedded_rime_with_java_core_uses_session_context_for_preview(embedded, monkeypatch):
    """Real x86 Rime service and Java HTTP adapter. Synthetic keys, no desktop I/O."""
    from http.client import HTTPConnection

    project = ROOT.parent
    if not shutil.which("java") or not (project / "agent-java/target/agent-java-0.1.0.jar").is_file():
        pytest.skip("Build the sibling Java service for this integration check")
    monkeypatch.syspath_prepend(str(project))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    from integration.service import JavaService

    package, _ = embedded
    profile = package.parent / "profile"
    session = "native-rime-java"
    script = package / "probe_java.py"
    script.write_text(JAVA_PROBE + """
assert "本地 mock" in press(118, True)["showMessage"]["message"]
for spelling, word in [("chiwan","吃完"), ("fan","饭"), ("zai","再"), ("yiqi","一起"), ("wan","玩")]:
    for key in spelling.upper().encode("ascii"):
        result = press(key)
    options = [s.split("    〔")[0].strip() for s in result["candidateList"]]
    press(49 + options.index(word))
assert ime.draft.text == "吃完饭再一起玩"
assert "正在翻译" in press(119, True)["showMessage"]["message"]
expected = "ご飯を食べ終わったら一緒に遊ぼう。"
assert ime._pending.future.result(timeout=5) == expected
assert displayed.wait(2) and not commits
assert expected in rendered[0] and "ユキ" in rendered[0] and "日语" in rendered[0]
press(121, True)
press(121, True)
assert commits == [expected]
ime.handleRequest(dict(method="onDeactivate"))
""", encoding="utf-8")
    with JavaService(package.parent / "java", model="mock") as service:
        timestamp = "2026-12-15T00:00:00Z"
        event = dict(schema_version="1.0", type="chat.observed", session_id=session, event_id="meal",
                     request_id=None, created_at=timestamp, payload=dict(
                         message_id="m1", revision=1, raw_text="ご飯を食べます。", author_hint="ユキ",
                         channel_hint=None, source="fixture", captured_at=timestamp, ocr_confidence=None))
        connection = HTTPConnection("127.0.0.1", service.ready["port"], timeout=5)
        try:
            connection.request("POST", "/events", json.dumps(event).encode(), {"Content-Type": "application/json"})
            with connection.getresponse() as reply:
                assert reply.status == 200 and json.load(reply)["payload"]["status"] == "ready"
        finally:
            connection.close()
        marker = profile / "java-session.json"
        marker.write_text(json.dumps(dict(url=service.url, instance_id=service.ready["instance_id"],
                                          model="mock", native_language="zh-CN", session_id=session)), "utf-8")
        try:
            subprocess.run([str(PYTHON), "-B", "-X", "utf8", str(script), str(profile)],
                           cwd=package, timeout=20, check=True)
        finally:
            marker.unlink(missing_ok=True)


def _load_selected_fixture(project, engine):
    from http.client import HTTPConnection
    from urllib.parse import urlsplit

    service = engine.ensure_service()
    session = "smart-" + uuid4().hex
    fixture = json.loads((project / "integration/fixtures/mix-ime.json").read_text("utf-8"))
    timestamp = "2026-12-16T00:00:00Z"
    for message in fixture["messages"]:
        event = dict(schema_version="1.0", type="chat.observed", session_id=session,
                     event_id=message["id"], request_id=None, created_at=timestamp, payload=dict(
                         message_id=message["id"], revision=1, raw_text=message["text"], author_hint=None,
                         channel_hint=None, source="ocr", captured_at=timestamp, ocr_confidence=.95))
        connection = HTTPConnection("127.0.0.1", urlsplit(service["url"]).port, timeout=5)
        try:
            connection.request("POST", "/events", json.dumps(event).encode(), {"Content-Type": "application/json"})
            with connection.getresponse() as reply:
                if message["id"] == "self":
                    assert reply.status == 204
                else:
                    assert reply.status == 200 and json.load(reply)["payload"]["status"] == "ready"
        finally:
            connection.close()
    return dict(active=True, paused=False, selecting=False, instance_id=service["instance_id"],
                session_id=session, hwnd=12, pid=34)


def test_embedded_one_f8_cold_quick_preview(embedded, monkeypatch):
    """Real x86 Rime, control pipe, Windows mappings and cold Java mock.

    A test loop stands in for the tray. Synthetic keys and intercepted preview
    rendering never touch a real application, TSF document or user profile.
    """
    from contextlib import ExitStack
    import time

    project = ROOT.parent
    if not shutil.which("java") or not (project / "agent-java/target/agent-java-0.1.0.jar").is_file():
        pytest.skip("Build the sibling Java service for this integration check")
    monkeypatch.syspath_prepend(str(project))
    from integration.desktop_ipc import Channel, api
    from integration.desktop_settings import Settings
    from integration.manager import Engine
    from integration.service import stop_process

    package, _ = embedded
    profile = package.parent / "MixTranslationIME"
    monkeypatch.setenv("LOCALAPPDATA", str(profile.parent))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    script = package / "probe_quick.py"
    script.write_text(JAVA_PROBE + """
from input_methods.mix_translation import java_preview
assert java_preview.binding() is None
assert "快捷翻译 · 英语" in press(118, True)["showMessage"]["message"]
def good_night():
    for key in b"WANAN":
        result = press(key)
    options = [s.split("    〔")[0].strip() for s in result["candidateList"]]
    press(49 + options.index("晚安"))
    assert ime.draft.text == "晚安"
good_night()
assert "正在启动" in press(119, True)["showMessage"]["message"]
assert not commits
assert ime._pending.future.result(timeout=40) == "Good night!"
assert displayed.wait(2) and not commits
assert "快捷翻译 · 英语" in rendered[0] and "Good night!" in rendered[0]
press(121, True)
press(121, True)
assert commits == ["Good night!"] and not ime.translation_mode
press(118, True)
good_night()
for alias, expected in [("JAN", "おやすみなさい"), ("KOR", "잘 자요!")]:
    displayed.clear()
    press(0xBF)
    for key in ("U " + alias + " ").encode("ascii"):
        press(key)
    press(121, True)
    assert ime.draft.text == "晚安" and commits == ["Good night!"]
    press(119, True)
    assert ime._pending.future.result(timeout=5) == expected
    assert displayed.wait(2) and expected in rendered[-1]
press(121, True)
assert commits == ["Good night!", "잘 자요!"]
from input_methods.mix_translation import ime_commands
ime_commands._actions.join()

# Simulate a confirmed selection using a known local transcript. No screen I/O.
from input_methods.mix_translation import mix_control
(Path(sys.argv[1]) / "selected").touch()
for attempt in range(200):
    if mix_control.snapshot().get("smart", {}).get("active"):
        break
    time.sleep(.02)
def smart_preview(label, text):
    displayed.clear()
    press(119, True)
    assert ime._pending.future.result(timeout=5) == text
    assert displayed.wait(2) and label in rendered[-1]
    press(121, True)
    assert commits[-1] == text
assert "智能回复 · 自动判断" in press(118, True)["showMessage"]["message"]
for spelling, word in [("chiwan","吃完"), ("fan","饭"), ("zai","再"), ("yiqi","一起"), ("wan","玩")]:
    for key in spelling.upper().encode("ascii"):
        result = press(key)
    options = [s.split("    〔")[0].strip() for s in result["candidateList"]]
    press(49 + options.index(word))
smart_preview("回复 Mia", "Let's play together after you finish eating.")
press(118, True)
good_night()
smart_preview("回复 ユキ", "おやすみなさい")
press(118, True)
good_night()
press(0xBF)
for key in b"U QUICK ":
    press(key)
smart_preview("快捷翻译 · 韩语", "잘 자요!")
press(118, True)
for key in b"HAO":
    press(key)
press(32)
displayed.clear()
press(119, True)
assert displayed.wait(2) and "回复对象不明确" in rendered[-1]
press(121, True)
assert ime.draft.text == "好" and len(commits) == 5
assert "Mia" in press(9)["showMessage"]["message"]
assert "ユキ" in press(50)["showMessage"]["message"]
smart_preview("回复 ユキ", "わかった。")
ime.handleRequest(dict(method="onDeactivate"))
""", encoding="utf-8")
    with ExitStack() as stack:
        channel = Channel(profile)
        stack.callback(channel.close)
        engine = Engine(profile, model="mock")
        settings = Settings(profile)
        stack.callback(engine.close)
        requested = []
        smart = {}

        def status():
            return dict(engine.status(), hotkeys=api.KEYS, target=settings.data["target"], smart=smart)

        def dispatch(row):
            requested.append(row)
            if row["action"] == "language":
                settings.save(dict(settings.data, target=row["target"]))
            else:
                engine.prepare()

        channel.publish(status())
        child = subprocess.Popen([str(PYTHON), "-B", "-X", "utf8", str(script), str(profile)], cwd=package)
        stack.callback(stop_process, child)
        deadline = time.monotonic() + 65
        while child.poll() is None and time.monotonic() < deadline:
            channel.process(dispatch, status)
            if not smart and (profile / "selected").exists():
                smart = _load_selected_fixture(project, engine)
            channel.publish(status())
            time.sleep(.02)
        assert child.poll() == 0
        assert requested[:2] == [dict(version=api.VERSION, action="prepare")] * 2
        assert [row["target"] for row in requested if row["action"] == "language"] == ["ja", "ko"]
        assert Settings(profile).data["target"] == "ko"
