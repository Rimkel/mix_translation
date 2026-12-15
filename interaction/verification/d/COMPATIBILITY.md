# D：普通编辑器与 HTTP 传输兼容性

日期：2026-10-31，Asia/Shanghai。此文件只记录本轮已观察到的能力及其边界；实际请求、结果和原生诊断见同目录证据。UI Automation（UIA）适配与网络传输不赋予后端窗口控制权，也不自动发送消息。

## 已测编辑器

| 环境 | 读取与能力探测 | 自动替换状态 |
| --- | --- | --- |
| Windows 11 Store 记事本 11.2607.14.0，输入控件 `RichEditD2DPT` | UIA ValuePattern 完整读取 `D_NOTEPAD_ORIGINAL`，18 个 ASCII 字符；保持空白与换行原样，不使用剪贴板。ValuePattern 可写，TextEditPattern 的 GetActiveComposition 成功返回 NULL（没有 range），得到明确的组词空闲证据。 | 本轮已实际替换为 `HTTP_UIA_v1` 并读回验证；F9 显式恢复原文成功。仅限本次绑定窗口、控件和本地验证会话，不是对所有记事本版本的承诺。 |
| 独立 WinForms 样例 `UIAPlainEditor.exe`，控件 `WindowsForms10.EDIT…` | ValuePattern 可读且报告可写；读到 `D_UIA_ORIGINAL`。UIA composition 状态为未知；严格 IMM 检查也未能确认空闲，返回 `is_ime=true` / `ime_layout_not_supported`。 | **拒绝自动写入**，记录 `uia_ime_composition_active_or_unknown`。这是一条有效的拒绝兼容性样例，不能因为 ValuePattern 报可写就宣布安全替换完成。 |
| 其他编辑器、其他记事本版本 | 未完成本轮实测。TextPattern-only 输入可以只读诊断，但没有 ValuePattern 时不会模拟全选或粘贴。 | 默认不授权自动输入；不可把未验证环境加入通用兼容性名单。 |
| 游戏 | 没有针对任何游戏完成本轮验证。 | **不启用自动输入**。即使传入 `--allow-exe`，不属于受限应用族的程序也会被策略拒绝。 |

本轮记事本实际进程路径：

```text
C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_11.2607.14.0_x64__8wekyb3d8bbwe\Notepad\Notepad.exe
```

样例进程限定为本模块的 `verification/d/UIAPlainEditor.exe`。原生适配器先检查受限应用族，再检查精确完整路径；不能使用 basename、窗口标题或通配符把任意进程变成已验证目标。经典 System32/SysWOW64 记事本路径和明确配置的 Microsoft Store 记事本包路径属于可探测范围，但自动写仍需当前会话明确绑定、可用读写能力和本地探测通过。

## 记事本与 HTTP 的实际过程

1. 在新记事本样例中输入 `D_NOTEPAD_ORIGINAL`，UIA 能力诊断先记录 `verified=false`，随后在原输入框焦点和窗口身份有效、无按键残留且组词状态已知空闲时完成本地 probe。
2. F8 读取完整草稿，版本 1 请求 ID 为 `9050560a-21c4-48d0-8912-b9ea06806a30`。经真实 HTTP POST 发往本地协议 peer；peer 约 8 秒后返回匹配 request_id、版本及原文哈希的提案。
3. 通过 UIA ValuePattern.SetValue 替换为 `HTTP_UIA_v1`，写后读回验证；实际结果为 `applied / replacement_verified_not_sent`。该结果也经 HTTP 发出并由 peer 确认。
4. 主代理实际按 F9 恢复原文。后续版本 2 请求 `ae49db6d-6718-4e79-b4bf-f7045144d30c` 重新读取到 `D_NOTEPAD_ORIGINAL`，支持恢复后完整读取的结论；版本 2 又经正常 HTTP 响应完成替换。
5. 版本 2 的响应先到达，随后才手动输入 x，形成 `xHTTP_UIA_v2`。因此这条顺序是正常应用后编辑，**不作为“旧结果迟到被拒绝”的证据**。

版本 3 请求 `8c3732f1-c9ba-41af-b931-4ff9cc7524ca` 基于 `xHTTP_UIA_v2`；等待期间输入 y，产生 `xyHTTP_UIA_v2`，约 10.5 秒时以 `draft_focus_or_activity_changed` 取消。客户端网络超时为 15 秒，短于 peer 设置的 25 秒延迟，因此本地约 15 秒收到的是传输层生成的 **failed**，不是已交付的 ready。该记录作为真实网络超时与编辑后的拒绝负例保留，不能冒充“25 秒后 ready 晚到”的验证。

独立的 `d-http-late` 补测已通过：客户端网络超时 45 秒、本地请求有效期 60 秒、peer 延迟 25 秒。请求后输入 z，9.389 秒时本地读取发生变化，取消为 `uia_read_changed_or_incomplete`；25.064 秒时真正收到 ready，紧随 ignored/no_active_request，没有 applied。随后按 F6 做只读双读，确认仍为 `xyzHTTP_UIA_v2`。失败的双读不会更新 `last_verified` 缓存，因此该缓存不能冒充实时文本；ready 前的新文本由实际截图观察，ready 后的最终文本由新 probe 独立证明。详见 [D 主验证记录](../D_VALIDATION.md)。

