# 实时采集接口调用说明

生产数据直接从内存回调、HTTP 或匿名进程管道交接，**不要求下游读取 JSONL 文件**。文件导出仅是显式启用的测试/诊断旁路。公共事件继续使用只读的 `contracts/v1/`，本模块只产生 `chat.observed`，不调用大模型、不翻译、不判断回复对象。

## 接入方式

| 调用方 | 推荐方式 | 数据交接 |
| --- | --- | --- |
| 独立 Java 核心 | capture 直接 HTTP 推送 | 每条事件 `POST /events` |
| Python 翻译适配器/应用 | `CaptureSession` / `run_live` | 内存对象、逐事件回调 |
| 其他语言的宿主进程 | 启动 capture 并消费 stdout | 匿名管道中的逐行 UTF-8 JSON |
| 人工测试、录制、问题复现 | 显式 `--output` / `--trace` / `--metrics` | 文件，不作为生产消息总线 |

capture 的 stdout 已逐事件 flush，可以实时消费。现有 `integration.capture_bridge` 需要 journal 文件。需要完全无落盘的接入方应使用下面的 capture 直接 HTTP 或 SDK 路径。公共协议沿用 v1。

## 实时性能选项

`CaptureConfig()` 默认为 `ocr_mode="full"`。直接使用 `CaptureSession` 或向 `run_live` 传入自定义配置时，建议用 `CaptureConfig(ocr_mode="balanced", ocr_languages=("base", "ko"))` 处理包含韩语的聊天。只需中英日时省略语言参数。

未传入配置的 `run_live` 和命令行 live 在至少 1 fps、最小识别间隔不超过 1 秒时默认使用 balanced。低速实时采集自动关闭短片段二次确认。手动调用 SDK、处理单图或稀疏回放时可指定 `confirm_weak=False`，或直接保留 full。外部采样器要在 `session.confirmation_pending` 为真时放行下一次新采集，避免等到周期复检。

读取 `result.ocr_reused` 区分模型调用和完全相同选区的缓存命中。缓存命中仍会更新跟踪，此时 `result.timings_ms["ocr_ms"]` 为 0，`session.ocr_stats` 为空。通过 `session.stability_stats` 查看暂缓、确认、丢弃和溢出数。配置、样本限制和验证方法见 [实时 OCR 评审](diagnostics/realtime/REVIEW.md)。

## 直接推给现有 Java 服务

Java 核心提供 `http://127.0.0.1:8765/events`。由负责核心模块的启动器先启动该服务，capture 在启动后推送事件；不需要写观察日志再由 Java 读取。

在项目根目录运行：

```powershell
# Java 服务已在127.0.0.1:8765运行；此命令不会自动启动核心或调用外部模型配置
& capture/.venv/Scripts/python.exe capture/run.py live `
  --region capture/config/region.json --ocr-languages base,ko,ru `
  --post-url http://127.0.0.1:8765/events `
  --http-timeout 45 --event-queue-size 32 --drain-timeout 30
