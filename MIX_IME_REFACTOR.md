# Mix 输入法改造清单与新会话交接

2026-12-16 · Windows 中文用户首版 · **M0–M4 已实现，M5 已在本机升级，发布验收未完成**。操作见 [README](README.md)，证据见[安装版报告](integration/verification/desktop/README.md)。下方保留原立项说明，实际状态以阶段记录为准。

**首个交付目标**　用户登录 Windows 后，切换到 Mix，直接在聊天框按 Ctrl+F7，输入“晚安”，按一次 Ctrl+F8 就看到“快捷翻译 · 英语”和译文。Ctrl+F10 只写入一次，用户自己按 Enter 发送。全程不用 PowerShell，不框选，不加载 OCR。

## 原始任务说明（供后续回归参考）

```text
工作目录 E:\mix_translation。先阅读根目录 MIX_IME_REFACTOR.md、README.md 和文中列出的代码及实测报告。请按清单实际改造 Mix 原生输入法，首版面向简体中文使用者，保留现有 Python、Java / Spring AI、DeepSeek 和 v1 事件协议。

先核对当前状态和基线，再从 M0、M1 开始，优先跑通未手动启动任何翻译脚本时的原生快捷翻译。接着完成语言指令、设置和热键、智能会话、发布验证。按阶段实现、测试并在清单中记录完成项、变更文件、证据和下一步。不要只给架构建议。遇到安装、API 或桌面实测受限时，先完成其余能独立验证的工作，明确区分 mock、真实 API、临时构建和正式安装结果。

保留普通拼音、原生焦点保护、一次预览、确认上屏、手动发送、手动框选和旧脚本回归路径。模拟器保持独立。禁止自动发送、读取已有聊天框正文或在用户未启动智能会话时采集屏幕。快译和公屏必须隔离。文中标为建议的默认值可根据验证结果调整并写明理由。
```

## 一、产品范围与默认行为

**已确定**　界面、引导、报错、语言名称一律使用简体中文。母语及公屏译入语言固定为 `zh-CN`，设置里暂不展示母语选择。保留协议中的 `native_language` 和开发参数。用户依旧可以与不同语言的玩家交流。中文界面国际化、其他母语输入方案留待后续。

**建议默认值**　新用户快译目标先选英语，首批提供英语、日语、韩语，保留智能会话已有的其他语言能力。原生三组快捷键均可改绑，新增全局快捷键还可禁用。默认单句确认后回普通拼音。下表为出厂默认值。实测机器已有应用占用 Ctrl+Alt+O，已通过设置框改为 Ctrl+Alt+Shift+O，其他按键保留默认值。

| 用户操作 | 应有反馈 | 作用范围 |
| --- | --- | --- |
| 选中 Mix，正常打字 | Rime 拼音选词直接上屏，无翻译请求 | 普通拼音 |
| Ctrl+F7 | 开启本地暂存并标出“快捷翻译 · 英语”或“智能回复 · 自动判断”。再按取消本句 | Mix 当前可用输入框 |
| Ctrl+F8 | 完成选词后按一次。冷启动显示进度，成功自动预览，同一在途请求不重复提交 | 仅暂存中 |
| Ctrl+F10 | 30 秒内确认当前可见译文，上屏一次后回普通拼音 | 仅有效预览 |
| Esc / Enter | Esc 先退出命令或候选选择，再取消整句。暂存期间拦截回车，上屏后才由用户回车发送 | 仅暂存中 |
| Ctrl+Alt+O | 开启智能会话并手动框选，确认后显示中文公屏。再按停止采集、关闭公屏并结束会话 | 桌面管理器全局键 |
| Ctrl+Alt+R / Ctrl+Alt+H | 重新框选 / 隐藏或恢复公屏悬浮窗。托盘始终可找回窗口或停止采集 | 智能会话中 |

### 两个独立开关

1. **是否采集公屏**由用户显式开启的智能会话决定。默认关闭。隐藏悬浮窗仍在采集，托盘应显示“采集中 · 悬浮窗已隐藏”。关闭会话才停止采集。重启后不自动恢复抓屏。
2. **本句是否用上下文**在进入暂存时确定。无会话默认快译。有可用会话且当前输入属于所选聊天窗口时默认智能回复。其他窗口走快译，不借用游戏对话。即使公屏开启，也能为当前句显式选快译。切成快译不会替用户停止已经开启的公屏采集。

例如，Mia 用英文说去吃饭，ユキ随后用日语道晚安。“吃完饭再一起玩”应预览“回复 Mia · 英语”，“晚安”应预览“回复 ユキ · 日语”。“好”有歧义时提供候选或改用快译，保留草稿。无可用上下文、遮挡暂停、窗口更换时清楚提示，不悄悄猜对象或用另一个会话。玩家名只用于说明选人结果，不追加 @、不切频道。

### 语言命令与设置

