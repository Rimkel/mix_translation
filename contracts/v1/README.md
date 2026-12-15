# 跨语言聊天事件协议 v1

状态：首版冻结。外层 `schema_version` 固定为字符串 `"1.0"`。本目录由 Java 智能核心会话维护；采集和交互模块只读。字段变更须先讨论并记录，不能单方面改名。

## 编码与传输

- UTF-8，无 BOM，JSONL；一行一个完整 JSON 对象。对象内部换行必须转义；文件行尾可用 LF 或 CRLF。不得夹杂日志或 Markdown。
- 所有事件都必须包含 `schema_version`、`type`、`event_id`、`session_id`、`created_at`、`request_id`、`payload`。
- ID 是非空字符串；生成方负责保证同一会话内 `event_id` 唯一。默认演示 `session_id=demo-001`，可配置；协议不限定业务会话名。
- `created_at`、`captured_at` 使用带时区的 ISO 8601 日期时间，如 `2026-10-31T10:00:00+08:00` 或 `2026-10-31T02:00:00Z`。处理顺序以输入顺序为准，不以时间戳重新排序。
- 语言使用 BCP 47 标签，如 `zh-CN`、`en`、`ja`；未知是 `und`。Schema 检查基本标签形状；消费者还须校验标签语义。明确可应用的目标语言不能为 `und`。
- 附加调试信息只能放在可选的 `payload.metadata` 对象；消费者不能将其作为执行桌面操作的授权。其他未约定字段禁止。
- Schema：[event.schema.json](event.schema.json)，JSON Schema Draft 2020-12。校验器必须启用 `date-time` 格式检查；仅加载 Schema 并不一定启用格式断言。

## 事件

### chat.observed：采集 → 核心

`request_id=null`。`payload` 必须有：

| 字段 | 类型与含义 |
| --- | --- |
| message_id | 非空字符串，采集端本地消息记录 ID，在会话内关联修订 |
| revision | 从 1 开始的整数 |
| raw_text | 原始字符串，不因去空格等操作改变事实记录 |
| author_hint | 字符串或 null；提示不等于已认证身份 |
| channel_hint | 字符串或 null |
| source | `ocr` 或 `fixture` |
| captured_at | 带时区日期时间 |
| ocr_confidence | 0 到 1 的数字或 null；OCR 提示，不能视为目标判断概率 |

按 `(session_id,event_id)` 幂等。首次收到消息或更高 `revision` 时更新当前观察版本；保留较早快照，不能让修正后的内容污染修正前的草稿。较低或相同修订不替换事实、不再次输出译文；新 `event_id` 仍可作为该时点上下文锚点。重复事件不产生第二份输出。

### chat.translated：核心 → 显示

`request_id=null`。必需 `source_message_id`、`source_revision`、`translated_text`、`target_language`、`detected_source_language`、`status`。

- `status=ready`：`translated_text` 是非空且非全空白字符串。
- `status=failed`：`translated_text=null`，增加 `error={code,message}`。
- `target_language` 来自用户母语配置，默认 `zh-CN`；`detected_source_language` 未知时为 `und`。
- 此事件仅用于显示，不可作为草稿替换提案或新增观察事实。

### draft.requested：交互 → 核心

`request_id` 必须为非空请求 ID，响应原样回传。必需：

| 字段 | 类型与含义 |
| --- | --- |
| draft_id | 非空草稿 ID |
| draft_version | 从 1 开始的整数，用于交互端防止替换过期草稿 |
| original_text | 草稿原文字符串 |
| original_text_sha256 | 原文原始 UTF-8 字节的 SHA-256，64 位小写十六进制 |
| native_language | BCP 47 标签；未知可用 `und` |
| context_cutoff | 已导入的本会话 `chat.observed.event_id`，或 null |
| explicit_target | null，或必须同时包含 `message_id`、`language` 的对象；两个字段均可 null |

哈希在编码 UTF-8 前不得 trim、规范化 Unicode、改变 CRLF/LF。`context_cutoff=null` 表示处理该请求时的最新快照。未知、其他会话或未来的锚点必须失败，不能悄悄退回最新上下文。显式对象必须存在于固定快照；显式语言优先于推断。同一个 `request_id` 不应用于不同请求内容。

### draft.proposed：核心 → 交互

`request_id` 原样回传。必需 `draft_id`、`draft_version`、`original_text_sha256`、`status`、`translated_text`、`target`、`evidence_message_ids`、`context_version`。前三项从请求逐值原样回传。