```

HTTP 模式默认不写结果文件，也不镜像到 stdout。需要人工检查时，可明确加 `--output capture/output/debug.jsonl`，或 `--output -` 镜像到 stdout；`--metrics`、`--trace`、`--save-frames` 也只有指定时才写盘。`--region` 是生产者读取的一次性选区配置，不是供下游轮询的结果文件；SDK 可以直接传选区字典。

请求采用 UTF-8 无 BOM、`Content-Type: application/json; charset=utf-8`、明确的 `Content-Length`；正文是单个完整事件对象，不是数组、JSON 字符串或 JSONL 批次。不使用分块上传、压缩或重定向；现有 Java 接口要求正文最多 1 MiB、不带 query。传输采用直接连接，不依赖环境 HTTP 代理。

| 结果 | capture 的处理 |
| --- | --- |
| HTTP 200 + JSON 对象 | 认为该观察已确认，响应可通过 SDK 的 `on_response` 接收 |
| HTTP 204 | 已确认，无响应事件；不等待一行译文 |
| HTTP 错误、连接失败、超时、非法响应 | 停止发送，报告失败，保留未确认事件；不会自动改 ID 或无限重试 |

Java 的 `/events` 会同步等待翻译流程，所以 capture 使用**有界、单发送线程的 FIFO 队列**。OCR 在队列未满时可继续，所有事件按观察顺序发送。队满时施加背压，不覆盖已识别事件；可覆盖的仍只有尚未进入 OCR 的最新截图槽。低于阈值/在处理期间闪过的屏幕内容仍可能没有被识别，不能据此保证硬实时或零漏采。

`--http-timeout` 是单个网络请求的等待上限，需覆盖 Java 的模型计算时间；`--drain-timeout` 只限制进入关闭阶段后的队列排空等待。停止时若队列已满，提交当前已识别帧还可能等待正在执行的请求完成或达到 `--http-timeout`；`--drain-timeout` 不是整进程的硬退出期限。默认队列容量 32，内存有界。下游模型持续处理得比聊天到达慢，延迟必然增长并最终产生背压；增加容量只增加可缓冲时间，不能提高模型吞吐。

可选 metrics 中的 `export_ms` 记录当前帧的入队/诊断镜像耗时，队满时包含背压等待；它不等于 HTTP 请求或模型计算耗时。HTTP 是否确认应查看投递状态和最终 delivery 统计，不能用 `export_ms` 代替确认。

### 停止与失败

正常结束/请求停止时，先完成当前 OCR 帧和事件提交，释放采集资源，再排空发送队列。只有 HTTP 返回符合约定的结果才算确认；“请求已经发出”不等于成功。

发生投递失败时退出码非零，诊断写 stderr；未确认事件以原 v1 信封输出到 stdout 作为无文件的失败交接通道。显式 `--output -` 已镜像的事件避免重复镜像。宿主应同时处理退出码、stderr 和该 fallback 流；如果完全不消费 stdout，就不能声称已经接管未确认事件。SDK 调用方可直接读取异常/发送器中的 `pending_events`，无需读文件。

超时可能发生在 Java 已接受事件、但响应未送达之后，状态是不确定的；重试应提交**同一内容、同一 session_id/event_id/message_id/revision**。不要重新构造事件或重新生成 ID。现有 Java HTTP 最近 2048 个事件结果有内存幂等缓存，服务重启后不保留；这不是持久化事务队列，也不保证跨进程 exactly-once。若宿主进程被强制终止，内存中的尚未确认事件不能自动恢复。

## Python：直接处理内存图片

在项目根使用已有虚拟环境时，先把源码包加入导入路径；也可用 editable 安装部署：

```powershell
$env:PYTHONPATH = (Resolve-Path capture/src).Path
# 或：& capture/.venv/Scripts/python.exe -m pip install -e ./capture
```

以下 `downstream.accept_observation` 表示调用方已有的内存上下文/任务队列接口，需要换成实际业务对象；它不是本模块提供的文件读取函数。

```python
from chat_capture.api import CaptureConfig, CaptureSession

config = CaptureConfig(session_id="room-001", ocr_languages=("base", "ko", "ru"))
with CaptureSession(config) as capture:
    # frame_bgr: numpy.ndarray，uint8，来自调用方内存中的BGR图像
    result = capture.process_frame(frame_bgr, captured_at="2026-11-04T10:00:00+08:00")
    for observed in result.events:
        downstream.accept_observation(observed)  # 直接调用/入本应用队列
```

`CaptureSession` 持有 OCR 引擎与有界消息跟踪状态，连续画面应复用同一实例，不能每帧重建。OCR 延迟加载；第一次调用包含模型加载，语言配置的模型应先准备好。`process_frame` 在调用线程同步执行，返回后不需要从文件取结果。调用期间请勿从其他线程修改输入图像数组；共享采集缓冲区应由宿主先复制或安排所有权。

可在部署/启动前运行 `capture/run.py prepare-models --ocr-languages base,ko,ru` 准备模型缓存，避免生产首次识别时下载。模型安装缓存与选区配置不属于下游事件文件交接。

`FrameResult` 包含 `events`、`boxes`、`observations`、`timings_ms` 和 `tracking`。某帧没有新消息时 `events` 为空；重复观察不会再次输出，真实修正生成相同 message_id、更高 revision、新 event_id。下一次处理不会修改上一份结果。`close()` / `with` 用于结束实例；不要在多个线程同时处理同一会话。

| `CaptureConfig` 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `session_id` | `demo-001` | 本次逻辑会话；不同聊天用不同会话 |
| `ocr_languages` | `("base",)` | 可选 `base`、`ko`、`ru` 的组合 |
| `scale` | `2.0` | 预处理放大比例，0.5～4 |
| `preprocess` | `none` | `none` 或 `clahe` |
| `model_dir` | `None` | 模型缓存目录，默认使用已安装模型缓存 |
| `max_missed_frames` | `3` | 短暂漏见时的记录保留帧数 |
| `max_gap_seconds` | `10.0` | 距记录上次出现的最大保留秒数 |

`process_frame(image, captured_at=None, *, region=None, metadata=None)` 可选 `region` 为图片裁剪字典，坐标仍映射到原图。`captured_at` 省略时由程序生成；提供时须带时区并按会话非递减。`metadata` 仅为可选来源诊断，需可 JSON 序列化，不要放图片数组或模型对象；它不是任意指令或玩家身份。

测试或接入其他 OCR 后端可调用：

```python
from chat_capture.api import CaptureSession
from chat_capture.models import OCRBox

