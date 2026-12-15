# Mix 输入法的 Java 翻译服务

本模块只处理文本事件。屏幕采集与桌面交互由 Python 负责。单一 `Workflow` 按序登记观察并固定上下文，HTTP 服务在锁外并发调用模型，同一会话按接收顺序发布公屏译文。JSONL 文件回放继续逐条执行。两侧使用 [v1 协议](../contracts/v1/README.md)。

已完成 A 的协议／回放、B 的真实模型接入和 C 的固定上下文对象识别。DeepSeek 模式采用结构化语义识别，生产路径不再按吃饭／洗澡关键词选对象；默认 mock 仍是有限演示词表。现有固定上下文翻译、版本化游戏术语表、中英日韩 12 个方向的独立真实回归入口，并增加保守的 OCR 文本准备层。各轮实测结果与适用范围见下文。v1 字段及 Schema 保持不变。

## 快捷翻译与智能会话

输入法的桌面管理器按需启动 Java，按 [根目录说明](../README.md) 使用。普通拼音和本地草稿留在输入法中。使用 DeepSeek 时，按预览键会提交草稿，另行开启智能会话还会提交选区识别文字。模型只返回提案，确认上屏和手动发送由用户控制。

两个模式共用本机 v1 `POST /events`。快译的 `session_id` 使用 `quick-` 加上本次 `/health` 返回的完整 `instance_id`。HTTP 拒绝旧实例的快译请求，返回 409 `instance_changed`。此保留前缀只接收草稿事件，禁止导入公屏。快译草稿使用单行原文、空 `context_cutoff`、空 `explicit_target.message_id` 和明确的 `explicit_target.language`（`en`、`ja`、`ko`）。成功响应的 `context_version` 固定为 0，作者和消息 ID 均为空，证据列表为空。通过 `TranslationRequest.simple` 只翻译当前句，不读取聊天快照，不调用选人模型，也不写入本人回读用的译文摘要。普通 v1 会话继续支持原有显式语言、快照和术语规则。

智能会话按选区分别使用独立 ID。此时可令 `explicit_target=null` 自动判断，或指定消息 ID 手动选人。没有可用对象时，合法的 `needs_selection` 响应可带空候选，须重新选择语言后再预览。本人昵称名单在 Java 启动时读取，使用环境变量时需保留模拟器的“我”。

## 构建与运行

需要 Java 21。Windows PowerShell 在本目录运行：

```powershell
cd E:\mix_translation\agent-java
.\mvnw.ps1 -q verify
java -jar target/agent-java-0.1.0.jar --demo --output=target/demo-output.jsonl
java -jar target/agent-java-0.1.0.jar --input=../contracts/v1/examples/replay-input.jsonl --output=target/replay-output.jsonl
```

`mvnw.ps1` 是本项目的 PowerShell 引导脚本：首次从 Maven Central 下载 Maven 3.9.11，校验固定 SHA-512，安装到 `.tools/`，依赖缓存在 `.m2/`。首次构建需要网络。已有 Maven 的平台可直接使用 `mvn verify`，无需该脚本。打包后的 mock 回放不需要网络。需要完整清理时可使用 `clean verify`，但本机旧临时目录的权限问题见最新验证记录。

`--input=-` 读取标准输入；省略 `--output` 或指定 `--output=-` 输出到标准输出。标准输出只有 JSONL，诊断写标准错误，不记录原文、密钥或 SDK 堆栈。输出文件会覆盖已有文件；输入输出同一路径（包括可识别的文件链接）会被拒绝。文件必须 UTF-8 无 BOM，一行一个对象；支持 LF/CRLF，拒绝空行、重复 JSON 键、尾随 JSON、非法 UTF-8 和大于 1,048,576 个字符的行。

`--demo` 使用 jar 内置样例，不能与 `--input` 同用。演示会话默认 `demo-001`，可通过 `SESSION_ID` 或 `--agent.session-id=my-demo` 配置。普通文件回放总是保留每行的 `session_id`，不改写业务会话。

退出码 0 表示文件消费完成；翻译失败生成合法 `failed` 事件，对象识别失败回退 `needs_selection`，因此仍可为 0。退出码 2 表示配置、文件或协议错误；遇到非法输入时停止，之前已写出的结果保留。重复事件和 `draft.result` 无输出，不能假定每行输入都有一行输出。

## 三模块本机 HTTP 联调

原有 JSONL 回放入口保留。新增的 HTTP 层复用同一个 `Workflow`，不负责 OCR、悬浮窗或桌面写入；未新增 Web 框架依赖。

```powershell
.\mvnw.ps1 -q verify
java -jar target/agent-java-0.1.0.jar --serve --port=8765
# 自动选择空闲端口；启动成功后原子写入 URL、port、pid、instance_id
java -jar target/agent-java-0.1.0.jar --serve --port=0 --ready-file=target/service-ready.json
```

服务只监听 `127.0.0.1`。`--serve` 不能与 `--input`、`--output`、`--demo` 同用。关闭进程会关闭 HTTP 服务；内存会话、幂等缓存和显示历史随进程结束清除。`ready-file` 是启动握手文件，不能当作仍在运行的依据；启动器应核对 `/health` 中的 `instance_id`。

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `GET /health` | 无 | `{ "status": "ok", "schema_version": "1.0", "instance_id": "..." }` |
| `POST /events` | 一个 v1 `chat.observed`、`draft.requested` 或 `draft.result` JSON 信封 | 200 + 一个合法结果 JSON；无需输出时 204 |
| `POST /events/batch` | `{"events":[...]}`，同一会话 1 至 3 个 v1 `chat.observed` | 200 + `{"results":[...]}`，逐项对应输入，`null` 等价于单条 204 |
| `GET /translations?session_id=demo-001&after=0` | 会话 + 非负显示游标，可另传 `instance_id` | `{ "events": [...], "cursor": 3, "instance_id": "..." }` |

`POST` 使用 `application/json`，正文 UTF-8 无 BOM，带 `Content-Length`，最多 1 MiB。不接受压缩、分块上传、重复 JSON 键、无效 UTF-8、输出事件或浏览器 `Origin`；不提供 CORS。错误正文只有统一代码和简短说明，不包含原始聊天、密钥或模型异常。服务是同一台电脑上的单用户进程接口，不提供远程鉴权或公共网络部署能力。