只在翻译暂存、没有未完成拼音时识别命令。先拦截半角 `/`，再按 ASCII 接收命令，避免 Rime 将字母当拼音。下表用空格确认完整命令。普通模式的游戏指令保持原样。

| 输入 | 建议语义 |
| --- | --- |
| `/u kor`、`/u ko`、`/u kr` | 保存快译默认语言为韩语 `ko`，本句立即切到快译，提示“已切换到韩语” |
| `/u jan`、`/u ja`、`/u jpn`、`/u jp` | 同上，保存为日语 `ja`。`jan` 仅为兼容用户习惯的别名 |
| `/u en`、`/u eng` | 设置英语 `en` |
| `/u` 后按空格 | 展示语言列表，可继续输入别名或数字选择。允许退格，Esc 取消选择 |
| `/u quick`、`/u auto` | 本句改用默认语言快译 / 恢复当前智能会话。无会话时给出开启提示，不自动抓屏 |
| `//` | 暂存一个字面量 `/`，不进入命令模式 |
| `/settings` | 空暂存时打开中文设置，先退出暂存。已有草稿时提示先处理，避免设置窗口抢焦点丢稿 |

- 命令不进正文、不进模型、不污染草稿哈希。可在已选词后换语言，保留原文、撤销旧预览，重新按预览键。别名忽略大小写，未知值提示可用语言，保留原设置。写配置失败不得声称已保存。
- 语言命令只持久化快译默认语言。当前句的手动模式随本句结束清除。下句按会话状态选择。切换译出语言不改变公屏译入语言或加载额外 OCR 模型。
- 设置首页放默认目标语言、按键录制与恢复默认。第二页放公屏选区、本人昵称、OCR 语言、悬浮窗和采集状态。高级页放登录启动、模型连接状态、诊断与隐私。托盘可直接打开设置、停止会话、退出管理器。

## 二、重构前基线与架构目标

```text
Mix 原生输入法  ── 唤起、查询、设置 ──→  当前用户的桌面管理器（建议新增）
    │                                     ├─ 按需启动并验证 Java，发布本机会话
    │                                     ├─ 托盘、设置、全局快捷键
    │                                     └─ 智能会话才启动框选、OCR 桥、悬浮窗
    └─ 预览请求 ─→ Java / Spring AI ─→ DeepSeek
         ↑              ↑
      仅返回提案       OCR 观察只进入公屏会话
```

| 责任 | 当前入口与改造重点 |
| --- | --- |
| 原生输入 | [translation_ime.py](interaction/ime/pime/translation_ime.py)、[ime_draft.py](interaction/src/desktop_interaction/ime_draft.py)、[focus.py](interaction/ime/pime/focus.py)。当前 Ctrl+F7 要求已有绑定。改为先本地暂存，异步准备服务。PIME 的 32 位 Python 不加载 Qt、OCR、JVM |
| 预览与提交 | [java_preview.py](interaction/ime/pime/java_preview.py)、[preview_window.py](interaction/ime/pime/preview_window.py)、[protocol.py](interaction/src/desktop_interaction/protocol.py)。目前请求写死 `explicit_target=None`，缺姓名时显示“未知玩家”。区分快译、智能、歧义、失败 |
| 桌面管理 | 从 [launch.py](integration/launch.py) 拆出可独立启停的工作，复用 [service.py](integration/service.py)、[native_session.py](integration/native_session.py)。新增普通用户权限的 Python 管理器和 PySide6 托盘设置，保留 [start.ps1](start.ps1) 用于开发、模拟器及故障回退 |
| 采集与展示 | [capture_bridge.py](integration/capture_bridge.py)、[selector.py](capture/src/chat_capture/selector.py)、[visibility.py](capture/src/chat_capture/visibility.py)、[feed_window.py](interaction/src/desktop_interaction/feed_window.py)。保持手动框选、遮挡暂停和本人消息过滤。解开关闭 UI 与销毁 Java 的绑定 |
| Java 核心 | [Workflow.java](agent-java/src/main/java/com/mixtranslation/agent/core/Workflow.java)、[TargetResolver.java](agent-java/src/main/java/com/mixtranslation/agent/core/TargetResolver.java)、[TranslationContextBuilder.java](agent-java/src/main/java/com/mixtranslation/agent/core/TranslationContextBuilder.java)。沿用独立草稿调度，智能模式才做对象判断和上下文选择 |
| 部署 | [mix_start.py](interaction/ime/native/mix_start.py)、[login_task.py](interaction/ime/native/login_task.py)、[server.py](interaction/ime/native/server.py)。原登录任务有两分钟执行上限，只负责预热和探测，长驻管理器需另设生命周期 |

### 数据隔离与兼容约定

建议共享一个 Java 进程，区分两个逻辑会话。沿用 [v1 协议](contracts/v1/README.md) 的 `POST /events`、`draft.requested`、`draft.proposed`。不增加第二套翻译接口。

