# v0.8 实时接口验证 · 2026-11-04

本轮只修改 `capture/`，公共协议、Java 核心与 integration 均只读。原 capture 的 stdout 已逐事件 flush，但没有正式内存 SDK；现有 integration bridge 要求 journal，因此不能作为本次无结果文件依赖的接入路径。新增路径绕过该 bridge，直接交接完整 v1 `chat.observed`。

## 实现与接入

- `CaptureSession.process_frame()`：内存图片 → 真实 CPU OCR → `FrameResult.events`；连续帧复用同一实例。
- `run_live(region, on_event)`：选区字典 → 逐事件回调；默认不保存截图或结果。
- `HttpEventSink` / `OrderedEventDispatcher`：有界 FIFO、独立发送线程、明确确认/超时/失败状态；已识别事件不作为最新帧覆盖。
- CLI `--post-url`：每事件一个 UTF-8 JSON HTTP POST，默认不创建结果文件、不镜像 stdout；显式 `--output` 等选项仅开启诊断旁路。
- 匿名 stdout 管道仍可直接消费，无需轮询文件；附 Python/Java 调用示例。

完整调用、返回值和失败接管说明见 [API.md](../../API.md)。运行依赖未增加，版本升为 0.8.0。

## 自动测试实际结果

Windows / CPython 3.13.2，启用真实 OCR：**305 项通过，51.587 秒，无跳过**。完整记录见 [tests.log](tests.log)。其中本轮新增 38 项：SDK 15、HTTP/队列 17、CLI HTTP 6。

复现（项目根目录 PowerShell）：

```powershell
$env:PYTHONPATH = (Resolve-Path capture/src).Path
$env:CAPTURE_REAL_OCR = '1'
$env:QT_QPA_PLATFORM = 'offscreen'
& capture/.venv/Scripts/python.exe -m unittest discover -s capture/tests -v
```

验证内容：

- SDK 内存 OCRBox 输入和字典选区回调在禁止普通文件读写时仍工作；合成 OCRBox 只验证管道。
- SDK 真实图片 CPU OCR 返回 6 条内存事件，包含中文、日文及两个不同消息 ID 的 `OK`；这是实际 OCR 验证。现有多语言/连续帧/采样真实 OCR 回归也通过。
- 非 JSON metadata、NaN/无穷值、非法置信度在跟踪提交之前拒绝；NumPy 几何/置信度转为可传输 JSON 数值；调用方修改输入/返回对象不污染后续跟踪。
- 合成本机 HTTP 接收端直接读请求体；无结果文件、无 stdout 镜像时收到 8 条。Content-Length、无 BOM、无分块、200/204、消息顺序、revision 和独立重复消息均通过。
- 慢服务尚未确认首条时，后续帧仍能处理至队列容量；队满施加背压，不丢弃已识别事件。
- HTTP 503、超时、非法响应、关闭取消保留未确认原 envelope；不自动重试。已确认事件不重新加入 pending；队列与当前帧未提交事件合并且保留顺序。
- 关闭能取消等待响应头或 HTTP/1.0 残缺响应体的请求；发送线程退出。CLI 投递失败返回非零并将未确认事件交给 stdout；显式 stdout 镜像避免再次输出。
- 回调和设备关闭同时报错时，最外层仍保留原 `EventEmissionError.pending_events`，关闭错误放在 `cleanup_error`；没有回调错误时，关闭错误仍正常报告。
- Python 与 Java 的 stdout 管道示例各实际收到 8 条事件、两个独立 `OK`，子进程退出码均为 0，见 [examples-report.json](examples-report.json)。

## 与真实 Java 服务联调

使用现有 Java jar，**强制 `agent.model=mock`**，未构建或修改 Java，也未调用外部模型。复现脚本为 [run_java_interop.py](run_java_interop.py)，结果为 [java-interop-report.json](java-interop-report.json)。

- capture fixture → 真实 Java `POST /events`：8 条接收，两个 `OK` 的消息 ID 不同。
- 未指定输出文件时 stdout 为空，Java 仍收到全部 8 条事件。
- 修正事件保留 message_id、revision 1 → 2、event_id 不同；Java 上下文版本 1 → 2，始终只有一条对应消息。
- 8 条 mock 翻译中 2 条 ready、6 条超出 mock 词表而 failed；本测试证明接口和上下文更新，不证明翻译质量，也不将 fixture 计为真实 OCR。
- jar SHA256 未变。Java PID 97828 已终止并 wait，随机监听端口已关闭。

## 清理与限制

本轮未启动桌面辅助、框选或真实屏幕采集；测试仅使用内存图像、回放及本机 HTTP。全部测试子进程退出，本机接收端与发送线程关闭。最终只读进程检查未发现本轮 capture/联调进程残留。

模型缓存/选区配置仍是启动输入，识别结果的交接不依赖文件。首次 OCR 包含模型加载；生产应预先准备模型。队列缓解短暂下游延迟，不能提高模型吞吐或保证硬实时；`export_ms` 是提交/镜像耗时，不是网络和模型耗时。关闭排空期限仅对关闭阶段生效，队满时提交当前已识别帧可能还需等待请求完成。

内存事件不具备进程崩溃后的持久恢复能力。超时后可能已被 Java 接受，调用方重试必须保留原始 ID/内容并处理不确定状态；Java 最近事件的内存幂等缓存不等于持久 exactly-once。捕获端只输出观察事件，文本输入为 `payload.raw_text`；模型调用、上下文裁剪与译文消费仍属于后续模块。