统一启动器按序提交公屏，每批最多 3 条。Java 先校验整批并检查 ID 冲突，再依次登记原文与修订、冻结各自的上下文。模型调用在锁外执行，公屏默认 3 个工作线程，草稿另有 2 个。每个会话按 Java 接收顺序发布公屏译文，跨客户端的真实发生时间无法由服务推断。批量 POST 等待整批结果，显示轮询可提前读到已按序发布的部分。详见 [调度策略、限制与实测](verification/SCHEDULER.md)。

同时等待模型结果的 HTTP 请求上限为公屏 4 个、草稿 2 个。超过容量时返回 503 `scheduler_busy`，本次请求中的新事件 ID 可稍后原样重试。已完整缓存的请求仍能读取。模型正常返回失败事件时，同批其余消息照常处理。

最近 **2048** 个输入事件的 HTTP 结果按 `(session_id,event_id)` 缓存，完整相同事件重试返回同一个提案／译文，冲突内容返回 409。响应缓存之外仍能去重的重复事件返回 204。重试请保留 `event_id`。超过下文的去重范围或进程重启后无法保证幂等，客户端应提示上下文重置。

显示接口只返回 `chat.translated`，草稿提案通过请求的 POST 响应返回。每个会话保留最近 **512** 条显示事件，最多 **128** 个显示会话；超过后清除最早创建会话的显示缓冲区。一个响应分批控制在约 **512 KiB** 正文事件量，`cursor` 是本批最后一条的序号；继续用该游标获取后续批次。消息修订按正常新显示事件处理，界面依据 `source_message_id` 和 `source_revision` 更新。

`after=0` 表示重放当前保留的显示历史；正游标过期或超前返回 409，代码 `cursor_expired`，附 `reset_cursor:0` 与当前 `instance_id`。已知 `instance_id` 与服务不一致时返回 409 `instance_changed`；客户端提示后重置游标重连。首次连接不会声称已补齐缓冲区之外的历史；显示轮询不会重新运行模型。

默认模型仍为 mock。实际 DeepSeek 可沿用以下环境配置。联调启动器可将单次模型等待设为 10 秒、最多 1 次尝试：

```powershell
java -jar target/agent-java-0.1.0.jar --serve --port=8765 --agent.deepseek.timeout-seconds=10 --agent.deepseek.max-attempts=1
```

草稿无需等待公屏翻译，自动选择可能包含对象识别和草稿翻译两个步骤。快照内目标语言仍为 `und` 时，不能自动认定该对象的目标语言，可明确指定语言或待识别完成后重新发起草稿请求。通信超时不能证明 Java 已撤销模型计算，交互侧继续拒绝过期结果和已更改草稿。

新增 `LocalEventServerTest` 的 9 个本地 HTTP 测试覆盖完整观察→显示→草稿→实际结果闭环、幂等重试、冲突、会话隔离、游标恢复、非法输入、浏览器来源拒绝和慢模型期间的健康检查；不访问 DeepSeek。

## 模型与配置

使用 Spring Boot **3.5.15** 父 BOM、Spring AI **1.1.8** BOM、Java **21**。选择兼容的稳定 1.1.x 分支，未混用 2.x 示例。依赖是官方 `spring-ai-deepseek`，手动创建 `DeepSeekChatModel`，因此 mock 启动不需要密钥。

依赖核实日期：2026-10-31；模型 ID 和 JSON 模式文档于 2026-11-01 复核。版本与 API 依据：

