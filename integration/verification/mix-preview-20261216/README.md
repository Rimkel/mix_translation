# Mix 单次翻译预览复测

2026 年 12 月 16 日，Windows 桌面，Computer Use 操作独立聊天模拟器。使用同一段本地背景视频、真实 Mix 拼音、RapidOCR、Java 和 DeepSeek。所有发送都发生在本地模拟器。没有录制新视频。

## 操作结果

| 实测项目 | 结果 |
| --- | --- |
| 会话连接 | 启动时新后台读取到与 Java 会话匹配的摘要，控制栏显示“Mix 输入法已连接”。未在中途重启输入法 |
| 较早的英语消息 | Mia 说要去吃晚饭，随后ユキ用日语道晚安。逐键输入“吃完饭再一起玩”，仅按一次 Ctrl+F8，弹出“回复 Mia · 英语”和“Let's play together after you finish eating.” |
| 日语消息 | 逐键输入“晚安”，仅按一次 Ctrl+F8，弹出“回复 ユキ · 日语”和“おやすみなさい” |
| 确认与发送 | 两次预览期间原输入框都保持空白。Ctrl+F10 只写入译文，Enter 后输入框清空。公屏两行“我”的 OCR 结果与确认的译文一致 |
| 本人消息 | 4 条观察对应 2 条玩家译文。核对来源消息 ID 后，两个翻译事件均属于玩家。两条本人消息都没有回译 |
| 外部遮挡 | 让独立测试窗口遮住公屏约 16 秒。采集记录 1 次暂停、78 次跳过轮询、1 次恢复。恢复后首帧仍识别出 4 条消息，新增 0 条。遮挡窗口的文字未进入识别记录 |

[会话配置](../../runs/mix-preview-1216/verify/run.json) · [目标窗口及选区](../../runs/mix-preview-1216/verify/capture-region.json) · [OCR 记录](../../runs/mix-preview-1216/verify/observed.jsonl) · [译文记录](../../runs/mix-preview-1216/verify/translated.jsonl) · [采集统计](../../runs/mix-preview-1216/verify/ocr-metrics.jsonl) · [启动和恢复日志](../../runs/mix-preview-1216/verify.err)

本轮选择了 952 × 287 像素区域，绑定窗口和模拟器的句柄、进程号一致。采集期间 DXGI 报告过输出切换，之后自动恢复。桥接统计中已有的 `duplicates` 计数包含两条返回空响应的本人消息。预览中的玩家名由屏幕实测核对，公屏日志只记录 OCR 事件和翻译，不保存草稿提案。姓名来自消息前缀，不能当作玩家账号验证或自动定向发送。

## 实测环境和限制

- 本机当时仍选中旧版 Mix，正式更新器要求先切换到其他输入法再通过 Windows 管理员确认。实测沿用系统注册的 TSF 组件，临时启动这次构建并校验的 PIME 后台。测试启动脚本将握手时校验的进程位置指向临时目录，实际核对后台返回的会话摘要。常规启动器检查旧版时返回 `outdated`。没有对已安装目录执行升级。
- 首轮播放动态背景时，发现透明浮层会被误绑定，画面中的招牌也可能进入 OCR。修正透明浮层识别后重新手动框选，暂停背景复测上述项目。遮挡防护针对普通外部窗口，游戏画面内部的文字和部分穿透浮层仍可能进入选区。
- 结束时已关闭模拟器和 Java，撤销会话并恢复用户原有的输入法后台。正式更新后还应在个人环境中确认控制栏状态。

## 启用新版

先切换到其他输入法，在普通 PowerShell 中执行更新并完成 Windows 管理员确认。首次使用时打开模拟器，播放对话并固定窗口位置，然后启动实时采集。

```powershell
Set-Location E:\mix_translation
.\interaction\native_ime.ps1 Update
.\start.ps1 --source live --model deepseek --native-ime --timings
```

选区只包含历史消息。确认控制栏提示 Mix 已连接，再切回 Mix。按 Ctrl+F7 开启暂存，选词后按一次 Ctrl+F8 等待预览，按 Ctrl+F10 确认，最后回车发送。Esc 取消。游戏公屏显示本人昵称时，请在启动翻译前配置 `$env:MIX_SELF_AUTHORS='我,你的游戏昵称'`。
