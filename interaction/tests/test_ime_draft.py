"""E2 draft authority independent of TSF, Rime and the target application."""
from hashlib import sha256

import pytest

from desktop_interaction.ime_draft import DraftBuffer


def test_confirm_once_after_selecting_words_and_previewing():
    draft = DraftBuffer()
    for word in ("  吃完", "饭", "再", "一起", "玩。 "):
        draft.append(word)
    original = "  吃完饭再一起玩。 "
    assert draft.text == original
    assert draft.original_text_sha256 == sha256(original.encode("utf-8")).hexdigest()
    with pytest.raises(ValueError):
        draft.confirm()
    assert draft.translate() == "Let's play together after dinner."
    assert draft.pending and draft.text == original
    assert draft.confirm() == "Let's play together after dinner."
    assert draft.text == "" and draft.preview is None
    with pytest.raises(ValueError):
        draft.confirm()


def test_edit_and_undo_never_revive_an_old_preview():
    draft = DraftBuffer()
    draft.append("吃饭")
    draft.translate()
    version = draft.version
    draft.append("吗")
    assert not draft.pending
    draft.backspace()
    assert draft.text == "吃饭" and draft.version > version
    with pytest.raises(ValueError):
        draft.confirm()


def test_expiry_keeps_original_and_requires_a_new_preview():
    now = [1.0]
    draft = DraftBuffer(clock=lambda: now[0], timeout=3)
    draft.append("原文")
    draft.translate()
    now[0] = 3.999
    assert draft.pending
    now[0] = 4.0
    with pytest.raises(ValueError):
        draft.confirm()
    assert draft.text == "原文" and draft.preview is None
    draft.translate()
    assert draft.confirm() == "Let's play together after dinner."


def test_focus_revocation_and_clear_are_local_to_one_input_context():
    first, second = DraftBuffer(), DraftBuffer()
    first.append("吃饭")
    first.translate()
    second.append("另一段")
    with pytest.raises(ValueError):
        second.confirm()
    first.invalidate()
    assert first.text == "吃饭"
    with pytest.raises(ValueError):
        first.confirm()
    first.translate()
    first.clear()
    with pytest.raises(ValueError):
        first.confirm()
    assert not first.text and second.text == "另一段"


@pytest.mark.parametrize("invalid", [
    "", " \u3000", None, b"abc", "a\x00b", "a\rb", "a\nb", "a\x85b",
    "\u2028b", "\u2029b", "a\x1cb", "x\ud800",
])
def test_invalid_segments_never_destroy_draft_or_leave_previous_confirmation(invalid):
    draft = DraftBuffer()
    draft.append("保留")
    draft.translate()
    with pytest.raises(ValueError):
        draft.append(invalid)
    assert draft.text == "保留"
    with pytest.raises(ValueError):
        draft.confirm()


def test_correction_can_leave_only_whitespace_but_cannot_translate_it():
    draft = DraftBuffer()
    with pytest.raises(ValueError):
        draft.translate()
    draft.append("  你")
    draft.backspace()
    assert draft.text == "  "
    with pytest.raises(ValueError):
        draft.translate()
    assert not draft.pending