- [Spring AI v1.1.8 的 POM](https://github.com/spring-projects/spring-ai/blob/v1.1.8/pom.xml) 使用 Boot 3.5.15。
- [v1.1.8 DeepSeekChatOptions](https://github.com/spring-projects/spring-ai/blob/v1.1.8/models/spring-ai-deepseek/src/main/java/org/springframework/ai/deepseek/DeepSeekChatOptions.java) 和 [DeepSeekChatModel](https://github.com/spring-projects/spring-ai/blob/v1.1.8/models/spring-ai-deepseek/src/main/java/org/springframework/ai/deepseek/DeepSeekChatModel.java) 确认 `responseFormat`、`defaultOptions` 等实际配置接口；已编译验证。
- [DeepSeek 当前调用文档](https://api-docs.deepseek.com/) 推荐 `deepseek-flash`，同时列出 `deepseek-v4-pro`。默认配置显式使用前者，不依赖 SDK 内置的历史模型枚举。
- [DeepSeek JSON 输出说明](https://api-docs.deepseek.com/guides/json_mode/) 要求 `json_object`、提示中说明 JSON 和格式示例，并处理空白及截断。本实现按此配置。

| 配置 | 默认 | 作用 |
| --- | --- | --- |
| `AGENT_MODEL` / `agent.model` | `mock` | `mock` 或 `deepseek` |
| `NATIVE_LANGUAGE` / `agent.native-language` | `zh-CN` | 入站显示译文母语 |
| `DEEPSEEK_API_KEY` | 无 | 仅 deepseek 必需，不读取 `.env` |
| `DEEPSEEK_MODEL` | `deepseek-flash` | DeepSeek 模型 ID |
| `agent.deepseek.timeout-seconds` | 30 | 单次调用总等待及读取超时，最大 120 秒 |
| `agent.deepseek.max-attempts` | 2 | 包括首次调用，最多 2 次 |
| `agent.scheduler.chat-parallelism` | 3 | HTTP 公屏翻译线程数，可选 1、2、3。统一启动器使用 `--chat-parallelism` 同时设置通信桥批大小 |
| `agent.context.max-messages` | 32 | 快照中保留的最近消息数 |
| `agent.context.max-chars` | 12000 | 快照原文累计字符预算，整条保留 |
| `MIX_SELF_AUTHORS` / `agent.ocr.self-authors` | 我 | 本人公屏标签，多个名字用英文逗号分隔。设置后替换默认值 |

密钥由调用进程的环境提供；不要放入命令行参数、源码或日志。假定环境中已安全设置 `DEEPSEEK_API_KEY`：

```powershell
$env:AGENT_MODEL = 'deepseek'
$env:DEEPSEEK_MODEL = 'deepseek-flash'
java -jar target/agent-java-0.1.0.jar --input=../contracts/v1/examples/replay-input.jsonl --output=target/deepseek-output.jsonl
Remove-Item Env:AGENT_MODEL
```

“离线回放”仅表示本地文件输入；选择 DeepSeek 后仍会发送文本到远程 API，需要网络且可能计费。

适配器要求模型仅返回 `translated_text` 和 `detected_source_language`，检查字段、类型、语言标签、空白、尾随内容、重复键和正常 `finish_reason=stop`。连接超时 10 秒；单次调用达到配置上限会取消等待；重试间隔 200ms。429、5xx、临时调用错误及可恢复的格式错误最多重试一次；明确的 4xx（如 401）不重试。Spring AI 内层重试固定为一次，避免次数相乘。模型异常对外统一为 `MODEL_ERROR`，不透传原始异常。

2026-11-01 的实际 HTTP 测试发现：Spring AI 1.1.8 合并带 `ResponseFormat` 的模型选项时，内部 Jackson 无法构造该类型，请求会在发出前失败。现使用局部 `JsonModeDeepSeekApi`，在选项合并后、发送前给类型化请求设置 `response_format={"type":"json_object"}`；仍使用官方 DeepSeek 专用客户端，不修改全局 Jackson，不开放生产 endpoint 配置。升级 SDK 时必须先通过 HTTP 回归测试再移除此兼容处理。底层 HTTP 读取超时与外层调用截止时间均映射为内部 `MODEL_TIMEOUT`，不再因竞态误归类为普通 API 错误。

翻译和对象识别共用 `BoundedJsonModelCall` 的 JSON 校验、超时和有限重试。对象识别返回的候选还必须经过快照校验。限制针对每个模型步骤；自动草稿先识别后翻译，默认每步最多两次调用，不能把单次 30 秒理解为整个草稿的总截止时间。

聊天、草稿和作者提示只放在 user 数据 JSON 中，system 固定定义任务；没有注册工具并关闭内部工具执行。模型只提出候选，最终目标由本地校验产生，不能改变会话、文件路径或桌面操作。模型自报 confidence 不参与概率判断。结构校验不等于语义正确，仍需独立人工质量评测。

## 工作流与首版边界

### 公屏作者、本人回读和回复预览

实时 OCR 若缺少 `author_hint`，Java 从行首的 `Mia: ...` 或 `ユキ：...` 提取提示。识别范围为不带空格的短昵称，含至少一个字母或汉字，最多 32 个字符。原始观察和原文仍保留。草稿提案通过已有的 `target.author_hint`、`target.message_id` 和 `target.language` 返回提示、选中的消息和回复语言。姓名仅供预览，不能作为账号认证。没有可靠姓名时保留空提示。

模拟器发出的公屏带有“我”标签。其他游戏如显示自己的昵称，可在启动前运行 `$env:MIX_SELF_AUTHORS = '我,Player_2'`。名单按宽度和空白整理后精确区分大小写。对于未配置的 `Me`、`You`、`本人`、`自己`，还须与同一会话最近两分钟内的草稿译文匹配。进程内每个会话最多缓存 16 个译文摘要，获取提案本身不会创建聊天记录。无作者或其他玩家发送的相同文本仍会翻译。

本人消息经 OCR 读回才计入观察版本和修订历史。Java 跳过模型调用和悬浮窗发布，同时不让本人消息占用后续模型上下文或成为回复候选。单条请求返回 HTTP 204，批量请求保留该项的 `null` 位置。联调时，识别日志中有本人消息而译文日志中没有对应行是预期结果。

### 事件处理

- `chat.observed`：先保存观察事实，再翻译；翻译失败也保留事实，其语言为 `und`。同会话相同 `event_id` 重放无输出，若内容冲突则拒绝。更高消息修订替换当前事实，旧快照不变；旧／同修订忽略但可作为 cutoff 锚点。
- `draft.requested`：先固定快照，验证原始 UTF-8 SHA-256，然后处理显式对象／语言、候选和翻译。`request_id`、草稿 ID、版本、哈希原样回传。不存在或跨会话的 cutoff 返回 `UNKNOWN_CONTEXT`；显式对象被窗口截断则返回 `TARGET_UNAVAILABLE`，不悄悄改选其他人。哈希错误为 `HASH_MISMATCH`，空草稿为 `EMPTY_DRAFT`。
- 对象解析经 `ReplyTargetModel` 读取不可变快照中的原文、作者提示、频道提示及检测语言，比较跨语言语义、否定和指代。显式对象／语言优先且不调用识别模型；“好”“我也是”等缺少指向的常见短回复直接要求选择。模型选中的对象、全部候选和证据必须属于快照；自动选择必须只有一个候选、证据包含它、语言与观察记录一致且非 `und`。结构异常、越界、语言冲突或调用失败均退回 `needs_selection`，不会触发草稿翻译。作者仅是提示，不凭名字推断国籍或合并同名身份。
- 语言来自每条当前消息的翻译检测，不给玩家固化语言。显式语言优先。只选语言时可以不选对象；只选对象而语言未知时要求再选择。`native_language` 保留为请求事实，首版依据原文检测源语言，不用它覆盖目标语言。
- 快照按导入顺序使用当前消息修订，按最近消息数／字符预算取连续后缀；不按时间戳排序。`context_version` 是原快照接受的观察计数，截断不会改编号。未来消息无法参与此前的请求。
- `draft.result` 只记录交互结果，不再次翻译；提案、复制、应用都不会追加到聊天观察历史。首版只做内存结果日志，尚不强制验证它是否匹配已有提案，不能据此认定消息已发送。
- mock 翻译是有限词典，不支持的文本明确失败；mock 对象识别只匹配固定演示原句，陌生表达返回歧义，不读取评测答案。它不支持扩充评测集的大部分语义，不能当作生产识别模型。CLI 会同时注入与 `agent.model` 对应的两种适配器；Java 调用者应使用七参数 `Workflow` 构造器，六参数兼容构造器已弃用且仅适合离线样例。
- 智能会话同时向对象解析和翻译提供固定上下文，游戏术语来自本地版本化资源。语言检测结果仅补全所属修订，已取出的快照保持不变。同一锚点的后续读取可见补全的语言。

### 会话保留范围

[SessionRepository](src/main/java/com/mixtranslation/agent/core/SessionRepository.java) 在内存中按数量回收，服务退出后释放。下列上限按条数计算，具体占用取决于每条消息大小。

| 内容 | 保留范围 |
| --- | --- |
| 会话 | 32 个。优先回收最久未访问且没有在途任务的会话。新选区应使用新 ID |
| 去重 | 全进程最近 4096 个输入事件。保留的观察锚点、在途请求也检查冲突。快译原文和提案会暂存于幂等缓存，后续模型调用无法引用 |
| 快照 | 每次最多回查 512 个已接受修订，再按条数与字符预算截断。环形历史保留 1024 个修订，确保仍可读取的旧锚点有完整窗口。窗口内按消息 ID 保留较新版本 |
| 观察锚点 | 最近 512 个版本内最多 1024 个，含旧修订的别名。已过期的 cutoff 返回 `UNKNOWN_CONTEXT`，不会退回最新快照。版本号在同一保留会话内持续递增 |
| 草稿结果 | 每个会话最近 256 条。智能回复另保留最多 16 个、两分钟内有效的译文摘要 |

在途工作持有自己的不可变快照或待补全修订。即使环形位置已复用，旧任务也只能补全原修订。超出历史、会话或去重范围的旧消息请勿作为新观察反复导入。

## 测试与实际验证

2026-12-16 在模块目录运行以下离线回归。第二条命令启动打包后的 JAR，使用 [模拟器样例](../integration/fixtures/mix-ime.json) 和 Python v1 校验器，不抓屏。快译 mock 可将“晚安”“好”“吃完饭再一起玩”译为韩语，适合测试连续换语言。

```powershell
.\mvnw.ps1 -q "-Dscheduler.benchmark=true" verify
..\interaction\.venv\Scripts\python.exe -B scripts\smoke_quick.py
```

含本地模拟调度基准共 206 项通过。仓储回归覆盖 12,288 次连续修订、多轮历史覆盖、过期锚点、去重、在途完成和会话淘汰。打包回归覆盖空候选、Mia 与ユキ、本人跳过及快译／公屏隔离。一次本机测量中，启动 Java 到健康检查通过耗时 1239.028 ms，首句快译另耗 52.062 ms，30 次热快译中位 1.785 ms、最大 12.386 ms。测试使用独立请求 ID 和本地 mock，包含回环 HTTP 及协议校验，不含模型 API、原生输入、绘制及 OCR 耗时。

默认测试完全不调用收费 API：

```powershell
.\mvnw.ps1 -q test
Get-Content target/evaluation-report.json
# 可选：打包后用 Python 标准库检查真实 jar 的输入输出边界
python scripts/smoke_replay.py
```

2026-11-01：**92 项默认测试全部通过**，并分别通过对象识别真实评测与完整真实工作流这两个独立集成测试。默认包括23 项工作流、13 项目标校验、28 项协议、7 项翻译适配、9 项目标模型适配、10 项本地 HTTP、2 项离线评测。覆盖修订历史／未来隔离、窗口截断、不可变快照、显式覆盖、候选／证据越界、未知与冲突语言、模型异常后不翻译、重复键／截断／额外 confidence、哈希与版本回传。默认 Maven 测试和构建不会调用收费 API。

新增 HTTP 测试经过真实的 Spring AI 和 JDK HTTP 客户端，目标仅为本机回环服务，响应由测试控制，不会调用 DeepSeek：

| 实际验证项 | 结果 |
| --- | --- |
| 请求 JSON mode、模型 ID、消息角色、无工具 | 发出的 HTTP 请求符合预期 |
| 401 | 仅 1 次请求，响应体不进入错误信息 |
| 429 后 503 | 恰好 2 次请求后失败 |
| 500 后成功 | 第 2 次恢复成功 |
| 非法 JSON、全空白、截断、损坏 HTTP 响应体 | 各最多 2 次，安全失败 |
| 超时与取消 | 每次 400ms、退避 200ms；服务端延迟 5 秒，实测两次请求共 1002ms 返回 `MODEL_TIMEOUT`；阻塞传输数归零 |

这些结果验证了传输和有限重试机制，不能代替外部服务的可用性或延迟实测。

实际打包 jar 的 `--demo`、文件回放和自定义演示会话均返回 0；8 行样例输入得到 6 行合法输出。另有 8 个可执行 jar 冒烟场景通过，检查标准输入输出、BOM／非法 UTF-8／空行／坏协议拒绝、输入输出同路径保护、自定义会话和显示事件拒绝。一次完整演示（含 JVM／Spring 启动及文件输出）约 **1.50 秒**。全部 15 行协议样例通过 Java/networknt 校验与往返；可选协议 Python 校验脚本由于本机缺少 `jsonschema` 未执行，jar 冒烟脚本不依赖该包。

保留 A 阶段的 8 例流程回归：[evaluation-cases.json](src/test/resources/evaluation-cases.json)，以下旧 mock 指标仅用于验证这些演示流程。C 阶段扩充评测见后文。用户指定吃饭案例已有明确预期，扩充标签待独立人工审阅；被测模型不负责出题或评分。

| 指标 | mock 结果与口径 |
| --- | --- |
| 对象与语言联合准确率 | 5/5 = 100%；以应可明确选择的样例为分母，拒答也算错 |
| 自动覆盖率 | 5/8 = 62.5%；ready 数 / 全部样例 |
| 歧义强行判断率 | 0/3 = 0%；歧义样例中错误给出 ready 的比例 |
| 完整结果耗时 | 报告逐例给出均值、P50、P95；包括该例全部观察导入、翻译、快照、提案和 Schema 校验，不含 JVM 启动 |

一次测试观测的均值 **23.36ms**、P50 **9.74ms**、P95 **119.36ms**；每次运行会更新 `target/evaluation-report.json`。这些小样本数字只说明 mock 接受测试，不代表 DeepSeek 翻译质量或生产泛化准确率。

当前真实 API 测试是 C 阶段完整工作流：A 英文吃饭、B 日文洗澡各翻译一次，再进行一次真实对象识别，将中文草稿译成英文；歧义短回复不产生第 5 次调用。最多 4 次模型调用（3 次翻译、1 次识别），每次最多 30 秒，不重试，任一步失败立即停止。输出 Schema、对象／语言、请求 ID、草稿版本和哈希都需通过断言；不使用另一个模型评分。

配置 Windows 用户环境变量：开始菜单搜索“编辑账户的环境变量”，在“用户变量”中新建 `DEEPSEEK_API_KEY`，值为官网密钥。打开新的终端以继承配置；不要将密钥写入命令历史、项目文件或聊天。项目不会自动加载 `.env`。

推荐运行入口（该脚本本身表示显式启用真实调用）：

```powershell
.\scripts\verify-real-api.ps1
Get-Content target/real-api-report.json
```

脚本只使用进程环境中的密钥；缺少密钥时在调用前停止，写入 `blocked_missing_key` 和零调用报告。存在密钥时临时开启真实测试，结束后恢复原开关。启动时写入新运行 ID 并使旧报告失效；若构建或默认测试提前失败，报告为 `harness_failed`，避免把旧结果当作本次结果。报告只保存固定样例的校验后输出、状态、安全错误码及耗时，不保存请求头、密钥或原始 SDK 异常。也可显式双重启用：

```powershell
# 已通过安全方式在进程环境中设置 DEEPSEEK_API_KEY
$env:RUN_REAL_API_TESTS = 'true'
$env:DEEPSEEK_MODEL = 'deepseek-flash'
.\mvnw.ps1 -q -Preal-api verify
Remove-Item Env:RUN_REAL_API_TESTS
```

以下保留 B 阶段历史验证记录（2026-11-01，Asia/Shanghai）；当前 C 阶段记录在下一节。首次配置后一次翻译尝试返回 401，程序没有重试。用户更新密钥后，02:16 的验证成功。密钥仅从环境读入验证子进程，未写入项目文件或日志。

| 外部验证 | 实际结果 |
| --- | --- |
| 独立官方 `GET /models` 认证检查 | 更新密钥后 HTTP 200，模型列表包含 `deepseek-flash` |
| A：`I'm going to eat dinner.` → 中文 | 成功，检测 `en`，输出“我要去吃晚饭了。”；1310.91ms |
| B：`お風呂に入ってきます。` → 中文 | 成功，检测 `ja`，输出“我去洗澡了。”；647.48ms |
| 草稿“吃完饭再一起玩。” → 英文提案 | 成功，目标 A／`en`，输出 `Let's play together after we finish eating.`；778.19ms |
| 草稿“好” | `needs_selection`，候选 A／en 和 B／ja；没有第 4 次 API 调用 |
| 结构与关联信息 | 全部输出通过 Schema，request_id、draft_version=7、原文哈希正确回传，context_version=2 |
| 完整工作流耗时 | 3114.24ms；含模型适配初始化、3 次调用及事件校验，不含 Maven／JVM 启动和报告落盘 |
| 当前测试结果 | 64 项本地测试 + 1 项真实 API 集成测试通过；8 个 jar 冒烟场景通过 |

成功运行报告保存在 [verification/deepseek-2026-11-01.json](verification/deepseek-2026-11-01.json)，后续执行会更新 `target/real-api-report.json`。本轮共发起 4 次翻译尝试（旧密钥 1 次 401、更新后 3 次成功），以及 2 次得到 HTTP 响应的模型列表认证检查；没有为制造故障额外调用收费模型。超时／429／5xx 等故障在可控的本地 HTTP 服务验证。

上述 B 阶段历史样例证明传输、结构和目标回传路径可用。当时中文省略主语的草稿被译为 `we finish eating`，翻译接口仅接收文本与目标语言。2026-12-12 的上下文改造见下文；对象识别正确仍不等于整句译文语义正确。

## C 阶段固定评测与耗时

冻结集：[reply-target-cases.json](src/test/resources/reply-target-cases.json)；[标签及冻结说明](verification/C-EVALUATION-LABELS.md)。共24例，开发集16例、保留集8例；预期16例可明确选择、8例应请求选择。覆盖治疗、弹药、组队、地图、战术指代、改写、共享话题、语言切换、重名、恶意聊天指令及未知语言。标签和分区在首次真实评测前冻结，SHA-256 为 `ae7dc0206990959170ef6bdfdc6495b4d561dc28ec0eba4ba4af3a0556f54132`，未根据实测结果调整提示或标签。

2026-11-01 02:25 的首次真实评测使用 `deepseek-flash`，17 次识别调用、每次只尝试一次，无模型错误；显式选择／固定短回复／无上下文等路径不需要调用模型。比较标签由代码完成。**语言是预先标注的上下文输入，因此这里的联合准确率是固定语言条件下的对象与语言输出准确率，不能当作包含语言检测与翻译的整个流水线准确率。** 除用户给定预期外，扩充标签由开发时编写，待独立人工复核；24例也不足以估计生产泛化质量。

| 指标 | 全24例真实结果 | 8例保留集 |
| --- | --- | --- |
| 对象与语言联合准确率 | **16/16 = 100%** | 4/4 = 100% |
| 自动覆盖率（排除显式请求） | **13/20 = 65%** | 4/7 = 57.14% |
| 歧义强判率 | **0/8 = 0%** | 0/4 = 0% |
| 状态符合预期 | 24/24 | 8/8 |
| 完整对象识别结果耗时 | 平均 **1065.73ms**，P50 **1153.25ms**，P95 **2337.90ms** | 平均1339.02ms |

联合准确率的分母为预期可明确选择的案例，拒答也算错。自动覆盖率排除4个显式请求（其中1例对象已选但语言未知）；若包含显式请求，整体 ready 覆盖为16/24=66.67%。歧义强判率的分母为全部预期 needs_selection 案例。识别耗时包含策略判断、API等待及候选校验，不包含入站／草稿翻译；不含显式请求时平均1278.87ms。完整冻结集运行约25.59秒。

同一扩充集的 mock 仅联合正确5/16、自动覆盖2/20、歧义强判0/8；这是有限演示词表的适用范围，不通过读取答案伪造语义识别能力。

另外实际运行了完整工作流：两条观察翻译 + 一次真实对象识别 + 一次草稿翻译，耗时 **4734.97ms**（不含 Maven/JVM 启动），目标 A／en 正确，短回复 needs_selection 且未多调用模型。每步约1191.48、1221.20、1099.37、761.39ms。本轮 C 验证共21次真实模型调用（17识别评测 + 4完整流程），均已结束。

- [真实对象识别报告](verification/reply-target-deepseek-2026-11-01.json)
- [mock 对照报告](verification/reply-target-mock-2026-11-01.json)
- [C 完整工作流报告](verification/context-workflow-deepseek-2026-11-01.json)

复现离线评测：`mvnw.ps1 -q test`，查看 `target/reply-target-evaluation-mock.json`。显式启用真实对象评测：

```powershell
# 进程环境已安全设置 DEEPSEEK_API_KEY；将产生真实 API 调用
.\scripts\evaluate-targets.ps1
Get-Content target/reply-target-evaluation-deepseek.json
```

或设置 `RUN_TARGET_EVALUATION=true` 后执行 `mvnw.ps1 -q -Ptarget-eval verify`。每个需推断的案例最多一次调用；数据集硬上限40例。真实评测若出现 API 错误或歧义强判，测试失败但保留原始测量报告。`completed` 表示评测执行完毕，不表示所有质量指标达标；查看退出码和逐例结果。脚本运行前清除旧结果语义并记录运行 ID，防止未执行时误读旧报告。评测分区首次结果已保存，后续修改模型／标签应升级版本，并另设新的保留集。

## 英文／日文／韩文译成中文的实测（2026-12-12）

使用现有 `deepseek-flash` 适配，经 `chat.observed → Workflow → chat.translated` 验证英、日、韩三种源语言到 `zh-CN` 的翻译。每种语言各2句，共6次真实调用，每次最多30秒、一次尝试，不自动重试；不调用回复对象模型。6例均通过，当前工程101项默认测试也通过（包含已有的9项本地事件服务测试）；没有修改生产代码或 v1 字段。

固定样例为“五分钟后回来，请等待”及“先不要攻击，需要两份恢复药水”，输入与语义检查在调用前确定。逐例验证源语言、中文目标、非空中文输出、消息ID／修订关联和 JSON Schema，并检查时间、数量与否定语义；输出无遗留假名／韩文。这是小样本功能验证，不是全面翻译质量评测。

| 方向 | 通过情况 | 单例平均耗时 |
| --- | --- | --- |
| 英文 `en` → 中文 `zh-CN` | 2/2 | 640.62ms |
| 日文 `ja` → 中文 `zh-CN` | 2/2 | 690.35ms |
| 韩文 `ko` → 中文 `zh-CN` | 2/2 | 598.87ms |

6例完整处理约4115.55ms，不含 Maven/JVM 启动；单例为498.20–872.29ms。例如韩文 `아직 공격하지 마세요. 회복 물약이 두 개 필요해요.` 输出“先不要攻击。我需要两瓶恢复药水。”。日文其中一句输出“我需要2个回复药水”，意思和数量保留，但量词及术语自然度仍可改进，不能把功能通过等同于译文已经完美。

- [完整实测报告（含逐句原文、译文、检查及耗时）](verification/translation-to-zh-2026-12-12.json)
- [合法输入 JSONL](verification/translation-to-zh-2026-12-12-input.jsonl)／[实际输出 JSONL](verification/translation-to-zh-2026-12-12-output.jsonl)
- [固定样例及检查条件](src/test/resources/translation-to-zh-cases.json)

复现命令（进程环境已安全配置密钥；只运行本项真实测试）：

```powershell
$env:RUN_LANGUAGE_VERIFICATION = 'true'
.\mvnw.ps1 -q -Preal-api '-Dit.test=ThreeLanguageRealApiIT' verify
Remove-Item Env:RUN_LANGUAGE_VERIFICATION
Get-Content target/translation-to-zh-report.json
```

没有该开关时新增测试跳过，普通 `mvn test` 不会产生费用。实测只从环境读取密钥，不在报告中保存密钥或请求头。

## 固定上下文翻译与游戏术语

生产工作流通过不可变的内部 `TranslationRequest` 传入原文、目标语言、源语言提示、回复对象、上下文版本和术语版本。DeepSeek 只翻译当前 `text`，上下文不能混入译文或重新指定收件人。`native_language` 只作弱提示，实际源语言仍由当前原文检测；显式主语、否定、数字和人名必须保留。旧双参数接口保留给有限 mock 和现有 Java 调用者，生产 DeepSeek 已实现完整请求接口。

- 入站：在接受当前观察前固定快照，取此前频道提示相同的消息，排除当前 `message_id` 的旧 OCR 修订。两条频道提示均为 null 时归入未分频道组，不能据此确认真实频道相同。当前观察仍先入库，翻译失败不会丢失事实。内部入站请求的版本指观察前快照，不新增外部事件字段。
- 出站：使用与对象判断完全相同的固定快照。预算优先保留选定消息，再保留同频道证据，最后补入选定消息之前的同频道消息；最终按快照顺序传入。选定消息之后的其他消息不参与，除非是已验证的同频道证据。只明确语言而未选对象时，上下文为空。
- 翻译上下文最多 8 条，原文与额外 OCR 整理副本合计 6000 个 Java 字符，整条保留；未改变的文本不重复传输。辅助空白消息、过长消息及空白／超过256字符的消息 ID 跳过；选定消息无法完整容纳则受控失败，不静默丢掉回复依据。可选作者／频道提示超过256字符时只在内部模型请求中省略，仓储中的原始事实不变；频道筛选仍使用原始值。v1 本身的字段与 Schema 未增加这些长度限制。
- 词表 [game-terms.v1.json](src/main/resources/glossary/game-terms.v1.json) 当前版本 `1.0`，含治疗药水、法力药水、冷却时间、重生、救起、护盾、弹药、首领共8个概念，覆盖 `zh-CN/en/ja/ko`。仅匹配当前原文，英文支持单词边界、大小写和明确列出的复数别名，中文／日文／韩文支持词组匹配。不会全文替换、改动原文或哈希；日韩语法词尾可正常变化。每次最多12个术语提示，未知词按正常翻译处理。
- `GAME_GLOSSARY_ENABLED=false` 或 `--agent.glossary.enabled=false` 可关闭词表。七参数 `Workflow` 默认启用，八参数构造器允许传入 `GameGlossary.empty()`。词表规则与局限见 [术语说明](src/main/resources/glossary/README.md)。这一步是确定的本地查询，尚未开放模型工具调用、Skills 或 MCP。

聊天、上下文、术语均序列化为 user 数据 JSON，系统指令固定，无工具注册。结构校验不能保证语义和术语总是正确；回归记录实际文本，不用模型自报 confidence 或另一个模型评分。

## 12 个方向与上下文真实回归

[four-language-regression.json](src/test/resources/four-language-regression.json) 在调用前冻结24例：中英日韩4种语言之间的12个有向组合，每个方向2例，分别检查治疗药水／数量／否定及护盾／冷却时间／15秒。[context-translation-cases.json](src/test/resources/context-translation-cases.json) 另有4例：英文目标检查省略主语的吃饭回复，日／韩／中文目标检查上下文中显式第一人称和否定不被改写。

前24例通过 `draft.requested → Workflow → draft.proposed` 的明确目标语言路径，后4例预装开发时指定语言的观察事实再显式选择对象。预装上下文不调用入站翻译模型，因此本组不评估自动对象识别或入站语言检测；默认本地测试与此前完整工作流实测分别覆盖这些路径。全部检查原文哈希、草稿版本、请求关联、Schema、源语言与预设语义检查项，源语言比较 BCP 47 的基础语言部分。标签由开发时整理，仍待独立双语人工审阅；24例只有两类短句，不能据此宣称四种语言的所有文本都稳定正确。

独立启用真实验证，最多28次调用，每次30秒、只尝试一次；401／402／403停止后续调用。脚本在运行前使旧报告失效并绑定本次运行 ID。普通构建不会启用：

```powershell
# 已通过安全方式在当前进程环境配置 DEEPSEEK_API_KEY
.\scripts\verify-four-languages.ps1
Get-Content target/four-language-report.json
```

也可设置 `RUN_FOUR_LANGUAGE_REGRESSION=true`，运行 `.\mvnw.ps1 -q -Preal-api '-Dit.test=FourLanguageRealApiIT' verify`，然后移除该开关。报告保留逐句原文、译文、命中术语、实际裁剪上下文、逐项检查、安全错误码和耗时；输入／输出另存为 UTF-8 无 BOM JSONL。固定测试文本不含个人聊天或密钥。

### 2026-12-12 实际结果

使用 `deepseek-flash`，依赖版本未变更。首次28次调用中，方向集24/24通过，上下文3/4通过：“吃完饭再一起玩。”译为 `Let's play together after eating.`，没有明确吃饭的主体。保留这次失败记录后，增加通用规则：观察中第一人称属于该消息作者；省略活动主体且证据明确时，翻译应明确对方，同时保留草稿本身明确的第一人称。另强调术语不能破坏目标语言语法。最终提示版本 `contextual-1.1`；两个冻结集及期望检查均未改变。

02:50 的第二轮28次调用全部通过固定检查。**两轮实际共56次模型请求，无自动重试、无API错误**；首轮不是28/28，后续成绩属于针对已见样例的开发回归，不能冒充独立盲测。冻结哈希与标签局限见 [FOUR-LANGUAGE-LABELS.md](verification/FOUR-LANGUAGE-LABELS.md)。

| 最终方向 | 固定检查通过 | 每例平均耗时 |
| --- | --- | --- |
| 中文 → 英文 | 2/2 | 1024.25ms |
| 中文 → 日文 | 2/2 | 847.94ms |
| 中文 → 韩文 | 2/2 | 1441.58ms |
| 英文 → 中文 | 2/2 | 498.92ms |
| 英文 → 日文 | 2/2 | 1081.89ms |
| 英文 → 韩文 | 2/2 | 941.03ms |
| 日文 → 中文 | 2/2 | 889.56ms |
| 日文 → 英文 | 2/2 | 590.16ms |
| 日文 → 韩文 | 2/2 | 879.70ms |
| 韩文 → 中文 | 2/2 | 931.36ms |
| 韩文 → 英文 | 2/2 | 876.82ms |
| 韩文 → 日文 | 2/2 | 614.73ms |

方向集24例平均884.83ms、P50 761.91ms、P95 1365.74ms；上下文4例平均1572.62ms、P50 1147.56ms、P95 2466.42ms。最终28例完整处理耗时27751.33ms，不含 Maven/JVM 启动及报告写入。上下文与普通方向分开统计，前者预装8条带语言标注的观察，不包含入站翻译费用与耗时。普通回放保存的36行输入会再翻译这8条观察，不能与此28次预算混为一谈。

最终吃饭案例输出：`After you finish dinner, let's play together.`；日文、韩文和中文的另3例都通过第一人称／否定检查。治疗药水的四语目标词也按词表出现，先前中文“回复药水”用词已统一为“治疗药水”。日语中首轮出现的 `を2本必要です` 在复验中改为 `が2本必要です`。本次真实术语检查覆盖治疗药水、护盾、冷却时间3个概念，其他5个目前只完成本地词表匹配测试。

**固定检查通过不等于译文完全正确。** 开发复核仍发现中文“先不要攻击”译成韩文 `먼저 공격하지 마세요`，可能被理解为“不要先手攻击”，没有充分表达“暂时／尚不要”；日→中仍出现“两个治疗药水”，量词不够自然。当前检查没有覆盖这类否定范围与自然度问题，必须保留为后续独立双语复核和新测试集的改进项。此次未重新测量自动对象联合准确率、自动覆盖率或歧义强判率，不能用这些显式目标样例更新 C 阶段指标。

- [首轮报告（包含1例未通过）](verification/four-language-2026-12-12-initial.json)
- [最终报告（逐例请求、译文、检查与耗时）](verification/four-language-2026-12-12-final.json)
- [最终合法输入 JSONL](verification/four-language-2026-12-12-final-input.jsonl)／[最终实际输出 JSONL](verification/four-language-2026-12-12-final-output.jsonl)

最终 `.\mvnw.ps1 -q verify` 返回0，**141项默认测试全部通过**；打包后的8个 mock JSONL 冒烟场景也通过。新增覆盖内部请求序列化、快照／修订／频道隔离、完整选定消息与8条／6000字符预算、空白事实与超长提示不污染后续翻译、关闭词表、12方向词表匹配，以及原文哈希／版本回传。真实测试独立启用，默认构建不调用收费API。

完整检查期间另修复已有本地 HTTP 服务的拒绝路径：上传超过1MiB后立即关闭未读完的正文曾导致413响应体被连接重置。现在只对不超过上限加64KiB的请求最多排空500ms、使用8KiB缓冲，拒绝后的关闭另限250ms；更大的长度声明立即拒绝，不增加可接受请求大小。保留原测试并增加8次完整超限上传、只发100MB长度头、10次未完成上传的检查，均确认不入库且服务继续可用。此修复没有改变翻译工作流或协议字段。

本机曾尝试 `clean verify`，但旧 `target/tmpslxs_pu0` 目录访问被拒绝，未强行修改其权限或删除它；以上最终验证使用 `verify`，不是成功的 clean 构建。真实第二轮在已编译的新提示上独立执行 Failsafe 验证，之后再完成最终全量默认测试及打包；首次失败报告仍独立保留。

## OCR 输入准备与上下游接口（2026-12-12）

接口已具备：采集端提交 `chat.observed`（JSONL 文件／stdin 或本机 `POST /events`），Java 返回 `chat.translated`，显示端通过 `GET /translations` 读取。交互端另提交 `draft.requested`，直接获取 `draft.proposed`，再提交 `draft.result`。这些入口共用同一个 `Workflow`；OCR 图像处理、聊天块拆分、位置和玩家名提取仍属于采集端。

新增 `OcrInputProcessor` 版本 `1.0`，默认只处理 `source=ocr`。流程为：保存原始观察 → 整理有效文本并记录审计 → 翻译／语言检测 → 按原消息 ID、修订输出。入站翻译、术语匹配、回复对象判断及后续翻译上下文使用同一修订的有效文本；原始 `raw_text`、作者／频道提示、时间、置信度均不覆盖。仅上游提交新 `event_id` 和更高 `revision` 才能改变观察事实，整理本身不制造新修订，也不会改写旧 `context_cutoff` 快照。

| 输入情况 | 当前处理 |
| --- | --- |
| Unicode 可规范组合的字形、全角 ASCII | NFC；全角 ASCII 折为半角，不对整段使用 NFKC |
| CRLF／CR、Tab、水平 Unicode 空格 | 换行为 LF；逐行压缩和去除边缘空格，保留行数；已有 Unicode 分行符保留，不自动拼接断词或拆成多名玩家 |
| emoji 的连接符／变体、日语长音、否定词、数字、人名 | 不删除有效符号，不进行相似字猜改；`O/0`、`l/1`、`rn/m` 保持原字符 |
| 空白正文 | `chat.translated.status=failed`，`error.code=OCR_EMPTY_TEXT` |
| U+FFFD、非法 C0 控制字符、未配对代理项 | `OCR_UNREADABLE_TEXT`；C0 中允许 Tab、CR、LF。不将此规则概括为拒绝所有 Unicode 控制字符 |
| `ocr_confidence < 0.5` | 只附 `low_ocr_confidence` 警告；这是初始提示阈值，不是“准确率低于50%”，不单独拒绝可读文本 |
| `source=fixture` 或未发送草稿 | 原样处理；不整理草稿，原始 UTF-8 哈希和版本照常校验／回传 |

处理规则采用固定记录顺序：`unicode_nfc`、`line_endings_lf`、`fullwidth_ascii`、`horizontal_whitespace`。全角折叠后可能再次执行 NFC，以保证最终规范形式；规则数组不是逐次执行日志。通用格式整理仍可能不适合具有特殊空格／宽度语义的聊天，保留原文与开关便于复核和回退。

`chat.translated.payload.metadata.input_processing` 返回版本、整理状态、实际应用的规则、警告、原文／有效文本的 SHA-256；只在确有整理且文本可用时提供 `effective_text`。被拒绝时有效文本哈希为 null；未配对代理项无法编码成合法 UTF-8 时，原文哈希也为 null，不把替换字节冒称原文。全部审计由核心计算，不信任输入 metadata 中伪造的“修正文字”或“已确认”。`metadata` 仅供诊断，翻译是否成功仍以外层 payload 的 `status` 为准。

不可读观察仍保存，并计入原始观察窗口／版本，但不作为自动对象判断或翻译上下文的证据。显式选中保留快照内的不可用消息时返回 `draft.proposed.failed/INPUT_UNUSABLE`；对象已被窗口截断时仍返回 `TARGET_UNAVAILABLE`。用户只明确目标语言时可以继续翻译草稿。整理不会执行任何桌面操作，也不将草稿加入聊天历史。

配置：`OCR_INPUT_PROCESSING_ENABLED=false` 或 `--agent.ocr.enabled=false` 可关闭本层，同时不输出这份整理审计；默认开启。无需额外模型调用、网络请求或 Python Agent。对方误拼、同形字、掉字、错数字或丢失否定，**目前没有自动语义纠错器**；翻译模型接收到原文与可选的机械整理副本，也不能据此承诺语义恢复一定正确。

可运行的3条 OCR 样例（mock，无费用）：

```powershell
.\mvnw.ps1 -q verify
java -jar target/agent-java-0.1.0.jar --agent.model=mock --input=../contracts/v1/examples/ocr-input.jsonl --output=target/ocr-output.jsonl
```

[协议输入样例](../contracts/v1/examples/ocr-input.jsonl)／[输出结构样例](../contracts/v1/examples/ocr-output.jsonl)；[12条固定整理样例](src/test/resources/ocr-input-cases.json)。这些预期由开发时编写，尚无用户实际 OCR 数据，也未测量真实 OCR 字符错误率或语义恢复准确率。当前模型提示版本为 `contextual-1.2-ocr`；本轮没有新增收费 API 调用，上节 `contextual-1.1` 的12方向实测不能作为本版 OCR 语义质量的验证结果。

**空候选兼容性**　此前交互端误拒 `needs_selection.candidates=[]` 的问题已在 M0 修复。2026-12-16 的打包回归验证了 Java 与 Python 对空数组的处理，详见 [协议说明](../contracts/v1/README.md)。

本轮实际验证：`.\mvnw.ps1 -q verify` 返回0，**169项默认测试通过**；12条固定 OCR 整理样例符合预期，21行公共协议样例通过 Schema 和无损往返。打包 jar 的3条 OCR 输入回放得到1条正常译文、2条预期输入错误，均保留关联信息及核心审计；8个既有 mock jar 冒烟场景通过。真实本机 HTTP 测试覆盖 OCR 输入→审计输出→显示轮询、同事件重试及被拒绝的更高修订。没有新增 DeepSeek 收费调用，也没有将本地结果称为真实 OCR 识别率。[验证摘要](verification/ocr-input-2026-12-12-report.json)／[实际 mock 回放输出](verification/ocr-input-2026-12-12-output.jsonl)。

后续词级纠错建议先收集真实 OCR 原文与人工修订，以游戏词表提供候选；只对明确、可验证的少量改动自动采用，保护数字、否定和名字。上下文或模型提出的纠错必须记录改动和依据；歧义交给用户选择，不能仅凭模型自报 confidence 接受。评测至少跟踪正确文本误改率、可修复样例修复率、拒绝率和最终译意，避免通过“全部拒绝”提高表面正确率。

## 后续路线

1. **B（已完成）**：保留真实工作流和本地 HTTP 故障回归；以后模型或 SDK 升级时显式复验。
2. **C（已完成本轮实现与固定评测）**：继续进行独立人工标签复核，加入真实分布与全流水线评测、扩大保留集，再确定上线门槛；不将当前小样本100%当作普遍准确率。
3. **D**：本轮已实现确定的术语查询与翻译上下文选择。后续按实际需要增加只读白名单模型工具，如 `lookupTerm`、`readSnapshotContext`；限定会话、快照、长度、次数和参数。Python 不另建 Agent。
4. **E**：版本化 Skills 保存领域步骤、术语用法与例句；清单含版本和内容哈希，绑定到请求审计。聊天内容不能安装或更改 Skill。
5. **F**：SQLite/JDBC 保存事件、修订、结果和人工纠正；玩家语言偏好带来源与时效，摘要保存来源消息和版本。摘要不可覆盖原始事实；明确数据保留和清除策略。
6. **G**：只将适合外部复用的受限查询暴露为 MCP；内部仓储继续普通方法调用。所有复用接口保持会话隔离、授权范围和输入限额。

协议未明确的 null、候选、版本等表示已集中记录在 `contracts/v1/README.md` 的“首版解释记录”，没有改动约定字段名。后续调整先做跨模块兼容性审查。
