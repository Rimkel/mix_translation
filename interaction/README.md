# Windows 翻译输入法与聊天模拟器

## 安装版

日常操作和独立安装包见[项目首页](../README.md)。安装后 Ctrl+F7 先进入本地暂存，按一次 Ctrl+F8 自动预览，Ctrl+F10 确认后由用户手动发送。空暂存下输入 `/settings` 再按空格打开设置。目标语言、改键、智能会话和登录启动均可在托盘中管理，见[中文设置页](../integration/verification/desktop/settings.png)。

## 单独打开模拟器

双击 [ChatSimulator.exe](../capture/dist/ChatSimulator/ChatSimulator.exe) 或从项目根目录运行 `.\start.ps1`，点击 **播放**。左侧居中的公屏下方是普通的单行输入框。输入文本并按 Enter，就会看到自己的消息随公屏上滚。模拟器没有内置 OCR、翻译快捷键、预览框或会话连接。

## E3 · Windows 原生翻译拼音

### 开发回归用旧脚本另开实时翻译

已安装 Java 预览版 Mix 时，可以在另一个普通 PowerShell 窗口执行以下命令。需要 Java、项目 Python 环境和 `DEEPSEEK_API_KEY`。旧的固定译文版需先切换到其他输入法，从项目根目录运行 `.\interaction\native_ime.ps1 Update` 并确认系统更新。首次安装步骤见下方。

```powershell
Set-Location E:\mix_translation
.\start.ps1 --source live --model deepseek --native-ime --ocr-languages "base,ko" --timings
```

1. 让模拟器公屏保持可见。手动框选历史消息，避开输入框和按钮，按 Enter 确认。外部翻译会读取选区内的消息，包括自己已经发送的文字。
2. 点击模拟器的空白输入框，用 **Win+空格** 切换到 Mix。按 **Ctrl+F7** 开启暂存，打字并完成选词。
3. 按一次 **Ctrl+F8** 请求翻译，等待自动出现回复对象、目标语言和译文。确认后按 **Ctrl+F10** 上屏。检查输入框中的文字，再按 **Enter** 将消息发到模拟器公屏。
4. 点翻译控制栏的 **关闭退出** 单独停止采集。关闭模拟器不会停止实时翻译。

模拟器和其他支持系统输入法的文本框使用同一条原生输入法路径。DeepSeek 模式会将公屏识别文字和明确提交的草稿发送至 API。详见 [联调说明](../integration/README.md)。

用户登录后，已启用的 Mix 登录任务会预热拼音引擎。普通拼音无需启动 Java。管理器未运行时，Ctrl+F7 会在后台唤起管理器和 Java。若已有 `--native-ime` 旧会话，插件兼容该绑定，旧启动器退出时撤销共享。在普通桌面应用里，首次连接若继承了关闭的中文输入开关，Mix 会向 Windows 请求开启一次，收到确认后开始处理按键。同一连接内手动关掉后不会反复重开。

### 普通拼音

在允许系统输入法的文本框中，用 **Win+空格** 选 **Mix Translation · 翻译拼音**。关闭大写锁定，直接输入 `nihao`，出现候选后按空格选“你好”。普通拼音无需按 Ctrl+F7。若无候选，先在未组词时轻按一次 Shift 切换中英文。不要用回车测试聊天框。

