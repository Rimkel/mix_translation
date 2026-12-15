"""Opt-in selection test. No default setting, keyboard hook or simulated input."""
import ctypes as ct
from datetime import datetime, timezone
import json
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel

import manage
import tsf


def select_profile():
    with tsf._api() as api:
        if not api.user_enabled():
            return {"skipped": "Please enable the installed profile first"}
        current = tsf._Profile()
        tsf._check(tsf._call(api.profiles, 10, ct.pointer(tsf._Guid.parse(tsf.KEYBOARD)),
                             ct.pointer(current)), "GetActiveProfile")
        # Only the explicit Switch command changes the current input language.
        # Do not set the default or write the user's enabled keyboard list.
        if current.langid != tsf.LANGID:
            with tsf._create(tsf._system_dll("ole32.dll"), *tsf._LANGUAGE) as lang:
                tsf._check(tsf._call(lang, 14, tsf._WORD(tsf.LANGID)), "ChangeCurrentLanguage")
        # TF_IPPMF_FORSESSION, without TF_IPPMF_ENABLEPROFILE.
        hr = tsf._call(api.profiles, 3, tsf._DWORD(1), tsf._WORD(tsf.LANGID),
                       api.clsid, api.profile, tsf._PTR(), tsf._DWORD(0x20000000))
        return {"previous_language": current.langid, "activate_hr": hr,
                "local_active": tsf._status(api)["active"]}


def main():
    if ct.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Use a normal PowerShell window to start or switch Mix.")
    manage.machine.check_owner()
    state = manage.fresh_status()
    if not (state["enabled"] and state["user_enabled"] and state["keyboard"]) or state["foreign_profiles"]:
        raise RuntimeError("Verify the installed profile first")
    manage.start()
    app = QApplication([])
    label = QLabel("正在检查当前桌面能否选择翻译拼音…")
    label.setWindowTitle(tsf.NAME)
    label.setStyleSheet("font-size:16px; padding:24px;")
    label.setMinimumWidth(440)
    result = dict(at=datetime.now(timezone.utc).isoformat(), enabled_before=state["enabled"])

    def check():
        other = manage.fresh_status()
        result.update(other_enabled=other["enabled"], other_active=other["active"])
        if other["enabled"] and other["active"]:
            label.setText("已选中翻译拼音。请在记事本正文输入 nihao，空格选词。")
        elif result.get("skipped"):
            label.setText(result["skipped"])
        else:
            label.setText("其他进程尚未选中。请检查 Win + 空格列表。")
        QTimer.singleShot(2000, label.close)

    def attempt():
        if not label.isActiveWindow():
            result.update(skipped="Window not active")
        else:
            try:
                result.update(select_profile())
            except OSError as err:
                result.update(skipped=str(err))
        QTimer.singleShot(1200, check)

    label.show()
    QTimer.singleShot(700, attempt)
    QTimer.singleShot(18000, app.quit)
    app.exec()
    print(json.dumps(result, indent=2))
    return 0 if result.get("other_active") and result.get("other_enabled") else 2


if __name__ == "__main__":
    raise SystemExit(main())
