# E · 翻译拼音验证记录

日期按 Asia/Shanghai 记录。原始 JSON/JSONL 时间以各自的时区偏移为准。

## E3 登录启动修复，2026-12-14

**故障现场**　15:50 检查时系统已运行约一小时。TSF 注册、枚举、机器和用户启用均正常。Mix 的旧 Run 值仍指向已安装的 PIMELauncher，未发现对应的禁用记录。没有 PIMELauncher 和 Mix 的 Python 进程，`pipe=false`。`active=false` 只表示检查进程未选用 Mix。相关应用及登录日志未找到能区分“未启动”和“启动后退出”的事件。15:52 通过 `Start` 启动后台后，管道握手、双架构 COM 和独立进程 TSF 激活均成功。

**处置**　上游的 [PIME 客户端](https://github.com/EasyIME/PIME/blob/cb496f0c7ba3d953000d012e3f9f0240cbdf1fcf/PIMETextService/PIMEClient.cpp) 在连接尚未就绪时放行按键。[启动器](https://github.com/EasyIME/PIME/blob/cb496f0c7ba3d953000d012e3f9f0240cbdf1fcf/PIMELauncher/src/main.rs) 能监护子进程，但需要父进程先运行。Windows [Run 项](https://learn.microsoft.com/en-us/windows/win32/setupapi/run-and-runonce-registry-keys)的执行时机没有保证。本次用[当前用户登录触发器](https://learn.microsoft.com/en-us/windows/win32/taskschd/logontrigger)替代旧项，使用普通交互令牌，在安装目录内启动。脚本先校验启动器，再核实管道对端的进程路径与会话，通过 `init → onActivate → onDeactivate` 真实预热。任务退出后不需要维护脚本或开发环境常驻。启动脚本和[任务级重试](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings)都有上限。

| 检查 | 本机记录 |
| --- | --- |
| 安装与迁移 | 第一次 Update 已安装文件，但 Windows 返回的本机账户名省略了域，任务归属检查报错，旧项保留。改为读取已注册任务 XML 核对账户 SID，复核程序、参数、工作目录、权限及触发人后继续 |
| 16:03 冷启动 | 确认 Mix 未选中，正常请求本模块后台退出，等到 `pipe=false`。由任务计划程序实际执行新登录任务。两个 PIMELauncher 和一个嵌入式 Python 在 16:03:03 启动。任务完成、独立握手成功后才移除旧项，3 秒后握手仍正常 |
| 16:07 重复执行 | `Repair` 返回 0。两次读取的后台父子进程 ID 一致，无第二组后台。任务返回 0，`legacy_run=false`，`pipe=true`，键盘顺序和默认覆盖值未改变 |
| 16:07:56 安装版校验 | [Verify 实际输出](e/e3-login-verify.json) 已遮去任务名中的账户摘要。156 个文件、x86/x64 签名与 COM、真实管道握手通过。独立进程激活成功且键盘服务匹配。通过私有连接模拟初始关闭、开启通知、手动关闭和再次激活，只有第一次响应请求打开。没有向桌面传递请求 |
| 输入回归 | 安装版 x86 Rime 在 [7 组模拟焦点](e/probe_pinyin.py)下完成“你好”、重新聚焦后“你”、切换取消及一次英文确认。`.\.venv\Scripts\python.exe -B -X utf8 -m pytest tests -q -p no:cacheprovider` 共 462 项通过，包含登录项迁移失败、手动禁用、超时重试、焦点监听恢复及旧预览撤销 |

**未验证范围**　这次按要求没有使用 computer use，没有操作实际编辑器，也未注销或重启机器。上表冷启动是手动调用已注册任务，尚未观察到下次真实登录的触发时机。开机后可以在 `interaction` 运行 `.\native_ime.ps1 Status` 核对 `login.last_run`、`login.last_result` 和 `pipe`，再用 `.\native_ime.ps1 Verify` 验证。登录任务没有周期性轮询，若父进程在任务成功后被外部关闭，可用 `.\native_ime.ps1 Start` 恢复。

## E3 原生测试，2026-12-13

**结论**　Windows 11 x64 已安装通用暂存版。普通拼音和手动翻译都无需登记应用。Ctrl+F7 开启一句，选词仅暂存，Ctrl+F8 生成离线固定英文，Ctrl+F10 确认后回普通拼音。原生输入法尚未接入真实翻译服务。游戏未验证，未开启自动输入。

### 通用翻译暂存，2026-12-13 约 15:39–15:58

最终安装版使用同一个 TSF 客户端内的 Rime 会话和本地 DraftBuffer。只有焦点有效、同进程、允许显示候选的非控制台会话可开启。未读取应用正文、进程路径或剪贴板。依据前台窗口、焦点句柄、进程、[焦点事件序号](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwineventhook)和输入法状态检查是否仍在原会话。收到强制[组词终止通知](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfcompositionsink-oncompositionterminated)时清理暂存。只有当前版本和原文哈希仍匹配且未过期的一次确认才能提交。

**实际桌面**　通过 computer-use 在 Chrome 158.0.8127.108 的[离线测试页](e/translation.html)和原生 [RichEdit 测试窗](e/MixEditor.cs)逐键检查。没有在真实聊天框写入，未按回车。页面没有提交动作，事件计数为整个页面的累计值。

| 最终安装版操作 | 观察结果 |
| --- | --- |
| Chrome 单行 A 框选中已有的 33 字符英文样例，开启翻译，`ni` 按空格，预览再 Esc | 原文仍与样例完全一致，input 保持 7 次。右箭头收起选区后按 `n`，普通拼音从第 34 字符开始。Esc 后仍为原 33 字符 |
| B 框预览“你”，点击同页 contenteditable 再确认 | 显示先开启翻译模式，两个区域都为空，input 保持 9 次 |
| 在 contenteditable 重新开启，`ni` 按 1，`h` 按 2，预览再确认 | 先暂存“你”“你好”，预览时正文 0 字符。确认后仅 `Let's play together after dinner.`，33 字符完全匹配。input 从 9 到 11，组词结束计数从 3 到 4。重复确认后 input 仍为 11，正文未追加，Enter 0 次 |
| B 框暂存“好”并预览，点 A 再点 B，期间未按键，回到 B 按确认 | 旧提示一度仍可见。确认时要求重新开启，B 保持 0 字符，input 仍为 11，Enter 0 次 |
| 原生测试窗显示激活成功、DLL loaded、Editor focus yes | 首次 Ctrl+F7 无提示，`ni` 两字母直接进入正文。按一次 Ctrl+空格后再按 Ctrl+F7 出现翻译模式。未记录系统键盘开关的初始值 |
| 保留上述 `ni` 前缀，`h` 按 2，预览再确认 | 暂存“好”，预览仍是 2 字符。确认后前缀保留，后面追加 33 字符样例，合计 35 字符，Enter 0 次 |

**修复过程**　最初在 Chrome A 框逐段选出“你好”，确认后只有 33 字符英文，input 1 次，Enter 0 次。随后用该样例测试选区，发现取消时显式返回空的 `compositionString` 会清空所选文本。只去掉空串又会留下旧组词范围，影响下一次普通输入。已在离线页撤销上述操作。最终版利用本地 PIMEClient.cpp 的消息定位顺序，显示候选时同时创建并隐藏临时提示，在本次按键结束前释放临时范围。翻译选词、预览和取消均不返回正文、空串写入或光标定位字段。上表为修复后重测。参见 [libIME2 文本服务实现](https://github.com/EasyIME/libIME2/blob/master/src/TextService.cpp)。

**安装及隔离测试**　最终 `Update`、`Switch` 都返回 0，两种位数的 COM 与签名、管道握手、155 个安装文件哈希通过。`focus.py` 与 `translation_ime.py` 分别匹配工作区 SHA-256 前缀 `5D0280F55D94` 和 `36AC6A951B0A`。更新前后语言列表与默认输入法覆盖值相同。中途并行构建时嵌入式 Python 被测试占用，导致缓存清单检查失败。退出测试后重新构建安装，再运行 `.\.venv\Scripts\python.exe -B -X utf8 -m pytest tests -q -p no:cacheprovider`，429 项全部通过。请按顺序运行构建和测试。

[安装版隔离结果](e/e3-general-translation.json)由[验证脚本](e/probe_pinyin.py)生成。使用真实 x86 Python、PIME、Rime 与模拟焦点，每例 163 条请求。7 例均先完成普通拼音，再验证焦点往返、强制终止、重新开启、确认及重复确认。应用名只作标签。Ctrl+F10 恰好在 30 秒时拒绝、原文保留并可重新预览的检查采用可控时钟。补测浏览器超时时，桌面工具两次报告 `failed to activate captured window`，未完成这项真实等待。未在 QQ、微信、Codex、Edge、游戏或新版记事本验证本轮翻译。原有普通拼音反馈和较早版本实测见下文。

**边界**　同一应用内共用窗口句柄、未上报焦点变化的编辑区无法可靠区分。焦点事件异步到达，旧提示可能保留至超时。移动光标或更改同一框的选区可能不触发通知。请在插入点处开启，切换前按 Esc，确认前检查当前目标。自绘敏感输入框依赖宿主正确禁用 IME。

### 历史版本 · 普通拼音通用化，2026-12-13 约 15:10–15:21

上一版只允许登记过的聊天客户端额外使用拼音，因而会放行浏览器和 Codex 的字母键。本版由 [TSF](https://learn.microsoft.com/en-us/windows/win32/tsf/about-text-services-framework) 路由普通输入，不查询聊天客户端注册表，也不要求指定可执行文件名或窗口类名。仅翻译需要核实同进程子控件与程序路径。无法获得进程路径时，翻译权限关闭。普通输入仍检查服务激活、键盘开启、焦点、控件是否可用及原生密码和只读样式。

`Update`、`Switch` 返回 0，前后读回默认覆盖值与键盘顺序一致。部署后 155 个文件校验通过，`focus.py` 和 `translation_ime.py` 与源码一致，管道握手通过。Chrome 和 Edge 各有一个进程加载了安装目录的 x64 PIMETextService.dll。

在[本地测试页](e/pinyin.html)依次聚焦三个空白区域，用桌面按键逐个输入 `n i h a o`，观察候选，再按空格。页面只观察输入和组词事件，不自动生成按键、不提交、不保存。表内“1 次”代表有文字的 `compositionend` 事件一次，最终文本严格等于“你好”。

| 环境 | 单行 input | 多行 textarea | contenteditable |
| --- | --- | --- | --- |
| Chrome 158.0.8127.108 | 1 次 | 1 次 | 1 次 |
| Edge 159.0.4402.55 | 1 次 | 1 次 | 首次首键漏出，刷新后 1 次 |

Edge 首次尝试富文本时 `n` 直接显示，`i` 开始组词，Esc 后剩下 `n`。仅刷新离线测试页，随后三个区域均通过。检查了本地 PIME 的 `PIMEClient.cpp`，客户端异步连接尚未就绪时会放行按键。插件也会在焦点失效时放行。没有此次异常的逐键日志，无法区分原因。未自动删除或回填字符，未按回车。

用户确认 QQ 在上一版本已可输入，新版本 Codex 会话中能用空格选出“你好”。两项均来自用户反馈，未由代理操作 Codex 界面。微信没有真实输入框验证。未验证所有浏览器或自绘控件。

当时的安装版隔离测试使用真实 Rime、模拟焦点和固定按键包。七个用例涵盖聊天客户端、浏览器、模拟桌面编辑器以及任意程序的自绘和原生输入框。每例按空格选出“你好”，模拟重新聚焦后按数字选出“你”，当时翻译热键均未启用。见[历史通用拼音结果](e/e3-general-pinyin.json)，其中程序名仅是测试标签。当前脚本已扩充翻译验证。

### 普通拼音兼容性，较早的聊天客户端试点

用户反馈记事本可输入中文，其他应用只能输入字母。原先普通拼音和翻译共用记事本、MixEditor 的控件限制，导致其他应用的按键直接放行。试点阶段曾按程序安装路径与焦点控件区分权限，QQ、微信只处理普通拼音。该名单已由上面的通用方案取代。

| 检查 | 结果 |
| --- | --- |
| 登录后后台状态 | 本次登录启动项存在，检查时 `pipe=false` 且无 PIMELauncher，运行 `Start` 恢复握手。未查明未运行原因，未验证下次登录 |
| 更新前记事本普通模式 | 从英语键盘临时切换到 Mix，空白标签页逐键输入 `nihao`，显示带下划线的拼音和“你好”首选。空格后正文 2 字符。全程未用 Ctrl+F7 或回车 |
| 客户端识别 | 本机 QQ 9.9.19.34606、微信 4.2.1.9 的签名检查均为 Valid。64 位工具与 32 位嵌入运行时均从安装信息识别 `QQ.exe`、`Weixin.exe`。运行时以登记路径和控件类型匹配，不做每键签名检查 |
| 本机部署 | `Update` 和 `Switch` 均返回 0。从 1033 语言键盘切换后 `activate_hr=0`、`other_active=true`，更新及切换前后键盘列表与默认覆盖值读回一致。安装后 155 个文件通过校验，两个插件文件与工作区哈希相同，管道握手成功。使用 [ChangeCurrentLanguage](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfinputprocessorprofiles-changecurrentlanguage) 和 [ActivateProfile](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfinputprocessorprofilemgr-activateprofile)，仅显式 Switch 切换当前桌面 |
| 试点版隔离验证 | 当时的脚本使用已安装的 x86 Python、PIME 和 Rime，读取本机客户端路径，模拟 Chromium 与 Qt 焦点及按键包。两条路径均获“你好”，模拟重新聚焦后选出“你”，Ctrl+F7/F8/F10 均未被当作翻译操作。详见 [历史结果](e/e3-pinyin.json) |
| 桌面验证边界 | 未在真实聊天框写入或发送。安装版隔离脚本不操作窗口，不核实真实控件类型或候选窗位置。自绘控件的密码、只读状态依赖宿主正确处理。游戏未启用 |

如需复现当前通用版隔离验证，在 `interaction` 运行下方命令。测试仅在 `.test-tmp` 创建独立词典配置，不复用用户词典。

```powershell
$profilePath = Join-Path (Get-Location) ('.test-tmp\pinyin-' + [guid]::NewGuid().ToString('N'))
& "$env:ProgramFiles\MixTranslationIME\python\python3\python.exe" -B -X utf8 .\verification\e\probe_pinyin.py $profilePath
```

### 记事本原生翻译输入

约 03:15–03:18，在系统记事本新建无标题空白页。以下为逐键操作和界面观察，未启动 E1/E2 的 UIA 桥，也没有把样例另存到文件。记事本进程已加载安装目录的 x64 PIMETextService.dll。新标签开始时出现其他输入法的候选，按 Esc 取消，确认 0 字符。用 `.\native_ime.ps1 Switch` 临时选中 Mix，返回 `activate_hr=0`、`other_enabled=true` 和 `other_active=true`。

| 操作 | 记事本观察 |
| --- | --- |
| Ctrl+F7 | 黄色“翻译模式 · 选词后按 Ctrl+F8”提示，正文 0 字符 |
| `chiwan` 选 1、`fan` 按空格、`zai` 选 2、`yiqi` 选 1 | 依次暂存“吃完”“吃完饭”“吃完饭再”“吃完饭再一起”。“在”为首项，“再”为第二项 |
| 输入 `wan`，组词未完成时按 Ctrl+F8 | 候选保留，未生成预览，正文 0 字符 |
| 选 1，然后 Ctrl+F8 | 先显示“暂存 吃完饭再一起玩”，再显示英文及 Ctrl+F10 确认提示。两次观察均为第 1 行第 1 列，0 字符 |
| Ctrl+F10，随后重复 Ctrl+F10 | 第一次仅写入 `Let's play together after dinner.`，重复确认后仍为第 1 行第 34 列，33 字符，无中文、换行或重复内容 |

上述步骤未按回车，未执行发送。记事本只观察正文和状态栏，Enter 计数来自下方专用窗口。

### 切换列表修复及跨进程复核

1. 用户再次报告 Win+空格中没有 Mix。旧版安装的 `machine_enabled=false`、`user_enabled=true`，独立进程 `enabled=false`。本次登录虽有启动项，却没有运行中的后台，`.\native_ime.ps1 Start` 恢复了管道和握手，独立进程仍未启用 Mix。尚未确定后台缺失原因，也未验证下一次登录自启。
2. `.\native_ime.ps1 Repair` 复核安装清单、COM 路径和 TSF 类别，只对 Mix 的简体中文配置调用 [EnableLanguageProfileByDefault](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfinputprocessorprofiles-enablelanguageprofilebydefault)。该初始启用值对所有用户生效。修复前后读回的 Windows 用户语言列表、键盘顺序和默认输入法覆盖值相同，保留百度输入法。新安装在 [RegisterProfile](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfinputprocessorprofilemgr-registerprofile) 时设置 `bEnabledByDefault=TRUE`，仍单独添加当前用户键盘。可对照[同类 Windows 11 切换列表案例](https://zenn.dev/x013318908/scraps/a715bf26930d2b)。
3. 修复后独立进程先报告 `enabled=true`、`active=false`。用户通过 Win+空格选中后，[修复后 Verify 记录](e/e3-repaired.json) 中 `before` 与 `fresh_process` 均为机器、用户、桌面启用且当前选中。155 文件、双架构 COM、后台握手和活动键盘服务均通过。再次运行 `Repair` 返回 0，未重复注册。没有强制注销、重启系统或终止系统文字服务。

### 修复前的安装记录

| 验证层次 | 本机结果 |
| --- | --- |
| 文件与 COM | `C:\Program Files\MixTranslationIME` 下 155 个清单文件通过校验。两种位数的 PIMETextService.dll 通过签名、本机注册路径与 COM 类工厂检查，能创建 ITfTextInputProcessor |
| 用户语言列表 | 原有百度输入法、微软拼音依序保留，第三项为 Mix，原有美式英语键盘保留。重读语言列表和默认覆盖值，重应用前后相同。未指定新的默认输入法。系统的默认覆盖查询初始有异常，未对原有覆盖项做修复 |
| 后台 | 用户 Run 项 `MixTranslationIME` 指向本机安装的 PIMELauncher。真实管道握手、x86 Python 和 Rime 方案初始化通过。实测更新时仅重启本模块后台 |
| 进程内 | x64 验证进程按 FORPROCESS + ENABLEPROFILE 激活，HRESULT 为 0。DLL 从未加载变为已加载。活动配置、语言 0x0804 及 ITfKeystrokeMgr 前台服务均匹配，flags 为 3 |
| 当前桌面 | 新进程能枚举配置。IsEnabledLanguageProfile 为真，EnumProfiles 的 enabled 和 active 均为假。单独在前台窗口请求 FORSESSION + ENABLEPROFILE 返回成功，但另一进程未观察到变化。最终 Check 退出码为 2 |

可复查 [修复前的安装验证 JSON](e/e3-installed.json)。其中 x86/x64 的 `activated=false` 表示工厂检查主动跳过激活，后续原生激活单独见 `local_process`。尚未实测 x86 应用上屏。

早期尝试包括检查 TSF 描述缓存和排序、重新应用原列表、移除再加回 Mix、区域配置变更通知及嵌入 DLL 图标，均未恢复桌面切换。本机走的是原地修复路径，未卸载重装。新安装参数、取消卸载与冲突保护用隔离测试覆盖。

### 原生窗口实测

约 02:25–02:29，通过 computer-use 在 [MixEditor](e/MixEditor.cs) 的独立空白窗口操作并逐步观察。以下是人工整理的界面观察，原生程序不保存用户输入。测试窗使用系统 msftedit.dll 的 RICHEDIT50W，自身进程请求 TSF 激活，编辑框不含拼音或翻译逻辑，也没有发送按钮。

| 操作 | 实际观察 |
| --- | --- |
| 打开 `.\native_ime.ps1 Editor`，聚焦空白正文 | 激活返回 0，PIME DLL loaded，Editor focus yes，字符数与 Enter 计数为 0 |
| Ctrl+F7 | 插入点旁显示翻译模式提示 |
| `chiwan` 选 1，`fan` 按空格，`zai` 选 2，`yiqi` 选 1 | 逐段显示“吃完”“吃完饭”“吃完饭再”“吃完饭再一起”。候选中的“在”排第一，“再”排第二 |
| `wan` 还在组词时按 Ctrl+F8 | 候选保留，未出现英文预览。选 1 后暂存“吃完饭再一起玩”，编辑器字符数为 0 |
| Ctrl+F8，随后 Ctrl+F10 | 先预览，确认后正文仅有 `Let's play together after dinner.`。待计数刷新后为 33 个字符，Enter 计数为 0 |
| 再次 Ctrl+F10 | 提示先生成新译文，未重复追加 |
| 另选 `ni` 首项并预览，切往第二个测试窗再返回，重新聚焦并按 Ctrl+F10 | 提示先开启翻译模式，正文仍为原 33 个字符，Enter 计数仍为 0。旧提示在切窗后曾继续显示，不能以提示可见判断确认权限 |

实测程序的 SHA-256 为 `D2932D78B4AC9B400CABB079F395028863C7BCD573E96E65F41E7BC0E78FDD1A`。原生候选和提示由 PIME 显示。焦点事件依赖系统异步通知，移动同一控件内的光标未单独跟踪。只有上述专用控件及指定记事本路径与控件具备翻译资格。游戏均未验证，未开放自动输入。

### 本地服务和自动化回归

另在记事本样例正文聚焦时，通过已安装的 PIMELauncher 私有连接发出固定的按键协议样例。共 143 条，按实际候选序号选字，退格后拒绝旧确认，重新生成后只返回一次英文，再次确认无效。测试进程消费回复，不向记事本写入，见 [RPC 记录](e/e3-launcher.json)。早期尝试在焦点不符时被拒，假设首选恒为“再”的测试也失败，已改为按候选内容选序号。

在 `interaction` 下运行以下命令。最后一项需要将焦点留在允许的空白编辑区，适合由另一个进程启动。普通回归不写系统注册或键盘配置。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m pytest tests -q -p no:cacheprovider
.\native_ime.ps1 Status
.\native_ime.ps1 Check
.\native_ime.ps1 Verify
.\.venv\Scripts\python.exe -B -X utf8 ime\native\probe_draft.py
```

完整回归 **412 项通过**。覆盖通用拼音、跨进程控件、翻译权限隔离、重新聚焦、密码与只读样式、键盘关闭、过期预览、编辑撤销确认、切窗再返回、组词未完成、按键重复、多行和回车拦截、会话隔离、安装冲突、签名与回滚保护，以及临时切换、机器级注册和修复前后证据检查。隔离的 PIME 服务测试替换了目标焦点，不能代替桌面实测。

依赖与接口依据见 [PIME v2.0.0-beta6](https://github.com/EasyIME/PIME/releases/tag/v2.0.0-beta6)、[微软 IME 要求](https://learn.microsoft.com/zh-cn/windows/apps/develop/input/input-method-editor-requirements)、[用户输入法启用](https://learn.microsoft.com/en-us/windows/win32/tsf/installlayoutortip)、[激活范围](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfinputprocessorprofilemgr-activateprofile)和[前台文本服务查询](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfkeystrokemgr-getforeground)。源代码与词典版本、哈希见 [prepare.py](../ime/prepare.py) 和 [package.py](../ime/native/package.py)。

## E1/E2，2026-12-12

早期样例使用真实 Rime 1.2.9、x86 Python、pinyin_simp 和独立 PySide6 桥。记事本为 WindowsNotepad 11.2609.11.0 x64。写入方式为 UIA.ValuePattern.SetValue。

- [E1](e/e1-live.jsonl) 选词“你好”并读回相同正文。随后活动监测失效，解除绑定。
- [E2](e/e2-verified.jsonl) 五次选词暂存“吃完饭再一起玩。”，阻止组词中的预览。退格后旧预览失效，补回句号并重新预览，确认后只读回 33 字符英文，无发送动作。
- [首次绑定失败](e/e1-first.jsonl) 和 [活动监测失效](e/e2-live.jsonl) 均无成功写入。[中止样例](e/e2-20261212T073037576Z.jsonl) 只有引擎启动与关闭事件。
