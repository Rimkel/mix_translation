# C：悬浮窗与候选选择的桌面验证

2026-10-31，Asia/Shanghai，主要交互约 04:32–04:38。环境：Windows 11 build 22631、Python 3.13.2、PySide6 6.10.2。本轮通过 computer-use 实际点击、拖动、缩放及按全局热键；正式记录为 session `c-live`，输入仅限自建宿主，未操作游戏或其他编辑器。

**C 的要求均在本机普通桌面完成实测；全程发送计数为 0。最终完整回归为 156 passed in 0.80s，比 B 结束时新增 58 项。**

## 桌面结果

| 项目 | 实际操作和观察 |
| --- | --- |
| 半透明显示 | 明确绘制暗色 `rgba(17,25,38,210)` 圆角面板。实际截图中能看见底层界面，文字可读；原生窗口包含 WS_EX_LAYERED。离屏像素检查确认面板 alpha 为 210，未误画成全透明或双层不透明。 |
| 初次显示不抢焦点 | 草稿输入框保持焦点时运行新悬浮窗探针，GetForegroundWindow 显示前后均为宿主 `9048038`；探针退出码 0。宿主诊断中的输入焦点与活动记录没有因显示探针改变。 |
| 默认显示及更新不抢焦点 | 公屏 ready、failed 及最终替换后的再次公屏更新均发生在宿主输入框聚焦时；显示前后草稿、前台 HWND 与输入焦点保持，原文、作者、消息 ID 和译文/失败原因可见。 |
| 鼠标穿透 | 实际把悬浮窗移到宿主“穿透点击测试”按钮上方，恢复默认模式并聚焦草稿；在宿主截图的按钮位置 `(580,485)` 点击，计数从 0 到 1。草稿焦点、宿主前台、文本和发送计数均保持。此时原生扩展样式为 `0x80800a8`，包含透明分层、穿透和不激活；命中落在底层宿主。 |
| 移动 | 在交互模式实际拖动标题，由 `(1793,30)` 移到 `(1793,300)`，再分段左移到 `(393,300)`；记录了 9 个不同的可见位置，没有替换或发送。 |
| 缩放 | 实际拖动右下角手柄：`380×340 → 340×320 → 354×334`。最小尺寸有效，缩小、放大均生效。 |
| 避开采集区域 | 已知聊天区域为 `(44,185,782,70)`。将悬浮窗从 y=300 上移至 y=265 时仍安全；再上移到 `(393,230,354,334)` 产生相交，立即隐藏，宿主显示避让提示。正式 trace 中没有“可见且与采集区域重叠”的快照。 |
| 安全恢复位置 | 点击“将悬浮窗移到安全位置”，恢复为 `(1827,12,354,334)`，安全、可见；不通过强制聚焦输入框来恢复。 |

以上几何为 Qt 全局逻辑像素，原生命中探针通过 GetWindowRect 获取调用线程的 Win32 屏幕坐标，避免把逻辑像素直接当成物理像素。这里验证的是当前显示环境，未外推到混合 DPI 多屏或独占全屏。

穿透点击由实际截图坐标操作确认按钮位于面板下方；trace 同时记录点击计数、焦点和原生命中。该次旧版诊断字段未单独保存按钮矩形，因此离线报告中的 `passthrough_button_coverage_checked=false` 如实表示未独立复算按钮中心覆盖，不把它伪装成完整的像素覆盖证明。它不表示实际点击失败。

## 公屏只显示

从 JSONL inbox 交付三类公屏样例：

- `c-chat-ready`：显示 `CHAT_MUST_NOT_REPLACE`，草稿仍为原中文。
- `c-chat-failed`：显示 `C visible failure`，草稿不变。
- `c-chat-after-apply`：版本 3 已替换后再显示 `POST_APPLY_CHAT_TEXT`，草稿仍为 `C_v3`。

这些事件均为 `request_id=null`，没有产生新的 draft.requested 或 applied。自动测试另外在等待、候选及完成状态检查了公屏分支不调用 InputAdapter.read/replace；入站字段不会赋予本地写入权限。

## 候选选择必须重新请求

正式过程共 3 个草稿请求，使用不同 request_id、递增版本，draft_id 和 session_id 保持：

