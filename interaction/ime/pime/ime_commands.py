"""ASCII commands local to one opted-in sentence. No editor or Rime I/O."""
from queue import Queue, Full
from threading import Event, Thread

from .mix_control import LANGUAGES


ALIASES = {
    "en": "en", "eng": "en", "1": "en",
    "ja": "ja", "jan": "ja", "jpn": "ja", "jp": "ja", "2": "ja",
    "ko": "ko", "kor": "ko", "kr": "ko", "3": "ko",
}
CHOICES = "1 英语 en · 2 日语 ja · 3 韩语 ko"


def feed(text, code, char):
    """Consume exactly one private key and return (action, value)."""
    if code == 27:
        return "cancel", ""
    if code == 8:
        return ("input", text[:-1]) if len(text) > 1 else ("cancel", "")
    if code == 32:
        if text == "/settings":
            return "settings", ""
        if text in ("/u", "/u "):
            return "input", "/u "
        if text.startswith("/u "):
            alias = text[3:]
            if alias in ALIASES:
                return "language", ALIASES[alias]
            if alias in ("auto", "quick"):
                return alias, ""
        return "unknown", ""
    if text == "/" and char == "/":
        return "literal", "/"
    if text == "/u " and char in ("1", "2", "3"):
        return "language", ALIASES[char]
    if char and char.isascii() and (char.isalpha() or char.isdigit() or char == "/") and len(text) < 25:
        return "input", text + char.lower()
    # Never execute a previously valid prefix after an unsupported keystroke.
    return "invalid", text[:25] + "?"


# Save in key order, including when two client contexts change the preference.
_actions = Queue(maxsize=8)
_worker = None


def _toast(message, editor, stopped):
    try:
        from .focus import current_target
        from .preview_window import show_preview
        def active():
            return not stopped.is_set() and current_target() == editor
        if active():
            show_preview(message, editor, stopped, active, lambda: None, 4)
    except Exception:
        pass  # A notice never grants authority to confirm a translation.


def _dispatch():
    from .mix_control import open_settings, save_language
    while True:
        code, editor, stopped = _actions.get()
        try:
            if code is None:
                open_settings()
                continue
            state = save_language(code)
            if state.get("target") != code:
                raise RuntimeError()
            message = "已保存默认快译语言 · " + LANGUAGES[code]
        except Exception:
            message = ("无法打开设置，请从开始菜单打开 Mix" if code is None else
                       "本句使用" + LANGUAGES[code] + "，默认语言未保存，请检查桌面管理器")
        finally:
            _actions.task_done()
        if not stopped.is_set():
            try:
                Thread(target=_toast, args=(message, editor, stopped), daemon=True).start()
            except (RuntimeError, OSError):
                pass


def send(code, editor):
    """Enqueue a preference or settings action from the serial PIME RPC loop."""
    global _worker
    if not _worker or not _worker.is_alive():
        _worker = Thread(target=_dispatch, daemon=True, name="MixSettings")
        _worker.start()
    stopped = Event()
    try:
        _actions.put_nowait((code, editor, stopped))
    except Full:
        raise RuntimeError("设置繁忙，请稍后重试") from None
    return stopped
