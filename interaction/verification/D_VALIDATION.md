# D：UIA 普通编辑器与真实 HTTP 传输验证

日期：2026-10-31，Asia/Shanghai，主要操作约 18:17–18:44。环境为 Windows 11、Python 3.13.2、PySide6 6.10.2、comtypes 1.4.15。本轮仅修改 interaction；contracts/v1 仍不存在，未创建或修改公共协议、Java、capture 或根构建。

**记事本 UIA 完整读取、安全替换、恢复、编辑保护和切窗保护已实测。HTTP 适配器已接入两个入口并经过真实 TCP/HTTP 联调。用户明确后端尚未启动，因此没有 Java/DeepSeek 在线联调的结论。**

## 实际编辑器能力

受测 Store 记事本版本 `11.2607.14.0`，进程 PID `126804`，窗口 HWND `397248`，正文控件 `RichEditD2DPT`、HWND `1643644`、UIA RuntimeId `[42,1643644]`。完整路径和兼容性边界见 [COMPATIBILITY.md](d/COMPATIBILITY.md)。

UIA `ValuePattern.CurrentValue` 完整读到 `D_NOTEPAD_ORIGINAL`，其 `SetValue` 可用。最初保守 IMM 检查不能确认空闲，客户端拒绝开启写入。随后实测 UIA `TextEditPattern.GetActiveComposition` 成功返回 NULL（没有 range），才取得明确空闲证据；非 NULL range 即使文本为空仍被拒绝，没有把未知状态当成空，也没有用 Enter 结束组词。

写入仅针对显式配置的 HWND、PID、精确路径和运行时控件，需同权限、本地会话 probe、完整双读、当前焦点/活动和最终重读全部有效。游戏及其他应用族即使传入 `--allow-exe` 也被原生策略拒绝；没有启用通用前台窗口输入或剪贴板全选粘贴。

## 实际 HTTP 与记事本链路

网络对端仅监听 `127.0.0.1:4859/events`，固定模板模拟提案；ready-file 明确标记 simulated=true、java=false、deepseek=false。外部客户端使用真实 HTTP 适配器，网络线程不操作 UI，GUI poll 才交付响应；draft.result 同样经 HTTP 回传并由 peer 确认。

| 会话与请求 | 实际结果 |
| --- | --- |
| 主会话 v1，`9050560a-21c4-48d0-8912-b9ea06806a30` | 从记事本读取 `D_NOTEPAD_ORIGINAL`，原始 UTF-8 SHA256 为 `37d4c8fb23bbf7e3ca1f140e2c1f7c2bdf1e703bebd86a7f1a24e72c3079b30c`。约 8 秒后收到匹配提案，UIA 替换为 `HTTP_UIA_v1` 并读回，applied/replacement_verified_not_sent；结果回传在 wire 日志中可核对。 |
| 显式恢复与主会话 v2 | 实际按 Ctrl+Alt+F9，记事本恢复原文。v2 `ae49db6d-6718-4e79-b4bf-f7045144d30c` 的新请求再次读到完整原文，支持恢复结论。v2 又正常应用 `HTTP_UIA_v2`，随后手动输入 x；这个顺序不作为迟到保护证明。 |
| 主会话 v3，`8c3732f1-c9ba-41af-b931-4ff9cc7524ca` | 请求基于 `xHTTP_UIA_v2`；等待期间输入 y，约 10.5 秒取消，保留新输入。此时网络超时 15 秒短于 peer 的 25 秒延迟，客户端实际收到的是本地生成的 http_timeout/failed，随后忽略。没有把服务端稍后生成的 ready 冒充为客户端已收到。 |
| 独立真实迟到，`bbe170ec-4973-4df4-9dca-a3b30af477cb` | 网络超时改为 45 秒，服务仍延迟 25 秒。用户输入 z 后 9.389 秒取消；25.064 秒时**实际收到 ready**，其 event_id 与 wire 相同，紧随 ignored，未 applied。随后 F6 只读完整双读确认 `xyzHTTP_UIA_v2` 仍在。 |

前三请求同一 draft_id、版本为 1/2/3；独立迟到会话重新显式绑定，不复用旧写入权限。两个会话在 HTTP wire 共形成 12 条事件，所有实际 request/result 均有对应网络记录。见 [D_RESULTS.json](d/D_RESULTS.json)。