| 约定 | 快捷翻译 | 智能回复 |
| --- | --- | --- |
| `session_id` | 从已验证的 Java 实例派生，如 `quick-<instance_id>`。只接收草稿，不导入公屏 | 每次新建或重新确认选区生成独立 ID，OCR、悬浮窗、智能草稿一致 |
| `explicit_target` | `{"message_id":null,"language":"ko"}`，语言来自确认过的白名单 | 自动判断为 `null`，用户选人时传有效的消息 ID |
| 模型输入 | 当前已选词的单行草稿、目标语言与必要的静态翻译规则。零公屏消息、零历史记忆、零选人模型调用 | 当前会话的有限快照。只在需要时判断对象，再做语境翻译 |
| 成功提案 | 目标语言匹配，作者和消息 ID 均为空，证据为空，`context_version=0` | 对象、语言和证据属于固定快照。歧义时不给可上屏译文 |

**容易出错的地方**

- `context_cutoff=null` 在 v1 中表示当前会话的最新快照。Java 的仅语言分支已不向翻译模型传对话，但 `Workflow` 仍会读快照并记录预览摘要。快译必须和 OCR 分会话，测试还要检查实际模型入参。
- `native_session` 当前只允许一个发布者。保留共享内存、JSON 租约和实例摘要握手，绑定仍为 `url / instance_id / session_id / native_language / model` 五个字段。管理器分开发送设置、活动窗口和状态，不向旧绑定塞字段。分别校验已发布的绑定和本次请求的逻辑会话。切换时撤销旧预览。
- 桌面管理器与插件建议使用限当前用户和登录会话的本机命名管道，控制消息只包含约定动作、必要的配置值、版本与状态。设置由管理器单点写入，插件读缓存。处理超时、版本不兼容、多客户端以及 MSIX 路径重定向。沿用本机回环 HTTP 传草稿，控制通道无需转发正文。
- 仅在用户按预览键时向翻译服务提交草稿。普通拼音、正在组的拼音和语言命令留在本地。使用 DeepSeek 时明确告知会发送草稿，智能会话还会发送选区识别文字。凭据不写入设置、日志、绑定或命令行。

## 三、按依赖顺序开发

### M0　留好回归基线

- [x] 核对当前源码、构建包、系统已安装版本和运行中的后台。记录基线测试结果。先读 [上次模拟器实测](integration/verification/mix-preview-20261216/README.md)，该次使用临时后台，不能据此认定正式安装已更新。
- [x] 保留独立模拟器、普通拼音和旧脚本实时模式。准备“晚安”“吃完饭再一起玩”“好”、两个玩家及本人消息样例。离线 mock 当前只覆盖中英日固定短句，为韩语补确定性用例或测试替身。
- [x] 补齐两类协议测试。显式语言快译没有会话污染。v1 允许 `needs_selection` 携带空 `candidates`，修正交互端误拒，空列表引导选语言，不能确认上屏。

**完成条件**　能独立复现并区分当前已工作的路径、已知限制和新增失败用例，保留可复跑命令。

### M1　先打通免脚本的单句快译

- [x] 抽出管理器的启动、待机、准备中、就绪、失败、停止状态。登录可启动轻量管理器，未运行时由 Mix 从可信安装位置异步唤起。显式停用登录启动时尊重用户选择。并发唤起只产生一份管理器和一个受管 Java 实例。
- [x] 复用 `JavaService` 的就绪文件、进程身份和回环地址校验。按需启动、空闲回收，存在进行中请求、有效预览或智能会话时不回收。旧脚本占用租约时不抢占、不杀进程，兼容原路径或提示冲突。
- [x] Ctrl+F7 先进入本地暂存并预热，Ctrl+F8 在冷启动时绑定这一份草稿等待就绪，成功自动预览。取消、改字或失焦后，尚未送出的请求不再送出，迟到响应不可显示或提交。不在 TSF 回调里阻塞等待进程、网络或配置 IO。
- [x] 接入显式目标和快译独立会话，默认先验证英语。真正的服务不可用时保留本地草稿并用中文说明重试方式，禁止降级到 `DraftBuffer.translate()` 的固定译文。离线测试入口保持隔离。
- [x] 复用并加强焦点、请求 ID、草稿版本、原文哈希、目标语言、模式和实例校验。后台只生成预览。仅原输入框的 TSF 确认操作可提交。30 秒过期、看不到预览或重复按键都不提交。保留密码框、只读框等现有限制。

首轮联调可先用开发构建和已有 Java 21 环境，从本地受控安装位置或测试目录启动管理器，避免让正式插件执行用户配置中的任意路径。首版沿用 `DEEPSEEK_API_KEY` 环境变量，需验证普通登录环境能否取到，不能依赖某个终端临时设置的值。正式发行依赖在 M5 处理。

**完成条件**　不运行 `start.ps1`，从无 Java 进程开始完成首页示例。无 OCR 进程、无选区、无公屏请求。断网、缺密钥和服务退出时普通拼音可用。

### M2　目标语言与暂存命令

