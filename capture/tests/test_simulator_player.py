"""Offscreen scene, local video and export tests; never capture a desktop."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import cv2
    import numpy as np
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from chat_capture.simulator_app import SimulatorWindow, sample_directory
    from chat_capture.simulator_export import export_video
    from chat_capture.simulator_render import ChatStyle, LocalVideo, SceneRenderer, image_bgr
    from chat_capture.simulator_script import ChatMessage, ChatScript
    QT_AVAILABLE = True
except ImportError:
    QT_AVAILABLE = False


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(QT_AVAILABLE, "requires local PySide6/OpenCV simulator dependencies")
class SimulatorPlayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = (ROOT / ".tmp" / f"simulator-player-{uuid4().hex}").resolve()
        self.directory.mkdir(parents=True)
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self.directory.parent, (ROOT / ".tmp").resolve())
        shutil.rmtree(self.directory)

    def script(self, text="小明: 到了。", *, seconds=1):
        return ChatScript((ChatMessage("first", 0, text),), seconds, "Local test")

    def script_path(self, filename="chat.json", *, text="민수: 지금 가요.", seconds=1):
        path = self.directory / filename
        path.write_text(json.dumps({"title": "Local test", "duration_seconds": seconds,
                                    "messages": [{"id": "first", "at_seconds": 0, "text": text}]},
                                   ensure_ascii=False), encoding="utf-8")
        return path

    def video_path(self, filename="background.mp4"):
        """Four actual encoded frames, with visibly different uniform colors."""
        path = self.directory / filename
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (320, 180))
        self.assertTrue(writer.isOpened(), "test requires the same MP4 encoder as video export")
        try:
            for color in ((0, 0, 230), (0, 230, 0), (230, 0, 0), (100, 100, 100)):
                writer.write(np.full((180, 320, 3), color, dtype=np.uint8))
        finally:
            writer.release()
        return path

    @contextmanager
    def decoded_video(self, path):
        video = LocalVideo(path)
        try:
            yield video
        finally:
            video.close()

    def window(self, *args, **kwargs):
        window = SimulatorWindow(*args, **kwargs)
        self.windows.append(window)
        return window

    def test_source_entry_autoplay_auto_quit_finishes_event_loop(self):
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
        result = subprocess.run(
            [sys.executable, str(ROOT/"tools/chat_simulator.py"), "--autoplay", "--quit-after", "0.2"],
            env=environment, capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_standalone_blank_editor_has_local_send_without_ocr_or_java(self):
        window = self.window()
        window.show()
        self.assertFalse(hasattr(window, "ocr"))
        self.assertFalse(hasattr(window, "composer"))
        editor = window.canvas.editor
        window.canvas.setFocus()
        self.app.processEvents()
        QTest.keyClick(window.canvas, Qt.Key.Key_Return)
        self.assertTrue(editor.hasFocus())
        self.assertEqual(editor.text(), "")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(window.renderer.snapshot(0)["visible_lines"], [])
        QTest.keyClicks(editor, "hello there")
        self.assertFalse(window.playing)
        self.assertEqual(window.renderer.snapshot(0)["visible_lines"], [])
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(window.renderer.snapshot(0)["visible_lines"][-1]["text"], "我: hello there")
        self.assertEqual(editor.text(), "")
        self.assertTrue(editor.hasFocus())

    def test_ime_preedit_and_modified_enter_do_not_send(self):
        window = self.window()
        window.show()
        editor = window.canvas.editor
        editor.setFocus()
        self.app.processEvents()
        editor.setText("先")
        self.app.sendEvent(editor, QInputMethodEvent("deng", []))
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(window.renderer.snapshot(0)["visible_lines"], [])
        self.assertEqual(editor.text(), "先")
        commit = QInputMethodEvent()
        commit.setCommitString("等一下")
        self.app.sendEvent(editor, commit)
        for modifier in (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier):
            QTest.keyClick(editor, Qt.Key.Key_Return, modifier)
        self.assertEqual(window.renderer.snapshot(0)["visible_lines"], [])
        self.assertEqual(editor.text(), "先等一下")
        QTest.keyClick(editor, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        self.assertEqual(window.renderer.snapshot(0)["visible_lines"][-1]["text"], "我: 先等一下")
        self.assertEqual(editor.text(), "")

    def test_paused_replies_are_ordered_with_script_and_follow_seeks(self):
        window = self.window()
        window.seek(3.5)
        editor = window.canvas.editor
        original = window.script.messages
        def history():
            return [row["text"] for row in window.renderer.snapshot(window.seconds)["visible_lines"]]
        before = history()
        for value in ("到啦", "OK", "OK"):
            editor.setText(value)
            window.canvas.send.click()
        self.assertEqual(history(), before + ["我: 到啦", "我: OK", "我: OK"])
        window.seek(2)
        self.assertEqual(history(), before[:1])
        editor.setText("更早")
        window.canvas.send.click()
        window.seek(6)
        self.assertEqual(history(), [original[0].text, "我: 更早", original[1].text,
                                     "我: 到啦", "我: OK", "我: OK", original[2].text])
        self.assertEqual(window.script.messages, original)
        window.restart()
        window.seek(6)
        self.assertEqual(history(), [msg.text for msg in original[:3]])

    def test_live_replies_wrap_scroll_and_stay_out_of_export(self):
        window = self.window()
        window.seek(18)
        window.toggle_play()
        text = "右边集合，等我过来。" * 7
        window.canvas.editor.setText(text)
        QTest.keyClick(window.canvas.editor, Qt.Key.Key_Return)
        self.assertTrue(window.playing)
        rows = window.renderer.snapshot(window.seconds)["visible_lines"]
        self.assertEqual(len(rows), window.style.rows)
        mine = [r for r in rows if r["message_id"] == rows[-1]["message_id"]]
        self.assertGreater(len(mine), 1)
        self.assertEqual("".join(r["text"] for r in mine), "我: " + text)
        self.assertNotIn(text, str(SceneRenderer(window.script).snapshot(window.seconds)))
        window.seek(53)
        self.assertNotIn(text, str(window.renderer.snapshot(53)))
        window.set_script(self.script_path())
        self.assertNotIn(text, str(window.renderer.snapshot(18)))

    def test_input_follows_left_center_panel_on_resize_fullscreen_and_style_changes(self):
        window = self.window()
        window.resize(1024, 625)
        window.show()
        canvas = window.canvas
        for change in (lambda: window.resize(1360, 860), window.toggle_fullscreen,
                       lambda: window.rows.setValue(12), lambda: window.font_size.setValue(28),
                       window.leave_fullscreen, lambda: window.resize(912, 585)):
            change()
            self.app.processEvents()
            panel = window.style.panel_for(canvas.scene_rect()).toRect()
            self.assertAlmostEqual(panel.center().y(), canvas.rect().center().y(), delta=1)
            self.assertLess(panel.left(), canvas.width() * .05)
            self.assertEqual(canvas.editor.x(), panel.left())
            self.assertGreater(canvas.editor.y(), panel.bottom())
            self.assertTrue(canvas.editor.isVisible())
            self.assertTrue(canvas.rect().contains(canvas.editor.geometry()))
            self.assertTrue(canvas.rect().contains(canvas.send.geometry()))

    def test_source_does_not_offer_capture_or_translation_flags(self):
        result = subprocess.run([sys.executable, str(ROOT/"tools/chat_simulator.py"), "--help"],
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        for flag in ("--panel-ocr", "--java-url", "--ocr-languages", "--model", "--session", "--jsonl"):
            self.assertNotIn(flag, result.stdout)

    def test_default_game_proportions_and_visual_line_eviction_after_wrapping(self):
        messages = [ChatMessage(f"m{index}", index, f"消息 {index}") for index in range(8)]
        long_text = "这是跨语言聊天折行测试，请在第二个蓝色箱子前等我。" * 2
        messages.append(ChatMessage("long", 8, long_text))
        script = ChatScript(tuple(messages), 12, "Wrapping")
        defaults = SceneRenderer(script).snapshot(7)
        self.assertEqual(defaults["reference_size"], [1920, 1080])
        self.assertEqual(defaults["font_px"], 20)
        self.assertEqual(defaults["rows_limit"], 8)
        self.assertEqual(defaults["chat_rect"][2], 620)
        self.assertLess(defaults["chat_rect"][3], 1080 / 4)

        renderer = SceneRenderer(script, ChatStyle(panel_width=300))
        before, after = renderer.snapshot(7), renderer.snapshot(8)
        self.assertEqual(len(before["visible_lines"]), 8)
        self.assertEqual(before["visible_lines"][0]["message_id"], "m0")
        self.assertEqual(len(after["visible_lines"]), 8)
        self.assertNotIn("m0", [line["message_id"] for line in after["visible_lines"]])
        long_lines = [line for line in after["visible_lines"] if line["message_id"] == "long"]
        self.assertGreater(len(long_lines), 1)
        self.assertLess(len({line["message_id"] for line in after["visible_lines"]}), 8)
        self.assertEqual("".join(line["text"] for line in long_lines), long_text)

    def test_one_message_longer_than_panel_keeps_last_visual_lines(self):
        text = "한글日本語中文折行測試" * 30
        renderer = SceneRenderer(self.script(text), ChatStyle(panel_width=300))
        lines = renderer.snapshot(0)["visible_lines"]
        self.assertEqual(len(lines), 8)
        self.assertEqual({line["message_id"] for line in lines}, {"first"})
        visible_text = "".join(line["text"] for line in lines)
        self.assertLess(len(visible_text), len(text))
        self.assertTrue(text.endswith(visible_text))
        self.assertTrue(all(line["original_text"] == text for line in lines))

    def test_repeated_ok_preserves_both_message_ids_and_backwards_seek(self):
        script = ChatScript((ChatMessage("ok-1", 1, "OK"), ChatMessage("ok-2", 2, "OK")), 5, "Repeated")
        renderer = SceneRenderer(script)
        earlier = renderer.snapshot(1)
        original_image = image_bgr(renderer.render(None, 1))
        later = renderer.snapshot(2)
        self.assertEqual([line["text"] for line in later["visible_lines"]], ["OK", "OK"])
        self.assertEqual([line["message_id"] for line in later["visible_lines"]], ["ok-1", "ok-2"])
        self.assertEqual(renderer.snapshot(1), earlier)
        self.assertTrue(np.array_equal(image_bgr(renderer.render(None, 1)), original_image))
        self.assertEqual(renderer.snapshot(0)["visible_lines"], [])

    def test_chinese_japanese_korean_text_paints_only_inside_chat_panel(self):
        texts = ("小明: 大家在北门集合。", "ユキ: ここで待っています。", "민수: 지금 북문으로 가요.")
        script = ChatScript(tuple(ChatMessage(f"lang-{index}", 1, text) for index, text in enumerate(texts)),
                            3, "Native scripts")
        renderer = SceneRenderer(script)
        before = image_bgr(renderer.render(None, 0))
        after = image_bgr(renderer.render(None, 1))
        snapshot = renderer.snapshot(1)
        self.assertEqual([line["text"] for line in snapshot["visible_lines"]], list(texts))
        changed = np.any(before != after, axis=2)
        self.assertGreater(np.count_nonzero(changed), 500)
        x, y, width, height = map(int, snapshot["chat_rect"])
        changed[y:y+height, x:x+width] = False
        self.assertFalse(np.any(changed), "timed messages must not change pixels outside the chat panel")

    def test_local_video_decodes_real_frames_caches_one_and_loops(self):
        with self.decoded_video(self.video_path()) as video:
            self.assertEqual(video.frames, 4)
            self.assertAlmostEqual(video.duration, 1)
            red = video.frame_at(0)
            self.assertIs(video.frame_at(0.1), red)
            self.assertGreater(red.pixelColor(100, 100).red(), 200)
            green = video.frame_at(0.25)
            self.assertGreater(green.pixelColor(100, 100).green(), 200)
            self.assertGreater(video.frame_at(0.5).pixelColor(100, 100).blue(), 200)
            self.assertGreater(video.frame_at(1.25).pixelColor(100, 100).green(), 200)
            self.assertGreater(video.frame_at(1).pixelColor(100, 100).red(), 200)
        self.assertTrue(video.closed)
        self.assertFalse(video.capture.isOpened())
        video.close()  # Repeated cleanup is safe.
        with self.assertRaisesRegex(RuntimeError, "closed"):
            video.frame_at(0)

    def test_default_window_loads_builtins_without_playing_or_showing(self):
        window = self.window()
        self.assertFalse(window.isVisible())
        self.assertFalse(window.playing)
        self.assertFalse(window.timer.isActive())
        self.assertEqual(window.background_path, (sample_directory()/"background.mp4").resolve())
        self.assertEqual(window.script_path, (sample_directory()/"chat_zh_ja_ko.json").resolve())
        self.assertEqual(len(window.script.messages), 20)
        self.assertEqual(window.style.rows, 8)
        window.close()
        self.assertTrue(window.video.closed)
        self.assertFalse(window.timer.isActive())

    def test_play_pause_seek_script_change_and_close_release_resources(self):
        window = self.window(self.video_path(), self.script_path(seconds=3))
        with patch("chat_capture.simulator_app.monotonic", side_effect=[100.0, 100.4]):
            window.toggle_play()
            self.assertTrue(window.timer.isActive())
            window.tick()
        self.assertAlmostEqual(window.seconds, 0.4)
        window.pause()
        self.assertFalse(window.playing)
        self.assertFalse(window.timer.isActive())
        window.seek(2)
        self.assertEqual(window.seconds, 2)
        self.assertEqual(window.progress.value(), 2000)
        window.seek(0)
        self.assertEqual(window.canvas.seconds, 0)

        old_video, old_renderer = window.video, window.renderer
        new_script = self.script_path("replacement.json", text="ユキ: 了解。", seconds=2)
        window.set_script(new_script)
        self.assertIs(window.video, old_video)
        self.assertFalse(old_video.closed)
        self.assertIsNot(window.renderer, old_renderer)
        self.assertEqual(window.script.messages[0].text, "ユキ: 了解。")
        self.assertEqual(window.seconds, 0)
        window.toggle_play()
        window.close()
        self.assertFalse(window.playing)
        self.assertFalse(window.timer.isActive())
        self.assertTrue(old_video.closed)
        self.assertFalse(old_video.capture.isOpened())

    def test_replacing_background_closes_old_decoder_and_bad_source_keeps_current(self):
        window = self.window(self.video_path(), self.script_path())
        old_video = window.video
        replacement = self.video_path("replacement.mp4")
        window.set_background(replacement)
        self.assertTrue(old_video.closed)
        self.assertFalse(old_video.capture.isOpened())
        self.assertEqual(window.background_path, replacement.resolve())
        current = window.video
        with self.assertRaises(ValueError):
            window.set_background(self.directory/"missing.mp4")
        self.assertIs(window.video, current)
        self.assertFalse(current.closed)

    def test_export_produces_real_five_frame_mp4_and_literal_truth(self):
        script = ChatScript((ChatMessage("zh", 0, "小明: 集合。"),
                             ChatMessage("ja", 0.2, "ユキ: はい。"),
                             ChatMessage("ko", 0.4, "민수: 네.")), 1, "One second test")
        output = self.directory/"export.mp4"
        report = export_video(self.video_path(), script, output, fps=5)
        self.assertEqual(report["frames"], 5)
        self.assertEqual(report["duration_seconds"], 1)
        capture = cv2.VideoCapture(str(output))
        try:
            self.assertTrue(capture.isOpened())
            self.assertEqual(int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 5)
            self.assertEqual((int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
                              int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))), (1920, 1080))
            count = 0
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                self.assertEqual(frame.shape[:2], (1080, 1920))
                count += 1
            self.assertEqual(count, 5)
        finally:
            capture.release()
        raw = Path(report["annotations"]).read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        truth = json.loads(raw.decode("utf-8"))
        self.assertEqual(truth["frames"], 5)
        self.assertEqual(truth["size"], [1920, 1080])
        self.assertEqual([(item["id"], item["text"]) for item in truth["messages"]],
                         [(item.id, item.text) for item in script.messages])
        self.assertEqual([line["message_id"] for line in truth["snapshots"][-1]["visible_lines"]],
                         ["zh", "ja", "ko"])

    def test_export_cancellation_removes_partial_video_and_publishes_nothing(self):
        background = self.video_path()
        before = set(self.directory.iterdir())
        output = self.directory/"cancelled.mp4"
        updates = []

        def cancel(current, total):
            updates.append((current, total))
            return False

        with self.assertRaises(InterruptedError):
            export_video(background, self.script(), output, fps=5, progress=cancel)
        self.assertEqual(updates, [(1, 5)])
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".mp4.timeline.json").exists())
        self.assertEqual(set(self.directory.iterdir()), before)

    def test_export_refuses_overwriting_video_or_truth_file(self):
        output = self.directory/"existing.mp4"
        output.write_bytes(b"keep this original")
        with self.assertRaises(FileExistsError):
            export_video("unused-background.mp4", self.script(), output, fps=5)
        self.assertEqual(output.read_bytes(), b"keep this original")
        output.unlink()
        truth = output.with_suffix(".mp4.timeline.json")
        truth.write_text("keep this truth", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            export_video("unused-background.mp4", self.script(), output, fps=5)
        self.assertFalse(output.exists())
        self.assertEqual(truth.read_text(encoding="utf-8"), "keep this truth")


if __name__ == "__main__":
    unittest.main()
