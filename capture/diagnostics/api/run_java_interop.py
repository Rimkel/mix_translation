"""Offline-only fixture interoperability check against the existing Java jar.

Never builds Java, never reads credentials, and always terminates its own server.
This verifies transport/context semantics, not OCR or real translation quality.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[3]
CAPTURE = ROOT / "capture"
OUT = Path(__file__).resolve().parent
TEMP = CAPTURE / ".tmp" / "java-api-interop"
JAVA = Path(r"C:\Program Files\Eclipse Adoptium\jdk-21.0.12.101-hotspot\bin\java.exe")
JAR = ROOT / "agent-java" / "target" / "agent-java-0.1.0.jar"
PYTHON = CAPTURE / ".venv" / "Scripts" / "python.exe"
OPENER = build_opener(ProxyHandler({}))


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fetch(url, event=None):
    body = None if event is None else json.dumps(event, ensure_ascii=False).encode("utf-8")
    req = Request(url, body, headers={"Content-Type": "application/json; charset=utf-8"})
    with OPENER.open(req, timeout=10) as response:
        raw = response.read()
        return None if response.status == 204 else json.loads(raw.decode("utf-8"))


def execute_cli(label, fixture, session, url, *, mirror):
    command = [str(PYTHON), "-m", "chat_capture.cli", "fixture", str(fixture),
               "--session-id", session, "--post-url", url + "/events",
               "--http-timeout", "10", "--drain-timeout", "10"]
    if mirror:
        command.extend(["--output", "-"])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(CAPTURE / "src")
    result = subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=30)
    (OUT / (label + "-stdout.jsonl")).write_bytes(result.stdout)
    (OUT / (label + "-stderr.log")).write_bytes(result.stderr)
    assert result.returncode == 0, (label, result.returncode)
    return [json.loads(line) for line in result.stdout.decode("utf-8").splitlines() if line]


def draft(session, cutoff, message_id=None):
    payload = {"draft_id": "interop-" + str(uuid4()), "draft_version": 1,
               "original_text": "好", "original_text_sha256": hashlib.sha256("好".encode()).hexdigest(),
               "native_language": "zh-CN", "context_cutoff": cutoff,
               "explicit_target": ({"message_id": message_id, "language": None}
                                   if message_id else None)}
    return {"schema_version": "1.0", "type": "draft.requested", "event_id": str(uuid4()),
            "session_id": session, "created_at": "2026-11-04T15:00:00+08:00",
            "request_id": str(uuid4()), "payload": payload}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    TEMP.mkdir(parents=True, exist_ok=True)
    assert JAR.is_file() and JAVA.is_file() and PYTHON.is_file()
    # An allowlist excludes all provider credentials, Spring overrides, Java
    # tool-agent options and proxy variables from the server process.
    required = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH"}
    child_env = {key: value for key, value in os.environ.items() if key.upper() in required}
    child_env.update({"TEMP": str(TEMP), "TMP": str(TEMP),
                      "AGENT_MODEL": "mock", "NATIVE_LANGUAGE": "zh-CN"})
    command = [str(JAVA), "-XX:-UsePerfData", "-Djava.io.tmpdir=" + str(TEMP),
               "-XX:ErrorFile=" + str(OUT / "java-error-%p.log"), "-jar", str(JAR),
               "--serve", "--port=0", "--agent.model=mock", "--agent.native-language=zh-CN",
               "--spring.config.location=classpath:/application.properties"]
    report = {"purpose": "real Java HTTP transport with synthetic boxed OCR fixtures",
              "real_ocr": False, "external_provider_enabled": False,
              "forced_model": "mock", "jar_sha256": hashlib.sha256(JAR.read_bytes()).hexdigest(),
              "jar_modified": False, "desktop_capture_started": False}
    process = None
    url = None
    try:
        with (OUT / "java-stdout.log").open("wb") as stdout, (OUT / "java-stderr.log").open("wb") as stderr:
            process = subprocess.Popen(command, cwd=TEMP, env=child_env, stdout=stdout, stderr=stderr)
            report["java_pid"] = process.pid
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and process.poll() is None:
                text = (OUT / "java-stderr.log").read_text(encoding="utf-8", errors="replace")
                match = re.search(r"Local event service listening at (http://127\.0\.0\.1:\d+)", text)
                if match:
                    url = match.group(1)
                    break
                time.sleep(.05)
            assert url is not None, "server failed to produce loopback readiness handshake"
            report["listen_url"] = url
            report["health"] = fetch(url + "/health")
            suffix = str(uuid4())
            session = "capture-java-a-" + suffix
            sent = execute_cli("java-a", CAPTURE / "samples" / "fixture_boxes.jsonl", session, url, mirror=True)
            feed = fetch(url + "/translations?session_id=" + session + "&after=0")
            save("java-a-feed.json", feed)
            assert len(sent) == len(feed["events"]) == 8
            assert len({event["payload"]["message_id"] for event in sent}) == 8
            for observed, translated in zip(sent, feed["events"]):
                assert translated["session_id"] == observed["session_id"]
                assert translated["payload"]["source_message_id"] == observed["payload"]["message_id"]
                assert translated["payload"]["source_revision"] == observed["payload"]["revision"] == 1
            oks = [event["payload"]["message_id"] for event in sent if event["payload"]["raw_text"] == "OK"]
            assert len(oks) == len(set(oks)) == 2
            report["sample_a"] = {"observed": len(sent), "translated_events": len(feed["events"]),
                                  "same_text_ok_distinct_ids": len(set(oks)),
                                  "ready": sum(e["payload"]["status"] == "ready" for e in feed["events"]),
                                  "failed_outside_mock_dictionary": sum(e["payload"]["status"] == "failed" for e in feed["events"])}

            # No result file and no stdout mirror: delivery is still immediate.
            session = "capture-java-default-" + suffix
            no_stdout = execute_cli("java-default-http", CAPTURE / "samples" / "fixture_boxes.jsonl", session, url, mirror=False)
            feed = fetch(url + "/translations?session_id=" + session + "&after=0")
            assert no_stdout == [] and len(feed["events"]) == 8
            report["file_free_http_default"] = {"stdout_event_count": 0, "server_received": 8}

            correction_fixture = OUT / "java-correction-fixture.jsonl"
            frames = [{"captured_at": f"2026-11-04T15:00:0{index}+08:00", "frame_width": 400,
                       "boxes": [{"text": text, "bbox": [0, 20, 300, 40], "confidence": confidence}]}
                      for index, (text, confidence) in enumerate([
                          ("I'm going to eat dinncr.", .6), ("I'm going to eat dinner.", .99)])]
            correction_fixture.write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in frames), encoding="utf-8")
            session = "capture-java-revision-" + suffix
            revised = execute_cli("java-revision", correction_fixture, session, url, mirror=True)
            assert len(revised) == 2
            message_id = revised[0]["payload"]["message_id"]
            assert [e["payload"]["revision"] for e in revised] == [1, 2]
            assert all(e["payload"]["message_id"] == message_id for e in revised)
            assert revised[0]["event_id"] != revised[1]["event_id"]
            feed = fetch(url + "/translations?session_id=" + session + "&after=0")
            save("java-revision-feed.json", feed)
            assert [e["payload"]["source_revision"] for e in feed["events"]] == [1, 2]
            assert all(e["payload"]["source_message_id"] == message_id for e in feed["events"])
            assert [e["payload"]["status"] for e in feed["events"]] == ["failed", "ready"]
            contexts = [fetch(url + "/events", draft(session, e["event_id"])) for e in revised]
            save("java-context-snapshots.json", contexts)
            assert [e["payload"]["context_version"] for e in contexts] == [1, 2]
            assert [len(e["payload"]["candidates"]) for e in contexts] == [1, 1]
            assert all(e["payload"]["candidates"][0]["message_id"] == message_id for e in contexts)
            assert [e["payload"]["candidates"][0]["language"] for e in contexts] == ["und", "en"]
            report["revision"] = {"same_message_id": True, "revisions": [1, 2],
                                  "different_event_ids": True, "translation_statuses": ["failed", "ready"],
                                  "context_versions": [1, 2], "context_message_counts": [1, 1],
                                  "context_languages": ["und", "en"]}
            report["passed"] = True
    except BaseException as exc:
        report["passed"] = False
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        if process is not None:
            termination_requested = process.poll() is None
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            port_closed = None
            if url is not None:
                with socket.socket() as connection:
                    connection.settimeout(.5)
                    port_closed = connection.connect_ex(("127.0.0.1", int(url.rsplit(":", 1)[1]))) != 0
            report["cleanup"] = {"java_pid": process.pid, "exit_code": process.returncode,
                                 "termination_requested": termination_requested,
                                 "wait_completed": process.poll() is not None,
                                 "service_stopped": process.poll() is not None,
                                 "port_closed": port_closed}
        save("java-interop-report.json", report)


if __name__ == "__main__":
    main()
