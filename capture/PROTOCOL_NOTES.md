# v1 协议对接记录（仅本模块内）

开始与最终检查时项目根 `contracts/v1/` 均尚不存在；实现采用任务提示的外层及 `chat.observed` payload，没有修改公共目录。

2026-11-01 韩俄模型接入（v0.5）：公共目录现已存在，已只读核对 `README.md` 与 `event.schema.json`。输出外层与 payload 必填字段保持不变；候选识别器、备选原文和分数仅位于 `payload.metadata.lines[].boxes[].ocr`。profile 不是检测语言或可靠玩家身份。不需要协议变更，未修改公共目录。上段为首版历史记录。

目前无必需协议变更。`metadata` 只放可选调试信息；Java 消费者应忽略未知 metadata，不把昵称、本地 ID 或坐标当作可靠玩家身份。

2026-11-03 滚动修复（v0.7）：对齐使用的 NFKC/空白比较键不写回 `raw_text`。等价重复观察不另造事件；真实修正继续保持 ID 并递增 revision，新追加的相同文字保留独立 ID。已录 OCR 轨迹重处理仍以原 `source=ocr` 输出，并在 metadata 明示 `reprocessed.new_inference=false`；没有运行新的 OCR。新的统计/宽度/顶部仅在诊断记录或 metadata，不修改公共外层与 payload 必需字段。

2026-11-04 实时接入（v0.8）：新增内存 SDK/逐事件回调、直接 HTTP `POST /events` 和 stdout 管道接入说明，完整 v1 envelope 不变。HTTP 正文每次为一个 UTF-8 无 BOM JSON 对象，携带 Content-Length；文件导出为可选诊断，不是下游依赖。SDK 回调接管与 HTTP 确认分别统计，失败保留原事件 ID/revision，重试不能重建 ID。真实 Java 联调使用显式 mock 验证观察和修订关系，不涉及协议变更或翻译质量验证；公共协议目录只读。详见 [API.md](API.md)。

待公共协议维护者确认的可选建议：

1. 明确 `captured_at` 可来自回放 manifest；`created_at` 必须来自运行程序，两者可以相距很久。
2. 如后续需要跨采集进程恢复，另约定观察 ID 持久化/会话重启语义，不能用文字哈希充当消息 ID。
3. 若未来需要空帧、采集故障或丢帧通知，应新增独立事件类型；本版本仅输出已观察消息，不伪造空消息，也不向 v1 自行加入错误事件。
