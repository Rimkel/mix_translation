# mix_translation · Mix 混合智能翻译输入法

Windows 简体中文首版。普通拼音由 Rime 在本地处理。选中 Mix 后即可在聊天输入框中暂存一句话、预览译文，再决定是否写入。**日常快译不需要运行 `start.ps1`，不框选、不加载 OCR。**

[阶段清单](MIX_IME_REFACTOR.md) · [安装版实测与限制](integration/verification/desktop/README.md) · [设置截图](integration/verification/desktop/settings.png) · [打包与开发验证](integration/README.md)

## 首次安装与升级

1. 使用 Windows x64 普通账户。解压完整的 MixDesktop 包，保留目录结构。切换到其他键盘，关闭正在使用的旧脚本和智能会话，双击 **MixSetup.cmd**，核对后确认 Windows 管理员提示。安装器仅为系统输入法注册及文件更新提权。已有其他 PIME 注册时会停止，避免覆盖。安装包由源码构建，Git 不存放运行时二进制包。
2. 在 Windows 的“编辑账户的环境变量”中新增用户变量 `DEEPSEEK_API_KEY`，填写自己的密钥。缺少密钥仍可使用普通拼音。请勿将密钥放入命令行、配置、截图或问题报告。密钥更换后退出管理器再开启。
3. 在开始菜单打开 **Mix 翻译输入法设置**。首次默认英语。可以设置目标语言、录制按键、禁用全局键、配置本人昵称和登录启动。托盘退出后全局键不可用，按输入法暂存键仍可唤起管理器。登录不会自动开始抓屏。
4. 选择系统输入法 **Mix Translation · 翻译拼音**，点击可编辑的聊天框。建议先在独立模拟器里试用。安装包带桌面 Python、Qt、Java 运行时、翻译服务和原生拼音。只有使用智能会话才需要含 OCR 的安装包。

## 快捷翻译

普通打字无需按快捷键。输入 `nihao` 后按空格即可选中“你好”，也可按数字选词。[主题候选窗](integration/verification/desktop/native-theme.png)优先显示在当前拼音行下方，底部空间有限时改为[紧凑单行](integration/verification/desktop/candidate-compact.png)，仍放不下才移到上方。没有系统光标的应用可能先短暂显示在窗口下沿，再跟随输入位置。应用不提供可用坐标时保留停靠位置。关闭自绘、绘制失败或显示超时时，PIME 原生候选框会接管。

QQ 桌面版如果只提供聊天编辑区边界，Mix 会按显示缩放估算编辑区首行的位置。此时换行或滚动可能出现偏差。能获取实际光标或字符位置时，候选窗跟随当前行。

可在设置的“横向候选与流畅打字”中切换自绘候选窗和每页候选数量。Windows 键盘布局使用[棱镜 M 图标](integration/verification/desktop/tsf-icon.png)，旁边的[“中”和“EN”](integration/verification/desktop/mode-icons.png)指示当前输入模式。底部短横线代表全角，右上角黄点代表大写锁定。[公屏悬浮窗](integration/verification/desktop/feed-theme.png)仅在手动开启智能会话后显示。

| 默认按键 | 行为 |
| --- | --- |
| Ctrl+F7 | 进入暂存，再按取消。本句只包含随后选定的词，不读取输入框已有正文 |
| Ctrl+F8 | 选词后按一次，等待自动预览。首次需要准备服务，失败时保留草稿 |
| Ctrl+F10 | 预览可见且仍在原输入框时，30 秒内确认上屏一次，随后回普通拼音 |
| Esc | 先退出命令、拼音或选人，再取消整句。切窗或失焦会丢弃暂存 |
| Enter | 暂存时拦截。**确认后检查译文，再自行按回车发送** |

例如按 Ctrl+F7，输入 `wanan` 并选“晚安”，按一次 Ctrl+F8。看到“快捷翻译 · 英语”和译文后，Ctrl+F10 只会写入。不要在密码框、只读控件或有文字被选中的位置试用。

仅在暂存中、已完成拼音选词时输入半角指令。完整指令用空格确认。

- `/u en` 或 `eng` 选英语，`/u ja`、`jan`、`jp`、`jpn` 选日语，`/u ko`、`kor`、`kr` 选韩语。别名也要跟在 `/u ` 后。可直接按 `/u` 加空格查看数字列表。切换保留原文并作废旧预览，保存失败时只影响本句。
- `/u quick` 只让本句快译。用 `/u auto` 重新关联当前窗口的智能会话。两者都不会启动或停止采集。
- `//` 输入字面斜杠。空暂存时用 `/settings` 加空格打开设置。

## 智能会话与隐私

