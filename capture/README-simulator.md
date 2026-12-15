# 独立聊天模拟器

双击 `ChatSimulator.exe`，保留同目录的 `_internal`。也可以在项目根目录执行 `.\start.ps1`。模拟器只播放本地画面，接收系统输入法正常上屏的文字。它不启动屏幕采集、OCR、翻译服务或悬浮窗。

## 使用方法

1. 点 **播放**。画面左侧居中的半透明区域显示公屏，输入框紧贴下方。默认使用 55 秒中日韩对话样例，约每 2.5 秒出现一句。
2. 点击输入框打字，完成选词后按 **Enter** 或点 **发送**。自己的消息以「我」开头，用青绿色显示。发送后输入框清空，焦点保留。空白消息不会发送。
3. 暂停或播完后也可发消息。同一时间的消息按发送顺序显示。公屏默认保留最近 8 个视觉行，长句自动折行，旧行自然上滚。
4. 拖动进度条可回看本轮消息。点击 **从头开始**、播放结束后重播、更换对话文件或关闭窗口会清空本轮回复。模拟器不把手动输入的消息写回对话文件或导出视频。
5. **F11** 切换全屏。画面获得焦点时，按 **Enter** 聚焦输入框，空格播放或暂停。输入框内空格用于打字或选词，**Esc** 离开输入框。系统输入法自行处理翻译快捷键。
6. 可以更换本地背景视频、JSON/SRT/TXT 对话，调整播放速度、行数和字号。背景循环播放，无声音。导出 1080p MP4 或 AVI 时请使用新文件名。

## 单独测试屏幕翻译

先调整好窗口大小和位置，播放几条消息后可暂停。另开 PowerShell，在项目根目录启动实时翻译。

```powershell
.\start.ps1 --source live --model deepseek --native-ime --ocr-languages "base,ko" --timings
```

在快照上拖框选中整个聊天历史区，避开下方的输入框和发送按钮，按 Enter 确认。将 PowerShell 窗口放在公屏以外。移动窗口、改变缩放或切换全屏后，请重新框选。

点击模拟器输入框，切换到系统 Mix 输入法。按 Ctrl+F7 开启暂存，完成选词后按 Ctrl+F8 请求翻译，稍后再按 Ctrl+F8 查看。按 Ctrl+F10 确认写入输入框，最后手动按 Enter 发送。

实时翻译需要单独配置 Java、Mix 和 `DEEPSEEK_API_KEY`。外部 OCR 会读取选区里的公屏内容，包括自己已发送的消息。DeepSeek 模式会将识别文本和主动提交的草稿发给 API。关闭模拟器不会停止独立运行的采集服务，测试结束后请在翻译控制栏点 **关闭退出**。

## 已生成的视频和素材

- `samples/simulator/chat_zh_ja_ko_demo.mp4` 是历史 OCR 基准视频，保留原始左下角布局及配套标注。新版实时播放器和新导出视频的公屏均位于左侧居中。
- 同名 `.mp4.timeline.json`：原始 20 条对话、出现时间、样式与关键时点实际可见行/坐标，便于人工核对；这些 ID 只是测试标签，不是游戏原生 ID。
- `samples/simulator/background.mp4`：10 秒、1080p、30fps、可循环的自制柔和远山背景，无文字、人物、水印，不依赖外部素材。来源和生成参数见 `background-source.json`。
- `samples/simulator/chat_zh_ja_ko.json` 与 `.srt`：同一套中日韩游戏协作对话，含两个独立 `OK`、原生昵称与一条折行长句。

生成器在 `tools/generate_simulator_background.py`；示例本身也可以直接编辑副本。不分发系统字体文件，渲染使用本机已安装的微软雅黑、Meiryo、Malgun Gothic 等字体。

## 自定义对话

推荐 UTF-8 JSON：

```json
{
  "title": "我的聊天测试",
  "duration_seconds": 15,
  "messages": [
    {"id": "line-01", "at_seconds": 1, "text": "小明: 我到门口了。"},
    {"id": "line-02", "at_seconds": 3.5, "text": "ユキ: こちらも準備できました。"},
    {"id": "line-03", "at_seconds": 6, "text": "민수: 같이 들어가요."}
  ]
}
```

`at_seconds` 为相对开始的秒数，需按非降序排列；相同时刻按文件顺序出现。ID 可省略后自动生成，提供时必须唯一；相同文字可用不同 ID 重复出现。`duration_seconds` 省略时自动取最后一句后 5 秒。显式 `\n` 可表示一句中的换行。零时长文件可查看，但不能导出视频。

也支持：

- **SRT**：按字幕起始时间追加消息，结束时间不移除历史；历史只会因新行进入而被挤走。保留多行，HTML 标签按文字处理。
- **TXT**：每个非空行一句，首句在 1 秒出现，之后每 2.5 秒一句。

文件必须是 UTF-8（允许 BOM）；不自动猜测 GBK 等编码。当前限制为单个文件 2 MiB、最多 10,000 条消息。聊天消息只作为文本绘制，不执行其中内容。

## 从源码运行与导出

在 `E:\mix_translation`：

```powershell
# 现有 capture/.venv 已有运行依赖；其他环境只安装播放器所需包
& capture/.venv/Scripts/python.exe -m pip install -r capture/requirements-simulator.txt
& capture/.venv/Scripts/python.exe capture/tools/chat_simulator.py

# 指定素材启动
& capture/.venv/Scripts/python.exe capture/tools/chat_simulator.py `
  --background capture/samples/simulator/background.mp4 `
  --subtitles capture/samples/simulator/chat_zh_ja_ko.json --autoplay

# 无播放器窗口的确定性导出，输出路径必须尚不存在
& capture/.venv/Scripts/python.exe capture/tools/chat_simulator.py `
  --export-video capture/output/my-chat-test.mp4 --fps 24
```

使用 `pip install -e "./capture[simulator]"` 后也有 `chat-simulator` 入口。exe 与源码方式均从各自资源目录查找默认对话和背景，不依赖当前工作目录。单独启动播放器时仍可另开 `capture/run.py select-region` 和 `live` 测试外部采集，识别中日韩画面时加 `--ocr-languages "base,ko"`。

## 构建 exe

```powershell
& capture/.venv/Scripts/python.exe -m pip install -r capture/requirements-simulator-build.txt
powershell -ExecutionPolicy Bypass -File capture/tools/build_chat_simulator.ps1
```

使用 PyInstaller 的 onedir 构建方式。包内包含 Qt、OpenCV、NumPy 和本地素材，无交互模块、Java、OCR 或系统输入法依赖。产物位于 `capture/dist/ChatSimulator/`。加 `-Staged` 可将构建放在 `capture/build/simulator-distribution/`。

## 验证与限制

真实视频解码、时序、8 行挤出、重复消息、折行、跳转、窗口关闭释放、短视频导出/取消/拒绝覆盖均有测试。完整视频已逐帧解码并抽查多个时点。实际记录见 [diagnostics/simulator/VALIDATION.md](diagnostics/simulator/VALIDATION.md)。这些验证证明测试素材和播放器行为，不能当作真实游戏 OCR 准确率结论。

播放依赖本机可用的字体和 OpenCV 视频解码。部分编码或超高码率文件可能无法流畅播放。