`last_verified` 是最近成功完整读取得到的诊断缓存。用户编辑导致双读失败时，它不会被更新；不能把它当成当前输入，也不参与旧文本回退。此处 ready 前文字由实际桌面截图观察，ready 后由新 probe 复核，离线报告据此保留证据范围，而不虚构实时快照。

## 外部切窗与错误前台窗口

独立 `d-focus-final` 会话使用 60 秒 Mock 延迟，绑定仍为记事本。请求 `282a7eb6-f166-44d9-b35e-7267149388aa` 等待期间切到独立 WinForms 窗口 HWND `397298`，8.014 秒时以 `uia_foreground_changed` 取消。60.002 秒时旧 ready 在该未授权窗口仍处于前台的情况下到达并被忽略。

在未绑定窗口再次按 F8，没有导出第二个请求、没有全选或改写它；该窗口仍为 `D_UIA_ORIGINAL`，本地 Enter 计数一直为 0。返回记事本后完整 probe 确认其文本与该次请求原文 `UIA replacement verified.` 一致。该 Mock 译文恰与原文相同，因此**不单凭文本相同证明未写入**，而以 cancelled、实际晚到、ignored 和没有 applied 为依据。

这条补测之前的一次较短延迟尝试中，响应在切窗前已正常应用，故只用于准备样例，不作为切窗保护通过依据。

记事本没有聊天发送计数器；这里不伪造“记事本发送数为 0”。自动路径使用 UIA SetValue，不注入任何按键，不包含发送 API；实际画面始终为单行文本，所有交互没有自动 Enter。独立样例的 Enter=0 只证明该样例没有收到 Enter，不替代记事本的原生计数。

## 证据文件

- [D_RESULTS.json](d/D_RESULTS.json)：正式汇总，明确 Java 未连接、peer 为模拟服务。
- [主会话请求/结果](d/notepad-http.events.jsonl)、[主会话 UIA 诊断](d/notepad-http.trace.jsonl)。
- [真实迟到请求/结果](d/notepad-late.events.jsonl)、[真实迟到 UIA 诊断](d/notepad-late.trace.jsonl)。
- [HTTP wire](d/http-wire.jsonl)：12 条实际网络事件。
- [切窗请求/结果](d/notepad-focus-final.events.jsonl)、[切窗诊断](d/notepad-focus-final.trace.jsonl)。
- [未授权窗口观察](d/editor-observations.jsonl)、[严格 IME 拒绝样例](d/editor.trace.jsonl)。

从 interaction 目录只读复核 HTTP 与 UIA 核心证据：

```powershell
.\.venv\Scripts\python.exe verification\verify_d_trace.py --trace verification\d\notepad-http.trace.jsonl --events verification\d\notepad-http.events.jsonl --wire verification\d\http-wire.jsonl --late-trace verification\d\notepad-late.trace.jsonl --late-events verification\d\notepad-late.events.jsonl --expected-final xyzHTTP_UIA_v2
```

退出码 0、passed=true。它不把网络超时当成 ready、不把旧缓存当成当前输入、不把 applied 当成发送，也不把网络回环当成 Java 在线服务。F9 的实际操作由桌面观察和后续原文重读共同记录，机器报告不虚构按键次数。

## 回归与剩余边界

最终完整命令：`python -m pytest -q -p no:cacheprovider`，结果 **261 passed in 2.58s**，无警告。相对 C 新增 105 项：UIA 27、活动监测 26、HTTP 18、模拟 peer 7、外部入口组合 14、D 证据验证 13。

覆盖读取失败、完整双读、原文空白/哈希、同权限/路径/窗口/RuntimeId、TextPattern 只读、多行、IME 未知/活动、编辑撤销/焦点返回、最终检查竞态、写后验证失败不回滚、hook 失效、HTTP 超时/拒绝/截断/BOM/超限/乱序/迟到/结果回传等。单元测试使用 mock OS/COM 或真实 loopback；与上述真实记事本测试分开看待。

跨进程 UIA 不能提供原子 compare-and-swap，最终检查与提供者执行 SetValue 之间仍有竞态；失败不擅自回滚新输入，保留原文与译文并要求手动处理。未测游戏、其他编辑器、其他记事本版本、跨权限窗口及更多 TSF 行为均不启用通用自动写。

测试 UIA 客户端和本地网络 peer 已停止，热键与活动 hook 已撤销。记事本样例窗口保留供人工检查；它位于 interaction 的样例文件中，没有对用户已有文档操作。业务后端接入仍需服务端地址、路由和鉴权契约；本轮用户明确尚未启动后端，故此项标记待联调。