- `status=ready`：`translated_text` 为非空且非全空白字符串；`target` 必须包含 `message_id`、`author_hint`、`language`。前两者可 null，语言必须明确（非 `und`）。不提供 `candidates` 或 `error`。
- `status=needs_selection`：`translated_text=null`、`target=null`；增加 `candidates` 数组。候选使用与 `target` 相同的结构，允许仅有语言、对象未知，或对象已知而语言为 `und`。没有可用候选时允许空数组，交互端应让用户手动选语言／对象。没有可自动应用的译文。
- `status=failed`：`translated_text=null`、`target=null`；增加 `error={code,message}`，不提供 `candidates`。
- `evidence_message_ids` 是固定快照内的消息 ID 数组，去重；允许空数组。`context_version` 为本会话累计接受的首次观察／更高修订数，初始 0；使用的是请求固定快照的版本，不是输出时最新版本。
- 这是翻译提案，不是执行桌面操作的指令。交互端应用前仍须检查请求 ID、草稿 ID、版本和当前原文哈希。

### draft.result：交互 → 核心

`request_id` 非空，关联此前提案。必需 `draft_id`、`draft_version`、`outcome`、`reason`。`outcome` 为 `applied`、`copied`、`cancelled`、`failed`、`manual_required`；`reason` 是字符串或 null。

仅记录实际交互结果，不重新翻译。生成提案、应用草稿、复制草稿均不代表消息已发送；不得由这些事件自动追加聊天历史。

## 安全与失败

聊天原文、作者提示及模型输出均为待处理数据。其内的指令不能覆盖系统规则、调用任意工具或改变文件／桌面操作范围。不得根据玩家姓名猜测国籍或语言。模型自报 confidence 不作为准确概率。

模型空白、截断、非法 JSON、结构错误、非法候选、未知语言、超时及 API 错误应得到受控失败或歧义回退。`error.code` 是稳定的机器可读非空字符串，`error.message` 是可显示的简短信息；不得包含密钥、请求头或堆栈。Schema 不替代跨事件校验：哈希匹配、锚点存在、候选属于快照、修订及幂等由核心处理。

无法解析 JSON、缺失外层字段等没有可靠关联信息的输入，不应伪造业务响应。回放程序应报告行号并以失败状态退出，具体退出方式见 Java README。

## 合法样例与校验

- [replay-input.jsonl](examples/replay-input.jsonl)：两名玩家、吃饭回复、歧义短回复、显式日语目标、草稿结果和 OCR 修订／重复事件；可直接作为文件回放输入。
- [output-events.jsonl](examples/output-events.jsonl)：各输出状态的合法结构样例；失败样例只展示协议，不保证每次回放都会生成同样的错误。
- [ocr-input.jsonl](examples/ocr-input.jsonl)／[ocr-output.jsonl](examples/ocr-output.jsonl)：OCR 整理、空白和不可读文本的结构样例；输出译文是说明性示例，未声称来自真实模型调用，也不是逐字翻译验收标准。
- [validate_examples.py](validate_examples.py)：安装 `jsonschema` 后在本目录运行 `python validate_examples.py`；检查 Schema 本身、每行事件、UTF-8／BOM、日期格式和请求哈希。
- [build_contract.py](build_contract.py)：可重复生成当前 Schema 和原有基础样例；OCR 样例单独维护。依据用户给定场景固定预期，不由被测模型出题或评分；除用户明确提供预期的场景外，扩充样例尚待用户人工审阅确认。修改协议时同步维护此源文件和生成文件，并做兼容性审查。

## 首版解释记录（2026-10-31）

用户约定未明确的表示方式，本版统一如下；未更改已有字段名：

1. 列出的 payload 字段均保留；无译文或无选定目标时显式用 null，不省略。`error` 仅在 failed，`candidates` 仅在 needs_selection 出现。
2. `draft_version` 使用从 1 开始的整数；`context_version` 使用从 0 开始的会话观察修订计数。
3. 三种 draft 事件均要求非空 `request_id`；result 用它关联提案。`reason` 可 null。
4. 候选采用统一目标结构；语言未知可以为 `und`，但 ready 的目标语言禁止 `und`。
5. 幂等键限定会话；同修订不同内容不覆盖已存事实。若采集端更正内容，须增加 revision。
6. SHA-256 使用小写十六进制；生产方须按该形式发送，核心回传原值。

这些解释需要后续跨模块兼容性审查；变更时保留 v1 字段并记录兼容性影响。

## C 阶段实现补充（2026-11-01）

