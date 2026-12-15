# C：实时框选与采集验证

日期：2026-10-31（Asia/Shanghai），模块 v0.3.0。仅修改 `capture/`；检查时 `contracts/v1/` 仍不存在，公共协议未修改。

## 环境与依赖

Windows 11 x64，Python 3.13.2，DXcam 0.3.0，PySide6/Essentials 6.12.0，comtypes 1.4.17，shiboken6 6.12.0。OCR 依赖沿用 A/B 的固定 CPU 环境；`pip check` 通过。

实际 DXGI 输出：设备 0 / 输出 0，3840×2160、旋转 0，Qt 报告 DPR=1.75（175% 缩放）。本轮安装使用完整 PySide6 包；应用只使用 Essentials 中的 QtCore/Gui/Widgets/QtTest，`requirements-live-lock.txt` 固定最小所需新增依赖，不要求 WebEngine/PDF。

首次在受限执行环境打开 DXGI 得到 E_ACCESSDENIED；在允许访问已登录桌面的执行环境中，真实 `grab` 返回 uint8 BGR 图像，见 `desktop-probe.log`。未改变 Windows 安全/隐私设置，未使用模拟图片冒充采集成功。

## 实际鼠标框选与配置

启动本项目 `desktop_chat_demo.py --stay-on-top` 展示自制聊天图片。在真实 `select-region` 界面拖动选区，并点击“使用此选区”。框选界面显示 **1877×933 实际像素，左上角 (196,242)**，保存到 `verified-region.json`。实际来源输出为 3840×2160，测试演示图像的桌面像素范围约为 (196,238,1883,942)；选区只保留其内部聊天图片。此结果确认本机 175% 缩放下，界面缩放/留白没有直接混用桌面逻辑坐标与采集像素坐标。

选区配置 UTF-8 无 BOM，含版本、输出名/尺寸、设备/输出编号和区域。默认拒绝覆盖；取消/重选/反向拖动、原子保存及分辨率不匹配另有自动测试。多显示器、负桌面原点、旋转屏和其他缩放比例尚未实机测试，不能由单屏结果推断已通过。

框选是新获取显示器画面的一次性快照，选择后关闭界面；它不是译文悬浮窗，不操作原聊天输入框。

## 真实静态采集、OCR、导出与回放

运行 `live --region verified-region.json --fps 2 --max-frames 3 --save-frames verified-live-frames`，输出为 `verified-live-events.jsonl`、`verified-live.metrics.jsonl`、`verified-live.trace.jsonl`、`verified-live.stderr.log`。

| 帧 | 真实 OCR 框 | 消息 | 新事件 | 总处理耗时 |
| --- | ---: | ---: | ---: | ---: |
| 0 | 7 | 6 | 6 | 1752.2 ms |
| 1 | 7 | 6 | 0 | 494.0 ms |
| 2 | 7 | 6 | 0 | 516.1 ms |

三次抓取均成功，空轮询 0；`max_frames` 正常停止并释放采集设备。最终 **6 条消息文字匹配 6/6**，两条 OK 的本地 ID 不同，多行 Rin 消息仍为一条。首次包含模型初始化；抓取平均约 68.2 ms，OCR 平均约 836.0 ms（包含首次初始化）。固定 `fps` 不是实际帧率保证。

`verified-live-frames/` 保存的是真实屏幕中该演示区域的裁剪 PNG，已人工检查，没有其他应用内容。其 `manifest.json` 指向追加式 `frames.jsonl`。运行 `replay verified-live-frames/manifest.json` 后，`replayed-events.jsonl` 同样导出 6 条、逐帧 6/0/0，与 live 的消息文字和顺序一致。

初次桌面尝试中其他窗口遮住了演示区域，这属于 DXGI 捕获实际可见像素的正常行为，不能当作聊天精度结果。已清理那次临时截图和内容事件，只保留无聊天内容的计数日志；最终以上述 `verified-*` 产物为准。

## 真实动态桌面测试及发现的限制

让置顶自制窗口每 3 秒轮播 B 图片。实际命令使用 `--duration 25 --fps 1 --max-missed-frames 8 --max-gap-seconds 20`；增大保留期限以覆盖连续几秒的遮挡。保存为 `sequence-*` 和 `sequence-frames/`，实际取得 **24 帧**，25.34 秒后以 `duration` 自动停止，空轮询 0。真实采集、逐帧 OCR 和写出均完成。

本次导出 **11 个 ID / 11 个事件**，样例的逻辑消息为 9 条；与标注文字多重集精确匹配 9 条，多余/不精确记录 2 条。检查事件与 trace 可见中文行先被读为 `小明: 我准备好了`，遮挡后变为 `小明:我准备好了`，随后又恢复空格；因均为较高 OCR 分数、未满足修正分数增幅门槛，现有 B 策略保守输出了两个额外 ID。未丢掉标注正文，但**不能宣称动态桌面零重复**。没有为追求通过而修改标注或隐藏这些输出。

这证明 C 连续采集路径可工作，也暴露了缩放后的真实图像与直接图片回放的差别。后续需改进“仅空格/标点变体”的关联证据，同时保持对真正相似新消息（gate 1/gate 2）的区分；本轮没有扩大到重写 B 的身份判定策略。

## 自动测试

`tests.log`：设置 `CAPTURE_REAL_OCR=1` 后 **120 项全部通过**。包括原有 A/B 测试，新增选区坐标/保存、Qt 反向拖动/取消/确认、DXcam 静止帧/模式变化/释放、实时限时限帧/超时/错误、停止时仍写出当前帧、截图存档回放和 SIGINT 恢复处理。

Qt 控件测试为离屏窗口事件；DXcam 异常和管道生命周期测试使用明确标注的模拟后端，不计为真实屏幕质量验证。真实图像 OCR 集成测试为原单图和 B 九帧序列；真实 C 桌面操作和上述采集是独立实测。全部 14 个 C JSONL 文件共 162 行已按 UTF-8 解码、无 BOM 检查和逐行 JSON 解析。

## 复现

```powershell
& capture/.venv/Scripts/python.exe -m pip install -r capture/requirements-live-lock.txt
& capture/.venv/Scripts/python.exe capture/tools/desktop_chat_demo.py --stay-on-top
# 另开终端运行框选，再采集；只选自制聊天图片内部
& capture/.venv/Scripts/python.exe capture/run.py select-region --output capture/config/region.json
& capture/.venv/Scripts/python.exe capture/run.py live --region capture/config/region.json `
  --max-frames 3 --output capture/output/c-events.jsonl `
  --metrics capture/output/c.metrics.jsonl --save-frames capture/output/c-frames
& capture/.venv/Scripts/python.exe capture/run.py replay capture/output/c-frames/manifest.json `
  --output capture/output/c-replayed.jsonl
```

所有命令的输出文件/存档目录必须尚不存在；日志写 stderr。`results.json` 保留静态 live、回放、动态统计和计时汇总。Ctrl+C 采用软停止：信号处理只请求停止，当前帧 OCR/已识别事件先导出，再关闭源；该边界由信号测试和处理中停止的管道测试验证。实际桌面本轮验证了限帧与限时停止，没有声称实测过游戏内 Ctrl+C。

后续 D 的变化检测、自适应采样和待处理帧覆盖策略尚未实现。当前同步路径没有后台帧/消息队列，不丢弃已经识别并待写出的消息；轮询间闪过的屏幕状态仍可能未被采到。