- [x] 实现独立的语言表、别名标准化、命令解析和用户配置。配置带版本，原子保存，损坏时恢复安全默认并提示。目标语言独立于母语、OCR 语言和界面语言。
- [x] 在 Rime 处理按键前接入命令状态。覆盖上表的 `/u`、别名、转义、退格、取消、大小写、非法输入和带草稿切换。全局设置与命令共用同一份默认值。
- [x] 切语言、切模式、改草稿都撤销旧提案。验证中文同一句连续切日语、韩语，旧英语请求晚到不能覆盖新结果，重启仍记得最后成功保存的语言。

**完成条件**　在模拟器暂存“晚安”，输入 `/u jan` 确认，原文仍为“晚安”。预览日语后改为 `/u kor`，旧预览不能再提交，重新预览只显示韩语。

### M3　中文设置与可配置快捷键

- [x] 交付中文托盘、设置页和 `/settings`。显示当前模式、快译目标、服务状态、OCR 状态和快捷键。提供恢复默认、连接故障提示和找回悬浮窗的按钮。原生 `server.py` 限制菜单指令，首版不依赖 PIME 菜单。
- [x] 输入法内动作交给 TSF，桌面全局动作交给管理器。管理器未运行时，全局键不可用，由插件缓存上次生效的暂存键（初始 Ctrl+F7）以唤起管理器，并提供开始菜单入口。精确匹配修饰键并防长按。支持录制、冲突提示、禁用可选全局键、失败回滚。保留 Esc 取消和 Enter 手动发送，拒绝危险或重复绑定。
- [x] 排查 `_shortcut` 对额外 Alt 的匹配、`showMessage` 对 Ctrl+Alt 的改写、预览和控制栏硬编码文案。旧 [win32.py](interaction/src/desktop_interaction/win32.py) 的解析器仅允许 Ctrl+Alt+F1…F11，O/R/H 用管理器单独的规则，不放宽历史 UIA 回填限制。
- [x] 改绑后同步提示与真实按键。避免在未结束的按键序列中途替换映射。冲突注册失败仍可用原组合或托盘操作。检查多输入框、多进程和重启后的设置一致性。

**完成条件**　不编辑文件即可改目标和热键。新键可用、旧键不再触发翻译，冲突不覆盖可用设置。只改显示设置不会启动 Java 或 OCR。

### M4　通过 Mix 启停智能会话

- [x] 交付全局开关、重新框选和窗口显隐。首次启动时说明选区快照和 API 处理范围。确认选区后才持续采集，取消则丢弃临时快照，不启动 OCR。重选时暂停旧采集，取消重选恢复原会话，确认新框后丢弃旧请求和玩家状态。框选不阻塞托盘和拼音。
- [x] 复用已有 OCR 桥、悬浮窗、遮挡与本人过滤。建议沿用 balanced、2 fps、基础中英日识别，韩语 OCR 另行勾选。遮挡时显示暂停，窗口失效时提示重新框选。停止后不再抓帧、排队或发布晚到结果。
- [x] 区分“隐藏悬浮窗”“停止智能会话”“退出管理器”。停止智能会话后新草稿仍可快译。退出管理器释放自己持有的进程、绑定和全局热键，普通拼音继续工作。
- [x] 只将智能草稿关联到已验证的目标窗口和会话。自动预览同时显示对象、语言、译文。歧义时保留候选，允许用 Tab 或数字选人后再预览，原生候选选词优先。无候选时允许本句转快译。
- [x] 复测公屏繁忙时草稿独立响应、本人回复不回译、切到其他应用不携带游戏聊天。保留模拟器为普通游戏聊天替身，不为它加自动框选或翻译特例。

**完成条件**　同一登录期内完成“纯快译 → 手动框选 → 两位不同语言对象的自动回复 → 只为一句切快译 → 停止采集 → 继续快译”，中途无需重启输入法或脚本。

### M5　安装、升级与发布前回归

- [x] M1 起每次新增 PIME 文件都要同步 [prepare.py](interaction/ime/prepare.py)、[package.py](interaction/ime/native/package.py)、[machine.py](interaction/ime/native/machine.py) 的打包清单，检查 [probe_draft.py](interaction/ime/native/probe_draft.py) 对旧提示的依赖。构建与正式安装分开验证。
- [x] 已解除对工程路径、两个 `.venv`、系统 Java 21 和开发 JAR 的运行依赖。随包 JRE、可选 OCR 和无 OCR 快译均在独立目录验证。本机老版本升级通过。
- [ ] 在新账户和重新登录后验收，复验实际回退、完整卸载和用户偏好保留。
- [x] 产品默认诊断只记状态、计数、错误码和耗时。当前 `run_bridge` 要求持久化原文，另加无正文模式并调整失败计数。开发回放仍可显式启用，提示保存内容及清理方法。检查选区、OCR、UI、PIME 子进程的密钥环境变量隔离。
- [x] 为 [SessionRepository.java](agent-java/src/main/java/com/mixtranslation/agent/core/SessionRepository.java) 的历史、去重索引和结果定义回收边界，测试长时间运行、在途请求与快照一致性。记录普通拼音输入延迟、冷启动、热预览、OCR 开关前后 CPU/内存及空闲回收结果。把本地耗时与 API 耗时分开。
- [x] 更新根目录和各模块使用文档，附安装、首次配置、关闭采集、故障恢复、快捷键和隐私说明。确认旧脚本的模拟器、实时模式、无界面测试仍可用。