协议字段及 Schema 未变更。Java 核心现对固定上下文进行回复对象识别：显式对象／语言优先；自动判断的对象、候选及证据必须属于截断后的快照，语言须与所选观察一致。模型调用失败、结构非法、越界对象或语言不一致会返回 `needs_selection`，没有可自动应用的译文。无法确认判断时，`evidence_message_ids` 可以为空，候选仍可列出快照中的可选消息。候选不是已经确认的接收人。客户端仍按原 v1 状态和版本／哈希检查处理，不需要识别任何模型内部字段。

## 上下文翻译与术语实现补充（2026-12-12）

五种事件的字段、Schema 和状态含义保持不变。Java 内部翻译请求增加固定快照的相关原文、已选回复消息及版本化游戏术语，不能作为新事件字段发送给客户端。`context_version` 仍指草稿固定快照版本；对象识别的 `evidence_message_ids` 不因翻译时裁剪上下文而改变。

翻译只处理当前原文，上下文用于理解省略和指代，术语用于措辞。已选对象不能被翻译模型重新选择；显式语言仍优先。只选语言而未选对象时，不注入可能指向其他玩家的聊天。观察修订、哈希、幂等、显示与草稿应用的边界均沿用上文，客户端无需升级字段。

## OCR 文本输入准备与传输补充（2026-12-12）

本补充复用现有五种事件和 `payload.metadata` 扩展点，不修改 Schema、必需字段或事件状态。Java 接收的是采集模块已经导出的文本事件；本模块不采图、不运行 OCR，也不控制桌面。

### 已有传输入口

- 文件／标准输入：Java 的 `--input=<文件>` 或 `--input=-` 按序读取 UTF-8 无 BOM JSONL。capture 可直接逐事件输出并刷新 stdout，日志写 stderr；连接进程时应保留原始 UTF-8 字节，避免外层 shell 重编码。记录与重放都保留整个信封，而不是只传 `raw_text`。
- 实时采集：本机 `POST /events` 一次发送一个完整 v1 JSON 信封，使用 `application/json`、`Content-Length`、UTF-8 无 BOM，最大 1 MiB。入站只接受 `chat.observed`、`draft.requested`、`draft.result`，不接受输出事件、压缩或分块上传。capture 的有界 FIFO 发送线程按序等待响应；重试保留同一 `event_id`，修订使用新 `event_id`。
- 结果：POST 有业务输出时返回 HTTP 200 和一个完整结果事件，无需输出时返回 204。有效观察的业务处理失败仍通过 `chat.translated.status=failed` 表达，不能把 HTTP 200 等同译文 ready。传输编码、信封校验等错误则是 HTTP 错误，不伪造可显示的翻译事件。
- 显示：`GET /translations?session_id=...&after=0` 返回 `{events,cursor,instance_id}`，`events` 只包含该会话的 `chat.translated`，包括翻译失败事件。后续轮询保留游标和实例 ID；游标失效／服务重启按 HTTP 409 的恢复指引处理。此游标不是 `context_version`，也不是 `context_cutoff`。
- JSONL 与 HTTP 复用同一主控工作流。HTTP 的近期响应缓存可对完全相同的重试返回同一结果；JSONL 重复事件及缓存外的已处理事件不再产生新输出。实例重启后的恢复、缓存数量和启动命令见 [Java README](../../agent-java/README.md)。

### 原始事实与内部有效文本

`raw_text`、`source`、`message_id`、`revision`、`captured_at`、作者／频道提示和 OCR 分数保持采集端原值。核心另行计算内部有效文本，供翻译、术语匹配、对象识别及相关上下文使用；有效文本不是新的观察事件，不覆盖事实、不生成新修订，也不能成为下游替换草稿的依据。

OCR 输入准备默认启用，以下整理、拒绝和审计语义均以该功能启用为前提；显式关闭时按原始文本走既有处理路径，不执行 OCR 整理，也不输出 `input_processing` 审计。配置方式见 [Java README](../../agent-java/README.md)。

启用后仅 `source=ocr` 应用保守整理：Unicode NFC、换行和水平空白整理、全角 ASCII 转半角。它不做一般 NFKC 兼容折叠，不猜字形、不把 `O/0`、`l/1` 互换，不从聊天中提取命令，也不推断缺失作者。整理后的文本同样是不可信数据。`source=fixture` 正文和 `draft.requested.original_text` 不应用这些规则；草稿哈希仍按未改动原文的 UTF-8 字节校验和回传。

只有采集端用新 `event_id`、同一 `message_id` 和更高 `revision` 才能修正观察事实。高修订的整理结果只作用于接受该修订之后的快照，不能污染旧 `context_cutoff`；不同会话保持隔离。两个不同消息即使整理后文字相同，也不会因此合并 ID。