普通拼音和翻译暂存都由 [Windows 文本服务框架 TSF](https://learn.microsoft.com/en-us/windows/win32/tsf/about-text-services-framework) 路由，无需逐个登记程序。控件需要允许系统输入法并提供有效焦点。普通模式选词后直接上屏。

可在 Chrome 或 Edge 打开[离线测试页](verification/e/pinyin.html)。分别点击单行框、多行框和可编辑区域，逐键输入 `nihao` 后按空格。每一框应显示“已合成 1 次”和“一致”。本机 Edge 首次聚焦时曾直接写入首字母，刷新测试页后复测通过。若遇到这种情况，先取消未完成的组词，检查已上屏的字母，再重新聚焦试打。输入法不会自动删除或补写正文。

如果所有程序都只输出字母，先用下面的命令恢复后台并临时选中 Mix。如果只有某个输入框异常，先在同一应用的其他普通文本框或离线页交叉检查，记录窗口类型、是否有候选、是否仅第一键异常。不要提供聊天正文。

```powershell
Set-Location E:\mix_translation\interaction
.\native_ime.ps1 Switch
```

### 通过系统 Mix 暂存和翻译

选中 Mix，**按 Ctrl+F7，看到“快捷翻译”或“智能回复”的提示后再打字**。暂存只处理开启后新选的字词，不读取框里已有的草稿。先把光标放在想插入的位置，避免选中已有文本，确认上屏可能替换选区。

| 操作 | 应看到的结果 |
| --- | --- |
| Ctrl+F7 | 在普通拼音和翻译暂存之间切换。退出会清空未提交内容 |
| 分段输入 `chiwan`、`fan`、`zai`、`yiqi`、`wan` | 每段按显示的数字选词或空格选首项。本机“再”是第二项。暂存为“吃完饭再一起玩”，正文仍为空 |
| Backspace | 先改正在组的拼音。没有拼音时删除一个暂存字符，旧预览立即失效 |
| Ctrl+F8 | 完成选词后，按一次请求翻译。预览不抢焦点，快译显示目标语言，智能回复显示玩家和语言。对象不明确时用 Tab 或数字选人后重新预览，没有候选时用 `/u quick` 切回快译 |
| Ctrl+F10 | 看到预览后 30 秒内确认一次，向当前编辑器提交单行译文并返回普通拼音。重复确认无效。过期后可重新请求预览 |
| Esc | 先退出语言命令、拼音或玩家候选，再取消整句并回到普通拼音。切换窗口、失焦或输入法停用后不要继续使用旧预览 |

如需观察按键计数，可在普通 PowerShell 中进入本目录，选任一简体中文输入法，再运行 `.\native_ime.ps1 Editor`。这个专用测试窗只对自身进程激活 Mix，关闭后不保存正文。核对 `ActivateProfile 0x00000000`、`PIME DLL loaded`，点击正文确认 `Editor focus yes`，再按上表操作。若专用测试窗没有提示且只输出字母，本机曾按一次 Ctrl+空格后恢复。其他应用可能占用该快捷键。

E3 使用 PIME 原生 DLL、PIMELauncher 和独立 Rime `pinyin_simp`。按键由 TSF 路由。原生服务不读写剪贴板，不用 UIA 改写正文，也不注入按键。普通拼音、候选和未选定的拼音留在本地。显式翻译请求只连接启动器绑定的本机 Java 服务，使用 DeepSeek 时由 Java 调用外部 API。连接失败、会话变更或提案不匹配时，旧结果不能上屏。TSF 提交无法证明外部编辑器已接受文字，请自行核对。暂存取消、失焦或确认后没有历史恢复，已上屏的文字可用编辑器自身的撤销功能处理。

普通拼音在组词期间拦截收到的回车，未组词时应用仍可能用回车发送。原生模式不提供自动输入或自动提交消息。游戏未验证，请勿用于游戏或登录、支付等敏感界面。原生 Edit 和 RichEdit 的密码及只读样式会被拒绝，自绘控件依赖宿主正确关闭敏感输入框的 IME。控制台、无候选界面的会话和前台窗口与焦点控件分属不同进程的场景不启用翻译。

翻译期间请留在原输入框。切换前先按 Esc，回来后重新开启。Mix 会检查焦点变化和组词终止通知。旧提示可能短暂残留，不能作为继续确认的依据。共用窗口句柄且没有报告焦点变化的自绘控件、同框移动插入点，以及 Windows 异步通知到达前的切换仍有限制。收到的快捷键也取决于应用和系统，未看到提示时请勿继续输入私密内容。

### 仅原生组件的开发安装、检查和卸载

本节命令只维护系统输入法，不包含 64 位桌面管理器。完整部署请用[独立安装包](../integration/README.md)。

新机器需要 x64 Windows、64 位 Python 3.11+、本目录的 `.venv`、7-Zip 和 Windows 自带的 .NET Framework 4.x C# 编译器。可用 `$env:MIX_7ZIP` 指定 `7z.exe` 的绝对路径。管理登录任务使用 comtypes，创建环境后在本目录执行 `.\.venv\Scripts\python.exe -m pip install -e ".[windows,test]"`。始终从普通 PowerShell 启动，机器级操作由 Windows 弹出管理员确认。已安装机器无需重复 Install。

登录任务位于 Windows 任务计划程序库根目录，名为 `MixTranslationIME-` 加当前账户的短标识。可在任务计划程序中查看或停用。它只在该用户登录时执行安装目录的 `pythonw.exe` 和 `mix_start.py`，不需要开发目录、管理员权限或保存密码。启动器就绪后通过私有管道验证 Rime 能够加载，成功即退出，后续由 PIME 自带的后台负责运行。启动脚本最多尝试 3 次，任务失败可再间隔 1 分钟重试 2 次。不会添加周期性任务。旧版 Run 项只有在新任务实际运行并通过独立握手后才会移除。手动停用的条目不会被覆盖。

| 命令 | 行为 |
| --- | --- |
| `.\native_ime.ps1 Build` | 下载并校验固定版本的 PIME、Rime 数据和安装包，在 `.ime-runtime` 构建。不会注册系统输入法 |
| `.\native_ime.ps1 Install` | 仅首次安装。部署到 `%ProgramFiles%\MixTranslationIME`，注册 x64/x86 COM 和 TSF，机器级启用 Mix，添加当前用户的键盘和登录启动项。检测到其他 PIME 安装时拒绝覆盖 |
| `.\native_ime.ps1 Status` | 查看注册、启用、激活、管道和 `login` 中的任务名、开关、上次运行时间、返回码和旧 Run 项状态 |
| `.\native_ime.ps1 Repair` | 修复机器级启用值，恢复缺失的登录任务，实际执行并检查握手。手动禁用的任务需由用户自行重新启用。保留默认键盘和已有顺序 |
| `.\native_ime.ps1 Check` | 检查两套 DLL 签名、COM 工厂、服务握手和用户配置。退出码 2 表示本机用户已启用但当前 TSF 枚举仍未启用，不能据此宣称记事本可用 |
| `.\native_ime.ps1 Verify` | 校验安装清单，在独立进程激活并检查按键服务，再从新进程复核。新版额外使用私有连接模拟中文开关通知，不向编辑器输入 |
| `.\native_ime.ps1 Start` | 单独启动本地 PIME 后台并检查握手 |
| `.\native_ime.ps1 Enable` | 重新启用当前用户的 Mix、后台与登录启动项，不设为默认 |
| `.\native_ime.ps1 Switch` | 检查并按需启动后台，支持从英文键盘临时切换到 Mix，保留默认键盘。独立进程未观察到切换则返回 2 |
| `.\native_ime.ps1 Update` | 先退出测试窗、切回其他输入法。更新插件、服务、登录脚本及测试窗，并迁移启用中的旧登录项。旧安装不含登录脚本时先运行此命令 |
| `.\native_ime.ps1 Uninstall` | 先切回其他输入法并关闭加载了 Mix 的应用。移除本项启用、启动项、服务注册和安装目录，保留用户配置与开发缓存。遇到文件占用先关闭相关应用再重试 |

如果 Win+空格中找不到 Mix 或记事本正文中 Ctrl+F7 没有提示，请先停止输入。在普通 PowerShell 中执行 `Set-Location E:\mix_translation\interaction` 和 `.\native_ime.ps1 Status`，按结果排查。

- `login.enabled=true`、`login.last_result=0` 表示上一次登录任务成功。请同时检查 `login.last_run` 是否属于本次登录。`pipe=true` 表示管道可连接，`Check` 或 `Verify` 进一步核实引擎能响应。
- `pipe=false` 时运行 `.\native_ime.ps1 Start` 恢复当次输入。若登录任务缺失或失败，检查 `login` 和 `.\native_ime.ps1 Repair`。首次连接期间若出现字母，请先停止打字，待引擎就绪后重新选 Mix。
- `user_enabled=false` 且本机已安装时，如需启用，运行 `.\native_ime.ps1 Enable`。`Repair` 会拒绝替用户启用已停用的配置。
- `user_enabled=true` 且 `machine_enabled=false` 时运行 `.\native_ime.ps1 Repair`。本机旧版安装用此命令恢复，无需卸载或重启。
- 运行 `.\native_ime.ps1 Check`。`enabled=true` 表示独立进程可用，`active=true` 表示当前选中。`Install`、`Enable`、`Repair` 和 `Check` 返回 2 表示独立进程仍未启用。请保留 Status 与 Check 的输出供排查。

E3 的 Rime 配置和编译缓存位于 `%LOCALAPPDATA%\MixTranslationIME\PIME\Rime`，初始关闭用户词典学习。原生服务不主动记录草稿或按键日志。`--native-ime` 运行期间的会话绑定文件为 `%LOCALAPPDATA%\MixTranslationIME\java-session.json`，其中不含 API 密钥。

**历史工具**　E1/E2 仍有独立的可选回归入口，使用 `.\run_ime.ps1 e1 -Prepare` 或 `.\run_ime.ps1 e2 -Prepare`，需安装 `.[windows,test]`。其 Ctrl+F6 绑定与 UIA 写入只用于早期记事本空白样例。E2 保留离线固定预览，用于单独验证输入流程，不连接本次 Java 会话。仅对无敏感数据的样例开启 `-Trace`，它会保存选词与正文读回结果。[E 阶段历史记录](verification/E_VALIDATION.md) 中的原生实测针对当时版本，新版的模拟焦点与真实 Rime 回环用例见 [原生服务测试](tests/test_ime_server.py)。

## A–D 历史测试宿主的安装与运行

下文是单模块测试、故障复现和记事本 UIA 试点的使用记录。经 `run.ps1` 或 `python -m desktop_interaction` 打开的受控宿主只用于独立回归。当前项目入口为根目录的 `.\start.ps1`。

Windows，Python 3.11 及以上。开发环境使用 Python 3.13.2、PySide6 6.10.2；测试依赖为 pytest 8.4.2。依赖固定在本目录的 `pyproject.toml`。

在 PowerShell 中执行：

```powershell
Set-Location E:\mix_translation\interaction
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\run.ps1
```

如系统执行策略阻止 `.ps1`，可直接启动：

```powershell
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
E:\mix_translation\interaction\.venv\Scripts\python.exe -m desktop_interaction
```

使用本地安装后的命令入口也可启动：

```powershell
.\.venv\Scripts\translation-interaction.exe --mode delay --delay 2 --timeout 8
```

参数均通过 `--help` 查看；常用参数如下：

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `--session` | `demo-001` | 协议会话 ID |
| `--native-language` | `zh-CN` | 草稿母语标签 |
| `--hotkey` | `Ctrl+Alt+F8` | 读取并翻译草稿 |
| `--restore-hotkey` | `Ctrl+Alt+F9` | 安全恢复上次原文 |
| `--mode` | `fixed` | Mock 模式 |
| `--translation` | `Hello, everyone. We are ready.` | 模拟译文，不代表实际翻译能力 |
| `--delay` | `0` | 模拟交付延迟，单位秒 |
| `--timeout` | `8` | 单次请求有效期，单位秒 |
| `--jsonl` | `interaction/logs/events.jsonl` | 请求和实际结果导出位置 |
| `--replay` | 无 | 启动时加载回放文件 |
| `--inbox` | 无 | 持续读取新追加入站事件，不更换当前请求 |
| `--retain-cancelled` | 关闭 | Mock 保留取消请求并实际交付迟到响应，供 B 验证 |
| `--trace` | 无 | 本地诊断 JSONL，包含实际入站响应、本地草稿、焦点、决定和发送计数；不是公共协议 |
| `--b-peer` | 关闭 | 创建无输入适配器授权的第二个本地窗口，供切窗测试 |
| `--capture-rect` | 无额外区域 | 添加采集排除矩形 `x,y,width,height`，可重复；坐标为 Qt 全局逻辑像素 |

热键使用 Windows `RegisterHotKey`，带 `MOD_NOREPEAT`。只接受 `Ctrl+Alt+F1` 至 `Ctrl+Alt+F11`；翻译与恢复组合必须不同。F12 保留，Enter、字母键、Tab、Shift/Windows 组合不提供。注册被占用时，状态区显示失败，应换用另一个允许的组合后重启。热键释放前不读取，所有修饰键稳定释放后才执行；等待释放期间切窗或超过 5 秒会取消。

## A：读取、固定译文、替换

1. 启动程序，确认日志提示全局热键已注册，且输入适配器为“受控宿主”。
2. 点击草稿输入框，输入一行中文；保持焦点在该输入框。
3. 按下并完全释放 `Ctrl+Alt+F8`。状态经历等待释放、等待提案、复核与替换，最后出现 `applied: replacement_verified_not_sent`。
4. 核对输入框为固定译文，“发送计数”仍为 0；下方备份区域保留原文和译文。
5. 输入框焦点和内容均未变化时，按 `Ctrl+Alt+F9`，确认原文恢复且发送计数仍为 0。

Enter 是宿主提供的**用户手动发送测试**：只有用户自行按下时，才增加本地发送计数并清空输入。自动读取、写入、验证和恢复路径均不模拟 Enter，也不提交消息。Shift+Enter 可手动产生多行草稿，但自动替换会拦截多行原文或译文；直接粘贴多行到测试输入框也会被拦截。

## B：MockBackend 故障复现

模式、延迟和固定译文可在宿主顶部调整，对下一次热键请求生效。调整控件后，先返回草稿输入框，再按热键。每个新请求由本模块增加草稿版本并生成新 request_id。

| 模式 | 操作与预期 |
| --- | --- |
| `fixed` | 使用当前固定译文；延迟为 0 时完成 A 的正常流程。 |
| `delay` | 设延迟 3 秒，发起后继续输入；请求取消，新输入保持原样。重新发起后切到其他窗口，也应取消。 |
| `fail` | 后端返回 failed；原文保留，结果为 failed。 |
| `ambiguous` | 返回候选对象，不写输入框。开启悬浮窗交互模式，选中候选并点击使用；返回草稿再次按热键，以新的 explicit_target 请求获得 ready。 |
| `out_of_order` | 设延迟 2 秒，第一次热键后很快再按一次。第二次响应先交付，旧请求响应随后交付并被拒绝；旧响应不覆盖新状态。 |
| `stale` | 返回错误草稿版本；本地拒绝提案，保留原文。 |
| `hash_mismatch` | 返回错误原文哈希；本地拒绝提案，保留原文。 |

另外可按以下步骤复现：

- **主动取消**：设延迟 3 秒，发起后点击“取消当前请求”。不应替换；点击其他控件本身也会使输入焦点校验失败。
- **超时**：用 `--delay 10 --timeout 2` 启动，保持焦点等待；超时后原文不变。
- **重复热键**：在延迟期间再次按热键，原请求记为 cancelled/superseded；新版本才能获得写入资格。
- **多行**：输入框用 Shift+Enter 产生两行，再发起请求；得到 manual_required，原文不变。单行模式下也会拦截包含换行、Unicode 行分隔符等控制字符的译文。
- **输入法组词**：中文输入法仍显示未提交的组词时尝试热键，宿主基于 Qt preedit 信号拒绝处理；不会通过 Enter 结束组词。真实输入法与外部应用的兼容性仍需逐项人工验证。
- **恢复保护**：成功替换后编辑译文、移动输入焦点或切窗再恢复，恢复应被阻止；使用“复制原文”后自行确认输入框并粘贴。

### B：四项桌面复现与证据验证

这组测试特意保留取消请求的 Mock 响应，验证它们**真正到达后被拒绝**，而不是只验证取消时清空队列。模拟译文中的字面 `{draft_version}`、`{original_text}` 会按各请求展开，可区分新旧提案。展开不修改请求原文或哈希。

先关闭此前的测试宿主，避免全局热键占用；每次只运行一个案例。下面的启动器不终止其他进程、不操作窗口，不删除已有证据。它为每次运行生成 `interaction/verification/b-runs/<UTC时间>-<场景>/` 目录，并拒绝复用已存在 `trace.jsonl` 或 `events.jsonl` 的目录。可用 `-OutputDirectory` 指定 interaction 内的其他子目录；相对路径以 interaction 为基准，路径不能经过链接或 junction。

从 `E:\mix_translation\interaction` 启动任一案例：

```powershell
.\verification\run_b.ps1 -Scenario switch
.\verification\run_b.ps1 -Scenario repeat
.\verification\run_b.ps1 -Scenario timeout
.\verification\run_b.ps1 -Scenario out_of_order
```

每次启动后，确认日志中的热键注册成功。所有案例均只使用宿主和它创建的辅助窗口，保持发送计数为 0，不按 Enter。计时从日志出现 `draft.requested`/“等待提案”开始，而不是从开始按键时算起。需要修改草稿时，点击已观察到的草稿框，再用 Ctrl+A 输入下面规定的单行标记；不要在等待期间操作其他设置控件。

| 案例 | 逐项操作 | 必须观察到的结果与最终草稿 |
| --- | --- | --- |
| `switch` | 在宿主输入框按下并完全释放翻译热键，确认请求已发出；在 30 秒内切到“B切窗测试窗口 · 无输入授权”。观察原请求取消，再回到宿主输入 `NEW_SWITCH_DRAFT`。不再发起请求，继续等到首请求发出至少 30 秒。 | 真实前台窗口发生变化，旧请求取消；旧 `OLD_SWITCH_v1` ready 随后仍到达并被忽略。宿主最终为 `NEW_SWITCH_DRAFT`，辅助窗口的 `PEER_UNCHANGED` 不应被自动修改。 |
| `repeat` | 保持原草稿不变，在几秒内连续两次按下并完全释放翻译热键；每次等日志确认请求已发出。两次之间不编辑、不移焦点。从第二次请求开始等待至少 25 秒。 | 第一次请求取消为 `superseded_by_hotkey`；两个 request_id 不同、版本从 1 到 2。旧响应确实到达并被忽略，新响应替换成功。最终为 `REPEAT_v2`。 |
| `timeout` | 按热键发起请求，保持焦点约 5 秒，直到出现 `cancelled: timeout`。此后在原框输入 `NEW_TIMEOUT_DRAFT`，不再按热键；继续等到原请求发出至少 25 秒。 | 超时后的 `OLD_TIMEOUT_v1` ready 仍实际到达并被忽略，最终仍为 `NEW_TIMEOUT_DRAFT`。 |
| `out_of_order` | 两次完整释放的翻译热键之间间隔少于 20 秒，保持草稿和焦点不变。第二个请求约在其发出 20 秒后得到 `ORDER_v2` 并 applied；马上将草稿改为 `NEW_ORDER_DRAFT`。继续等到首请求发出至少 40 秒。 | 第二个 ready 先到并完成替换；第一个 `ORDER_v1` ready 后到并被忽略，不能覆盖应用后新增的草稿。最终仍为 `NEW_ORDER_DRAFT`。 |

每项完成后关闭测试宿主，等启动器返回，再检查它显示的目录。`events.jsonl` 是公共协议请求及实际结果；`trace.jsonl` 是独立的本地诊断格式，含原文、前台 HWND、输入活动、实际入站事件及忽略决定。诊断默认关闭，也不发送到后端。

用实际运行目录替换下面的 `$caseDirectory`，再执行对应场景的验证命令。无需 Java 在线，也不会对任何窗口执行输入：

```powershell
$caseDirectory = 'E:\mix_translation\interaction\verification\b-runs\实际目录'
.\.venv\Scripts\python.exe verification\verify_b_trace.py "$caseDirectory\trace.jsonl" --scenario switch --expected-final NEW_SWITCH_DRAFT
.\.venv\Scripts\python.exe verification\verify_b_trace.py "$caseDirectory\trace.jsonl" --scenario repeat --expected-final REPEAT_v2
.\.venv\Scripts\python.exe verification\verify_b_trace.py "$caseDirectory\trace.jsonl" --scenario timeout --expected-final NEW_TIMEOUT_DRAFT
.\.venv\Scripts\python.exe verification\verify_b_trace.py "$caseDirectory\trace.jsonl" --scenario out_of_order --expected-final NEW_ORDER_DRAFT
```

每个目录只运行与之对应的一条验证命令。验证器要求：旧 ready 确实在取消后交付、紧随其后的 ignored 决定没有改变草稿、旧 ID 没有 applied、最终文本完全一致，且所有记录的发送计数均为 0。切窗、超时、乱序三项还要求规定的新草稿在旧 ready 到达前已经存在，不能在响应之后才补输入最终标记。重复/乱序案例必须恰好有两个递增版本；乱序还要求新 ready 及新 applied 早于旧 ready。缺少迟到响应、提前结束、额外发起请求、发生发送或最终草稿不符均返回非零状态，不能作为通过证据。

## C：悬浮显示与候选选择

悬浮窗默认是置顶的 `Qt.Tool` 窗口，鼠标穿透、不接收焦点，显示和公屏更新不主动激活窗口。深色卡片背景为 `rgba(17,25,38,210)`，保留半透明效果；文字保持清晰。它展示译文、source_message_id 和版本，事件附带原文、作者时也一并显示，否则标记未提供。`chat.translated` 只更新显示，不生成草稿请求、不写输入框，ready 和 failed 都不获得写入权限。

勾选“悬浮窗交互模式”后，悬浮窗切换为可从任务栏或窗口列表选择的 `Qt.Window`，允许点击和选择候选。拖动顶部标题可移动，拖动右下角手柄可缩放，最小尺寸为 340×320 个逻辑像素。取消勾选后恢复穿透与不接收焦点。进入交互模式及实际点击会影响草稿焦点，等待中的本地写入权限会随之撤销。

采集排除不依赖 25 毫秒定时器：标题拖动、缩放及程序设置几何位置先检查新矩形；已知区域相交时先隐藏，再改变几何。宿主或聊天区域移动/缩放时也会同步更新排除区域。窗口显示只有在区域安全时才允许；重叠隐藏后可点击宿主“将悬浮窗移到安全位置”恢复。若当前屏幕没有足够的安全位置，保持隐藏并提示调整区域或尺寸。

默认排除宿主的“聊天采集测试区域”。真实 capture 区域必须显式提供，不能从宿主矩形推断任意屏幕采集位置：

```powershell
.\run.ps1 --capture-rect '1200,200,500,280' --capture-rect '100,100,400,120'
```

每项为 `x,y,width,height`，宽高必须为正数，坐标是 **Qt 全局逻辑像素**。它不是 OCR 或 Win32 物理像素坐标；缩放比例、多屏及物理坐标到逻辑坐标的转换需由实际接入方验证。这里没有启动 OCR；对真实采集区域的避让保证只覆盖明确提供的矩形。

### C：可复现交互入口

先关闭之前的测试宿主，避免热键占用。从 `E:\mix_translation\interaction` 运行：

```powershell
.\verification\run_c.ps1
```

启动器使用 `c-demo` 会话、ambiguous 模式、90 秒超时和版本标记译文 `C_v{draft_version}`，并启用取消后的 Mock 交付。每次生成新的 `interaction/verification/c-runs/<UTC时间>/`，其中 `events.jsonl`、`trace.jsonl`、`inbox.jsonl` 均在同一目录。可用 `-OutputDirectory` 指定 interaction 内的新子目录；已有目录、越界路径或经过链接/junction 的路径会被拒绝。启动器不控制窗口、不终止进程、不删除或混录已有证据。

按下列顺序检查；只使用样例草稿，保持发送计数为 0，不按 Enter：

| 项目 | 操作 | 应核对的边界 |
| --- | --- | --- |
| 默认显示不抢焦点 | 点击宿主草稿框，保持光标在其中；观察默认悬浮窗及收到的公屏更新。 | 草稿保持焦点，前台仍是宿主；公屏内容出现在悬浮窗，草稿与发送计数不变。 |
| 移动与缩放 | 勾选交互模式，从任务栏选中悬浮窗；拖动标题，再拖动右下角手柄，尝试缩到最小尺寸。 | 标题拖动只改变位置，手柄改变尺寸，不能小于 340×320；不会触发草稿替换或发送。 |
| 实际鼠标穿透 | 在交互模式将悬浮窗放到宿主“穿透点击测试”按钮上方，避开聊天采集区；返回宿主取消交互模式，重新聚焦草稿，再点击屏幕上该按钮所在位置。 | 点击穿过悬浮窗，底层按钮计数增加；该按钮不抢输入焦点，草稿仍在原框，发送计数为 0。不要用交互模式下的按钮点击代替穿透测试。 |
| 采集区域避让 | 在交互模式拖动或缩放悬浮窗，使其与宿主聊天采集区或显式额外矩形相交。 | 相交时立即隐藏；“将悬浮窗移到安全位置”可恢复安全显示，不能只等一个定时器周期才隐藏。 |
| 候选只建立显式目标 | 回到草稿框按下并完全释放翻译热键，等候选出现；勾选交互模式，选中候选并点击“使用候选”。 | 选择本身不提交新请求、不替换、不发送。旧候选批次被清空，宿主显示 explicit_target，必须回到输入框重新按热键。 |
| 重新请求才可替换 | 回到原输入框，确认草稿后再次按下并完全释放热键。 | 新 request_id、新 draft_version 及当前完整草稿哈希重新生成；ready 的 target、ID、版本、哈希、窗口、控件及输入活动全部有效才替换。 |
| 选择后仍可失效 | 将延迟设为数秒，返回草稿框发起选择后的新请求；等待期间继续编辑或切窗，或让其超时。 | 仍撤销本地写入权限；选择候选不是永久授权，旧结果不能覆盖新输入。 |

候选关联当前请求和本地展示的批次，未知候选、与所列语言/消息不匹配的目标、已消费或被新请求清空的旧批次均会被拒绝。收到 needs_selection 后，该 request_id 已锁定为“必须重新请求”；即便后端再送同 ID、同版本、同哈希的 ready，也不能直接升级为写入权限。若要验证该边界，可在第二个终端先启动倒计时，再回宿主于倒计时内按热键并保持原输入焦点：

```powershell
$caseDirectory = 'E:\mix_translation\interaction\verification\c-runs\实际目录'
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
.\.venv\Scripts\python.exe -m desktop_interaction.jsonl_tool propose --requests "$caseDirectory\events.jsonl" --output "$caseDirectory\inbox.jsonl" --translation SAME_ID_MUST_NOT_APPLY --wait 15
```

工具倒计时结束才读取最新请求，追加与之匹配的 ready；如果它对应当前 needs_selection 请求，应显示拒绝后续响应、保留原候选与草稿，而不是替换成 `SAME_ID_MUST_NOT_APPLY`。先在终端启动倒计时，再回宿主发起请求；请求后才切到终端会先因焦点变化失效，验证的是另一条保护。

### C：公屏入站与本地诊断

启动器创建的 inbox 可由独立进程追加符合公共协议的 `chat.translated`。事件 session_id 需为 `c-demo`、request_id 为 null；每个 event_id 必须唯一，否则 inbox 去重后不会再次显示。可将下面示例作为 UTF-8、无 BOM 的完整 JSONL 行追加到该目录的 inbox；时间为带时区 ISO 8601 示例，实际后端应使用实际生成时间：

```json
{"schema_version":"1.0","type":"chat.translated","event_id":"c-chat-display-001","session_id":"c-demo","created_at":"2026-10-31T04:00:00+08:00","request_id":null,"payload":{"source_message_id":"c-message-001","source_revision":1,"translated_text":"只应显示的公屏译文","target_language":"zh-CN","detected_source_language":"en","status":"ready","author":"Casey","original_text":"Display this chat only"}}
```

在草稿等待、候选展示和替换结束后都可观察公屏更新：作者/原文/消息 ID 与译文一并显示，但不修改草稿、不新增 draft.requested、不触发发送。failed 公屏事件也只显示错误，不进入草稿分支。通过另一进程写入可保持宿主焦点；若手动切到终端编辑文件，焦点已经变化，应单独核对焦点保护，而不能据此声称显示动作抢走焦点。

`--trace` 的本地 snapshot 还包含 `explicit_target`、候选来源 request_id、穿透点击计数、悬浮窗位置/尺寸/可见性/模式、采集区域及原生焦点/命中检查等诊断字段。`candidates_offered`、`candidate_selected`、`candidate_rejected`、`chat_displayed`、`passthrough_clicked` 等记录用于关联实际 UI 操作；这些字段不是公共协议，不能授予输入写权限，也不会传给后端。诊断默认关闭，开启后包含原始草稿和窗口身份，应选择合适的本地保存位置。

## D：显式绑定外部编辑器与 HTTP 通信

D 的外部入口与自建宿主分开运行。它不因某个窗口在前台就尝试全选、复制或写入；用户必须明确提供窗口 HWND 和完整进程路径，再在所选输入框内执行本次会话的能力验证。允许范围限于明确路径的 Windows 记事本家族及本目录的独立 UIA 编辑器样例，不能通过 `--allow-exe` 把任意游戏加入自动输入名单。具体已测版本与结果以 D 验证记录为准，不把样例的成功推断为所有编辑器兼容。

Windows 额外依赖为 `comtypes==1.4.15`：

```powershell
Set-Location E:\mix_translation\interaction
.\.venv\Scripts\python.exe -m pip install -e '.[windows,test]'
```

### 选择并验证记事本输入框

先自行打开只含样例文本的记事本，再用只读命令辨认窗口与路径；有多个窗口或进程时自行确认目标，不取列表第一项：

```powershell
Get-Process notepad | Select-Object Id, MainWindowHandle, MainWindowTitle, Path
$selectedId = [int](Read-Host '输入你确认的记事本进程 Id')
$selected = Get-Process -Id $selectedId
.\run_external.ps1 -TargetHwnd ([long]$selected.MainWindowHandle) -ProcessPath $selected.Path
```

启动器只启动本模块客户端，不查找、启动、关闭或终止目标程序。输出写入全新的 `interaction/verification/d-runs/<UTC时间>/`；`-OutputDirectory` 可选，但必须是 interaction 内的新子目录，不能经过链接或 junction，已有目录不会被删除或混录。客户端默认 session_id 为 `demo-001`；没有 `-BackendUrl` 时使用明确标识的 Mock 模式。

1. 客户端启动后，回到你选定的记事本文本输入框，保持焦点。
2. 按下并完全释放 **Ctrl+Alt+F6**，验证当前完整草稿：UIA 连续读取两次并核对一致；关联目标 HWND、PID、完整路径、控件 runtime ID、原生控件 HWND、焦点及同权限级别。只验证读取能力，不替换、不发送。
3. 日志显示验证成功后，仍在原输入框按下并释放 **Ctrl+Alt+F8**。当前草稿、原始 UTF-8 哈希、新 request_id 与本模块管理的版本生成请求；只有当前 ready 提案和全部本地检查有效，才通过 **UIA ValuePattern.SetValue** 替换并重读验证。
4. 原窗口、控件、文本与活动快照仍有效时，**Ctrl+Alt+F9** 显式恢复原文。编辑、切窗或状态不明后恢复会被拒绝；可使用客户端的“复制原文/复制译文”手动处理。按钮只显式复制，不自动粘贴或发送。

“取消”会撤销等待热键释放及当前请求；新请求也会撤销旧请求。后端迟到响应不能重新赋予写入权限。`draft.result.outcome=applied` 仅表示替换已经重读验证，始终不表示发送。所有自动路径不注入 Enter、不通过 Enter 完成输入法组词、不盲目全选，也不读取旧剪贴板。

### 读取、输入法与兼容性边界

- 如果目标只有可读 TextPattern 而没有可写 ValuePattern，只记录读取能力，自动替换降级为 `manual_required`。UIA 版本和具体控件能力需逐个验证，不能只按程序名称宣称可写。
- 输入法状态必须有当前本地证据。受支持的 UIA TextEditPattern.GetActiveComposition 成功返回 NULL（没有 range），且活动监测健康、没有按键处于按下状态时，才可认为该项检查通过；返回非 NULL range 时即使其文本为空也拒绝。UIA 未提供此证据时保留严格 IMM 策略，未知状态拒绝，不静默当作空。
- `-EnglishNonIme` 对应 `--english-non-ime`，只显式启用保守的英文非 IME 布局回退：仍需目标焦点属于同一窗口、IMM context 可读且 composition buffer 已知为空。它不切换输入法、不禁用组词，也不使中文或未知 TSF 状态自动通过；UIA 已有可靠组词证据时不必使用这个参数。
- 键鼠低层 hook 和前台/控件焦点事件保留用户活动历史，包括编辑后撤销、离开又返回；GetLastInputInfo 只作 hook 健康交叉检查，不能代替事件历史。监测失效、读数未知或权限不一致时保持关闭。
- 外部 UIA 没有原子 compare-and-swap。最终重读/活动检查与 SetValue 是跨进程的分开调用，仍存在很小的竞态窗口；写后验证失败时保留原文与译文，不盲目自动回滚未知新输入。不能从这组试点结果宣称支持所有编辑器、管理员窗口或游戏。

外部客户端当前以验证、日志和显式复制为主；收到 `needs_selection` 时不写入，也不会自动选目标。C 的完整悬浮候选交互仍在自建宿主入口，未在这里声称已合并进所有外部窗口。独立能力探测样例位于 `verification/d/UIAPlainEditor.cs`，用同目录 `build_editor.ps1` 编译；它是普通单行 WinForms 编辑器，本机因组词状态未知而拒绝自动写入。实际读写正例是上述已测版本的记事本，不外推为其他编辑器的兼容性证明。

### 显式 HTTP 后端

早期 D 验证使用本地 loopback 模拟 peer，只返回明确的固定样例译文，用于验证传输与桌面安全链路。现在同一 `HttpBackendClient` 也可配置到 Java `/events` 接口；使用 mock 模型完成通信不等于验证 DeepSeek 翻译质量。

对明确配置的 URL，客户端 POST 一个 UTF-8、无 BOM 的完整 v1 envelope。请求的响应可为单个 `application/json` 事件，或以完整行结束的 `application/x-ndjson`；只消费合法的 draft.proposed/chat.translated，仍由本地校验当前请求、版本、哈希与写入权限。实际操作的 draft.result 也 POST 到同一 URL，允许空的 2xx/204 确认。这是本模块的可配置传输约定，不假定任何 Java 路由，也不修改只读 contracts。

HTTP 任务在后台执行，poll 才在客户端线程交付。连接/超时、状态码、非法 JSON/BOM/不完整 JSONL、响应过大和关联错误不会触发输入替换。不自动重试 POST、不自动跟随重定向，也不把网络发送成功记成草稿已发送。结果投递失败会单独通知，保留本地 JSONL 中的实际操作结果。

需要鉴权时，在启动客户端前由用户设置 `MIX_TRANSLATION_BACKEND_TOKEN` 环境变量；程序不打印令牌、不通过命令行传令牌，不要把它放进 URL。`--token-env` 可指定另一个环境变量名称。携带 bearer token 的远程地址要求 HTTPS，显式 loopback 测试地址除外。

有实际服务地址时，明确传入：

```powershell
.\run_external.ps1 -TargetHwnd ([long]$selected.MainWindowHandle) -ProcessPath $selected.Path -BackendUrl $backendUrl
```

也可从自建宿主验证同一传输层：

```powershell
.\run.ps1 --backend-url $backendUrl
```

HTTP 响应中的公屏事件只显示，JSONL inbox 仍可独立使用。持续公屏消息通过下面的独立 GET 订阅获得；WebSocket 尚未实现。服务需要其他 URL、请求包装或响应流时，应修改传输适配层并与实际服务协议核对，而不是绕过本地状态机。

### 本地 loopback 联调

在第一个 PowerShell 终端启动仅监听本机的模拟 peer，端口 0 让系统分配空闲端口：

```powershell
Set-Location E:\mix_translation\interaction
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
.\.venv\Scripts\python.exe -m desktop_interaction.http_demo_server --port 0 --ready-file logs\d-peer-ready.json --log logs\d-peer-events.jsonl
```

保留该终端运行。在第二个终端中读取它写出的地址，再启动明确绑定的外部客户端：

```powershell
Set-Location E:\mix_translation\interaction
$peer = Get-Content logs\d-peer-ready.json -Raw | ConvertFrom-Json
Get-Process notepad | Select-Object Id, MainWindowHandle, MainWindowTitle, Path
$selectedId = [int](Read-Host '输入你确认的记事本进程 Id')
$selected = Get-Process -Id $selectedId
.\run_external.ps1 -TargetHwnd ([long]$selected.MainWindowHandle) -ProcessPath $selected.Path -BackendUrl $peer.url
```

按前述 F6/F8/F9 组合键完成验证、替换和恢复，并核对客户端和 peer 两侧的 request_id/版本/哈希及实际结果。`ready-file` 中明确标记 simulated=true、java=false、deepseek=false；真实 TCP/HTTP 验证不能被描述成真实模型翻译。

默认网络超时为 5 秒。模拟 peer 的 `--delay` 必须小于网络超时，才能验证 ready 迟到后的本地拒绝；大于 5 秒时观察到的是网络超时，不能误称 ready 已交付。长延迟场景使用客户端 CLI 明确配置较长超时，例如：

```powershell
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
.\.venv\Scripts\python.exe -m desktop_interaction.external_app --target-hwnd ([long]$selected.MainWindowHandle) --allow-exe $selected.Path --backend-url $peer.url --network-timeout 45 --timeout 60 --jsonl logs\d-long-events.jsonl --trace logs\d-long-trace.jsonl
```

完成网络联调后，在运行模拟 peer 的终端按 Ctrl+C 正常结束；启动器不会代用户终止任何程序。

## 独立测试宿主与外部 UIA 客户端的通信参数

控制宿主与外部 UIA 客户端都支持以下参数。无需通过草稿请求搭载公屏消息；GET 订阅与 POST 草稿各自在后台进行，回调由 GUI 线程交付。

| 参数 | 用途 |
| --- | --- |
| `--backend-url http://127.0.0.1:8765/events` | `draft.requested` 请求及 `draft.result` 实际结果回执 |
| `--translations-url http://127.0.0.1:8765/translations` | 每 0.5 秒订阅当前 session 的 `chat.translated`，同时至多一个请求 |
| `--session demo-001` | 必须与采集、Java 会话一致 |
| `--native-language zh-CN` | 草稿母语，与 Java 公屏目标语言共同配置 |
| `--network-timeout 40 --timeout 45` | 网络等待与本地请求有效期；后者略长于前者，网络最大 60 秒 |
| `--capture-region-file <region.json>` | 读取 capture 生成的物理像素选区，转换为 Qt 全局逻辑坐标以避免悬浮窗入镜 |

例如 Java 服务已启动后，从 interaction 目录运行：

```powershell
.\.venv\Scripts\python.exe -m desktop_interaction --backend-url http://127.0.0.1:8765/events --translations-url http://127.0.0.1:8765/translations --session demo-001 --network-timeout 40 --timeout 45
```

公屏接口约定为 `GET /translations?session_id=...&after=0`，响应 `{events:[...],cursor:整数,instance_id:字符串}`。后续请求附带 `instance_id`。响应必须仅包含当前 session 的 `chat.translated`；整批校验通过后才显示和推进游标。重复 event_id 不重复显示，断线会提示并重连；服务返回 `409 cursor_expired` 或 `409 instance_changed` 时明确提示可能缺失的历史或服务重启，再从游标 0 重放服务仍保留的消息。客户端不把公屏消息交给输入框替换逻辑，不因为订阅创建草稿请求。

HTTP 模式的控制宿主停用 Mock 控件，也不插入虚构欢迎译文。外部 UIA 客户端复用相同悬浮窗与候选选择：选择候选后仍需返回已验证输入框，重新按热键；订阅或候选选择都不授予未绑定控件写权限。外部模式仍需先用验证热键检查指定编辑器，已有输入法、焦点与版本守卫保持生效。

`--capture-region-file` 要求文件含 `output_name`，唯一匹配当前 Qt 屏幕，并核对屏幕尺寸、缩放比例后向外取整选区。多屏原点和不同 DPI 会被纳入坐标转换；无法可靠匹配时隐藏悬浮窗并提示重新选区。选区文件在本次启动中固定，重新选择后需重启客户端；当前屏幕几何在运行期间持续复核。手工指定的 `--capture-rect` 仍使用 Qt 逻辑像素，不能直接填写 DXcam 物理像素。尺寸转换自动测试不等于已验证所有显示器和游戏组合。

2026-11-01 完整交互模块回归为 **276 项通过**。新增检查包含真实 loopback GET、重连、游标过期/重启、跨会话与非公屏事件拦截、同一消息更高修订更新原行，以及 Qt offscreen 中公屏更新不会读取或替换草稿。原生热键和游戏兼容性仍按独立桌面记录验证。

## JSONL 导出与回放

每行一个完整 JSON，UTF-8、无 BOM，使用带时区 ISO 8601 时间。自动导出 `draft.requested` 及终态 `draft.result`；不是自动导出所有入站事件。导出包含原始草稿，请自行选择合适的本地保存路径。哈希直接作用于原文 UTF-8 字节，不去空格、不先修改换行。示例：

```powershell
.\run.ps1 --session demo-001 --jsonl E:\mix_translation\interaction\logs\demo.jsonl
.\run.ps1 --replay E:\mix_translation\interaction\examples\chat.jsonl
.\run.ps1 --replay E:\mix_translation\interaction\examples\replay-stale.jsonl --delay 1
```

启动回放模式后，返回输入框按翻译热键才开始交付；也可用宿主“载入 JSONL 回放”按钮选择文件。回放只交付 `chat.translated` 和 `draft.proposed`；文件中的出站事件不会再次执行。文件整体校验通过后才进入回放，BOM、无效 JSON、缺失字段、无时区时间或非法协议字段会被拒绝。

**回放保留录制时的全部 ID、版本与哈希，不重绑定当前请求。** 每次热键生成新 request_id，因此旧的 draft.proposed 预期被拒绝；`examples/replay-stale.jsonl` 专门演示此行为。`examples/chat.jsonl` 可验证公屏显示事件不会替换草稿。

“载入 JSONL 回放”会取消当前请求，再按热键会产生新 ID。因此，不应把“改文件为上一次导出的 ID 再加载”当作可成功替换的在线联调。需要给当前等待中的请求交付文件提案时，使用独立的 `--inbox` 追加读取入口；它不更换当前请求。HTTP 适配器及后续 WebSocket 接入都需使用当前 request_id、draft_version、哈希原样返回，并接受本地复核。

`backend.append_jsonl(path, event)`、`read_jsonl(path)` 可独立用于传输适配器。现有输出文件若最后一条没有换行，会拒绝追加，避免把两个 JSON 对象连接成一行。

### 对当前请求进行文件提案联调

可用下面的工具先校验文件，不触发任何桌面动作：

```powershell
.\.venv\Scripts\python.exe -m desktop_interaction.jsonl_tool validate examples\chat.jsonl
```

要验证“导出请求 → 独立进程生成匹配提案 → inbox 接收 → 校验替换”，从 `E:\mix_translation\interaction` 启动宿主：

```powershell
.\run.ps1 --mode delay --delay 60 --timeout 120 --jsonl E:\mix_translation\interaction\logs\live-requests.jsonl --inbox E:\mix_translation\interaction\logs\live-inbox.jsonl
```

在第二个 PowerShell 终端执行：

```powershell
Set-Location E:\mix_translation\interaction
$env:PYTHONPATH = 'E:\mix_translation\interaction\src'
.\.venv\Scripts\python.exe -m desktop_interaction.jsonl_tool propose --requests logs\live-requests.jsonl --output logs\live-inbox.jsonl --translation 'Hello from the JSONL proposal.' --wait 5
```

命令显示倒计时提示后，**在 5 秒内返回宿主、点击草稿输入框并按下后释放翻译热键，随后保持焦点不动**。工具等完 5 秒才读取日志中的最后一个 draft.requested，将其原始 request_id、draft_id、draft_version 和哈希用于提案，追加到 inbox；宿主接收后可完成替换，发送计数仍应为 0。需要更多操作时间时将 `--wait` 调大。

不要先发起请求再切到终端依赖该请求：离开输入框会取消它。正确顺序是先在终端启动倒计时，再回宿主发起当前请求。若倒计时先结束、用户继续编辑或切换窗口，提案会被拒绝；原文保持。工具只生成模拟提案，不接入真实翻译服务，也不会强制绕过焦点保护。

## 独立测试宿主的原文保留、复制与恢复

备份区域保留最近一次请求的原文和收到的译文。新请求会替换这份内存备份；程序退出后不会自动恢复未保存的会话。JSONL 请求日志包含原文，可供后续人工检查。

- `Ctrl+Alt+F9`：只在上次写入的窗口、控件、文本和输入活动快照仍一致时显式恢复原文；状态不明时不自动回滚。
- “复制原文”或“复制译文”：显式写入系统剪贴板，不自动粘贴、不自动发送。
- 受控宿主使用直接读取和直接文本写入，不借助剪贴板采集，因此没有自动备份或恢复旧剪贴板的过程。手动复制的内容会留在剪贴板中。
- `draft.result.outcome=applied` 表示替换已读取验证，绝不表示已发送。后续显式复制译文成功时，会追加一条同请求的 copied 操作记录；先前 applied、manual_required 等结果保留，不改写。复制失败不记录 copied。

## 模块边界与后续接入

| 文件 | 职责 |
| --- | --- |
| `ime_draft.py` | 预览的版本、哈希、截止时间与单次确认校验 |
| `ime/pime/translation_ime.py`、`ime/pime/java_preview.py` | 原生 Mix 的焦点与快捷键处理、Java 会话检查和异步预览 |
| `core.py` | InputAdapter 接口、本地快照、状态机、提案与原始请求关联校验、安全恢复 |
| `qt_adapter.py` | 仅绑定自建宿主的完整读取、输入法信号、焦点/编辑活动检测、原子比较后写入 |
| `backend.py` | BackendClient、MockBackend、原始 ID 回放、JSONL |
| `jsonl_tool.py` | 文件协议校验、延时读取最新请求并生成匹配模拟提案 |
| `protocol.py` | v1 外层与四类事件字段校验、精确原文哈希 |
| `win32.py` / `hotkeys.py` | RegisterHotKey、释放门控、前台窗口身份检查；IMM32 辅助诊断 |
| `overlay.py` / `app.py` | 显示、候选、手动操作、受控宿主与离线演示 |
| `trace.py` | 可选本地诊断 JSONL；记录草稿、输入状态、候选与悬浮窗状态，不参与输入授权 |
| `uia_adapter.py` / `external_app.py` | 显式绑定、同权限的外部 UIA 读取与 ValuePattern 替换试点；探针验证及本地守卫 |
| `activity.py` | 键鼠/焦点事件历史、hook 健康交叉检查、输入法状态诊断；不记录按键文本、不授予目标权限 |
| `http_backend.py` | 非阻塞 HTTP 请求与实际结果投递；严格响应校验，主线程交付，无自动重试/重定向 |
| `http_demo_server.py` | 仅 loopback 的模拟 HTTP peer，返回固定样例，不调用 Java 或 DeepSeek |

窗口身份、焦点、活动计数、原始草稿与写入权限始终留在本地，后端事件不能赋予输入框写权限。复核先核对 session/request/draft/version/hash，再重读完整文本并核对窗口、控件和活动；受控宿主的最终比较和写入在同一 GUI 线程内完成，不在中间让出事件处理。

外部适配目前提供明确路径和控件绑定的 UI Automation 试点；其会话能力验证、本地状态与输入法守卫不能省略。自动复制粘贴读取/替换回退仍未启用；未来只有确认新复制的完整草稿、保护用户新剪贴板、验证组词及最终写入后才可考虑启用。不能从自建宿主的直接写入或单个编辑器结果推断任意游戏支持。

HTTP 草稿请求和公屏订阅已作为可配置传输适配层接入；WebSocket 尚未实现。OCR、DeepSeek 直连、回复对象推断、长期语言记忆均不属于本模块。

Qt offscreen 自动测试中的宿主与控件是真实 Qt 对象，但其全局热键使用仅信号的测试 stub，Windows 前台读取守卫在夹具内关闭；它验证本地交互逻辑，不证明原生 RegisterHotKey、焦点或鼠标穿透兼容性。真实桌面验证与这类夹具测试分开记录。

## 验证

从本目录运行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

2026-10-31 本机完整回归 **261 项通过**。记事本 UIA、HTTP、编辑与切窗保护见 [D 验证记录](verification/D_VALIDATION.md)，支持范围见 [兼容性记录](verification/d/COMPATIBILITY.md)。C/B/A 的前期记录分别见 [C](verification/C_VALIDATION.md)、[B](verification/B_VALIDATION.md)、[A](verification/VALIDATION.md)。单元测试不能外推到未验证的编辑器、TSF 输入法或游戏。

实现依据：[Microsoft RegisterHotKey](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerhotkey) 说明全局注册、MOD_NOREPEAT 与占用失败；[Qt 窗口标志](https://doc.qt.io/qtforpython-6/PySide6/QtCore/Qt.html#PySide6.QtCore.Qt.WindowType) 定义 WindowTransparentForInput、WindowDoesNotAcceptFocus；[Qt QWidget](https://doc.qt.io/qtforpython-6/PySide6/QtWidgets/QWidget.html) 说明透明窗口属性和不激活显示属性。平台行为仍需真实桌面验证。
