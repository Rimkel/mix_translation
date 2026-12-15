"""Explicitly bound UI Automation input, without simulated keys or clipboard reads.

Only a fresh, same-session capability probe enables ValuePattern writes. A
TextPattern-only document remains readable but cannot be automatically replaced.
External providers do not expose compare-and-swap: the final re-read/SetValue
interval is a documented race, never a claim of all-editor or game support.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import ntpath
import os
from pathlib import Path
import re
import sys
from typing import Callable, Protocol, Sequence

from .core import Snapshot, UnsafeInput, single_line
from .win32 import foreground_window, window_identity


def normalized_process_path(value: str) -> str:
    """Exact, case-insensitive Windows path comparison; no basename/glob match."""
    return ntpath.normcase(ntpath.normpath(value))


def supported_app_family(path: str) -> bool:
    """Bounded pilot scope; a custom allowlist cannot turn games into profiles.

    Store package paths must still be explicitly selected in the constructor.
    This path gate is not a claim that arbitrary Notepad versions are verified.
    """
    normalized = normalized_process_path(path)
    windows = os.environ.get("WINDIR", r"C:\Windows")
    classic = {normalized_process_path(ntpath.join(windows, folder, "notepad.exe"))
               for folder in ("System32", "SysWOW64")}
    if normalized in classic:
        return True
    fixture = normalized_process_path(str(Path(__file__).resolve().parents[2] /
                                          "verification" / "d" / "UIAPlainEditor.exe"))
    if normalized == fixture:
        return True
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    store = normalized_process_path(ntpath.join(program_files, "WindowsApps"))
    package_path = re.escape(store) + (
        r"\\microsoft\.windowsnotepad_\d+(?:\.\d+){3}_(?:x64|x86|arm64|neutral)__8wekyb3d8bbwe"
        r"\\notepad\\notepad\.exe"
    )
    return bool(re.fullmatch(package_path, normalized))


@dataclass(frozen=True)
class UiaBinding:
    hwnd: int
    pid: int
    process_path: str
    runtime_id: tuple[int, ...]
    control_hwnd: int = 0
    control_name: str = ""
    control_class: str = ""
    can_write: bool = False


@dataclass(frozen=True)
class UiaCapture:
    hwnd: int
    pid: int
    process_path: str
    runtime_id: tuple[int, ...]
    focused_runtime_id: tuple[int, ...]
    window_identity: str
    text: str | None
    foreground_hwnd: int
    control_hwnd: int = 0
    can_read: bool = True
    can_write: bool = False
    enabled: bool = True
    password: bool = False
    readonly: bool = False
    same_integrity: bool = True
    has_focus: bool = True
    read_pattern: str = "ValuePattern"
    composition_idle: bool | None = None


class ActivityMonitor(Protocol):
    def current_epoch(self) -> int: ...
    def composition_known_idle(self, hwnd: int) -> bool: ...


class UiaProvider(Protocol):
    def is_allowed_path(self, path: str) -> bool: ...
    def capture(self, binding: UiaBinding) -> UiaCapture: ...
    def set_value(self, binding: UiaBinding, text: str,
                  prewrite_check: Callable[[UiaCapture], None]) -> None: ...


class UiaInputAdapter:
    """Local authority over one explicitly selected and probed control.

    The monitor must retain user-input and focus history, including edit/undo and
    focus-away/back between polls. A single GetLastInputInfo sample is insufficient.
    ``verified`` is intentionally per adapter instance, not a persisted app profile.
    """
    def __init__(self, provider: UiaProvider, binding: UiaBinding,
                 activity: ActivityMonitor, *, verified: bool = False,
                 copy_text: Callable[[str], None] | None = None):
        self.provider, self.binding, self.activity = provider, binding, activity
        self.verified, self.copy_text = bool(verified), copy_text
        self.last_capture: UiaCapture | None = None
        if not binding.hwnd or not binding.pid or not binding.runtime_id:
            raise UnsafeInput("uia_invalid_explicit_binding")
        if not provider.is_allowed_path(binding.process_path):
            raise UnsafeInput("uia_process_not_explicitly_allowed")

    def _guard(self, capture: UiaCapture):
        binding = self.binding
        if (capture.hwnd != binding.hwnd or capture.pid != binding.pid or
                normalized_process_path(capture.process_path) != normalized_process_path(binding.process_path)):
            raise UnsafeInput("uia_window_or_process_changed")
        if not self.provider.is_allowed_path(capture.process_path):
            raise UnsafeInput("uia_process_not_explicitly_allowed")
        if capture.runtime_id != binding.runtime_id:
            raise UnsafeInput("uia_bound_control_changed")
        if capture.foreground_hwnd != binding.hwnd:
            raise UnsafeInput("uia_foreground_changed")
        if capture.focused_runtime_id != binding.runtime_id or not capture.has_focus:
            raise UnsafeInput("uia_input_focus_changed")
        if binding.control_hwnd and capture.control_hwnd != binding.control_hwnd:
            raise UnsafeInput("uia_native_control_changed")
        if not capture.same_integrity:
            raise UnsafeInput("uia_integrity_mismatch_or_unknown")
        if not capture.enabled or capture.password:
            raise UnsafeInput("uia_disabled_or_password_control")
        if not capture.can_read or not isinstance(capture.text, str):
            raise UnsafeInput("uia_complete_read_unavailable")

    def read(self) -> Snapshot:
        handle = self.binding.control_hwnd or self.binding.hwnd
        if self.activity.composition_known_idle(handle) is not True:
            raise UnsafeInput("uia_ime_composition_active_or_unknown")
        before = self.activity.current_epoch()
        first = self.provider.capture(self.binding)
        self._guard(first)
        second = self.provider.capture(self.binding)
        self._guard(second)
        after = self.activity.current_epoch()
        if (before != after or first.text != second.text or
                first.window_identity != second.window_identity or
                first.read_pattern != second.read_pattern):
            raise UnsafeInput("uia_read_changed_or_incomplete")
        if self.activity.composition_known_idle(handle) is not True:
            raise UnsafeInput("uia_ime_composition_active_or_unknown")
        self.last_capture = second
        return Snapshot(second.text, second.window_identity,
                        "uia:" + ":".join(map(str, second.runtime_id)), after)

    def verify_read(self, expected_text: str | None = None) -> Snapshot:
        """Explicit capability probe; optional known text proves the selected draft."""
        self.verified = False
        snapshot = self.read()
        if expected_text is not None and snapshot.text != expected_text:
            raise UnsafeInput("uia_probe_text_mismatch")
        self.verified = True
        return snapshot

    def replace(self, expected: Snapshot, text: str) -> Snapshot:
        if not self.verified:
            raise UnsafeInput("uia_session_capability_not_verified")
        if not text or not single_line(text) or not single_line(expected.text):
            raise UnsafeInput("uia_empty_multiline_or_control_write_blocked")
        current = self.read()
        if current != expected:
            raise UnsafeInput("uia_prewrite_snapshot_changed")
        capture = self.last_capture
        if not self.binding.can_write or capture is None or not capture.can_write or capture.readonly:
            raise UnsafeInput("uia_valuepattern_write_unavailable_manual_required")
        # UIA has no atomic compare-and-swap. Do not yield or synthesize keys here.
        # The provider additionally repeats foreground/focus/process/capability guards.
        def final_check(latest):
            self._guard(latest)
            if (latest.text != expected.text or latest.window_identity != expected.window or
                    not latest.can_write or latest.readonly or
                    self.activity.current_epoch() != expected.activity or
                    self.activity.composition_known_idle(self.binding.control_hwnd or self.binding.hwnd) is not True):
                raise UnsafeInput("uia_final_prewrite_state_changed")
        self.provider.set_value(self.binding, text, final_check)
        verified = self.read()
        if (verified.text != text or verified.window != expected.window or
                verified.control != expected.control or verified.activity != expected.activity):
            # Do not restore automatically: an intervening user edit may exist.
            raise UnsafeInput("uia_write_verification_or_activity_failed")
        return verified

    def copy(self, text):
        if self.copy_text is None:
            raise UnsafeInput("uia_explicit_copy_callback_unavailable")
        self.copy_text(text)


class _NativeProcessInfo:
    """Read-only process identity and integrity queries, with explicit signatures."""
    def __init__(self):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.security = ctypes.WinDLL("advapi32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                   ctypes.POINTER(wintypes.HANDLE)]
        self.security.OpenProcessToken.restype = wintypes.BOOL
        self.security.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                       wintypes.LPVOID, wintypes.DWORD,
                                                       ctypes.POINTER(wintypes.DWORD)]
        self.security.GetTokenInformation.restype = wintypes.BOOL
        self.security.GetSidSubAuthorityCount.argtypes = [wintypes.LPVOID]
        self.security.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        self.security.GetSidSubAuthority.argtypes = [wintypes.LPVOID, wintypes.DWORD]
        self.security.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

    def inspect(self, pid):
        process = self.kernel.OpenProcess(0x1000, False, pid)
        if not process:
            raise UnsafeInput("uia_process_identity_unavailable")
        token = wintypes.HANDLE()
        try:
            size = wintypes.DWORD(32768)
            image = ctypes.create_unicode_buffer(size.value)
            if not self.kernel.QueryFullProcessImageNameW(process, 0, image, ctypes.byref(size)):
                raise UnsafeInput("uia_process_path_unavailable")
            if not self.security.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
                raise UnsafeInput("uia_process_integrity_unavailable")
            needed = wintypes.DWORD()
            self.security.GetTokenInformation(token, 25, None, 0, ctypes.byref(needed))
            if not needed.value or needed.value > 65536:
                raise UnsafeInput("uia_process_integrity_unavailable")
            information = ctypes.create_string_buffer(needed.value)
            if not self.security.GetTokenInformation(token, 25, information, needed, ctypes.byref(needed)):
                raise UnsafeInput("uia_process_integrity_unavailable")
            # TOKEN_MANDATORY_LABEL begins with SID_AND_ATTRIBUTES, whose first field is PSID.
            sid = ctypes.cast(information, ctypes.POINTER(wintypes.LPVOID)).contents.value
            count = self.security.GetSidSubAuthorityCount(sid)
            if not count or not count[0]:
                raise UnsafeInput("uia_process_integrity_unavailable")
            integrity = self.security.GetSidSubAuthority(sid, count[0] - 1)
            if not integrity:
                raise UnsafeInput("uia_process_integrity_unavailable")
            return image.value, int(integrity[0])
        finally:
            if token:
                self.kernel.CloseHandle(token)
            self.kernel.CloseHandle(process)


class NativeUiaProvider:
    """UIAutomationCore COM access, created and used on one caller thread.

    This provider never activates windows, invokes controls, sends keys, reads
    clipboard contents, or discovers games. It binds only the currently focused
    Edit/Document in an exact allowlisted process path.
    """
    def __init__(self, allowed_process_paths: Sequence[str] | None = None):
        if sys.platform != "win32":
            raise UnsafeInput("uia_windows_required")
        if allowed_process_paths is None:
            windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
            allowed_process_paths = [str(windows / "System32" / "notepad.exe"),
                                     str(windows / "SysWOW64" / "notepad.exe")]
        self.allowed_process_paths = frozenset(normalized_process_path(p) for p in allowed_process_paths)
        if not self.allowed_process_paths or any(not ntpath.isabs(p) or "*" in p or "?" in p for p in self.allowed_process_paths):
            raise ValueError("UIA requires exact absolute process paths, without wildcards")
        if any(not supported_app_family(path) for path in self.allowed_process_paths):
            raise ValueError("uia_unsupported_app_family: only scoped Notepad and verification/d/UIAPlainEditor.exe")
        try:
            import comtypes.client
            module = comtypes.client.GetModule("UIAutomationCore.dll")
            self._uia = module
            coclass = getattr(module, "CUIAutomation8", module.CUIAutomation)
            self.automation = comtypes.client.CreateObject(coclass, interface=module.IUIAutomation)
            # A stalled provider should not use UIA's long default transaction wait.
            if hasattr(module, "IUIAutomation2"):
                timed = self.automation.QueryInterface(module.IUIAutomation2)
                timed.ConnectionTimeout = 500
                timed.TransactionTimeout = 1000
        except ImportError as exc:
            raise UnsafeInput("uia_optional_comtypes_dependency_missing") from exc
        except Exception as exc:
            raise UnsafeInput("uia_com_initialization_failed") from exc
        self._process = _NativeProcessInfo()
        self._own_integrity = self._process.inspect(os.getpid())[1]
        self._elements = {}

    def is_allowed_path(self, path):
        return supported_app_family(path) and normalized_process_path(path) in self.allowed_process_paths

    @staticmethod
    def _key(binding):
        return binding.hwnd, binding.pid, binding.runtime_id

    def _runtime(self, element):
        identity = tuple(int(part) for part in element.GetRuntimeId())
        if not identity:
            raise UnsafeInput("uia_runtime_id_unavailable")
        return identity

    def _pattern(self, element, identifier, interface):
        try:
            unknown = element.GetCurrentPattern(identifier)
            return unknown.QueryInterface(interface) if unknown else None
        except Exception:
            return None

    def _root_hwnd(self, element):
        from .win32 import user32
        walker = self.automation.ControlViewWalker
        current = element
        for _ in range(64):
            if not current:
                break
            hwnd = int(current.CurrentNativeWindowHandle or 0)
            if hwnd:
                return int(user32.GetAncestor(hwnd, 2) or 0)
            current = walker.GetParentElement(current)
        raise UnsafeInput("uia_root_window_unavailable")

    def bind_focused(self, expected_hwnd: int | None = None) -> UiaBinding:
        """Read-only probe of one explicit, currently focused input control."""
        try:
            element = self.automation.GetFocusedElement()
            hwnd = self._root_hwnd(element)
            identity = window_identity(hwnd)
            pid = int(element.CurrentProcessId)
            if (identity is None or identity.process_id != pid or hwnd != foreground_window() or
                    (expected_hwnd is not None and hwnd != expected_hwnd)):
                raise UnsafeInput("uia_focused_window_mismatch")
            image, integrity = self._process.inspect(pid)
            if not self.is_allowed_path(image):
                raise UnsafeInput("uia_process_not_explicitly_allowed")
            if integrity != self._own_integrity:
                raise UnsafeInput("uia_integrity_mismatch_or_unknown")
            if int(element.CurrentControlType) not in (50004, 50030):
                raise UnsafeInput("uia_focused_control_not_edit_or_document")
            if not element.CurrentHasKeyboardFocus or not element.CurrentIsEnabled or element.CurrentIsPassword:
                raise UnsafeInput("uia_focused_control_not_safe")
            value = self._pattern(element, 10002, self._uia.IUIAutomationValuePattern)
            binding = UiaBinding(hwnd, pid, image, self._runtime(element),
                                 int(element.CurrentNativeWindowHandle or 0),
                                 str(element.CurrentName or ""), str(element.CurrentClassName or ""),
                                 value is not None and not bool(value.CurrentIsReadOnly))
            self._elements[self._key(binding)] = element
            return binding
        except UnsafeInput:
            raise
        except Exception as exc:
            raise UnsafeInput("uia_bind_failed_or_control_unavailable") from exc

    def capture(self, binding):
        try:
            element = self._elements.get(self._key(binding))
            if element is None:
                raise UnsafeInput("uia_control_not_bound_in_this_session")
            identity = window_identity(binding.hwnd)
            if identity is None:
                raise UnsafeInput("uia_window_unavailable")
            image, integrity = self._process.inspect(identity.process_id)
            focused = self.automation.GetFocusedElement()
            password = bool(element.CurrentIsPassword)
            value = self._pattern(element, 10002, self._uia.IUIAutomationValuePattern)
            readonly = bool(value.CurrentIsReadOnly) if value is not None else True
            text, read_pattern = None, "unavailable"
            if not password:
                if value is not None:
                    text, read_pattern = value.CurrentValue or "", "ValuePattern"
                else:
                    textual = self._pattern(element, 10014, self._uia.IUIAutomationTextPattern)
                    if textual is not None:
                        text, read_pattern = textual.DocumentRange.GetText(-1) or "", "TextPattern"
            return UiaCapture(binding.hwnd, identity.process_id, image, self._runtime(element),
                              self._runtime(focused), str(identity), text, foreground_window(),
                              int(element.CurrentNativeWindowHandle or 0),
                              text is not None, value is not None and not readonly,
                              bool(element.CurrentIsEnabled), password, readonly,
                              integrity == self._own_integrity, bool(element.CurrentHasKeyboardFocus),
                              read_pattern, self.composition_idle(binding))
        except UnsafeInput:
            raise
        except Exception as exc:
            raise UnsafeInput("uia_current_read_failed_or_control_unavailable") from exc

    def composition_idle(self, binding) -> bool | None:
        """Read TextEditPattern composition evidence for the bound focused input.

        A successful GetActiveComposition with a null range means known idle;
        any range, including an empty one, means composition is active. Missing
        pattern/interface, stale focus or a provider error means unknown. This
        diagnostic alone does not grant write authority or replace input history.
        """
        try:
            element = self._elements.get(self._key(binding))
            interface = getattr(self._uia, "IUIAutomationTextEditPattern", None)
            identity = window_identity(binding.hwnd)
            if (element is None or interface is None or identity is None or
                    identity.process_id != binding.pid or foreground_window() != binding.hwnd):
                return None
            focused = self.automation.GetFocusedElement()
            if (self._runtime(element) != binding.runtime_id or self._runtime(focused) != binding.runtime_id or
                    int(element.CurrentProcessId) != binding.pid or
                    not element.CurrentHasKeyboardFocus or not element.CurrentIsEnabled or element.CurrentIsPassword):
                return None
            pattern = self._pattern(element, 10032, interface)
            if pattern is None:
                return None
            composition_range = pattern.GetActiveComposition()
            return not bool(composition_range)
        except Exception:
            return None

    def set_value(self, binding, text, prewrite_check):
        if not text or not single_line(text):
            raise UnsafeInput("uia_empty_multiline_or_control_write_blocked")
        # Repeat native scope guards immediately before the sole write API.
        current = self.capture(binding)
        if (current.pid != binding.pid or current.foreground_hwnd != binding.hwnd or
                current.runtime_id != binding.runtime_id or current.focused_runtime_id != binding.runtime_id or
                not current.has_focus or not current.enabled or current.password or current.readonly or
                not current.same_integrity or not current.can_write or not binding.can_write or
                normalized_process_path(current.process_path) != normalized_process_path(binding.process_path) or
                not self.is_allowed_path(current.process_path)):
            raise UnsafeInput("uia_native_prewrite_guard_failed")
        try:
            element = self._elements[self._key(binding)]
            pattern = self._pattern(element, 10002, self._uia.IUIAutomationValuePattern)
            if pattern is None or pattern.CurrentIsReadOnly:
                raise UnsafeInput("uia_valuepattern_write_unavailable_manual_required")
            prewrite_check(current)
            pattern.SetValue(text)
        except UnsafeInput:
            raise
        except Exception as exc:
            raise UnsafeInput("uia_setvalue_failed_state_unknown") from exc
