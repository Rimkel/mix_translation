"""Local, single-threaded E2 draft. Each IME input context owns its own buffer.

Pass only confirmed Rime segments to append(), never the raw spelling. The
caller checks focus and composition before translate()/confirm() and calls
invalidate() on focus loss. Nothing here has access to an editor or a network.
"""
from hashlib import sha256
from math import isfinite
from time import monotonic
from typing import Callable, NamedTuple, Optional
from unicodedata import category


FIXED_TRANSLATION = "Let's play together after dinner."
PREVIEW_SECONDS = 30.0


def _validate(text: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty_or_invalid_text")
    if any(category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in text):
        raise ValueError("control_or_line_break")


class _Proposal(NamedTuple):
    version: int
    digest: str
    deadline: float
    translation: str


class DraftBuffer:
    """Keep selected text local until an explicit, one-shot confirmation."""

    def __init__(self, *, clock: Callable[[], float] = monotonic, timeout: float = PREVIEW_SECONDS):
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("invalid_preview_timeout")
        self._clock = clock
        self._timeout = timeout
        self._text = ""
        self._version = 0
        self._proposal: Optional[_Proposal] = None

    @property
    def text(self) -> str:
        return self._text

    @property
    def version(self) -> int:
        return self._version

    @property
    def original_text_sha256(self) -> str:
        return sha256(self._text.encode("utf-8")).hexdigest()

    @property
    def preview(self) -> Optional[str]:
        proposal = self._proposal
        if proposal is None:
            return None
        if (self._clock() >= proposal.deadline or self._version != proposal.version
                or self.original_text_sha256 != proposal.digest):
            self.invalidate()
            return None
        return proposal.translation

    @property
    def pending(self) -> bool:
        return self.preview is not None

    def invalidate(self) -> None:
        """Revoke the preview without discarding the user's selected words."""
        self._proposal = None

    def append(self, text: str) -> None:
        # Even a rejected edit revokes permission to submit a previous preview.
        self.invalidate()
        _validate(text)
        self._text += text
        self._version += 1

    def backspace(self) -> None:
        self.invalidate()
        if self._text:
            self._text = self._text[:-1]
            self._version += 1

    def clear(self) -> None:
        self.invalidate()
        self._text = ""
        self._version += 1

    def translate(self) -> str:
        """Offline fixture for the portable E2 sample only."""
        return self.accept_preview(FIXED_TRANSLATION, version=self.version, digest=self.original_text_sha256)

    def accept_preview(self, translation: str, *, version: int, digest: str) -> str:
        """Bind a validated backend response to exactly one unchanged draft."""
        self.invalidate()
        _validate(self._text)
        _validate(translation)
        if version != self.version or digest != self.original_text_sha256:
            raise ValueError("draft_changed")
        self._proposal = _Proposal(version, digest, self._clock() + self._timeout, translation)
        return self._proposal.translation

    def confirm(self) -> str:
        """Consume one valid preview and return the only text to commit."""
        translation = self.preview
        if translation is None:
            raise ValueError("no_valid_preview")
        self.clear()
        return translation