## 后端通信边界

本轮已经使用实际 HTTP 客户端、线程化传输和本地回环网络 peer 验证传输通路，包含请求、模拟提案及实际结果回传。peer 使用固定模板生成译文，**不是 Java 核心、DeepSeek 或真实翻译业务服务**。用户当前没有 Java 后台，因此没有声称完成 Java 在线联调或真实翻译质量验证。

后续接入业务服务时应提供真实端点及其 HTTP 契约配置；仍通过 `BackendClient` 适配层，并继续由本地 Controller 检查 session、request、draft/version/hash、显式目标和桌面状态。HTTP 返回的 ready 本身不能授权窗口写入。公共 `contracts/v1/` 保持只读，本模块不修改 Java、OCR 或根目录构建。

## 本地安全条件与限制

- **明确绑定**：窗口 HWND、PID、完整进程路径及 UIA RuntimeId 必须对应本次显式选择的控件，前台根窗口和 UIA 当前焦点必须一致。窗口标题或“进程在前台”不构成授权。
- **同权限**：目标进程完整性级别应与交互模块一致；跨权限或无法确认时拒绝，不尝试绕过权限边界。
- **完整读取**：使用当前 ValuePattern 值，或只读 TextPattern.DocumentRange.GetText(-1)，连续两次读取及活动 epoch 一致才接受；读取失败不删除原文，TextPattern 没有写入能力时为手动处理。
- **组词**：IMM 未知始终仍是未知。受测记事本另有 UIA TextEditPattern.GetActiveComposition 成功返回 NULL（没有 range）作为明确空闲证据；非 NULL range 即使文本为空仍为正在组词，接口不存在或失败为未知。不能把未知、异常或空文本猜成“没有组词”，不会模拟 Enter 结束组词。
- **活动记录**：键盘/鼠标/焦点活动持续留在本地；hook 失效、焦点切换或用户编辑应撤销旧权限。仅比较最后文本不能识别“修改后撤销”或“切窗后返回”，不能用单次 GetLastInputInfo 代替活动历史。
- **替换前后复核**：最终 provider capture 仍比较原文、窗口与活动；ValuePattern.SetValue 后再次读取验证。多行和可能作为分隔/发送的控制字符被拦截；自动路径没有 Enter、键盘注入或剪贴板采集。
- **跨进程竞态**：UIA 没有原子的 compare-and-swap。最终检查与 SetValue 之间，以及外部提供者实际执行写入时，仍存在无法完全消除的间隙；若读回不符或有新活动，降级为手动处理，保留原文和译文，不擅自回滚覆盖状态不明的新输入。这不是对任意游戏、TSF 实现或编辑器的无竞争保证。
- **结果含义**：`applied` 只表示替换后已验证，不表示已发送。恢复与手动复制需要显式操作，不能把记录中的 `applied` 解释成公屏发送成功。

## 证据索引

| 文件 | 内容及用途 |
| --- | --- |
| [notepad-http.events.jsonl](notepad-http.events.jsonl) | 记事本各版本的公共出站请求及实际结果。 |
| [notepad-http.trace.jsonl](notepad-http.trace.jsonl) | UIA capability/probe、本地校验、提案交付和结果关联；包含真实控件、焦点及读回文本。 |
| [http-wire.jsonl](http-wire.jsonl) | 本地 peer 观察到的 HTTP 协议往返；证明网络传输，不证明连接了 Java 或真实翻译服务。 |
| [notepad-late.trace.jsonl](notepad-late.trace.jsonl) / [notepad-late.events.jsonl](notepad-late.events.jsonl) | 真实 ready 迟到后被拒绝，最终完整双读确认用户继续输入的文本。 |
| [notepad-focus-final.trace.jsonl](notepad-focus-final.trace.jsonl) / [notepad-focus-final.events.jsonl](notepad-focus-final.events.jsonl) | 外部切窗撤销权限，60 秒旧 ready 在未授权窗口前台时被忽略；未授权输入框保持原文。 |
| [notepad-final.trace.jsonl](notepad-final.trace.jsonl) | 前期记事本能力可读，但组词状态未知而拒绝 probe 的负例；不能单独作为后续可写验证。 |
| [editor.trace.jsonl](editor.trace.jsonl) | 独立 WinForms 样例因组词状态未知拒绝自动写入的记录。 |

实现依据：[ValuePattern.SetValue 条件](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationvaluepattern-setvalue) 要求启用且非只读；[TextPattern 概览](https://learn.microsoft.com/en-us/dotnet/framework/ui-automation/ui-automation-textpattern-overview) 不提供文本插入或修改；[GetActiveComposition](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationtexteditpattern-getactivecomposition) 返回 NULL 表示没有当前转换；[RuntimeId](https://learn.microsoft.com/en-us/dotnet/api/system.windows.automation.automationelement.getruntimeid) 是本地比较用的不透明运行时标识，可能随时间复用，不应当成永久身份。
