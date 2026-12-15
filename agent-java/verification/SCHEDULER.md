# 公屏与草稿的翻译调度

2026-12-15 · Windows · 本机 HTTP · 模拟模型

## 使用与调参

从项目根目录运行。默认公屏并发上限为 3，快捷键草稿使用独立的 2 个工作线程。以下演示无需 API 密钥。

```powershell
.\start.ps1 --source demo --model mock --ui none --timings
```

实时模式下，识别出的文字和提交的草稿会发送到 DeepSeek。已配置 `DEEPSEEK_API_KEY` 时可用以下命令。

```powershell
.\start.ps1 --source live --model deepseek --timings
```

- 公屏经常同时出现多条文字时，保留默认值。遇到 API 限流时可加 `--chat-parallelism 2`。若消息很稀疏，或希望逐条提交，改为 `--chat-parallelism 1`。这个参数只控制公屏，不能限制账号的总请求速率。
- 打开本次运行目录的 `latency-summary.json`，查看 `bridge_timings.events_by_batch_size`、`queue_wait_ms` 和 `post_ms`。同一批每条消息都记录相同的 POST 时长。原始记录在 `bridge-timings.jsonl`。
- 确认目标语言前，按快捷键可能得到 `needs_selection`。可手动指定语言，或等公屏译文出现后再次发起请求。正在处理的草稿固定使用接收时的上下文。

## 设计与取舍

1. [采集桥](../../integration/capture_bridge.py) 先记录原始事件，取到一条后最多用 12 毫秒收集同一队列中的后续消息。达到条数或正文大小上限就分批。单条仍走 `POST /events`，多条走 `POST /events/batch`。统一启动器同步设置 Java 线程数和桥的批大小。独立运行桥时默认逐条，可指定 `--batch-size 3`。
2. [调度器](../src/main/java/com/mixtranslation/agent/transport/TranslationScheduler.java) 在登记前检查整批，合并重复事件。冲突返回 409。每个公屏批次都属于同一会话，最多 3 条。公屏最多有 4 个 HTTP 请求等待结果及 12 个尚未发布的任务，草稿各为 2 个。超载返回 503，未接收的新 ID 可以原样重试。最近 2048 个已完成结果可直接读取。
3. [工作流](../src/main/java/com/mixtranslation/agent/core/Workflow.java) 先按序登记原文，冻结每条消息自己的上下文，再在锁外调用模型。前一条能为后一条提供原文，语言可能暂为 `und`。同批后一条不会进入前一条的上下文。[会话仓储](../src/main/java/com/mixtranslation/agent/core/SessionRepository.java) 只向对应修订补全语言。2026-12-16 已增加[历史、锚点和去重上限](../README.md#会话保留范围)，快译跳过公屏快照。
4. 公屏按会话接收顺序发布，模型失败的消息产生失败事件。批量 POST 仍等待整批完成才返回，桥随后再交下一批。先到的慢消息会拖延同会话后续显示。草稿和结果确认不经过公屏发布队列，仍受供应商延迟和账号限流影响。

## 本地对照

[基准测试](../src/test/java/com/mixtranslation/agent/transport/SchedulingBenchmarkTest.java) 预热后使用同一 Java 服务，分别逐条提交和每批提交 3 条。每次公屏模型调用模拟等待 250 毫秒。计时从首次 HTTP 请求开始，截止收到并解析本组全部响应。显示轮询在计时结束后检查。

| 12 条公屏消息 | 逐条等待 | 每批 3 条 |
| --- | ---: | ---: |
| 本地 HTTP 提交次数 | 12 | 4 |
| 模型调用次数 | 12 | 12 |
| 同时运行的公屏模型调用峰值 | 1 | 3 |
| 总耗时 | 3072.653 ms | 1023.306 ms |
| 显示记录 | 12 条，顺序正确 | 12 条，顺序正确 |

本次固定延迟对照的处理速度约为逐条提交的 3 倍。另将 3 条公屏调用全部暂停，指定英文目标的草稿模型模拟等待 20 毫秒，HTTP 在 24.599 毫秒后返回可用提案，3 条公屏调用此时仍未释放。该草稿跳过了自动对象识别。见 [原始测量值](scheduler-2026-12-15.json)。

上述计时不含 OCR、采集桥凑批、真实 DeepSeek、桌面热键和绘制。单条翻译没有 3 倍加速承诺。两种模式的模型调用次数相同，费用还受实际 token 用量和重试影响。

2026-12-16 再测本地模拟基准，12 条逐条等待耗时 3041.345 ms，分批为 1015.012 ms，顺序均正确。阻塞三条公屏时，草稿提案耗时 22.627 ms，含 20 ms 本地模拟等待。

## 复验

在项目根目录运行。第二条命令单独开启计时测试，结果写入 `agent-java/target/scheduler-benchmark.json`。

```powershell
.\agent-java\mvnw.ps1 -q verify
.\agent-java\mvnw.ps1 -q "-Dscheduler.benchmark=true" "-Dtest=SchedulingBenchmarkTest" test
.\interaction\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
.\interaction\.venv\Scripts\python.exe integration\smoke.py --real-ocr
```

本次 Java 默认回归 189 项、单独基准 1 项、Python 回归 495 项均通过。使用合成文字图片的真实 RapidOCR、打包后的 Java mock 与 Qt 离屏界面通过 6 组联调检查。另将 12 条观察每批 3 条导入，再按相同 ID 逐条重放，两次响应逐项一致，显示游标仍为 12。尚未进行真实游戏内测试或收费 API 压测。
