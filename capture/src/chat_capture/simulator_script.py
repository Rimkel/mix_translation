"""Local chat simulator timelines; subtitle text remains literal test data.

Messages accumulate after their appearance time. SRT end times describe the
source cue duration, but do not remove a message from the simulated chat history.
The renderer, rather than this module, limits history by wrapped visual lines.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from numbers import Real
from pathlib import Path
import re


MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_MESSAGES = 10_000
MAX_TEXT_CHARACTERS = 10_000
DEFAULT_TEXT_INTERVAL = 2.5
TEXT_FIRST_MESSAGE_SECONDS = 1.0
TAIL_SECONDS = 5.0


def _seconds(value, name: str, *, positive=False) -> float:
    try:
        valid = (not isinstance(value, bool) and isinstance(value, Real)
                 and math.isfinite(value) and value >= 0 and (not positive or value > 0))
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"{name} must be a finite {'positive' if positive else 'nonnegative'} number")
    return float(value)


@dataclass(frozen=True)
class ChatMessage:
    id: str
    at_seconds: float
    text: str

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("message id must be a nonempty string")
        object.__setattr__(self, "at_seconds", _seconds(self.at_seconds, "at_seconds"))
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("message text must be a nonempty string")
        if len(self.text) > MAX_TEXT_CHARACTERS:
            raise ValueError(f"message text exceeds {MAX_TEXT_CHARACTERS} characters")


@dataclass(frozen=True)
class ChatScript:
    messages: tuple[ChatMessage, ...]
    duration_seconds: float
    title: str

    def __post_init__(self):
        if not isinstance(self.messages, (list, tuple)) or not self.messages:
            raise ValueError("script messages must be a nonempty sequence")
        messages = tuple(self.messages)
        if len(messages) > MAX_MESSAGES:
            raise ValueError(f"script exceeds {MAX_MESSAGES} messages")
        ids, previous = set(), -1.0
        for message in messages:
            if not isinstance(message, ChatMessage):
                raise ValueError("script messages must contain ChatMessage objects")
            if message.id in ids:
                raise ValueError(f"duplicate message id: {message.id}")
            if message.at_seconds < previous:
                raise ValueError("message appearance times must be nondecreasing")
            ids.add(message.id)
            previous = message.at_seconds
        duration = _seconds(self.duration_seconds, "duration_seconds")
        if duration < messages[-1].at_seconds:
            raise ValueError("duration_seconds must not precede the last message")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("script title must be a nonempty string")
        object.__setattr__(self, "messages", messages)
        object.__setattr__(self, "duration_seconds", duration)


def _json_script(content: str, title: str) -> ChatScript:
    try:
        value = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid chat JSON at line {exc.lineno}: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise ValueError("chat JSON must be an object with a messages array")
    items = value.get("messages")
    if not isinstance(items, list) or not items:
        raise ValueError("chat JSON messages must be a nonempty array")
    if len(items) > MAX_MESSAGES:
        raise ValueError(f"script exceeds {MAX_MESSAGES} messages")
    messages = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict) or "at_seconds" not in item or "text" not in item:
            raise ValueError(f"message {index} must contain at_seconds and text")
        try:
            messages.append(ChatMessage(item.get("id", f"msg-{index:04}"), item["at_seconds"], item["text"]))
        except ValueError as exc:
            raise ValueError(f"message {index}: {exc}") from exc
    duration = value.get("duration_seconds", messages[-1].at_seconds + TAIL_SECONDS)
    return ChatScript(tuple(messages), duration, value.get("title", title))


_TIMESTAMP = r"(?P<{prefix}hours>\d{{2,}}):(?P<{prefix}minutes>\d{{2}}):(?P<{prefix}seconds>\d{{2}})[,.](?P<{prefix}milliseconds>\d{{3}})"
_TIMING_LINE = re.compile(r"^\s*" + _TIMESTAMP.format(prefix="start_") + r"\s*-->\s*"
                          + _TIMESTAMP.format(prefix="end_") + r"\s*$")


def _cue_time(match, prefix: str) -> float:
    hours = int(match[f"{prefix}hours"])
    minutes = int(match[f"{prefix}minutes"])
    seconds = int(match[f"{prefix}seconds"])
    milliseconds = int(match[f"{prefix}milliseconds"])
    if minutes >= 60 or seconds >= 60:
        raise ValueError("SRT timestamp minutes and seconds must be below 60")
    return _seconds(hours * 3600 + minutes * 60 + seconds + milliseconds / 1000, "SRT timestamp")


def _srt_script(content: str, title: str) -> ChatScript:
    content = content.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    blocks = re.split(r"\n[ \t]*\n", content) if content else []
    messages, duration = [], 0.0
    for index, block in enumerate(blocks, 1):
        lines = block.split("\n")
        if lines and lines[0].strip().isdigit():
            message_id = f"srt-{lines.pop(0).strip()}"
        else:
            message_id = f"msg-{index:04}"
        timing = _TIMING_LINE.fullmatch(lines.pop(0)) if lines else None
        if timing is None:
            raise ValueError(f"SRT cue {index} requires a valid start --> end timing line")
        begin, end = _cue_time(timing, "start_"), _cue_time(timing, "end_")
        if end < begin:
            raise ValueError(f"SRT cue {index} ends before it starts")
        try:
            messages.append(ChatMessage(message_id, begin, "\n".join(lines)))
        except ValueError as exc:
            raise ValueError(f"SRT cue {index}: {exc}") from exc
        duration = max(duration, end)
        if len(messages) > MAX_MESSAGES:
            raise ValueError(f"script exceeds {MAX_MESSAGES} messages")
    return ChatScript(tuple(messages), duration, title)


def _text_script(content: str, title: str, text_interval: float) -> ChatScript:
    interval = _seconds(text_interval, "text_interval", positive=True)
    lines = [line for line in content.splitlines() if line.strip()]
    if len(lines) > MAX_MESSAGES:
        raise ValueError(f"script exceeds {MAX_MESSAGES} messages")
    messages = tuple(ChatMessage(f"txt-{index+1:04}", TEXT_FIRST_MESSAGE_SECONDS + index * interval, line)
                     for index, line in enumerate(lines))
    duration = messages[-1].at_seconds + TAIL_SECONDS if messages else 0.0
    return ChatScript(messages, duration, title)


def load_script(path: str | Path, text_interval: float = DEFAULT_TEXT_INTERVAL) -> ChatScript:
    """Load a local UTF-8 JSON/SRT/TXT file; an input BOM is tolerated.

    TXT: one nonblank line per message, first at 1 second, then text_interval.
    SRT: start timestamps control arrival, not deletion; multiline text is kept.
    JSON: chronological messages require at_seconds/text; missing IDs are local.
    """
    path = Path(path)
    extension = path.suffix.lower()
    if extension not in {".json", ".srt", ".txt"}:
        raise ValueError("chat source must be a .json, .srt or .txt UTF-8 file")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"chat source exceeds {MAX_FILE_BYTES} bytes")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("chat source must be UTF-8; save the file as UTF-8 and retry") from exc
    if extension == ".json":
        return _json_script(content, path.stem)
    if extension == ".srt":
        return _srt_script(content, path.stem)
    return _text_script(content, path.stem, text_interval)


def visible_at(script: ChatScript, seconds: float) -> tuple[ChatMessage, ...]:
    """Return arrived history in source order; seeking backwards is supported."""
    seconds = _seconds(seconds, "playback seconds")
    end = 0
    for message in script.messages:
        if message.at_seconds > seconds:
            break
        end += 1
    return script.messages[:end]
