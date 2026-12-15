# 当前环境验证记录

E 阶段已验证记事本的 E1/E2 桥接、E3 原生 RichEdit 输入及 Windows 11 系统切换。普通拼音已移除应用名单，Chrome 和 Edge 各三种输入区域实测完成，Edge 首次输入出现过首字母直接上屏。用户确认 QQ 与 Codex 可以选字。翻译暂存仍限于指定编辑器。完整回归 **412 项通过**。详见 [E 验证记录](E_VALIDATION.md)。

D 阶段已完成本机记事本 UIA 读取/替换/恢复/编辑与切窗保护，以及真实 HTTP 回环传输，完整回归 **261 项通过**。用户尚无业务后端，Java 在线联调待接入。详见 [D 验证记录](D_VALIDATION.md) 与 [兼容性记录](d/COMPATIBILITY.md)。

C 阶段已完成本机普通桌面的焦点、穿透、移动缩放、采集避让、公屏只显示及候选重新请求验证，完整回归 **156 项通过**，详见 [C 验证记录](C_VALIDATION.md)。

后续 B 阶段已补齐四项真实桌面验证和 **98 项**完整回归，详见 [B 验证记录](B_VALIDATION.md)。下面保留上一轮 A 阶段的原始记录与测试数量。

日期：2026-10-31，Asia/Shanghai。桌面操作发生于约 03:55–04:02；原始事件中的 UTC 时间为 2026-10-30 19:55–20:02。操作系统为 Windows 11，build 22631，Python 3.13.2，PySide6 6.10.2，pytest 8.4.2。

## 真实 Windows 桌面

通过 computer-use 技能操作本次创建的聊天测试宿主。只操作样例草稿，没有对用户的其他编辑器或游戏执行输入。以下为实际观察，未使用 mock 替代原生热键注册或前台窗口判断。

| 项目 | 实际结果 |
| --- | --- |
| RegisterHotKey | Ctrl+Alt+F8/F9 注册成功；真实组合键经 WM_HOTKEY 进入释放等待。重复启动造成占用时，明确显示 Windows 1409，未静默启用替代快捷键。 |
| A 固定译文 | `大家好，我们准备好了。` → `Hello, everyone. We are ready.`；状态 applied/replacement_verified_not_sent，发送计数为 0。 |
| 延迟正常交付 | 3 秒延迟后完成相同替换，发送计数仍为 0。 |
| 显式恢复 | 保持草稿焦点，Ctrl+Alt+F9 恢复 `大家好，我们准备好了。`；状态“已显式恢复原文；没有发送”，发送计数为 0。 |
| 等待期间编辑 | 将延迟设为 30 秒，发起版本 3 后输入 x；3.5 秒内取消为 draft_focus_or_activity_changed，保留 `Hello, everyone. We are ready.xx`，未覆盖新增内容，发送计数为 0。 |
| 独立 JSONL 提案 | 以 60 秒 Mock 延迟、120 秒超时启动 inbox。热键导出请求后，独立进程读取请求并生成 `Matched JSONL reply.`；宿主通过 inbox 接收并完成替换，发送计数为 0。替换发生在 Mock 正常响应前。 |

证据：`desktop-events.jsonl` 保存本次实际请求和结果；`live-proposal.jsonl` 是实际联调提案。固定译文请求 `0ceb1ca5-a381-47ac-a1d7-080225e52029`；修复后恢复所对应请求 `3cf53ecd-5e62-402f-b14e-960f47a6dce7`；编辑保护请求 `a90f3f67-d461-4af4-a3be-1ba54dda4852`；JSONL 联调请求 `3a4afc19-1a21-4432-b88b-6570cbf983c0`。恢复是本地显式操作，协议没有 restored outcome，因此不伪装成发送或另一次 applied。

桌面测试发现 Ctrl/Alt 的纯修饰键事件导致恢复误拒绝；已将纯修饰键排除出编辑活动计数，并重新实际验证恢复成功。导航、鼠标点击、文本变化、IME 活动和离开焦点仍使旧写入权限失效。安全审查另补充了释放等待阶段的取消，以及手动复制写入验证；均有回归测试。

