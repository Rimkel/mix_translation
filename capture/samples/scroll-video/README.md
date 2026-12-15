# 滚动视频真实 OCR 回放

输入来自本项目既有 `simulator/chat_zh_ja_ko_demo.mp4`，每句出现约 0.2 秒后抽一帧，共 20 帧。先裁视频参考聊天矩形 `[32,772,620,244]`，再以 OpenCV 三次插值缩放为 734×284，近似本次用户选区尺寸。**这是合成视频的缩放测试输入，不是用户原始屏幕截图。**

`manifest.json` 的真值来自视频生成时保存的时间轴，不读取 OCR 结果。每帧只保留实际显示的最后 8 个视觉行；长句仍标为一个逻辑消息，其 `raw_text` 按真实视觉行保留换行，`source_text` 保留未折行原句。两个 `OK` 使用不同逻辑 ID。逻辑标签只用于后处理评价，不能驱动识别或跟踪。

在项目根生成到一个新目录（默认拒绝覆盖）：

```powershell
& capture/.venv/Scripts/python.exe capture/samples/scroll-video/generate.py --output capture/output/scroll-video-new
```

真实 CPU OCR：

```powershell
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/scroll-video/manifest.json `
  --ocr-languages base,ko --output capture/output/scroll-video-real.jsonl `
  --metrics capture/output/scroll-video-real.metrics.jsonl --trace capture/output/scroll-video-real.trace.jsonl
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/scroll-video-real.jsonl `
  --expected capture/samples/scroll-video/manifest.json --trace capture/output/scroll-video-real.trace.jsonl
```

采样时钟为合成基准时间加视频帧时间，不是实际屏幕采集时间。仅将本地图片交给真实 OCR；未打开播放器、未访问桌面。统计必须保留原真值，不能为通过测试改成 OCR 错字。

本机实际结果：20 条消息/20 个 ID，128/128 次可见观察正确关联，无重复/ID 切换/身份合并；两个 OK 保留独立 ID，长句合为一个 ID。原始文字精确 4/20，其余为已记录的空格/全半角差异；仅评价归一化后 20/20 等价。详见 [真实验证记录](../../diagnostics/scroll-fix/video-real.VALIDATION.md)。
