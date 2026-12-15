# B：延迟与过期结果的桌面验证

2026-10-31，Asia/Shanghai 04:14–04:19；Windows 11 build 22631，Python 3.13.2，PySide6 6.10.2。使用 computer-use 技能实际点击、切换自建窗口并按全局热键；没有 mock 前台窗口检查、输入活动或 RegisterHotKey。四个场景各自启动独立宿主和日志文件，测试结束后关闭宿主并释放热键。

**四项通过：取消后的旧 ready 均实际交付，均未获得写入权限；发送计数始终为 0。** 最终完整回归为 **98 passed in 0.44s**，相对上一轮新增 21 项。

## 实际结果

下表时间相对每个旧请求导出时刻；精确关联字段与时间见 [B_RESULTS.json](B_RESULTS.json)。入站事件的外层 created_at 是生成时间；判断到达先后使用本地 trace 的接收时间，未将生成时间误当成交付时间。

| 场景 | 实际操作与响应顺序 | 最终草稿与结果 |
| --- | --- | --- |
| 等待期间切窗 | 延迟 30 秒。请求后切到另一个顶层窗口“B切窗测试窗口 · 无输入授权”，4.164 秒时因 configured_host_input_not_focused 取消。返回宿主输入新草稿；旧 ready 在 30.005 秒到达并被忽略。 | `NEW_SWITCH_DRAFT`。旧结果未替换；发送 0。 |
| 重复热键 | 延迟 20 秒。在原输入框连续按两次完整释放的 Ctrl+Alt+F8，相隔约 3.24 秒；旧请求立即以 superseded_by_hotkey 取消。旧 ready 先到，此时版本 2 仍在等待，按 request_id_mismatch 忽略；随后只应用版本 2。 | `REPEAT_v2`。版本 1 从未 applied，新请求没有被旧结果取消；发送 0。 |
| 超时 | 超时 5 秒、响应延迟 25 秒。保持输入焦点，5.004 秒时 cancelled/timeout。随后输入新草稿；旧 ready 在 25.002 秒实际到达并被忽略。 | `NEW_TIMEOUT_DRAFT`。未删除、回滚或覆盖新输入；发送 0。 |
| 乱序响应 | 第一次请求延迟 40 秒，约 2.72 秒后再按热键产生第二次请求，后者延迟 20 秒。版本 2 先到并 applied 为 `ORDER_v2`；随后将草稿改为新内容。版本 1 在 40.013 秒到达，此时新草稿已经存在，被忽略。 | `NEW_ORDER_DRAFT`。旧版本没有覆盖新译文后的继续编辑；发送 0。 |

切窗使用两个真实 HWND，宿主 HWND `16649338`，辅助窗口 HWND `28904354`。辅助窗口未绑定 InputAdapter；此次切窗测试没有对记事本、游戏或其他用户应用执行写入。新版草稿在旧 ready 到达之前就存在，验证器明确检查这一条件，不能在旧响应到达后补输文本来获得通过结果。

## 原始证据

每个 `events.jsonl` 均为公共协议的出站请求与实际结果；每个 `trace.jsonl` 是独立的本地诊断格式，不写入 contracts，也不发送给后端。

| 场景 | 公共出站事件 | 本地接收与草稿快照 |
| --- | --- | --- |
| 切窗 | [b-switch.events.jsonl](b-switch.events.jsonl) | [b-switch.trace.jsonl](b-switch.trace.jsonl) |
| 重复热键 | [b-repeat.events.jsonl](b-repeat.events.jsonl) | [b-repeat.trace.jsonl](b-repeat.trace.jsonl) |
| 超时 | [b-timeout.events.jsonl](b-timeout.events.jsonl) | [b-timeout.trace.jsonl](b-timeout.trace.jsonl) |
| 乱序 | [b-out_of_order.events.jsonl](b-out_of_order.events.jsonl) | [b-out_of_order.trace.jsonl](b-out_of_order.trace.jsonl) |

关键请求关联：

- 切窗：`16b6518d-d17f-43d7-846e-50c60fee3fd0`。
- 重复热键：旧 `51761490-6676-4ad9-a630-0a84f719f309`，新 `4220f8ea-7811-4dd1-8fb8-79ead86d171e`。
- 超时：`dbaf9a65-3320-4eda-b340-dcf2499ba8b4`。
- 乱序：旧 `6117b17f-5b81-4759-b064-46e577c29f82`，新 `a85a967f-8d29-4d57-a188-3315c4de9cf4`；ready 交付顺序为新、旧。

## 本轮实现与回归

原 delay 模式取消时会删除排队响应，不能证明本地能挡住真正晚到的响应。本轮增加显式 `--retain-cancelled`，保留取消后的交付；默认行为保持不变。Mock 固定译文支持 `{draft_version}` 和 `{original_text}` 标记，区分各个响应。

`--trace` 可选记录入站回调、本地忽略决定、实际结果以及变化时的草稿、焦点、前台 HWND、活动计数和发送计数。它只提供诊断，不参与写入授权；日志异常不会使提案获得资格。不启用参数就不写这份诊断日志。日志含原始草稿，真实资料测试时应自行选择本地保存位置。

新增 11 项 Controller+MockBackend 联合回归，均确认旧响应的回调实际执行后仍不能写入，覆盖切窗返回、新请求等待、重复热键释放前撤销、截止时刻、超时后的新请求、乱序后继续编辑、IME 和编辑撤销。新增 10 项证据验证器测试，包括没有真正晚到、发送非零、最终文本错误、忽略时改稿、伪乱序、缺失序列、旧请求 applied 和旧响应后才编辑等负例。

复现入口和逐项手动步骤见 [README](../README.md) 的“B：四项桌面复现与证据验证”。例如从 interaction 目录运行：

```powershell
.\verification\run_b.ps1 -Scenario out_of_order
```

离线复核本次四份证据，无桌面动作：

```powershell
.\.venv\Scripts\python.exe verification\verify_b_trace.py verification\b-switch.trace.jsonl --scenario switch --expected-final NEW_SWITCH_DRAFT
.\.venv\Scripts\python.exe verification\verify_b_trace.py verification\b-repeat.trace.jsonl --scenario repeat --expected-final REPEAT_v2
.\.venv\Scripts\python.exe verification\verify_b_trace.py verification\b-timeout.trace.jsonl --scenario timeout --expected-final NEW_TIMEOUT_DRAFT
.\.venv\Scripts\python.exe verification\verify_b_trace.py verification\b-out_of_order.trace.jsonl --scenario out_of_order --expected-final NEW_ORDER_DRAFT
```

四条均返回 0 和 passed=true。验证器要求旧 ready 确实在取消后到达、紧随的忽略决定未改变草稿、旧 ID 从未 applied、最终文本精确匹配和发送计数始终为零；重复与乱序还要求两个递增版本及新请求恰好应用一次。

本轮改动均在 interaction 内；没有修改公共协议、capture、Java 核心或根目录构建。B 的上述普通桌面验证已完成；不将这组受控宿主结果外推到游戏、外部 UI Automation/复制粘贴适配、真实输入法兼容性或独占全屏场景。
