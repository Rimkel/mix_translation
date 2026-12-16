"""Own one local Java service process, using a fresh readiness file."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
SOURCE_JAR = ROOT / "agent-java/target/agent-java-0.1.0.jar"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def python_for(module: str) -> Path:
    if (ROOT / "runtime/python.exe").is_file():
        resource = "ocr" if module == "capture" else "runtime"
        path = ROOT / resource / "python.exe"
        if not path.is_file():
            raise RuntimeError("请先安装 Mix 公屏识别组件")
        return path
    path = ROOT / module / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not path.is_file():
        raise RuntimeError(f"Missing {module} Python environment; see {module}/README.md")
    return path


def stop_process(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


class JavaService:
    def __init__(self, run_dir: Path, *, model="mock", native_language="zh-CN", port=0, chat_parallelism=3,
                 managed=False, key=None, cancel=None):
        if type(chat_parallelism) is not int or not 1 <= chat_parallelism <= 3:
            raise ValueError("chat_parallelism must be 1, 2 or 3")
        self.chat_parallelism = chat_parallelism
        self.run_dir = Path(run_dir)
        self.model, self.native_language, self.port = model, native_language, port
        self.process = None
        self.logs = []
        self.ready = None
        self.managed, self.key, self.cancel = managed, key, cancel

    def __enter__(self):
        try:
            return self.start()
        except BaseException:
            self.close()
            raise

    def start(self):
        if self.model not in ("mock", "deepseek"):
            raise ValueError("Unsupported model adapter")
        if self.model == "deepseek" and not (self.key or os.environ.get("DEEPSEEK_API_KEY")):
            raise RuntimeError("DeepSeek mode requires DEEPSEEK_API_KEY in this process environment")
        jar = SOURCE_JAR
        if (ROOT / "runtime/python.exe").is_file():
            java, jar = ROOT / "jre/bin/java.exe", ROOT / "agent.jar"
        else:
            java = shutil.which("java")
        if not java or not jar.is_file():
            raise RuntimeError("Java 21 and a built agent jar are required; run agent-java/mvnw.ps1 -q verify")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        ready_path = self.run_dir / "java-ready.json"
        if ready_path.exists():
            raise RuntimeError("Readiness file already exists; use a fresh run directory")
        if not self.managed:
            self.logs = [(self.run_dir / name).open("xb") for name in ("java.stdout.log", "java.stderr.log")]
        command = [java, "-jar", str(jar), "--serve", f"--port={self.port}",
                   f"--ready-file={ready_path}", f"--agent.model={self.model}",
                   f"--agent.native-language={self.native_language}",
                   f"--agent.scheduler.chat-parallelism={self.chat_parallelism}",
                   "--agent.deepseek.timeout-seconds=10", "--agent.deepseek.max-attempts=1"]
        env = dict(os.environ)
        env.pop("DEEPSEEK_API_KEY", None)
        if self.model == "deepseek":
            env["DEEPSEEK_API_KEY"] = self.key or os.environ["DEEPSEEK_API_KEY"]
        self.key = None
        self.process = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                        stdout=self.logs[0] if self.logs else subprocess.DEVNULL,
                                        stderr=self.logs[1] if self.logs else subprocess.DEVNULL,
                                        creationflags=NO_WINDOW)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.cancel is not None and self.cancel.is_set():
                raise RuntimeError("Startup cancelled")
            if self.process.poll() is not None:
                raise RuntimeError("Java service exited during startup; inspect this run's Java logs")
            if ready_path.is_file():
                try:
                    value = json.loads(ready_path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    time.sleep(.05)
                    continue
                if (value.get("pid") != self.process.pid or not isinstance(value.get("instance_id"), str)
                        or str(UUID(value["instance_id"])) != value["instance_id"]
                        or type(value.get("port")) is not int or not 1 <= value["port"] <= 65535
                        or value.get("url") != f"http://127.0.0.1:{value['port']}"):
                    raise RuntimeError("Java readiness file failed ownership validation")
                self.ready = value
                self.url = value["url"]
                return self
            time.sleep(.05)
        raise RuntimeError("Java service did not become ready within 30 seconds")

    def close(self):
        stop_process(self.process)
        for stream in self.logs:
            stream.close()

    def __exit__(self, *exc):
        self.close()