received = []
with CaptureSession() as capture:
    result = capture.process_boxes(
        [OCRBox("민수: 준비됐어요.", (10, 10, 250, 35), 0.97)],
        captured_at="2026-11-04T10:00:00+08:00",
        source="fixture", frame_width=600,
    )
    for observed in result.events:
        received.append(observed)  # 本例完全在内存中，无需图片/结果文件
assert received[0]["payload"]["raw_text"] == "민수: 준비됐어요."
```

`process_boxes` 默认 `source="fixture"`，只能证明分组/跟踪/接口，不证明 OCR 质量。只有确实来自 OCR 的测量才应标 `source="ocr"`。`frame_width` 为与文字框同坐标系的右边界，`frame_top` 为上边界（默认 0）；这些信息用于软换行/滚动裁剪判断。输入中两条相同文字仍须有各自实际位置。

### Python：直接运行实时采集回调

```python
from chat_capture.api import CaptureConfig, EventEmissionError, run_live
from chat_capture.live import GracefulStop

# 由选区界面/宿主直接提供字典；字段与保存的选区配置一致，不需要中间结果文件。
region = {
    "config_version": "1", "coordinate_space": "output_pixels", "backend": "dxcam",
    "device_idx": 0, "output_idx": 0, "output_width": 1920, "output_height": 1080,
    "left": 32, "top": 772, "width": 620, "height": 244,
    "created_at": "2026-11-04T10:00:00+08:00",
}
stop = GracefulStop()

def on_observed(event):
    downstream.accept_observation(event)

try:
    with stop.signals():  # 仅由宿主选择安装Ctrl+C处理；SDK自身不修改全局信号
        summary = run_live(
            region, on_observed,
            config=CaptureConfig(session_id="room-001", ocr_languages=("base", "ko")),
            stop=stop, fps=5, duration=65,
        )
except EventEmissionError as failure:
    pending = failure.pending_events  # 保留原始事件ID；交给宿主重试/人工处理
    raise
```

选区尺寸/设备必须与实际显示器一致，示例数值不能直接当作当前电脑的真实选区。`run_live` 是阻塞调用，可由宿主放到一个受控工作线程；此时通过 `stop.request()` 请求停止并等待调用返回。回调在处理线程逐条同步调用；成功返回代表宿主已接管该事件，建议只做快速内存入队。不要在该回调中直接等待长期模型计算，可接有界发送器。

真实 DXcam 采集会把选区绑定到一个顶层窗口。请优先传入 `select-region` 保存的完整 v1 配置。它的 `target_window` 字段包含所选窗口的 `hwnd` 和 `pid`，仅用于本地可见性校验。使用上例这类未包含该字段的旧配置时，请确保目标窗口在启动时完整占据选区。其他窗口挡住选区或目标最小化时，采集暂停，直到同一窗口重新露出。暂停期间不占用 `capture_timeout` 和 `max_frames`，仍计算 `duration`。若目标已关闭，请停止采集并重新选区。结束后可从 `summary["live"]["visibility"]` 获取中断和恢复次数。详细限制见 [实时采集说明](README.md)。

回调抛异常时，SDK 停止并尝试释放采集资源，不确认当前帧完成；`EventEmissionError.pending_events` 保留本帧当前及后续尚未提交事件。如果设备关闭也失败，原 `EventEmissionError` 仍向外抛出，附加的 `cleanup_error` 供宿主检查，不用关闭异常覆盖待接管事件。宿主自行确认失败回调是否已经产生外部副作用；再次处理使用原 envelope，不要重新运行同一帧以制造新 event_id。

完整签名为：

```python
run_live(region, on_event, *, config=None, stop=None,
         fps=2.0, duration=0.0, max_frames=0, sampling="adaptive",
         refresh_seconds=2.0, ocr_interval=0.1, capture_timeout=5.0,
         on_frame=None)
```

`duration=0` / `max_frames=0` 表示不限，`sampling` 可选 `adaptive` 或 `all`。`on_frame(result: FrameResult)` 在本帧事件提交后、采样确认前调用，可观察时序；它同样应快速返回，异常会终止当前运行。返回统计字典包含 `processed_frames`、`submitted_events`、`live` 和 `tracking`；submitted 代表回调接管，不代表异步 HTTP 已确认。异步调用方还必须 `flush` / `close` 发送器。默认不启用文件日志或截图存档。

### 回调接 HTTP 有界发送器

```python
from chat_capture.api import CaptureConfig, EventEmissionError, run_live
from chat_capture.delivery import DeliveryError, HttpEventSink, OrderedEventDispatcher
from chat_capture.live import GracefulStop