## 原生透明与穿透检查

`overlay_probe.py` 在真实桌面创建本模块自己的悬浮窗，仅查询原生标志及窗口命中，不注入输入，也不激活其他应用。原始结果见 `native-overlay.json`，进程退出码 0：

- 默认扩展样式 `0x80800a8`，包含 WS_EX_LAYERED、WS_EX_TRANSPARENT、WS_EX_NOACTIVATE。
- 显示前后 GetForegroundWindow 均为 `267940`，没有抢焦点。
- 悬浮窗 HWND 为 `1251172`；其中心的 WindowFromPoint 返回底层 HWND `29364444`，命中穿过悬浮窗。
- 交互模式样式变为 `0x80088`，取消输入穿透，可以接收鼠标输入。

这是本机普通桌面的原生样式、命中和焦点验证。拖动/缩放、候选输出及模式标志另有真实 Qt 控件的 offscreen 测试；没有把窗口命中检查描述为对所有游戏的端到端鼠标点击验证。

复现原生探针（从 interaction 目录，在普通桌面运行）：

```powershell
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
.\.venv\Scripts\python.exe verification\overlay_probe.py verification\native-overlay-new.json
```

## 自动回归

最终命令（项目根目录）：

```powershell
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
interaction\.venv\Scripts\python.exe -m pytest interaction/tests -q -p no:cacheprovider
```

结果：**77 passed in 0.42s**，无警告。

| 测试组 | 数量 | 验证范围 |
| --- | ---: | --- |
| core | 31 | 取消、过期/乱序/旧请求、错误版本/哈希、焦点离开返回、编辑撤销、超时、空译文、多行、只显示入站事件、写后验证失败不回滚、恢复、显式复制结果、传输异常 |
| Qt host | 13 | 真实 Qt 草稿控件读取/替换/恢复且 send_attempted 为 0，IME preedit、多行 MIME、导航活动、修饰键恢复回归、悬浮窗标志、候选、剪贴板静默失败 |
| Windows safety | 10 | 热键白名单、修饰键高位状态、两次释放采样、释放超时/切窗/重复通知、释放等待取消后迟到定时器不得执行 |
| protocol/backend | 10 | 必需字段、UTF-8 原文哈希、关联字段、模拟失败/歧义/乱序/过期、取消后迟到、无 BOM JSONL |
| JSONL tool | 5 | 原 ID 提案、倒计时后读取最新请求、错误路径/参数与协议拒绝 |
| inbox | 8 | 匹配当前请求实际替换、旧 ID 忽略、尾行完整性、BOM、重复事件、chat 只显示、焦点变化拒绝 |

Qt host 使用 offscreen 平台，关闭测试夹具内的 Windows 前台检查；Windows safety 的释放门使用 mock 系统读数。它们用于覆盖边界，不能替代上面的真实桌面记录。示例 JSONL 分别校验为 1、2 条合法事件。

## 兼容性与范围

阶段 A 已在受控宿主完成；阶段 B 有可运行 Mock、JSONL 文件联调和自动回归入口。透明显示及候选交互已有基础实现。普通外部编辑器、记事本、游戏、UI Automation/复制粘贴输入适配及 HTTP/WebSocket 传输均未启用、未宣称验证完成。真实中文输入法/TSF 多种实现、管理员权限窗口、独占全屏、多屏/DPI 混合场景仍待逐项验证。

自动读取和替换不使用剪贴板，因此没有自动恢复剪贴板造成覆盖的路径；仅显式复制会改变剪贴板。采集区域避让仅对宿主的已知聊天矩形生效，真实 capture 区域接入仍待后续完成。

改动全部位于 interaction 内；未修改 capture、agent-java、contracts 或根目录构建文件。本次开始时未发现适用 AGENTS.md，interaction 为空，contracts/v1 尚不存在。