- 默认 **Ctrl+Alt+O** 开启或停止，**Ctrl+Alt+R** 重新框选，**Ctrl+Alt+H** 隐藏或恢复悬浮窗。若被占用，在设置页点击录键框换用其他组合，例如 Ctrl+Alt+Shift+O。禁用全局键用退格。注册失败时使用托盘，原有可用组合不会被覆盖。
- 同意后从快照上手动框选聊天记录，避开输入框和敏感区域，回车确认，Esc 取消。遮挡会暂停，重选取消后恢复。**隐藏仍在采集**，需点托盘“停止智能会话”或再按开关键才停止。
- 公屏固定译为简体中文。仅所选窗口内的新草稿默认智能回复，其他窗口使用快译。预览显示玩家和语种，歧义时用 Tab 或数字选人，再按预览键。没有合适候选可切快译。不会自动添加 @、切频道或发送。
- 按预览键会将本句草稿发送给 DeepSeek。智能会话还会发送选区识别文字。窗口内其他文字可能被识别，昵称过滤可能受 OCR 错误影响。管理器默认不记录截图、聊天正文和译文。语言和昵称等偏好保存在 `%LOCALAPPDATA%\MixTranslationIME\settings.json`。

## 检查、回退和卸载

先停止采集并退出托盘，再运行安装包中的 **MixCheck.cmd**。它会检查系统注册、文件清单与本机 mock 实例握手，不向 API 发送正文。快译失败时先检查网络、密钥和旧脚本占用。可从开始菜单找回设置和托盘。升级保留个人设置。**MixRollback.cmd** 仅在保留上一份桌面组件时可回退该组件，系统输入法版本请用匹配的原生安装包恢复。**MixRemove.cmd** 卸载输入法和受管桌面组件，保留个人设置及拼音词库。占用 DLL 或含未识别文件时将拒绝删除。

## 旧脚本和独立模拟器回归

以下为开发入口。脚本实时模式会在 `integration/runs` 保存选区、OCR 原文和译文等调试记录。完成后可删除对应的运行目录。使用 `--native-ime` 前先从托盘退出管理器，避免抢占同一租约。

1. 双击 [ChatSimulator.exe](capture/dist/ChatSimulator/ChatSimulator.exe)，或在项目根目录执行 `.\start.ps1`。它只打开独立播放器，无需安装 Mix 或连接 Java。
2. 点击 **播放**。聊天记录在画面左侧居中。点击下方输入框并完成选词，按 **Enter** 或点 **发送**，公屏会出现以「我」开头的青绿色消息。发送仅在本地生效。
3. 如需测试翻译，先固定模拟器的位置和大小，再另开 PowerShell 运行下面的命令。框选整个公屏记录区，避开输入框和发送按钮，按 Enter 确认。

```powershell
Set-Location E:\mix_translation
.\start.ps1 --source live --model deepseek --native-ime --ocr-languages "base,ko" --timings
```

确认控制栏显示“Mix 输入法已连接”，切换到系统 Mix 输入法，按 **Ctrl+F7** 开启暂存并完成选词。按一次 **Ctrl+F8** 后等待自动显示回复对象、目标语言和译文。确认无误后按 **Ctrl+F10** 写入输入框，再按 **Enter** 发送。如果安装版本不匹配，请用完整安装包升级。

窗口遮住选区时实时 OCR 自动暂停，恢复可见后继续。模拟器中“我”发出的消息会被识别并跳过回译。游戏里使用昵称时，可先在同一个 PowerShell 中设置 `$env:MIX_SELF_AUTHORS='我,你的昵称'` 再启动。

外部 OCR 可以读到你已经发在公屏上的消息。DeepSeek 模式需要配置 `DEEPSEEK_API_KEY`，会将识别文本及主动提交翻译的草稿交给 API。测试后先点翻译控制栏的 **关闭退出**，再关模拟器。详见 [播放器说明](capture/README-simulator.md) 和 [联调说明](integration/README.md)。

## 实时游戏聊天

已设置 `DEEPSEEK_API_KEY` 时，从项目根目录运行以下命令。识别出的文字和提交翻译的草稿会发给 DeepSeek。

```powershell
.\start.ps1 --source live --model deepseek --timings
```

在快照上拖框选择聊天历史，避开输入框、闪烁光标和动态头像，按 Enter 确认。默认使用 `balanced`，每秒抓取 2 次。中英日用默认模型，韩语加 `--ocr-languages "base,ko"`，俄语加 `--ocr-languages "base,ru"`。如果特殊字体或很小的字出现漏读，可加 `--ocr-mode full` 对照。

实时模式默认显示公屏译文和控制栏。需要将同一会话用于系统 Mix 输入法时，按 [输入法说明](interaction/README.md) 更新原生组件并在启动参数中加 `--native-ime`。具体游戏对系统输入法的兼容性需单独验证。

公屏默认最多同时翻译 3 条，同一会话按接收顺序显示。快捷键草稿有独立处理线程。遇到 API 限流可加 `--chat-parallelism 2`，设为 `1` 则逐条提交公屏。每条有效新消息仍单独调用模型。

正常停止后打开本次运行目录的 `latency-summary.json`，分别查看 OCR、通信桥排队和请求耗时。详见 [翻译调度与实测](agent-java/verification/SCHEDULER.md) 和 [OCR 设计评审](capture/diagnostics/realtime/REVIEW.md)。

如果修改了 Java 源码，先重新构建：

```powershell
.\agent-java\mvnw.ps1 -q verify
```

模块文档：[采集](capture/README.md) · [Java 核心](agent-java/README.md) · [桌面交互](interaction/README.md) · [v1 事件协议](contracts/v1/README.md)
