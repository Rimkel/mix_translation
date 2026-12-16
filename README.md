# Mix 混合智能翻译输入法

在 Windows 聊天框里用拼音写中文，预览外语译文，再决定是否写入。和多国队友聊天时，还可以框选聊天记录看中文翻译，让 Mix 根据上下文判断这句话要回给谁、用哪种语言。

**[下载 Windows x64 完整安装包](https://github.com/Rimkel/mix_translation/releases/download/v0.1.0/MixDesktop-0.1.0-win-x64.zip)** · [校验文件](https://github.com/Rimkel/mix_translation/releases/download/v0.1.0/MixDesktop-0.1.0-win-x64.zip.sha256) · [最新版本](https://github.com/Rimkel/mix_translation/releases/latest) · [架构与技术路线](#架构与技术路线) · [开发与构建](#开发与构建)

| 模式 | 适合的场景 | 处理范围 |
| --- | --- | --- |
| 本地拼音 | 日常中文输入 | Rime 本地选词，无需密钥或网络 |
| 快捷翻译 | 把一句中文翻成英语、日语或韩语 | 预览时只提交本次暂存的内容，无需框选或加载 OCR |
| 智能会话 | 看懂游戏公屏，结合上下文回复 | 手动框选聊天记录，识别文字后翻译为简体中文 |

## 安装与首次使用

1. **解压完整安装包。** 在 Windows 10/11 x64 上下载 `MixDesktop-0.1.0-win-x64.zip`。Release 中的 `Source code` 是源码。完整包自带 Python、Qt、Java 运行时、原生拼音和 OCR 模型，无需单独安装开发环境。
2. **安装输入法。** 先停止智能会话，退出 Mix 托盘和旧脚本，用 `Win + 空格` 切到其他键盘。在文件资源管理器中用普通账户双击解压目录里的 **`MixSetup.cmd`**。注册或更新系统输入法时，Windows 会请求管理员确认。升级也使用这个入口。
3. **试打中文。** 按 `Win + 空格` 选择 **Mix Translation · 翻译拼音**。在空白文本框里输入 `nihao`，按空格选中“你好”。也可以用数字键选词。
4. **启用在线翻译。** 在 Windows 搜索“编辑账户的环境变量”，新增用户变量 `DEEPSEEK_API_KEY`，值填自己的 DeepSeek API 密钥。设置或更换后，从托盘退出管理器，再从开始菜单打开 **Mix 翻译输入法设置**。使用在线服务可能产生 API 费用。

日常使用无需执行 `start.ps1`。安装后请保留完整解压目录，检查、回退和卸载都会用到其中的文件。

<details>
<summary>如何校验下载的 ZIP</summary>

将 ZIP 和同名 `.sha256` 文件放在一起。在下载目录打开 PowerShell，运行以下命令。只有返回 `True` 时校验才通过。

```powershell
$zip = 'MixDesktop-0.1.0-win-x64.zip'
$expected = ((Get-Content -LiteralPath "$zip.sha256" -Raw) -split '\s+')[0]
(Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash -eq $expected
```

</details>

## 翻译第一句话

默认目标语言为英语。以“今晚八点见”为例，先点进聊天输入框，确保没有选中其他文字。

| 默认按键 | 操作 | 你会看到 |
| --- | --- | --- |
| `Ctrl + F7` | 开始暂存，输入 `jinwanbadianjian` 并按空格选词 | “今晚八点见”留在暂存区，原输入框保持不变 |
| `Ctrl + F8` | 按一次，等候翻译 | 预览卡显示目标语言和译文，例如 “See you at eight tonight!” |
| `Ctrl + F10` | 预览可见后，在 30 秒内确认 | 译文写入原输入框，随后恢复普通拼音 |

**确认上屏只写入文字。** 检查译文后，再按聊天软件的发送键。暂存期间会拦截回车。按 `Esc` 逐层取消指令、拼音或选人，再取消整句，也可再按 `Ctrl + F7` 直接退出。切换窗口或失焦会丢弃暂存。

<p align="center">
  <img src="integration/verification/desktop/native-theme.png" width="680" alt="Mix 普通拼音、英语快译、智能回复预览及深浅色候选栏">
</p>

## 切换语言与快捷键

**最快切换默认语言** 的方法是在暂存中完成拼音选词后，输入半角 `/u ja`，再按空格。当前原文会保留，旧预览作废。按 `Ctrl + F8` 即可重新预览日语译文。

| 暂存指令 | 用途 |
| --- | --- |
| `/u en`、`/u ja`、`/u ko` | 分别切换到英语、日语、韩语，并保存为默认快译语言。保存失败时只影响本句 |
| `/u` 加空格 | 显示语言列表，按数字选择 |
| `/u quick`、`/u auto` | 本句强制快译，或重新关联当前窗口的智能会话。不会启动或停止采集 |
| `/settings` | 在空暂存中打开设置 |
| `//` | 输入一个普通斜杠 |

除 `//` 和数字选择外，完整指令都用空格确认。也支持 `/u eng`、`/u jp`、`/u jpn`、`/u jan`、`/u kr` 和 `/u kor`。

从开始菜单打开 **Mix 翻译输入法设置**。在“翻译与热键”中点击录键框，按下新组合并保存。全局快捷键可以按退格禁用。若按键被占用，可使用托盘菜单。退出管理器后全局键暂停，输入法暂存键仍可唤起管理器。

在“输入与外观”中可切换三套主题、深浅色、每页 5/7/9 个候选和用户词频学习。任务栏的“中”和“EN”表示当前输入模式。[设置页预览](integration/verification/desktop/settings.png) · [任务栏图标](integration/verification/desktop/mode-icons.png)

## 智能会话

1. 按 `Ctrl + Alt + O`，阅读采集说明并同意。只框选同一窗口内的聊天记录，避开输入框和敏感内容。按回车确认，`Esc` 取消。
2. [公屏悬浮窗](integration/verification/desktop/feed-theme.png)显示简体中文译文。默认识别中英日，韩语识别和本人昵称在“智能会话”页设置，下次框选生效。
3. 在所选窗口按 `Ctrl + F7` 暂存回复，按 `Ctrl + F8` 预览并核对对象和语种。对象不明确时，用 `Tab` 或数字键选人，再按预览键。Mix 不会自动添加 @、切换频道或发送。其他窗口仍使用快译。
4. 按 `Ctrl + Alt + R` 重新框选，按 `Ctrl + Alt + H` 隐藏或恢复悬浮窗。**隐藏时仍在采集。** 再按 `Ctrl + Alt + O` 或点托盘“停止智能会话”才会结束采集。

### 数据与隐私

- 快译按下预览键后，本句草稿会发送给 DeepSeek。智能会话还会发送选区识别出的文字。选区内的其他文字也可能被识别，昵称过滤和回复对象判断都可能出错。
- 桌面版默认不将截图、聊天正文和译文写入日志。偏好设置位于 `%LOCALAPPDATA%\MixTranslationIME\settings.json`。请勿将密钥写入该文件、代码、截图或问题报告。
- 登录启动管理器不会自动采集。检测到目标窗口被遮挡或最小化时会暂停。开发联调脚本可能在 `integration/runs/` 中保存选区和正文，仅用于本地排查。

## 架构与技术路线

Mix 把原生输入、桌面控制、屏幕识别和翻译调度分开。普通拼音在本地完成，翻译服务按需启动，只有用户确认选区后才开始持续识别。

```mermaid
flowchart TB
    UI["Windows 输入框"] -->|按键| IME["TSF / PIME · Rime"]
    IME -->|启动与控制请求| Manager["Python · PySide6 桌面管理器"]
    Manager -->|设置、会话状态| IME
    Manager -->|按需启动| Java["Java 21 · Spring Boot / Spring AI"]
    Manager -->|手动框选| OCR["DXcam · RapidOCR · ONNX Runtime"]
    OCR -->|识别事件| Bridge["Python 采集桥"]
    Bridge -->|批量提交| Java
    IME -->|预览请求| Java
    Java <-->|翻译与回复对象判断| LLM["DeepSeek API"]
    Java -->|公屏译文| Feed["透明悬浮窗"]
    Java -->|单句译文或选人候选| IME
    IME -->|选词或手动确认| UI
```

| 模块 | 实现与关键约束 |
| --- | --- |
| [原生输入与交互](interaction/README.md) | Windows TSF/PIME 接入 Rime。拼音候选用 Win32、GDI+ 绘制，异步校正光标位置。确认译文时复核焦点、草稿版本、摘要和有效期 |
| [桌面管理器](integration/README.md) | Python 与 PySide6 管理托盘、设置、全局热键和进程。登录会话内通过命名管道与共享内存同步状态，草稿通过本机回环 HTTP 直接交给 Java |
| [屏幕识别](capture/README.md) | DXcam 获取选区像素，RapidOCR 与 ONNX Runtime 在 CPU 上识别文字。结合变化检测、滚动对齐和跨帧去重生成消息事件 |
| [翻译服务](agent-java/README.md) | Java 21、Spring Boot 与 Spring AI 管理会话上下文和模型调用。公屏默认最多并发翻译 3 条，按会话顺序展示。主动预览使用独立工作线程 |
| [事件协议](contracts/v1/README.md) | JSON Schema 定义跨模块事件。公屏译文只用于展示，草稿提案须经过输入法的确认流程 |

## 维护与故障排查

先停止智能会话、退出托盘并切换到其他输入法，再从解压目录运行维护工具。

| 入口 | 用途 |
| --- | --- |
| `MixSetup.cmd` | 首次安装或升级。若已有其他 PIME 注册，安装器会停止以避免覆盖 |
| `MixCheck.cmd` | 核对安装文件、系统注册和本机模拟服务握手，无需提交真实聊天内容 |
| `MixRollback.cmd` | 恢复保留的上一份桌面组件。系统输入法需要用匹配的原生安装包恢复 |
| `MixRemove.cmd` | 卸载输入法和受管桌面组件，保留个人设置与拼音词库 |

- **快译没有结果**。检查用户环境变量、网络与 API 账户状态，确认没有旧脚本占用会话。首次预览需要等待服务启动。
- **拼音词库无法初始化**。已验证简体中文 Windows 下的中文路径。旧版 Rime 需要系统当前代码页能够表示安装路径和用户目录里的所有字符。
- **候选窗位置有偏差**。应用不提供文字坐标时会临时停靠。QQ 只提供编辑区边界时会估算首行，滚动或换行后可能偏移。绘制失败或超时会回退到原生候选。
- **智能会话无法框选**。确认正在使用可交互的 Windows 桌面，检查显示驱动和显存余量。游戏内覆盖层可能干扰定位，建议先用普通窗口测试。

## 开发与构建

源码按单仓库管理。Windows x64 构建使用 CPython 3.13、JDK 21、7-Zip 和 .NET Framework 4.x C# 编译器。桌面与采集使用独立虚拟环境。**先按[开发说明](integration/README.md)准备依赖和模型**，再在仓库根目录执行以下命令。

```powershell
.\agent-java\mvnw.ps1 -q clean verify
.\interaction\native_ime.ps1 Build
.\interaction\.venv\Scripts\python.exe -B -X utf8 -m pytest -q
.\interaction\.venv\Scripts\python.exe -B -X utf8 -m integration.release
```

最后一条命令根据 [VERSION](VERSION) 在 `release/` 生成完整 ZIP 和校验文件，不执行系统安装或远程发布。`start.ps1` 默认只打开独立聊天模拟器。[模拟器说明](capture/README-simulator.md) · [安装版验证记录](integration/verification/desktop/README.md) · [重构清单](MIX_IME_REFACTOR.md) · [第三方组件](docs/THIRD_PARTY_NOTICES.md)
