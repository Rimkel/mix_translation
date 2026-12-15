# 聊天测试播放器与成片验证 · 2026-11-03

本轮只修改 `capture/`，未修改其他模块或公共协议。新增工具以本地背景视频和字幕模拟聊天，方便后续采集测试；它自身不访问屏幕、原聊天应用或输入框，不调用 OCR 或翻译。

## 交付物

- `capture/dist/ChatSimulator/ChatSimulator.exe`：Windows x64 GUI 播放器。exe 4,742,167 字节，整个目录 274,141,537 字节（约 261.4 MiB，237 文件），保留 `_internal` 后无需安装 Python。
- `capture/samples/simulator/chat_zh_ja_ko_demo.mp4`：55 秒、1920×1080、24fps，共 1320 帧，8,185,044 字节，无音频。SHA256：`4660efc419222272cd46725805cde6c472b2827e456793012c9d285772d86098`。
- 同名 `.mp4.timeline.json`：20 条原文、出现时间、样式与关键时点实际可见行和坐标；标签不充当游戏消息 ID。
- `chat_zh_ja_ko.json/.srt`：相同的中日韩 20 句游戏协作对话，第一句 1 秒出现，默认间隔 2.5 秒，最后一句 48.5 秒，55 秒结束。含原生昵称、两个独立 OK 和折行长句。
- `background.mp4`：本地自制无字无人物远山渐变背景，10 秒循环、1920×1080、30fps，1,178,073 字节；无需下载外部素材。

## 尺寸与时序

场景以 1920×1080 为参考等比显示，聊天区位于左下角，坐标为 x=32、y=772、宽=620、高=244，字体 20 像素，行高 28。框面积约占画面的 7.3%。最多显示 8 个**视觉行**；一条消息折行时占多行，按实际折行后的历史挤出最早行。文字均按字面渲染。

播放器提供本地背景与 JSON/SRT/TXT 文件选择、暂停/继续、回退跳转、速度、字体/行数调整、F11 全屏和视频导出。背景循环，对话按独立时间轴累积；到对话结尾停止，重新播放时从头开始。关闭会停止定时器和释放解码器。

## 视频实际验证

OpenCV 实际完整解码背景 300/300 帧、成片 1320/1320 帧，无解码失败。成片检查结果见 `demo-video-validation.json`；背景检查见 `background-validation.json`。背景末帧到首帧平均通道差 0.145/255，适合循环。

抽查 0、1、8.5、21、35、43.5、54.875 秒，视觉行数分别为 0/1/4/8/8/8/8；21 秒时最早 demo-01 已被挤出；长句 demo-17 占两行；末尾 demo-20 位于底部。时间轴原文与字幕源逐条一致。已查看实际解码预览，中日韩文字没有缺字方框，聊天框为小比例区域。

预览：`preview-demo-full-21s.png`、`preview-demo-timeline.png`。播放器自身窗口预览为 `player-window-final.png`。这些图片来自自有视频/窗口离屏渲染，不是桌面截图。

## 源码测试

Python 3.13.2，PySide6-Essentials 6.12.0，NumPy 2.5.4，OpenCV headless 5.0.0.93。运行依赖兼容，`pip check` 通过。播放器独立运行依赖列在 `requirements-simulator.txt`，不要求安装 OCR 模型。

最终完整测试 **231 项全部通过，30.930 秒，无跳过**，见 `tests-final.log`；包括原有真实 CPU OCR 测试，以及新增 19 项时间轴/字幕解析和 12 项播放器/视频测试。播放器测试覆盖真实本地视频解码、8 行挤出、折行、重复消息 ID、反向 seek、切换素材关闭旧解码器、窗口关闭、真实短 MP4 导出、取消、拒绝覆盖，以及程序事件循环自动退出。

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'capture/src')
$env:CAPTURE_REAL_OCR = '1'
& capture/.venv/Scripts/python.exe -m unittest discover -s capture/tests -v
```

本轮验证不把成片或播放器测试当作真实游戏 OCR 准确率结论；没有对新成片给出未经实测的识别精度。

## exe 构建和实际启动

PyInstaller 6.22.3、hooks-contrib 2026.9，完整构建依赖单独锁定，未将工具加入原 OCR 运行锁。只在 `capture/.venv` 安装工具，未改系统 Python、PATH 或 DLL。初次安装的临时目录权限问题在允许的执行环境中解决，保留安装诊断。

正式产物为 Windows GUI 子系统；412 个 Python 模块中未发现 RapidOCR、ONNX Runtime、DXcam、comtypes 或采集模块，包含本地视频所需的 OpenCV FFmpeg DLL。最终源文件散列和体积见 `packaging-result.json`。

| 最终 exe 检查 | 结果 | 耗时 |
| --- | --- | ---: |
| 离屏读取内置资源、渲染自有画面、关闭解码器 | exit 0 | 0.443 秒 |
| Windows 原生平台启动、自动播放、1.2 秒后关闭 | exit 0 | 1.979 秒 |
| 离屏平台启动、自动播放、1.2 秒后关闭 | exit 0 | 1.461 秒 |

报告 `packaging-final-checks.json`、`exe-smoke.json`：`decoder_closed=true`、`timer_active_after_close=false`。窗口验证为有限时长的本程序测试，没有操作用户其他应用。

构建中发现的两个问题均已解决：

1. 外部工具 PATH 中的同名 ICU DLL 曾误入打包，导致 QtCore 启动失败。构建脚本现在只在子进程隔离 Python/Windows DLL 搜索路径并还原，不修改用户系统；spec 对误收的外部 ICU 作失败检查。
2. 冻结版离屏事件循环退出曾异常。入口现在在 QApplication 存活时显式关闭/销毁窗口与字体布局，再处理待删除事件，最终两种平台启动退出均通过。

早期失败日志仅用于复现诊断，最终结果以 `packaging-result.json` 和 `packaging-final-checks.json` 为准。离屏 Qt 初始字体库为空的问题也已修复：程序使用本机安装字体，未打包/分发系统字体。

## 清理和限制

本轮测试与导出进程全部等待退出，最终进程检查未发现本项目播放器、采集、回放或测试进程，见 `cleanup.json`。未启动屏幕采集或桌面辅助进程。

exe 只在本机 Windows x64 验证，其他机器/字体组合尚未实测。依赖本机已安装的中日韩字体；部分视频编码、损坏/DRM 文件或高码率内容可能无法解码。当前不播放声音、不支持网络视频或拖动聊天框定位。MP4 使用 OpenCV 的 mp4v 编码（文件标识 FMP4），可改导出 AVI；不要把编码兼容性或播放器运行测试解释为所有第三方播放器均已验证。