**完成条件**　正式安装后重新登录，无需打开代码目录或终端即可完成两条主路径。未做正式安装测试时，记录缺项，不标记发布通过。

## 四、回归与交接记录

以下为仓库当前的开发验证入口，运行目录为项目根目录。构建插件不会更新系统已安装版本。先核对本机依赖，再按改动范围执行。

```powershell
Set-Location E:\mix_translation
.\agent-java\mvnw.ps1 -q verify
.\interaction\native_ime.ps1 Build
```

以下命令在单独的临时 PowerShell 窗口中执行，结束后关闭该窗口。桌面实测使用未设置 `QT_QPA_PLATFORM=offscreen` 的环境。

```powershell
Set-Location E:\mix_translation
$env:QT_QPA_PLATFORM = 'offscreen'
.\interaction\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
.\interaction\.venv\Scripts\python.exe -B integration\smoke.py
.\interaction\.venv\Scripts\python.exe -B integration\smoke.py --real-ocr
Push-Location capture
try {
    $env:PYTHONPATH = 'src'
    .\.venv\Scripts\python.exe -B -m unittest discover -s tests
} finally {
    Pop-Location
}
```

| 编号 | 必验场景 | 可观察的通过条件 |
| --- | --- | --- |
| T1 | 普通输入与冷启动 | 普通拼音不启动 Java。没有翻译脚本、OCR 或预先运行的 Java 时，首次快译只按一次预览键 |
| T2 | 快译隔离 | 先给公屏导入带唯一标记的对话，再对同一句快译。检查模型替身捕获的入参，不含标记，选人调用为 0，无玩家标签 |
| T3 | 切语言与改键 | `kor`、`jan`、非法值、退格和 `//` 行为正确。改键冲突可恢复，重启后保留成功的设置 |
| T4 | 迟到与误发 | 快速连按、改字、改语言、Esc、切窗再回来、过期、服务重启均不能提交旧结果。确认不替用户发送 |
| T5 | 智能回复 | 在独立模拟器手动框选。先后回复 Mia 和 ユキ，目标与语种正确。歧义可处理，本人消息不回译 |
| T6 | 采集生命周期 | 隐藏后状态可见且能找回，遮挡暂停、恢复不重发，重选不串会话，停止后抓帧计数不再增长 |
| T7 | 故障与隐私 | 缺密钥、离线、无 OCR、重复启停、后台崩溃均有明确提示。普通拼音可用，默认日志无正文和密钥 |
| T8 | 正式部署 | 正式更新后重新登录，验证插件版本、实际快捷键与服务握手。区分临时构建、安装版、真实 API 和 mock，记录未测项 |

在 [interaction/tests](interaction/tests)、[integration/tests](integration/tests)、[Java 测试](agent-java/src/test/java/com/mixtranslation/agent)、[capture/tests](capture/tests) 补回归。离屏测试覆盖逻辑，原生按键、前台焦点、真实框选和最终上屏需在独立模拟器复验。仅使用本地模拟器发送测试消息。

**后续迭代**　单句临时语言前缀（如 `/ja`）、连续暂存、锁定玩家与解除锁定（`/lock Mia`、`/unlock`）、按游戏记住偏好、多母语和界面国际化。先用现有 Spring AI 做好选人和翻译，后续有独立需求再接入 Skills、MCP 或长期记忆，避免增加快译延迟或引入聊天记录。

| 阶段 | 当前状态 | 完成后补充 |
| --- | --- | --- |
| M0 基线 | 已完成 | 见下方 M0 验证记录 |
| M1 快译 | 已安装并实测预览和上屏 | 见下方 M1 验证记录 |
| M2 语言 | 开发验证通过 | 见下方 M2 验证记录 |
| M3 设置 | 实机改绑并重启验证通过 | 见下方 M3 验证记录 |
| M4 智能会话 | 开关联调通过，待用户确认实屏采集 | 见下方 M4 验证记录 |
| M5 发布 | 本机升级通过，正式发布待验收 | 见下方 M5 验证记录 |

### M0 验证记录 · 2026-12-16