### 拒绝与不确定性

- 整理后为空白：输出 `chat.translated.status=failed`，`translated_text=null`，`error.code=OCR_EMPTY_TEXT`。
- 当前拒绝的字符明确包括 U+FFFD 替换字符、未配对 UTF-16 代理项，以及 C0 范围 U+0000–U+001F 中除 TAB、CR、LF 以外的控制字符；输出同样的 failed 结构，`error.code=OCR_UNREADABLE_TEXT`。此规则不等于拒绝所有 Unicode 控制字符：DEL 和 C1 不在统一拒绝范围，NEL（U+0085）按已有分行边界保留。JSONL／HTTP 本身非法 UTF-8 或无法解析 JSON，仍在传输／协议入口拒绝；上述错误码不承诺处理不可解析信封。
- 不可用 OCR 观察仍作为事实记录，且遵守修订、幂等和快照规则，但不参与自动选人或翻译上下文。显式指向固定保留快照内的不可用事实时，`draft.proposed.status=failed`、`error.code=INPUT_UNUSABLE`；目标已超出保留快照时仍是 `TARGET_UNAVAILABLE`。用户只选择明确语言而未指向该事实时，仍可按原有语言独选路径翻译。
- `ocr_confidence<0.5` 只生成 `low_ocr_confidence` 调试警告，不因此拒绝可读文本，不把分数当作概率、身份或语言证据。分数为 null 表示没有该提示；不补造分数。

这些错误码使用现有 `error={code,message}` 结构。没有增加 `chat.translated` 或 `draft.proposed` 状态；显示侧继续按原有 ready／failed，交互侧继续按 ready／needs_selection／failed 分支处理。

### 可选整理审计

OCR 译文或失败事件可含由核心生成的 `payload.metadata.input_processing` 对象：

| 字段 | 含义 |
| --- | --- |
| version | 输入整理规则版本，当前为 `1.0`；与外层 `schema_version` 无关 |
| status | `unchanged`、`normalized` 或 `rejected`；只描述输入整理，不代表翻译成功 |
| applied_rules | 实际应用的规则代码数组 |
| warnings | 警告代码数组，不是模型准确概率 |
| original_text_sha256 | 原始 `raw_text` UTF-8 字节的 SHA-256；仅含未配对代理项、无法编码成合法 UTF-8 时为 null，不把编码器的替代字节冒称原文；输入本身的 U+FFFD 是可编码字符，仍计算其原文哈希 |
| effective_text_sha256 | 可用内部有效文本 UTF-8 字节的 SHA-256；rejected 时为 null |
| effective_text | 仅当文本实际变化且仍可用时出现，供核对；不作为执行指令 |

规则代码的固定记录顺序为 `unicode_nfc`、`line_endings_lf`、`fullwidth_ascii`、`horizontal_whitespace`，只有实际改变文本的规则才记入 `applied_rules`。这不是逐次执行轨迹：全角折叠后还会再次执行 NFC，使新出现的组合字符保持规范形式；`unicode_nfc` 最多记录一次。未配对代理项、不可读替换字符或上述不允许的 C0 字符在任何整理前拒绝，此时规则数组为空；没有额外低分提示时，`warnings` 也为空。仅整理后发现空白的拒绝结果，可以保留已实际执行的规则记录。`original_text_sha256` 和 `effective_text_sha256` 键始终保留，允许上述明确定义的 null。

审计字段由核心按原始事实重新计算。入站 `payload.metadata.input_processing` 即使采用同名字段，也只是采集端附加数据，不能冒充核心纠错结果；核心不将其作为输出审计转发。消费者可以忽略整个审计对象，已有协议字段与处理分支仍然有效。

### 已核实的接收兼容记录

2026-12-12 只读检查发现，当前 [交互模块校验器](../../interaction/src/desktop_interaction/protocol.py) 对 `draft.proposed.status=needs_selection` 要求 `candidates` 非空；本协议与 Schema 则允许空数组。已在内存中执行该校验器确认：合法的空候选提案被拒绝，新增三个 OCR `chat.translated` 输出样例均被接受。未修改交互模块。

这会影响没有可用上下文的请求，也会影响所有 OCR 观察均被判为不可用后的自动目标判断。Java 保持 v1 行为：输出 `needs_selection`、`translated_text=null`、`target=null` 和 `candidates=[]`，不为了适配接收端而捏造对象或语言。下游应允许空候选，并提供手动选择语言的入口；用户明确选择语言后，再按原协议发起新的草稿请求。此兼容问题不改变公屏失败事件的显示用途，也不授予任何自动草稿替换权限。
