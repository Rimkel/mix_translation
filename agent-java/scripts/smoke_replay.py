"""Optional standard-library executable-jar checks; build the jar first. No API calls."""
import json
import pathlib
import subprocess
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
JAR = ROOT / "target" / "agent-java-0.1.0.jar"
FIXTURE = ROOT.parent / "contracts" / "v1" / "examples" / "replay-input.jsonl"


def run(*args, data=None):
    return subprocess.run(
        ["java", "-jar", str(JAR), "--agent.model=mock", *args],
        input=data, capture_output=True, timeout=30, cwd=ROOT,
    )


def main():
    path = ROOT / "target" / ("smoke-input-" + uuid.uuid4().hex + ".jsonl")
    try:
        result = run("--input=-", data=FIXTURE.read_bytes())
        assert result.returncode == 0, result.stderr
        assert not result.stdout.startswith(b"\xef\xbb\xbf")
        output = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines()]
        assert len(output) == 6
        assert output[2]["payload"]["target"]["language"] == "en"
        assert output[3]["payload"]["status"] == "needs_selection"
        for bad in [b"\xef\xbb\xbf" + FIXTURE.read_bytes(), b"\xff\n", b"\n", b"{}\n"]:
            rejected = run("--input=-", data=bad)
            assert rejected.returncode == 2
            assert not rejected.stdout
        # Same-path protection must run before opening/truncating output.
        original = FIXTURE.read_bytes()
        path.write_bytes(original)
        assert run(f"--input={path}", f"--output={path}").returncode == 2
        assert path.read_bytes() == original
        custom = run("--demo", "--agent.session-id=smoke-session")
        assert custom.returncode == 0
        assert all(json.loads(line)["session_id"] == "smoke-session" for line in custom.stdout.splitlines())
        rejected = run("--input=-", data=(json.dumps(output[0]) + "\n").encode("utf-8"))
        assert rejected.returncode == 2  # Display events cannot become observations.
    finally:
        path.unlink(missing_ok=True)
    print("8 executable-jar smoke scenarios passed (mock only).")


if __name__ == "__main__":
    main()