- 已先读 12 月 16 日模拟器报告。基线为 Windows，Python 3.13.2 × 2、PIME x86 3.15.1、Java 21.0.12.1。Status 显示已注册、启用、登录任务及管道正常，当前未选中 Mix。两份 PIMELauncher 和一个安装版 Python，无 Java。正式清单 0D8A37C5、构建清单 BFE141DA（SHA-256 前八位）只差 MixBrand.dll。用户级密钥存在，仅核对是否设置。旧报告的临时后台结论不能替代本轮安装验收。
- 改动前按第四节命令验证，Maven verify 196 项中 195 通过、1 项可选基准跳过，pytest 584 通过，采集 357 项中 9 跳过、其余通过。仓库原无 .git，统一 main，忽略工具链、会话、桌面录屏和非回归所需的原始诊断。模拟器保持独立，新增 [三人样例](integration/fixtures/mix-ime.json) 和三句韩语 mock。
- protocol.py 及 PIME 接受空候选但禁止确认。pytest 指定 test_c_candidates.py、test_pime_module.py、test_protocol_backend.py 共 136 通过。Maven 指定 ContextualWorkflowTest、OcrSpeakerWorkflowTest、ProtocolCodecTest 共 52 通过，覆盖 T2 模型实参、零选人、空候选。遗留旧版依赖预先绑定，M1 处理。

### M1 验证记录 · 2026-12-16

- 追加实机验证见 M5。无 Java 时一次 F8 自动预览、一次上屏与手动发送已通过。彻底退出后，按 F7 能重新唤起管理器，改键仍有效。
- 变更 integration/manager.py、desktop_ipc.py、service.py、PIME 插件和打包三处清单、Workflow 与 LocalEventServer。命名管道限本次登录，状态独立共享，Java 惰性启动并经 PID、回环、健康实例和五字段绑定验证，默认空闲 180 秒回收。请求和确认窗口受保护，兼容旧租约。快译不读取会话快照、不记录预览摘要。
- Maven verify 200 通过、1 个可选基准跳过。原生 test_pime_module.py 125、test_ime_server.py 12 通过。新 test_embedded_one_f8_cold_quick_preview 在 x86 Rime 和真实管道上按合成 F7、一次 F8 后才启动 Java mock，“晚安”预览为 Good night!，连续 F10 只有一次 commit。焦点和预览呈现为测试替身。
- Build 及 test_ime_install.py、test_desktop.py、test_native_session.py 共 65 通过。独立管理器无初始绑定，6 路并发只启动一个 Java，启动 1195 ms，无 OCR 或日志，退出撤销租约。缺密钥回退通过。实际 Windows 登录、真实输入框、正式安装和 API 另在 M5 记录。

### M2 验证记录 · 2026-12-16

- ime_commands.py、translation_ime.py 在选词完成后拦截 ASCII 命令。语言表只接受 en、ja、ko，管理器和 PIME 共用版本校验，原子落盘；写入失败仅影响本句，不谎报保存。原文哈希、拼音选词和指令分离。
- test_pime_module.py 和 integration/tests/test_desktop.py 共 155 通过，含错误值、别名、数字、退格、转义、保存失败、损坏配置、旧英语响应迟到。再次运行 test_ime_server.py -k quick（16.94 秒）通过，现用实际 Engine、Settings 和 Java mock。x86 Rime 的“晚安”从英语切 /u jan、/u kor 后依次得到おやすみなさい、잘 자요!，旧预览不能确认，重读设置为 ko。仍由离屏测试替代前台显示。

### M3 验证记录 · 2026-12-16

- 追加安装版验证。默认全局开关被占用时显示中文提示。已在录键框保存 Ctrl+Alt+Shift+O，真实桌面上能打开首次采集说明，管理器重启后保留设置。
- 交付中文[设置首页](integration/verification/desktop/settings.png)、[智能会话页](integration/verification/desktop/session.png)、[高级页](integration/verification/desktop/privacy.png)及托盘。截图为 Qt 离屏渲染。TSF 精确匹配三项原生键并固定当前按键序列。全局键通过 RegisterHotKey 注册，支持禁用，先保留原注册再写盘。为避免编辑冲突，字母组合要求 Ctrl 和 Alt，功能键只允许 Ctrl 配合 F1 至 F11（排除 F4），可加 Shift。
- test_desktop.py 27 项通过，含录键、重复键、冲突、换位、失败回滚、禁用和只改设置不启动 Java/OCR。原生、服务、安装和管理器合跑 227 项通过，因另一个 x86 测试锁定构建缓存导致 1 项清单比对失败，结束后独立重新 Build 再跑安装 46 项全部通过。test_engine_lifecycle.py 4 项通过，真实 mock Java 进程覆盖旧租约、崩溃、重试、在途和预览保护与空闲回收（加速时钟）。真实桌面按键和登录状态仍需验收。

### M4 验证记录 · 2026-12-16

