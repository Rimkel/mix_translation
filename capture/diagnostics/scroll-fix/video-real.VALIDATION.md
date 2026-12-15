# 新滚动图片序列：真实 CPU OCR

输入：`capture/samples/scroll-video/manifest.json`，20 张 734×284 PNG。每句出现约 0.2 秒后，从本项目已有 MP4 抽帧，裁参考聊天矩形 `[32,772,620,244]` 并进行三次插值缩放；**不是本次用户的原始桌面截图**。真值只来自既有视频生成时间轴，原始整句保留于 `source_text`，视觉折行保留于 `raw_text`。标注只用于后处理评价，不驱动识别或跟踪。

实际命令：

```powershell
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/scroll-video/manifest.json `
  --ocr-languages base,ko --output capture/diagnostics/scroll-fix/video-real.jsonl `
  --metrics capture/diagnostics/scroll-fix/video-real.metrics.jsonl `
  --trace capture/diagnostics/scroll-fix/video-real.trace.jsonl
```

实际运行了 RapidOCR / ONNX Runtime CPU 推理，没有复用用户旧 OCR 结果，也没有启动播放器或屏幕采集。

| 项目 | 结果 |
| --- | --- |
| 输入处理帧 | 20 |
| 输出事件/本地消息 ID | 20 / 20 |
| 每帧新增事件 | 全部为 1 |
| 修正事件 | 0 |
| 可见消息观察关联 | 128/128 |
| 缺失/额外观察 | 0/0 |
| ID 切换/身份合并 | 0/0 |
| 两条 OK | 2 个不同 ID |
| 第 17 条长句 | 一个 ID，保留两行 |
| 日文 `ユキ: 左の通路は安全です。` | 正文完整，没有被选成 `그` |

原始字面精确匹配 **4/20**；另外 16 条只有冒号后/词间空格缺失，或冒号、问号全半角差异。逐个逻辑 ID 比较，**仅在评价时**做 NFKC 和删除全部空白后，20/20 等价，未发现其他正文错字。没有改变导出的 `raw_text`；不能把该归一化结果称为逐字 100% 准确。

完整逐条原文/结果、几何关联与字面统计见 `video-real.stats.json`。最终结果没有重复 event_id、重复 message_id/revision 或无效修订。统计按视频标注几何与阅读顺序匹配，未按全局文字哈希归并两条 OK。

平均 OCR 502.1 ms、平均总处理 509.1 ms；第一帧含引擎初始化及首次加载，约 1117.2 ms。性能仅代表当前本机与缩放样例。CLI 正常退出，视频解码句柄已释放，无桌面/采集进程。