| 版本 | request_id | 结果 |
| --- | --- | --- |
| 1 | `5a2998e5-e3f6-4d18-a0fc-35ad1ef9de9b` | 返回 needs_selection，展示 Alex/en 与 Hana/ja。在原输入框仍聚焦时，注入同 ID、版本、哈希均匹配的 ready，译文为 `FORGED_SAME_ID_READY`；明确 ignored/selection_requires_new_request，草稿未改，原候选保留。 |
| 选择操作 | 来源为版本 1 | 在真实悬浮窗点击 Alex/en 和“使用候选”。只保存 `explicit_target={message_id:mock-en,language:en}`，清空已消费的候选批次，恢复默认显示。此刻仍为原中文，没有新请求、没有写入。交互造成焦点离开后，版本 1 已被本地取消。 |
| 2 | `9b7c46b8-8965-480c-9417-45b97c83b1f1` | 返回原框再次按热键，导出新 ID、版本 2 及显式目标。响应延迟 15 秒；等待期间编辑为 `C_LOCAL_EDIT`，因活动/文本变化取消。匹配的 ready 随后实际到达，被忽略，未覆盖新输入。 |
| 3 | `1ca9914f-16b1-4fb6-9189-89c955e9e1c6` | 将下一次延迟设为零，回原框再次按热键。重新读取 `C_LOCAL_EDIT`，精确 UTF-8 哈希为 `c525f7c81e5b67775134688615a6a5d969104115516c0751d85758ffaddf9b98`。新提案的请求、版本、哈希和目标匹配，窗口/焦点/活动仍有效，最终只此请求 applied 为 `C_v3`。 |

因此，候选点击既不是写入授权，也不会把旧请求直接提升为 ready；即使选过候选，新请求仍受本地状态复核约束。其他测试覆盖伪造候选、旧批次、目标/哈希不匹配、切窗、编辑、迟到及公屏事件；没有依靠 UI 提示文本代替状态机校验。

## 原始证据与复核

- [C_RESULTS.json](C_RESULTS.json)：独立离线验证器的正式汇总，passed=true。
- [c-live.trace.jsonl](c-live.trace.jsonl)：69 条正式本地诊断记录，包含原生样式、命中、焦点、几何、采集矩形、候选选择与实际响应交付。
- [c-live.events.jsonl](c-live.events.jsonl)：6 条公共出站事件，3 个请求、2 次 cancelled、1 次 applied；applied 不表示发送。
- [c-live.inbox.jsonl](c-live.inbox.jsonl)：4 条手动注入事件，含公屏样例和同请求 ready 提升尝试。
- [c-native-initial.json](c-native-initial.json)：实际初次显示、透明与焦点探针，passed=true。

从 interaction 目录运行，只读复核，不操作桌面：

```powershell
.\.venv\Scripts\python.exe verification\verify_c_trace.py verification\c-live.trace.jsonl --events verification\c-live.events.jsonl --native-probe verification\c-native-initial.json --expected-final C_v3
```

退出码 0。验证器检查可见窗口与实际矩形不相交、真实几何变化、重叠隐藏后安全恢复、穿透点击的本地/原生状态、公屏前后文本和焦点、候选来源、同请求提升拒绝、失效提案真正晚到、新请求的目标/版本/哈希及唯一 applied。

交互复现启动器与逐项操作见 [README](../README.md) 的 C 章节：

```powershell
.\verification\run_c.ps1
```

## 回归与本轮修复

新增测试：候选状态机 10 项、真实 Qt 悬浮窗 11 项、原生查询 13 项、真实宿主集成 12 项、离线 C 证据验证器 12 项，共 58 项。完整命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

结果 **156 passed in 0.80s**，无警告。Qt 窗口集成使用 offscreen，原生热键以 QObject 信号 stub 隔离，未将其声称为真实 Windows 热键测试；上面的桌面记录使用真实 RegisterHotKey 和前台检查。初期离屏夹具直接构造原生过滤器曾导致测试进程异常，已隔离后重跑通过，生产宿主本轮没有发生此异常。

本轮发现并修复：顶层透明窗背景未可靠绘制导致白字难读、标题拖动/手柄缩放可靠性不足、仅定时检查可能延迟避让，以及 needs_selection 后同请求 ready 可绕过重新请求。正式证据使用修复后的单一宿主；调试过程的临时日志未作为通过依据。

## 范围

仅修改 interaction。真实 capture 必须明确提供一个或多个采集矩形，当前支持 `--capture-rect x,y,width,height`；未对未提供的区域宣称避让，也未启动 OCR。自建宿主、当前普通桌面已验证；外部编辑器、游戏、混合 DPI、独占全屏、真实 UIA/复制粘贴适配和 HTTP/WebSocket 仍不在本轮支持声明中。