- 实机首次采集说明显示期间，管理器保持 consent、paused，无选区。未代替用户授权屏幕采集，退出后未恢复会话。当前安装版未做真实手动框选和遮挡复验。
- SmartSession、受控采集与桥接、托盘、悬浮窗和原生智能预览串联。单独的同意对话框，手动确认后才采集。按窗口/进程/实例/选区会话限制上下文，重选暂停，取消恢复，隐藏时托盘标记，停止丢弃迟到结果。歧义不直接上屏。本人昵称在桥内过滤，快译不需要 OCR。
- test_smart.py、test_capture_bridge.py、test_launch_ocr.py、test_pime_module.py 合跑 198 项通过。另一次 M3 原生、x86 与草稿组合 172 通过。CAPTURE_REAL_OCR=1 且 Qt 离屏下 capture 360 项全部通过。模拟的抓帧源和真实子进程覆盖停止、遮挡、重选取消和显隐。
- test_ime_server.py -k quick 再扩展，通过 x86 Rime、Engine 与 Java mock 注入三条样例，Mia 与ユキ分别命中英、日语，本人 204。/u quick 本句韩语，“好”没有可提交译文，Tab 和数字选人后可重新预览。agent-java/scripts/smoke_quick.py 独立回环通过。未实测真实游戏或登录后手工框选。

### M5 验证记录 · 2026-12-16

- 新增 integration/bundle.py、ocr_bundle.py、desktop_install.py、smoke_desktop.py，更新原生清单、管理器登录项、开始菜单、安装检查和旧探针拦截。根目录 README 和各模块文档已同步。所有源码、协议和用例在一个 main 分支维护，根 .gitignore 集中过滤运行时、凭据、实测正文和发布包。无需逐模块 git init。
- 本机已从原安装版本升级至 2026-12-16 Windows x64 测试包，安装清单 SHA-256 前八位为 07B1C781（构建原生清单，升级时保留原品牌 DLL）和 3F165825（桌面清单）。压缩包 MixDesktop-20261216-win-x64.zip 共 3648 个条目，逐项 CRC 检查通过，SHA-256 为 8c7559e306b325b664ad47b62bc23cd6d3d13f7ec9b2b5db8bb27648d4374dc7。发布包仅保存在本地 release 目录。
- 真实安装目录、升级、当前用户启动项、实例摘要、手动上屏、冲突改绑和真实 DeepSeek 两次“晚安”样例见[安装版验收](integration/verification/desktop/README.md)。独立快译测试包无需 OCR，随包 Java 准备 1459 ms，API 预览另计 680 ms。含 OCR 的正式目录再次离屏启动至待机 584 ms，检查后无采集。旧脚本 demo --ui none、smoke.py、smoke.py --real-ocr 均通过，后两项各 6 个检查，使用 Java mock。模拟器保持独立。未另开真实旧 live 抓屏。
- 全量 pytest 674 项通过，含安装、升级回滚、密钥隔离和无正文模式，测试使用离屏 Qt。Maven 加 -Dscheduler.benchmark=true 后 206 项全部通过，旧 JAR 回放 8/8。SessionRepository 最多保留 32 个会话、4096 个去重事件，每会话 512 个修订的可读窗口、1024 个环形事实、1024 个锚点及 256 个结果。12,288 次连续修订与在途保护通过。三路公屏阻塞时草稿 22.627 ms（含 20 ms 模拟延迟）。
- 本地 Java mock 复测至健康检查 1141 ms，首次预览 47 ms，30 次热预览中位 1.63 ms。运行 interaction/tests/benchmark_pinyin.py 测得合成焦点、实际 x86 拼音 1200 键 P50 为 0.292 ms、P95 为 0.504 ms，0 管理器请求。合成回放配真实 OCR 的平均工作集 48.99 → 187.94 → 49.13 MiB，开启时 CPU 占整机 1.943%，[范围和原始测量方法](integration/verification/OCR_RESOURCES.md)。
- 安装版于 05:17:36 启动随包 Java，在约 180 秒后回到 idle。Java 进程、临时目录和绑定均已回收，托盘继续运行，公屏保持关闭。
- 未注销当前 Windows 账户，未在新账户执行完整安装和卸载。回退、故障回滚及偏好保留有隔离目录和替身测试，没有卸载现用输入法。真实智能会话须用户同意后在独立模拟器中手工框选，T5、T6 当前为合成联调，T8 缺重新登录，均不据此宣告发布通过。

### UI 改版后拼音输入修复 · 2026-12-16

- [x] 修复按键回调同步查询前台应用光标造成的等待。只读取 Win32 光标状态。没有合适的光标、投递或绘制失败、12 毫秒内未确认显示时保留 PIME 原生候选。已显示的自绘窗在失焦后自动收起。
- [x] 不再为改变每页候选数量而先删除可用的拼音文件。启动时检查方案和索引，缺失或为空时执行完整部署。保留个人词典和手改的 YAML。
- [x] 根目录 pytest 703 项通过，含 [候选窗故障回退](interaction/tests/test_candidate_hud.py)、[升级与损坏恢复](interaction/tests/test_ime_upgrade.py) 和拼音、暂存隔离回归。x86 合成焦点下 1,200 次按键 P95 为 0.675 毫秒，未发起管理器请求。该数据不包含实际候选窗绘制。
- [x] 本机已升级并通过安装检查。[实测记录](integration/verification/desktop/README.md) 覆盖有无系统光标两种编辑器和本地聊天模拟器。尚未确定最初发生异常的应用，未在该应用内复验。

