# 手动采集的 OCR 轨迹回归

`recorded-ocr.jsonl` 保留 2026-11-03 手动采集的 39 个真实 OCR 帧的原文字框、分数、候选和采集时间。输入来自本项目自制播放器，未将识别错字替换成理想文字。桌面绝对位置、设备名、旧派生消息/跟踪记录已移除；原文件散列见 `provenance.json`。没有保存当时的像素帧，因此此回放只验证后处理，**不会重新运行 OCR，不能声称验证了新的 OCR 推理精度**。

`expected-messages.json` 是独立的原始 20 句字幕，包含两次真正的 OK 和一条折行长句；只在测试/结果评价时读取，不参与候选选择、消息分组或跟踪。初始 `65秒后自` 是实际误采到的非聊天屏幕文字，仍然保留。采集模块无法仅凭本文字证明它属于其他窗口，不使用硬编码过滤词。

原实现导出 46 个本地 ID：23 个额外重复 ID、1 个折行导致的额外消息、1 个短韩语误选和1个外部屏幕片段，使20句源对话变成46条。空白和全半角波动是重复的主要触发；原始原文仍应保留，不以全局哈希消除重复发送的 OK。

在项目根运行：

```powershell
& capture/.venv/Scripts/python.exe capture/tools/reprocess_capture_trace.py `
  capture/samples/manual-scroll/recorded-ocr.jsonl --reselect-ocr `
  --output capture/output/manual-reprocessed.jsonl `
  --trace capture/output/manual-reprocessed.trace.jsonl `
  --metrics capture/output/manual-reprocessed.metrics.jsonl
```

文件输出拒绝覆盖；stdout 只写事件、日志写 stderr。重处理保留事件 `source=ocr`，因为原测量确实来自 OCR；所有消息 metadata 同时明确标记 `reprocessed.new_inference=false`，metrics 的 `ocr_calls=0`。

修复后实际回放结果：

| 后处理方式 | 事件 / 本地 ID | 原20句可对应完整文字 | 额外内容 |
| --- | ---: | ---: | --- |
| 原实现（原采集输出） | 46 / 46 | 19句完整，长句拆成两条 | 重复、外部片段和韩语误选 |
| 新滚动关联/布局，保留旧候选选择 | 22 / 22 | 20 / 20 | `65秒后自`、`그` |
| 新滚动关联/布局并重新选择已有候选 | 21 / 21 | 20 / 20 | 仅保留外部屏幕片段 `65秒后自` |

上述“可对应完整文字”仅在评价时忽略全部空白与 NFKC 全半角差异，不是严格逐字 OCR 准确率；输出没有按此规范化改写原文。两个 OK 始终为两个不同 ID，长句保留换行合为一条，未产生修订事件。此对比没有重新采集、没有新 OCR 推理，也不证明任意相似文本均可安全合并。
