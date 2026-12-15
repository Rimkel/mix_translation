# 混合智能聊天翻译

三个模块已通过本机 HTTP 接通：Python 采集 → Java / Spring AI 核心 → Python 悬浮窗与草稿交互。Java 是唯一的翻译及对象识别主控，桌面端保留最终回填权限。

下一版规划见 [Mix 输入法改造清单与新会话交接](MIX_IME_REFACTOR.md)。下文仍是当前版本的使用方法。

## 用聊天模拟器做手动测试

1. 双击 [ChatSimulator.exe](capture/dist/ChatSimulator/ChatSimulator.exe)，或在项目根目录执行 `.\start.ps1`。它只打开独立播放器，无需安装 Mix 或连接 Java。
2. 点击 **播放**。聊天记录在画面左侧居中。点击下方输入框并完成选词，按 **Enter** 或点 **发送**，公屏会出现以「我」开头的青绿色消息。发送仅在本地生效。
3. 如需测试翻译，先固定模拟器的位置和大小，再另开 PowerShell 运行下面的命令。框选整个公屏记录区，避开输入框和发送按钮，按 Enter 确认。

```powershell
Set-Location E:\mix_translation
.\start.ps1 --source live --model deepseek --native-ime --ocr-languages "base,ko" --timings
```

确认控制栏显示“Mix 输入法已连接”，切换到系统 Mix 输入法，按 **Ctrl+F7** 开启暂存并完成选词。按一次 **Ctrl+F8** 后等待自动显示回复对象、目标语言和译文。确认无误后按 **Ctrl+F10** 写入输入框，再按 **Enter** 发送。若仍需按两次 F8，先切到其他输入法，运行 `.\interaction\native_ime.ps1 Update` 更新已安装的插件。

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