### 应用内主题与输入法图标修复 · 2026-12-16 16 时

- [x] 无系统光标时也先显示主题候选，后台异步校正位置。保留 12 毫秒的本地绘制确认时限、失焦保护与故障回退。快捷翻译暂存和中英文切换提示使用同一主题。
- [x] 修复旧版升级时仅核对插件 ICO 而沿用旧系统资源的问题。安装、升级和 MixCheck 均核验实际嵌入的图标。升级保留原 TSF 注册、系统默认键盘和用户设置。
- [x] 根目录 pytest 712 项通过。实际安装版分别在普通输入框和无系统光标的输入框验证候选、选词、切换、快译预览及取消。详见[验证记录和范围](integration/verification/desktop/README.md)。已验证注册图标资源，Windows 切换面板是否已刷新及用户原应用中的位置仍需目视确认。

### 任务栏模式图标与候选窗位置 · 2026-12-16 16 时 41 分

- [x] 任务栏“中”和“EN”与 Mix 的 M 使用同一底版。保留中英文切换、全半角和大写锁定状态。原生准备、安装和升级共用文件清单。
- [x] 修复缺少系统光标时按窗口高度停靠、遮挡拼音的问题。后台优先取当前组合串的末行矩形，查询不读取正文。候选窗优先放在行下方，空间紧张时用单行，单行也放不下才翻到上方。慢速打字复用同一次组词的可见位置，失焦、取消或结束后清除。
- [x] 741 项测试通过。本机升级后恢复选中 Mix，已验证 x86/x64 注册、Java 实例摘要和离线 WebView2 的三种输入位置。详见[实测记录](integration/verification/desktop/README.md)。
- [ ] 未在原截图应用内复测，也未直接查看任务栏的最终绘制。缺少系统光标时首键可能先短暂停靠，应用拒绝提供坐标时仍使用停靠位置。

### QQ 聊天输入区定位 · 2026-12-16 17 时

- [x] 确认本机 QQ 可返回高 195 物理像素的编辑区，但本次未取得字符矩形。原先高于 180 像素的区域会直接放弃定位，导致候选窗停靠到整个 QQ 窗口下方。
- [x] 后台补查同一进程的 Chromium 渲染子窗和焦点编辑器的字符位置。只有 QQ 聊天编辑区仅提供边界时，才按缩放估算首行。保留焦点、密码控件、位置时效检查和手动发送机制。
- [x] 765 项测试通过。完成本机原生更新并恢复 Mix，独立安装包验证通过。见[实测范围与位置回放](integration/verification/desktop/README.md)。
- [ ] 只有边界时无法确定实际换行或滚动位置，仍需在 QQ 会话里目视复验。

### 候选窗短暂闪白与模式图标刷新 · 2026-12-16 17 时 20 分

- [x] 候选窗在原生后端启动时预热。首键遇到窗口初始化时等待本次绘制确认，线程异常退出后可重试。相同输入位置、相同内容且仍可见的候选不重复绘制。旧编辑器的停用通知不会收起新编辑器的候选。
- [x] 隐藏候选时不再向 PIME 发送列表或光标更新。保留原生候选回退、焦点保护和手动发送。
- [x] 任务栏中英文按钮在创建、更改和键盘重新开启时使用 Mix 图标。保留停用状态和中英文、全半角、大写锁定切换。
- [x] 根目录 pytest 772 项通过。已升级本机并恢复选中 Mix。安装版 300 次离屏显示检查、图标回包、173 项文件校验和独立安装包检查通过。详见[验证记录](integration/verification/desktop/README.md)。
- [ ] 未直接捕获用户看到的瞬时画面。Windows 停用时的图标外观仍由系统控制，绘制失败或 12 毫秒内未确认显示时仍可能看到原生候选。

### Windows x64 发布包 v0.1.0 · 2026-12-17

- [x] 更新项目首页、架构图、安装和使用说明、开发流程与第三方组件说明。统一使用根目录 `VERSION` 标识发布包版本。
- [x] 拆分设置页构建、输入法快捷键和预览确认逻辑。保留原窗口焦点校验、手动确认上屏与手动发送。
- [x] 统一桌面与 OCR 运行时依赖收集和校验。增加 `python -m integration.release`，生成完整 ZIP 和 SHA-256 文件。修复简体中文 Windows 下旧版 Rime 对中文用户路径的处理。
- [x] 根目录 pytest 799 项、采集测试 360 项、Java 测试 206 项（含单独执行的调度基准）通过。21 份协议示例校验通过。解压包通过离线检查、管理器启停和模拟输入验证。详见[发布包验证记录](integration/verification/desktop/README.md)。
- [ ] 实时显示器枚举未通过，测试时显存仅剩 11 MiB。需在显存充足的交互桌面复测框选和采集。本轮未改变系统输入法注册，未调用付费翻译接口。
