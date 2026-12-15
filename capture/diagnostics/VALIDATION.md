# 实际验证记录

日期：2026-10-31（Asia/Shanghai）。所有输入是本项目自制样例，不是游戏截图。此处将真实 OCR 与 fixture 管道结果分开记录。

## 运行环境

Windows 11 x64，Python 3.13.2，RapidOCR 3.10.0，ONNX Runtime 1.31.1，NumPy 2.5.4，OpenCV headless 5.0.0.93，Pillow 13.0.0。实际使用 CPU；未安装 GPU 运行库、DXcam 或 PySide6。`pip check` 返回 `No broken requirements found.`。固定依赖见 `../requirements-lock.txt`。

## 真实 OCR

运行：

```powershell
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/manifest.json `
  --output capture/output/new-baseline.jsonl --metrics capture/output/new-baseline.metrics.jsonl `
  --trace capture/output/new-baseline.trace.jsonl
```

最终代码验证产物为 `verified-baseline.jsonl`、`verified-baseline.metrics.jsonl`、`verified-baseline.trace.jsonl` 和对应 stderr 日志。此前同样通过的初次产物为 `real-baseline.*`。

| 帧 | OCR 框 | 分组消息 | 导出事件 | 文字精确匹配 | 总耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 初始画面 | 7 | 6 | 6 | 5/6 | 1424.7 ms |
| 相同画面 | 7 | 6 | 0 | 5/6 | 368.4 ms |
| 上滚并追加两条 | 7 | 6 | 2 | 5/6 | 497.5 ms |

共导出 8 条不同本地消息，最终文字精确匹配 **7/8**；两条 `OK` 是不同 `message_id`，Rin 的两行始终合为一条，静止帧未重复导出，滚动未重发四条重叠消息。没有重复 event_id/message_id+revision，也没有无效修订顺序。

唯一不精确文字：标注 `Yuki: こんにちは`（ASCII 冒号后空格）识别为 `Yuki：こんにちは`（全角冒号）。日文字符正确，标点未被擅自改回。高分 OCR 也会出错。每帧均是相同标点差异，不能把 `missed_exact_messages=1` 解读为真的漏掉一条消息。

首次 `ocr_ms=1327.7`，其中构造引擎约 488.6 ms，另含首次模型加载；后两帧 OCR 分别约 363.1/491.6 ms。总耗时均值约 763.5 ms，受 CPU、初始化及并行测试影响，只作为本机样例测量，不作为实时帧率承诺。

小字纹理挑战 `real-challenge.*`：真实 OCR 检测 7 框、分组/导出 6 条消息，精确匹配 **5/6**，仍是全角冒号差异；首帧含初始化总耗时约 1370.0 ms。图片是 18 像素文字与已合成 RGB 纹理，不是实时透明窗口。

## Fixture 与修正

`fixture-events.jsonl`、`fixture.metrics.jsonl`：理想 OCR 框回放得到 6/0/2 个事件，共 8 条消息，与标注文字匹配 **8/8**。这不证明 OCR 质量。

最终代码的 `verified-corrections.jsonl`：两条事件拥有不同 event_id、相同 message_id，revision 为 **1、2**，`source=fixture`。旧低分 `blve` 到新高分 `blue`。这证明协议/跟踪修正路径，不声称来自真实 OCR 的自然修正。

## 自动测试与格式

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'capture/src')
$env:CAPTURE_REAL_OCR = '1'
& capture/.venv/Scripts/python.exe -m unittest discover -s capture/tests -v
```

**44 项测试全部通过**（`tests.log`），包含一次真实 CPU OCR 图片集成测试，及消息边界、滚动、重复 `OK`、修正、高分相似新消息、缺失置信度、alpha 合成、裁剪坐标、无 BOM/纯 JSONL stdout、输入失败和拒绝覆盖文件测试。后端结果模拟测试仅检查异常数据处理，不被计为 OCR 质量验证。

另外逐个解码并解析了 diagnostics 中全部 **13 个 JSONL 文件**，均为 UTF-8、无 BOM，所有非空行是完整 JSON 对象。

## 范围与未验证项

没有修改其他模块或公共协议文件。`contracts/v1/` 在两次检查中均不存在。没有实测屏幕采集、框选保存、采样策略或实际游戏；没有覆盖不同 DPI、头像/表情、复杂频道时间戳、密集无缩进换行、遮挡/局部裁切、反向滚动历史与任意长间隔。

初次 venv 创建受到临时目录权限限制；完成独立环境安装后，模型可以直接从已安装的 RapidOCR wheel 加载。保留 `install.log`；没有尚未完成的模型下载。下一步优先补充 B 的真实复杂帧样本，再实施 C 和 D。
