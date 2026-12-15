"""Local subtitle timelines only; no game, desktop access, or OCR required."""
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import shutil
import unittest
from uuid import uuid4

from chat_capture.simulator_script import (
    ChatMessage, ChatScript, MAX_FILE_BYTES, load_script, visible_at,
)


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples/simulator/chat_zh_ja_ko.json"


class SimulatorScriptTests(unittest.TestCase):
    def setUp(self):
        self.directory = (ROOT / ".tmp" / f"simulator-script-{uuid4().hex}").resolve()
        self.directory.mkdir(parents=True)

    def tearDown(self):
        self.assertEqual(self.directory.parent, (ROOT / ".tmp").resolve())
        shutil.rmtree(self.directory)

    def source(self, name, content, *, bom=False):
        path = self.directory / name
        path.write_text(content, encoding="utf-8-sig" if bom else "utf-8")
        return path

    def json_source(self, value):
        return self.source("chat.json", json.dumps(value, ensure_ascii=False))

    def test_sample_contains_twenty_arrivals_and_distinct_duplicate_messages(self):
        script = load_script(SAMPLE)
        self.assertEqual(len(script.messages), 20)
        self.assertEqual([item.at_seconds for item in script.messages],
                         [1.0 + index * 2.5 for index in range(20)])
        self.assertEqual(script.duration_seconds, 55.0)
        self.assertEqual(len({item.id for item in script.messages}), 20)
        oks = [item for item in script.messages if item.text == "OK"]
        self.assertEqual(len(oks), 2)
        self.assertNotEqual(oks[0].id, oks[1].id)
        texts = "\n".join(item.text for item in script.messages)
        self.assertIn("大家在北门集合", texts)
        self.assertIn("北の門に向かっています", texts)
        self.assertIn("지금 북문으로 가고 있어요", texts)
        self.assertGreater(len(script.messages[16].text), 40)
        self.assertFalse(SAMPLE.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_sample_srt_matches_json_literal_text_and_arrival_times(self):
        script = load_script(SAMPLE)
        srt = load_script(SAMPLE.with_suffix(".srt"))
        self.assertEqual([(item.at_seconds, item.text) for item in script.messages],
                         [(item.at_seconds, item.text) for item in srt.messages])
        self.assertEqual(srt.duration_seconds, script.duration_seconds)

    def test_visible_history_obeys_exact_boundary_and_backwards_seek(self):
        script = load_script(SAMPLE)
        self.assertEqual(visible_at(script, 0.999), ())
        self.assertEqual(visible_at(script, 1), script.messages[:1])
        self.assertEqual(visible_at(script, 3.499), script.messages[:1])
        self.assertEqual(visible_at(script, 3.5), script.messages[:2])
        self.assertEqual(len(visible_at(script, 55)), 20)
        self.assertEqual(visible_at(script, 0), ())
        # Eight visual lines are a renderer limit, not eight message records.
        self.assertEqual(visible_at(script, 100), script.messages)

    def test_equal_timestamp_messages_keep_source_order(self):
        messages = (ChatMessage("first", 1, "OK"), ChatMessage("second", 1, "OK"))
        script = ChatScript(messages, 5, "same timestamp")
        self.assertEqual(visible_at(script, 1), messages)

    def test_json_preserves_literal_multiline_text_and_generates_local_ids(self):
        text = "  ユキ: <b>待っています</b>\n  민수: 지금 가요.  "
        path = self.json_source({"messages": [{"at_seconds": 1, "text": text}]})
        script = load_script(path)
        self.assertEqual(script.messages[0].text, text)
        self.assertEqual(script.messages[0].id, "msg-0001")
        self.assertEqual(script.title, "chat")
        self.assertEqual(script.duration_seconds, 6)

    def test_srt_multiline_message_stays_after_cue_end(self):
        path = self.source("chat.srt", "1\n00:00:01,250 --> 00:00:02,000\n민수: 같이 가요.\n다음 문 앞에서 기다려요.\n\n2\n00:00:05,000 --> 00:00:07,000\nOK\n")
        script = load_script(path)
        self.assertEqual(script.messages[0].at_seconds, 1.25)
        self.assertEqual(script.messages[0].text, "민수: 같이 가요.\n다음 문 앞에서 기다려요.")
        self.assertEqual(visible_at(script, 3), script.messages[:1])
        self.assertEqual(script.duration_seconds, 7)

    def test_srt_dot_milliseconds_and_missing_indexes_are_supported(self):
        path = self.source("chat.srt", "00:00:00.000 --> 00:00:01.500\n小明: 到了。\n\n00:00:01.500 --> 00:00:03.000\nユキ: 了解。\n")
        script = load_script(path)
        self.assertEqual([item.at_seconds for item in script.messages], [0, 1.5])
        self.assertEqual([item.id for item in script.messages], ["msg-0001", "msg-0002"])

    def test_txt_uses_one_second_lead_in_and_skips_blank_lines(self):
        path = self.source("chat.txt", "  小明: 集合。  \n\nユキ: はい。\n \t\n민수: 네.\n")
        script = load_script(path, text_interval=3)
        self.assertEqual([item.at_seconds for item in script.messages], [1, 4, 7])
        self.assertEqual(script.messages[0].text, "  小明: 集合。  ")
        self.assertEqual(script.duration_seconds, 12)

    def test_utf8_bom_is_tolerated_for_each_source_format(self):
        contents = {".json": '{"messages":[{"at_seconds":0,"text":"集合"}]}',
                    ".srt": "1\n00:00:00,000 --> 00:00:02,000\n集合\n",
                    ".txt": "集合\n"}
        for suffix, content in contents.items():
            with self.subTest(suffix=suffix):
                script = load_script(self.source("bom"+suffix, content, bom=True))
                self.assertEqual(script.messages[0].text, "集合")

    def test_non_utf8_encoding_has_actionable_error(self):
        path = self.directory / "chat.txt"
        path.write_bytes("小明: 集合。".encode("gbk"))
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            load_script(path)

    def test_unknown_format_and_oversized_input_are_rejected(self):
        with self.assertRaisesRegex(ValueError, ".json, .srt or .txt"):
            load_script(self.source("chat.csv", "time,text"))
        path = self.directory / "large.txt"
        path.write_bytes(b"A" * (MAX_FILE_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            load_script(path)

    def test_invalid_json_shapes_and_missing_fields_fail(self):
        for value in ([], {}, {"messages": []}, {"messages": "text"},
                      {"messages": ["one"]}, {"messages": [{"text": "missing time"}]},
                      {"messages": [{"at_seconds": 1}]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_script(self.json_source(value))
        with self.assertRaisesRegex(ValueError, "line 1"):
            load_script(self.source("bad.json", "{ nope"))

    def test_nonfinite_negative_bool_and_string_times_are_rejected(self):
        for value in (-1, True, "1", None, float("nan"), float("inf"), 10**400):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ChatMessage("id", value, "text")
        for value in (-1, True, "1", None, float("nan"), float("inf")):
            with self.subTest(duration=value), self.assertRaises(ValueError):
                ChatScript((ChatMessage("id", 0, "text"),), value, "title")

    def test_nonchronological_or_duplicate_ids_fail_instead_of_reordering(self):
        for messages in ([{"id": "one", "at_seconds": 3, "text": "later"},
                          {"id": "two", "at_seconds": 1, "text": "earlier"}],
                         [{"id": "one", "at_seconds": 1, "text": "OK"},
                          {"id": "one", "at_seconds": 2, "text": "OK"}]):
            with self.subTest(messages=messages), self.assertRaises(ValueError):
                load_script(self.json_source({"messages": messages}))

    def test_duration_before_last_message_is_rejected(self):
        path = self.json_source({"duration_seconds": 1,
                                 "messages": [{"at_seconds": 2, "text": "late"}]})
        with self.assertRaisesRegex(ValueError, "last message"):
            load_script(path)

    def test_empty_sources_text_and_ids_are_rejected(self):
        for extension in (".txt", ".srt"):
            with self.subTest(extension=extension), self.assertRaises(ValueError):
                load_script(self.source("empty"+extension, "\n \n"))
        for values in (("", 0, "text"), ("id", 0, " \n "), ("id", 0, 3)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                ChatMessage(*values)

    def test_srt_malformed_times_empty_cues_and_reverse_interval_fail(self):
        contents = ["1\n00:00:01 --> 00:00:02\ntext",
                    "1\n00:60:01,000 --> 01:00:02,000\ntext",
                    "1\n00:00:60,000 --> 00:01:02,000\ntext",
                    "1\n00:00:02,000 --> 00:00:01,000\ntext",
                    "1\n00:00:01,000 --> 00:00:02,000\n\n",
                    "1\n00:00:02,000 --> 00:00:03,000\nsecond\n\n2\n00:00:01,000 --> 00:00:02,000\nfirst"]
        for index, content in enumerate(contents):
            with self.subTest(index=index), self.assertRaises(ValueError):
                load_script(self.source(f"bad-{index}.srt", content))

    def test_txt_interval_and_playback_position_must_be_finite(self):
        path = self.source("chat.txt", "text")
        for interval in (0, -1, True, "2", float("nan"), float("inf")):
            with self.subTest(interval=interval), self.assertRaises(ValueError):
                load_script(path, text_interval=interval)
        script = load_script(path)
        for seconds in (-1, True, "2", float("nan"), float("inf")):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                visible_at(script, seconds)

    def test_records_are_immutable_and_script_owns_message_sequence(self):
        message = ChatMessage("id", 0, "text")
        items = [message]
        script = ChatScript(items, 5, "title")
        items.clear()
        self.assertEqual(script.messages, (message,))
        with self.assertRaises(FrozenInstanceError):
            message.text = "changed"
        with self.assertRaises(FrozenInstanceError):
            script.title = "changed"


if __name__ == "__main__":
    unittest.main()