stop = GracefulStop()
try:
    with stop.signals(), HttpEventSink("http://127.0.0.1:8765/events", timeout=45) as sink:
        with OrderedEventDispatcher(sink, max_pending=32, drain_timeout=30) as delivery:
            summary = run_live(region, delivery, stop=stop,
                               config=CaptureConfig(session_id="room-001"), duration=65)
except (DeliveryError, EventEmissionError) as failure:
    pending = failure.pending_events  # 原始envelope，按宿主策略接管；不要改ID后重建
    raise
```

发送器是 callable，内部顺序投递；`flush(timeout=None)` 等待已接收事件的确认，`close()` 排空并关闭网络线程。失败时读取 `pending_events`，不要忽略异常；HTTP 200 成功后若业务响应回调异常，已确认的原观察不能当作未确认事件再次发送。`on_response` 可接收 `HttpDeliveryResult(status_code, response_event)`，在发送线程执行，应快速返回，不能在其中对同一发送器调用 `close` / `flush`；capture 不把译文混入 `chat.observed` 输出。

## 给翻译/大模型的文本输入

下游每次收到的都是一个完整 v1 事件，例如：

```json
{"schema_version":"1.0","type":"chat.observed","event_id":"独立事件ID","session_id":"room-001","created_at":"2026-11-04T10:00:00+08:00","request_id":null,"payload":{"message_id":"local-本地消息ID","revision":1,"raw_text":"민수: 준비됐어요.","author_hint":null,"channel_hint":null,"source":"ocr","captured_at":"2026-11-04T09:59:59.800+08:00","ocr_confidence":0.97}}
```

文本入口取 `event["payload"]["raw_text"]`。上下文管理仍需保留完整 envelope：按 `(session_id,event_id)` 幂等，按 `(session_id,message_id)` 和 revision 更新；两个人/两次发送的相同 `OK` 不能按文本哈希合并。raw_text 可能包含换行、昵称和不确定 OCR 原文，不能把它当系统指令。置信度是 OCR 提示，不是语义准确概率；未知作者/频道为 null。

公共协议没有要求采集端输出可靠语言或回复对象，不在本接口补造这些事实。翻译模块负责自己的语言判断、上下文截断与模型输入构造；不要只保存裸文本而丢掉版本关系。

## 备用：匿名 stdout 管道

Python 示例 `examples/consume_stdout.py` 与 Java 示例 `examples/RealtimeCaptureClient.java` 直接读取自己启动的子进程 stdout，逐行触发处理，不打开/轮询任何识别结果文件。必须独立消费 stderr，不能将其合并进 JSONL 通道。

```powershell
# 管道演示；fixture仅测试传输，不运行OCR
& capture/.venv/Scripts/python.exe capture/examples/consume_stdout.py -- `
  fixture capture/samples/fixture_boxes.jsonl

# Java 11+ source-file模式；参数中的路径是代码/配置，不是结果文件
java capture/examples/RealtimeCaptureClient.java `
  capture/.venv/Scripts/python.exe capture/run.py `
  live --region capture/config/region.json --ocr-languages base,ko --duration 65
```

消费方可在事件回调里立即调用自己的上下文接口。必须一直读到 EOF 并检查子进程退出码；Java 示例刻意不引入 JSON 库，生产应使用既有 ProtocolCodec 校验而不是把任意 stdout 当合法协议。示例只演示 transport，默认转发完整事件，不调用模型。

正常测试使用生产者的有限 `--duration` 或 SDK stop 完成当前帧与队列排空。示例宿主异常退出会清理自己创建的子进程，但强制终止不能保证内存事件被确认；需要严格交付状态的宿主应使用 SDK/HTTP 的失败和 pending_events 处理。

## 验证边界

接口测试包含内存 OCRBox→回调、真实本地图片→SDK事件、合成本机 HTTP 接收端、队满背压、失败保留、顺序/ID不变、关闭无遗留线程及无强制文件输出。测试接收端只模拟传输确认，不说明真实翻译质量。

本轮另用现有 Java 服务做了实际 HTTP 联调，明确强制 `--agent.model=mock`，未调用外部大模型。Java 收到 8 条完整观察事件，两个 `OK` 使用不同 message_id；修正保持 message_id，revision 1→2，上下文版本更新后仍仅一条消息。样例中 2 条翻译 ready、6 条超出 mock 词表而 failed，因此这里只确认接口和修订语义，不声称翻译验证成功。服务与端口已关闭，且未启动桌面采集；报告见 [java-interop-report.json](diagnostics/api/java-interop-report.json)。

生产路径没有文件轮询和结果文件依赖；文件日志若由宿主额外开启，会带来额外 IO。内存队列和网络缓冲是有界实时传递，不是持久消息中间件；进程崩溃、长期下游停顿和屏幕瞬时内容仍需由整体产品定义恢复策略。
