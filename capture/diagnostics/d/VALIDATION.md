# D：变化检测与采样验证

日期：2026-10-31（Asia/Shanghai），模块 v0.4.0。仅修改 `capture/`；最终检查 `contracts/v1/` 尚不存在，公共协议未修改。依赖沿用 C 的 CPU/桌面环境，无新增安装，`pip check` 通过。

## 真实 OCR 回放对比

输入 `capture/samples/d/manifest.json`，共 14 帧，包含静止、±3 背景噪声、局部颜色变化、渐变亮度、周期复检、滚动和新增重复 OK。两组均实际执行 RapidOCR/ONNX Runtime CPU，采样决策没有读取聊天标注。

| 结果 | 全帧模式 | adaptive |
| --- | ---: | ---: |
| 输入帧 | 14 | 14 |
| 实际 OCR 调用 | 14 | 8 |
| 导出事件 / 本地消息 ID | 9 / 9 | 9 / 9 |
| 标注文字精确匹配 | 9/9 | 9/9 |
| 额外/不精确记录 | 0 | 0 |
| 重复 event_id / 无效 revision | 0 / 0 | 0 / 0 |

采样选择帧 **0、3、5、8、9、11、12、13**，其余 6 帧明确跳过。三个 OK 都具有不同本地 ID；两组导出的文字及顺序完全一致。OCR 调用减少 **42.9%**。本次 OCR 阶段累计耗时约 6.437 秒与 4.264 秒，均包含各自冷启动；调用比例不能直接当作耗时、耗电或真实游戏漏采率改善。

局部单字输入 `localized_manifest.json` 将 gate 2 改为 gate 3，只有 203 个像素达到阈值，低于全局变化比例 0.001，仍由局部网格检出。检测测试还覆盖 4×4 字形编辑位于网格交点、纯颜色变化及低幅噪声，避免只靠缩略图或全局比例吞掉小字变化。

最终输入使用低对比的局部 G+20 色块验证检测，色块不作为消息标注。开发时更亮的色块曾被 OCR 读成黑方块，发现后替换为当前样例并重新运行；没有把额外候选标成聊天来伪造精度。所有样例都是项目自制素材，不是游戏截图。

产物：`all-events.jsonl`、`adaptive-events.jsonl`，对应 `*.metrics.jsonl`、`*.trace.jsonl`、`*.stderr.log`。`results.json` 保存两组统计与实际选择的帧号。

## 真实桌面采样

复用 C 已验证的 4K/175% 缩放选区，在固定位置打开本项目自制聊天演示窗口。启动前检查 ready-file 的物理图像位置与已有选区一致。只捕获演示图片内部；本轮没有调用桌面验证 UI 工具或启动新的 computer-use 辅助进程。

实际参数：`--sampling adaptive --fps 8 --duration 8 --refresh-seconds 2`，静止窗口。

- 成功采集 **57 帧**，空轮询 0。
- OCR **3 次**：初始 1 次，周期复检 2 次；没有被检测为正文变化的帧。
- 未识别待处理像素覆盖 **13 次**，比较后跳过 **41 帧**；3+13+41=57。
- 待处理槽峰值 **1**；没有存放已识别事件的覆盖队列。
- 导出 **6 条消息**，逐次事件数 **6/0/0**，两条 OK 保持独立 ID。
- producer 持续约 **8.001 秒**，以 `duration` 正常结束；summary `worker_alive=false`。

57 次抓取不是“57 次 OCR”，也不与同样条件下的串行速度基准混淆。周期复检仍会产生部分相同文字 OCR；消息重复由原有跟踪器处理。

真实 stdout 被独立重定向到 `live-events.jsonl`，每行均为完整事件，没有线程日志混入。`live-frames/` 保存全部 57 张裁剪 PNG 和可回放的追加式帧列表，包含后来被覆盖/跳过的画面；`live.metrics.jsonl` / `live.trace.jsonl` 记录进入 OCR 的 3 帧。图像与输出都是实际 DXcam 抓取及真实模型结果，不是 mock。

## 关键保证与回归

完成 OCR、跟踪和事件 flush 后才 ACK 基准，跳过帧不更新它；渐变累积和周期复检因此不会被“最近一次抓取”覆盖。像素比较使用完整分辨率 BGR 最大通道差，四组重叠网格补充全局比例。

后台采集线程独占本轮 DXcam/COM 的创建、抓取、释放，主线程独占 OCR/事件写出。Python stdout 改为线程局部诊断路由，避免原先全局 `redirect_stdout` 在并发情况下把事件或日志送错位置。

测试明确检查 A→B→A：当主线程处理 A 时，即使 B 出现后消失，待处理槽也必须变成最新 A，不能保留旧 B。自然结束时，最后变化帧若尚在 OCR 冷却期，会保留/等待再判断；外部停止只放弃未识别候选，当前已识别事件仍完整 flush。采集异常在最后成功候选处理后报告，原有输出保留。

`tests.log`：**172 项测试全部通过**，包括单图、B 九帧和 D 全帧/采样三项真实 CPU OCR 测试。其余后端异常、线程调度、stdout、停止/错误路径使用明确标注的模拟源，只证明管道行为；它们不冒充实际桌面质量验证。全部 D JSONL 共 **10 个文件、146 行** 已通过 UTF-8、无 BOM 和逐行 JSON 解析检查。

后续小幅扩充了计时汇总：处理帧之外，离线跳过成本在 `sampling.skipped_timings_ms`，实时全部抓取/检测成本在 `live.capture_timings_ms` / `live.detector_timings_ms`。这些计时汇总有界，不保存无限历史。历史实测的 OCR/事件计数和线程退出结果不受该计时字段扩充影响。

## 测试进程清理

实际桌面测试使用受控进程句柄：采集本身限时，演示窗口定时关闭；外层 `finally` 等待退出，超时才按本次已记录的 PID 清理。测试结束后再次检查，**没有本项目采集/演示 Python 进程残留**。证据见 `cleanup.json`，本轮采集线程也已正常 join。

系统原有一个 Codex 桌面辅助进程并非本轮启动。结束它的操作被自动审批阻止后，用户明确选择“仅清理本轮进程”；最终据此保留该原有辅助进程，没有关闭 ChatGPT 或其他应用。本轮没有开启桌面验证抓取会话。

原生显示驱动若卡死超过 5 秒，线程关闭会报错；Python 不能保证强制中断该驱动调用。不能把正常测试通过推广成所有驱动异常都必定可释放。本次实际测试没有发生该问题。

## 复现与边界

```powershell
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/d/manifest.json `
  --sampling adaptive --output capture/output/d.jsonl --metrics capture/output/d.metrics.jsonl
& capture/.venv/Scripts/python.exe capture/run.py live --region capture/config/region.json `
  --sampling adaptive --fps 8 --duration 8 --refresh-seconds 2 `
  --output capture/output/d-live.jsonl --metrics capture/output/d-live.metrics.jsonl
```

输出必须使用新文件/目录。完整参数及阈值见 `capture/README.md`，样例预期见 `samples/d/README.md`。

动态背景、光标、透明背景变化可能增加 OCR；低于阈值的小变化可能等到复检。最新帧覆盖会漏掉处理期间短暂出现后消失的文字，这属于明确统计的未识别画面有损采样，不能宣称任意游戏零漏采。C 中的高分空格变体重复问题没有在 D 中重写；本轮结果仅覆盖上述自制样例和静止桌面测试。
