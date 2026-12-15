"""Launch the standalone chat simulator or an independent translation session."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from uuid import uuid4

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integration.capture_bridge import capture_environment, run_bridge
from integration.analyze_latency import analyze
from integration.service import JavaService, NO_WINDOW, ROOT, python_for, stop_process
from integration.native_session import native_session, native_status


def parser():
    p = argparse.ArgumentParser(description="Open the standalone chat simulator or run a translation session")
    p.add_argument("--model", choices=("mock", "deepseek"), default="mock")
    p.add_argument("--source", choices=("simulator", "demo", "replay", "live", "none"),
                   help="Default simulator only plays local chat. Use live separately for screen translation.")
    p.add_argument("--native-ime", action="store_true",
                   help="Share this Java session with an updated native Mix IME for explicit previews")
    p.add_argument("--manifest", type=Path, help="Image replay manifest for real OCR")
    p.add_argument("--region", type=Path, help="Existing capture region JSON; live without it opens selection")
    p.add_argument("--fps", type=float, default=2)
    p.add_argument("--ocr-mode", choices=("balanced", "full"),
                   help="Balanced by default for live at >=1 fps, full for replay")
    p.add_argument("--ocr-languages",
                   help="Comma-separated OCR profiles (base,ko,ru). Only enable profiles you need")
    p.add_argument("--timings", action="store_true",
                   help="Record OCR frame metrics and bridge queue/HTTP timings in the run directory")
    p.add_argument("--chat-parallelism", type=int, choices=(1, 2, 3), default=3,
                   help="Maximum concurrent incoming translations. 1 uses the original single-event transport")
    p.add_argument("--ui", choices=("simulator", "overlay", "host", "external", "none"))
    p.add_argument("--target-hwnd", type=int, help="Explicit target window handle for external UIA mode")
    p.add_argument("--allow-exe", action="append", default=[], help="Exact executable path permitted by the existing external adapter")
    p.add_argument("--english-non-ime", action="store_true", help="External adapter's existing opt-in IME policy")
    p.add_argument("--session", default=None)
    p.add_argument("--native-language", default="zh-CN")
    p.add_argument("--port", type=int, default=0, help="0 chooses a free local port")
    p.add_argument("--run-dir", type=Path)
    return p


def capture_command(args, python, run_dir):
    base = [str(ROOT / "capture/run.py")]
    if args.source == "demo":
        return base + ["fixture", str(ROOT / "integration/fixtures/demo-boxes.jsonl"), "--session-id", args.session]
    options = ["--ocr-languages", args.ocr_languages]
    if args.ocr_mode:
        options += ["--ocr-mode", args.ocr_mode]
    if args.timings:
        options += ["--metrics", str(run_dir / "ocr-metrics.jsonl")]
    if args.source == "replay":
        return base + ["replay", str(args.manifest.resolve()), "--session-id", args.session, *options]
    if args.source == "live":
        if args.region is None:
            args.region = run_dir / "capture-region.json"
            result = subprocess.run([str(python), *base, "select-region", "--output", str(args.region)], cwd=ROOT,
                                    env=capture_environment(), creationflags=NO_WINDOW)
            if result.returncode or not args.region.is_file():
                raise RuntimeError("Region selection was cancelled or failed")
        return base + ["live", "--region", str(args.region.resolve()), "--session-id", args.session,
                       "--fps", str(args.fps), *options]
    return None


def run_simulator():
    # This is the game stand-in. It never owns a capture bridge or an IME session.
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    command = [str(python_for("capture")), str(ROOT / "capture/tools/chat_simulator.py")]
    print("仅启动本地聊天模拟器。此窗口只播放聊天和接收输入，忽略翻译、输入法联调和计时参数。", flush=True)
    print('测试翻译时请在项目目录另开 PowerShell，运行下方命令并手动框选聊天记录。\n'
          '.\\start.ps1 --source live --model deepseek --native-ime --ocr-languages "base,ko"', flush=True)
    return subprocess.run(command, cwd=ROOT, env=env).returncode


def ui_command(args, python, base_url, run_dir):
    if args.ui == "overlay":
        command = [str(python), "-m", "desktop_interaction.feed_window", "--session", args.session,
                   "--translations-url", base_url + "/translations"]
        if args.source == "live" and args.region:
            command += ["--capture-region-file", str(args.region.resolve())]
        return command
    module = "desktop_interaction" if args.ui == "host" else "desktop_interaction.external_app"
    command = [str(python), "-m", module, "--session", args.session,
               "--native-language", args.native_language, "--backend-url", base_url + "/events",
               "--translations-url", base_url + "/translations", "--network-timeout", "40",
               "--timeout", "45", "--jsonl", str(run_dir / "interaction-events.jsonl")]
    if args.region and args.source == "live":
        command += ["--capture-region-file", str(args.region.resolve())]
    if args.ui == "external":
        command += ["--target-hwnd", str(args.target_hwnd)]
        for executable in args.allow_exe:
            command += ["--allow-exe", executable]
        if args.english_non_ime:
            command += ["--english-non-ime"]
    return command


def parse_options(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.source is None:
        args.source = "simulator" if args.ui in (None, "simulator") else "demo"
    if args.ui is None:
        args.ui = "simulator" if args.source == "simulator" else "overlay"
    if (args.source == "simulator") != (args.ui == "simulator"):
        p.error("--source simulator runs its own input window. Use --source demo for the legacy demo.")
    if args.source == "simulator":
        if args.region or args.manifest or args.ocr_mode is not None or args.ocr_languages is not None:
            p.error("模拟器只显示本地聊天。请另开 --source live 手动框选并指定 OCR 参数，"
                    "或用 --source replay 指定回放文件。")
        return args
    if args.ocr_languages is None:
        args.ocr_languages = "base"
    if args.source == "replay" and not args.manifest:
        p.error("--source replay requires --manifest")
    if args.ui == "external" and not args.target_hwnd:
        p.error("--ui external requires an explicitly chosen --target-hwnd")
    if not 0 <= args.port <= 65535 or not 0.1 <= args.fps <= 30:
        p.error("port must be 0..65535 and fps must be within [0.1,30]")
    if args.source in ("replay", "live"):
        if not all(v.strip().lower() in ("base", "ko", "ru") for v in args.ocr_languages.split(",")):
            p.error("--ocr-languages accepts comma-separated base,ko,ru")
        args.ocr_mode = args.ocr_mode or ("balanced" if args.source != "replay" and args.fps >= 1 else "full")
    elif args.ocr_mode is not None or args.ocr_languages != "base":
        p.error("OCR options require --source live or replay")
    args.session = args.session or "integrated-" + uuid4().hex[:12]
    return args


@contextmanager
def _ime_connection(args, service):
    """An unavailable IME must not prevent public-chat translation."""
    if not args.native_ime:
        yield None
        return
    with ExitStack() as leases:
        try:
            leases.enter_context(native_session(service, args.session, args.native_language,
                                                args.model, enabled=True))
        except (OSError, RuntimeError, ValueError):
            print("无法发布 Mix 输入法会话，请检查是否有其他启动器正在使用输入法。", flush=True)
            status = "unavailable"
        else:
            status = native_status(service, args.session, args.native_language, args.model)
        yield status


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = parse_options(argv)
    ui = None
    worker = None
    stop = threading.Event()
    outcome = {}
    try:
        if args.source == "simulator":
            return run_simulator()
        run_dir = (args.run_dir or ROOT / "integration/runs" /
                   (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])).resolve()
        if args.model == "deepseek" and not os.environ.get("DEEPSEEK_API_KEY"):
            raise RuntimeError("DeepSeek mode requires DEEPSEEK_API_KEY in this process environment")
        if run_dir.exists():
            raise RuntimeError("Use a new --run-dir; existing runs are never overwritten")
        run_dir.mkdir(parents=True)
        capture_python = python_for("capture") if args.source != "none" else None
        interaction_python = python_for("interaction") if args.ui != "none" else None
        if capture_python:
            print("开发联调会把原文和译文写入本次运行目录。关闭后可删除该目录，日常使用请从 Mix 托盘开启。", flush=True)
        capture_args = capture_command(args, capture_python, run_dir)
        with (JavaService(run_dir, model=args.model, native_language=args.native_language,
                          port=args.port, chat_parallelism=args.chat_parallelism) as service,
              _ime_connection(args, service) as ime_status):
            (run_dir / "run.json").write_text(json.dumps({
                "session_id": args.session, "source": args.source, "model": args.model,
                "native_language": args.native_language, "url": service.url, "ui": args.ui,
                "native_ime": args.native_ime, "native_ime_status": ime_status, "ocr_mode": args.ocr_mode,
                "ocr_languages": args.ocr_languages if args.ocr_mode else None,
                "timings": args.timings,
                "chat_parallelism": args.chat_parallelism,
            }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"本次运行：{run_dir}\n本机服务：{service.url}\n会话：{args.session}", flush=True)
            print("演示模式使用固定 OCR 框和 Java mock 词典。" if args.source == "demo" and args.model == "mock"
                  else f"采集来源：{args.source}；翻译模式：{args.model}", flush=True)
            if args.model == "deepseek":
                print("DeepSeek 模式会发送识别文字和草稿到 API。", flush=True)
            if args.ocr_mode:
                print(f"OCR 模式 {args.ocr_mode}，识别模型 {args.ocr_languages}", flush=True)
            if capture_args:
                print(f"公屏翻译并发上限 {args.chat_parallelism}，草稿独立调度", flush=True)
            if ime_status == "ready":
                print("Mix 输入法已确认当前 Java 会话。按 Ctrl+F7 暂存选词，Ctrl+F8 请求翻译。", flush=True)
            elif ime_status == "outdated":
                print("正在运行的 Mix 后台版本较旧。请切换到其他输入法后执行 .\\interaction\\native_ime.ps1 Update。公屏翻译仍可用。", flush=True)
            elif ime_status:
                print("Mix 输入法未确认当前会话。请运行 .\\interaction\\native_ime.ps1 Status 检查安装和后台。公屏翻译仍可用。", flush=True)
            if args.ui != "none":
                env = dict(os.environ)
                env["PYTHONPATH"] = str(ROOT / "interaction/src")
                env.pop("MIX_IME_STATUS", None)
                if ime_status:
                    env["MIX_IME_STATUS"] = ime_status
                # The UI needs the local endpoint only; API credentials stay with Java.
                env.pop("DEEPSEEK_API_KEY", None)
                ui = subprocess.Popen(ui_command(args, interaction_python, service.url, run_dir),
                                      cwd=ROOT, env=env, creationflags=NO_WINDOW)

            def capture_work():
                try:
                    outcome["counts"] = run_bridge(
                        backend_url=service.url + "/events", session_id=args.session,
                        journal=run_dir / "observed.jsonl", response_journal=run_dir / "translated.jsonl",
                        timing_path=run_dir / "bridge-timings.jsonl" if args.timings else None,
                        batch_size=args.chat_parallelism,
                        capture_python=capture_python, capture_args=capture_args, timeout=40, stop_event=stop)
                except Exception as exc:
                    outcome["error"] = getattr(exc, "code", type(exc).__name__)
                    outcome["counts"] = getattr(exc, "counts", {})

            if capture_args:
                worker = threading.Thread(target=capture_work, name="capture-bridge", daemon=True)
                worker.start()
            printed_capture = False
            try:
                while True:
                    if service.process.poll() is not None:
                        raise RuntimeError("Java service stopped unexpectedly")
                    if outcome.get("error"):
                        raise RuntimeError("Capture bridge stopped: " + str(outcome["error"]) + "; retained events are in this run directory")
                    if worker and not worker.is_alive() and not printed_capture:
                        print("采集输入已完成：" + json.dumps(outcome.get("counts", {})), flush=True)
                        printed_capture = True
                    if ui and ui.poll() is not None:
                        if ui.returncode:
                            raise RuntimeError("Desktop client exited with an error")
                        break
                    if args.ui == "none" and printed_capture:
                        break
                    time.sleep(.1)
            finally:
                stop.set()
                stop_process(ui)
                if worker:
                    worker.join(timeout=60)
                    if worker.is_alive():
                        # Close our endpoint to release an outstanding HTTP read,
                        # then allow the bridge to reap its owned capture child.
                        service.close()
                        worker.join(timeout=20)
                    if worker.is_alive():
                        raise RuntimeError("Capture cleanup did not finish; inspect this run before restarting")
                (run_dir / "capture-summary.json").write_text(json.dumps(outcome, ensure_ascii=False, indent=2) + "\n",
                                                              encoding="utf-8")
                if args.timings and (run_dir / "observed.jsonl").is_file():
                    try:
                        report = analyze(run_dir)
                        target = run_dir / "latency-summary.json"
                        target.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
                        print(f"分段耗时报告已保存到 {target}", flush=True)
                    except (OSError, ValueError):
                        print("未能生成耗时报告，原始运行记录仍可单独分析。", file=sys.stderr)
        return 0
    except KeyboardInterrupt:
        print("已停止本次联调。", flush=True)
        return 0
    except Exception as exc:
        print(f"启动/联调失败：{exc}", file=sys.stderr)
        return 1
    finally:
        stop.set()
        stop_process(ui)


if __name__ == "__main__":
    raise SystemExit(main())
