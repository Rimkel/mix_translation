# Mix 桌面管理器与三模块联调

## 开发环境

下列命令从仓库根目录运行。准备 Windows x64、CPython 3.13 x64、JDK 21（含 jlink）、7-Zip 和 .NET Framework 4.x C# 编译器。桌面管理器和 OCR 使用不同版本的 Qt，请分别创建虚拟环境。翻译和 OCR 的日常使用只需[下载完整包](https://github.com/Rimkel/mix_translation/releases/latest)。

```powershell
py -3.13 -m venv interaction/.venv
.\interaction\.venv\Scripts\python.exe -m pip install -e "./interaction[windows,test]"
.\interaction\.venv\Scripts\python.exe -m pip install jsonschema rfc3339-validator
py -3.13 -m venv capture/.venv
.\capture\.venv\Scripts\python.exe -m pip install -r capture/requirements-live-lock.txt
.\capture\.venv\Scripts\python.exe -B -X utf8 capture/run.py prepare-models --ocr-languages base,ko
```

仅构建快译版时可跳过 `capture` 环境。初次构建需要联网准备 Maven、[原生依赖](../interaction/README.md)及[识别模型](../capture/README.md)。原生安装器和四个 ONNX 模型有独立的 SHA-256 校验。

## 验证

```powershell
.\agent-java\mvnw.ps1 -q clean verify
.\agent-java\mvnw.ps1 -q '-Dscheduler.benchmark=true' '-Dtest=SchedulingBenchmarkTest' test
.\interaction\native_ime.ps1 Build
.\interaction\.venv\Scripts\python.exe -B -X utf8 contracts/v1/validate_examples.py
.\interaction\.venv\Scripts\python.exe -B -X utf8 agent-java/scripts/smoke_quick.py
$env:QT_QPA_PLATFORM = 'offscreen'
.\interaction\.venv\Scripts\python.exe -B -X utf8 -m pytest -q
$env:PYTHONPATH = Join-Path (Get-Location) 'capture/src'
$env:CAPTURE_REAL_OCR = '1'
.\capture\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s capture/tests -q
```

建议在单独的 PowerShell 窗口完成测试，结束后关闭该窗口，避免离屏模式影响其他 Qt 应用。Java 调度基准使用固定模拟延迟，不代表 DeepSeek 的线上耗时。`Build` 只准备本地原生组件，不注册系统输入法。详见[测试结果与范围](verification/desktop/README.md)。

## 构建与发布

[VERSION](../VERSION) 只管理桌面产品版本，各子模块使用自己的依赖与构建版本。准备完整发布时，先完成上面的验证，再执行以下命令。

```powershell
.\interaction\.venv\Scripts\python.exe -B -X utf8 -m integration.release
```

构建器在临时目录组装完整安装包，按文件清单打包并回读每一个 ZIP 条目。成功后在 `release/` 生成 `MixDesktop-<版本>-win-x64.zip` 和 `.zip.sha256`，已有同名文件时停止。调试重建可以指定 `--output-dir release/recheck`。发布时把这两个文件附到指向已验收提交的 GitHub Release，标签为 `v<版本>`。不要提交虚拟环境、原生缓存或 `integration/runs/`。

日常开发也可以只生成展开目录。每条命令应指定尚未创建的路径。

```powershell
.\interaction\.venv\Scripts\python.exe -B -X utf8 -m integration.bundle --output release/MixQuick
.\interaction\.venv\Scripts\python.exe -B -X utf8 -m integration.bundle --ocr --output release/MixDesktop
```

`integration.bundle` 组装桌面、翻译服务及原生输入法，`integration.ocr_bundle` 补充识别依赖和模型。两个解释器共用 `integration.runtime_files` 的模块选择与 wheel 文件校验。构建时离屏加载控件、检查 Java 服务健康状态，OCR 版会初始化识别器。DXcam 导入会创建 Direct3D 设备，实机显卡检查单独进行。

### 解压后验收

以下命令将完整包解压到新的测试路径，检查本地文件、冷启动、固定图片识别和显示器枚举。测试不会修改系统输入法注册，也不会发起在线翻译或采集屏幕。请在可交互桌面运行最后一项。

```powershell
$v = (Get-Content VERSION -Raw).Trim()
Expand-Archive -LiteralPath "release/MixDesktop-$v-win-x64.zip" -DestinationPath release/verify
$kit = "release/verify/MixDesktop-$v"
& "$kit/desktop/runtime/python.exe" -I -B -X utf8 "$kit/setup.py" verify
.\interaction\.venv\Scripts\python.exe -B -X utf8 integration/smoke_desktop.py $kit
& "$kit/desktop/ocr/python.exe" -I -B -X utf8 "$kit/desktop/capture/run.py" image capture/samples/frame_001.png --ocr-mode balanced --ocr-languages base,ko
& "$kit/desktop/ocr/python.exe" -I -B -X utf8 "$kit/desktop/capture/run.py" outputs
```

`smoke_desktop.py` 使用临时用户目录，只有加上 `--real-api` 才会把固定样例“晚安”发送给 DeepSeek。安装包的四个维护入口见[安装说明](../docs/INSTALL.txt)。请从文件资源管理器运行安装器，某些 MSIX 终端可能重定向 AppData。

## 运行边界

- manager.py 由登录项或输入法按需唤起。Qt 托盘和全局键留在 64 位管理器，选择器和识别进程只在智能会话需要时启动。每次登录用专用共享页和限登录 SID 的命名管道。管道只传动作和状态。原有的五字段 Java 绑定继续使用共享内存、租约和摘要确认。
- 原生插件经回环 HTTP 向当前 Java 实例提交草稿。快译专用 quick- 实例会话不导入事件。smart- 会话按确认选区重建，插件核对前台 HWND 和 PID。服务闲置 180 秒回收，智能会话、在途与预览期间保持运行。退出桌面管理器会清理自己启动的进程。
- 桌面版桥使用无正文模式。开发脚本为了回放仍写入本次 `integration/runs` 目录，可能包含选区、OCR 原文、译文和测试草稿。调试结束后可删除此次运行目录。不要上传原始记录或密钥。

以下为保留的旧脚本和开发回放路径。若需 `--native-ime` 请先退出桌面管理器，避免两个启动器同时发布会话。

## 数据流与边界

```text
手动框选的屏幕区域 → capture/run.py → OCR 事件 JSONL
          ↓ 原始事件先写本地日志，按顺序提交，每批 1 至 3 条
Java POST /events 或 /events/batch ── 同一会话上下文
          ↓ chat.translated           ↑ draft.requested / draft.result
Java GET /translations                ↓ draft.proposed
          ↓ 游标轮询                 interaction 的 HTTP 客户端
透明悬浮窗显示                        本地焦点/版本/哈希检查 → 回填
```

`capture_bridge.py` 负责传输、落盘和背压。Java 按序固定上下文，使用独立的公屏与草稿工作线程执行 Spring AI 工作流。公屏译文通道只接受 `chat.translated`，不能修改输入框。草稿提案仍经过原有的版本、焦点、输入活动、哈希、单行检查，且不自动发送 Enter。

五种业务事件沿用 `contracts/v1`，不改变字段。HTTP 的健康状态、显示游标与进程实例编号属于传输信息。

## 启动方式

所有命令都在仓库根目录执行。实时翻译使用已有的 Python 虚拟环境和 Java 21。修改 Java 时执行 `agent-java\mvnw.ps1 -q verify`。

### 1. 独立聊天模拟器

```powershell
.\start.ps1
```

也可以直接双击 `capture/dist/ChatSimulator/ChatSimulator.exe`。默认入口和 `--source simulator` 仅打开本地播放器。模拟器不会启动 Java、采集、悬浮窗、翻译或输入法会话。原有的翻译参数只对独立的翻译会话有效。

点击 **播放**，在画面左侧居中的公屏下方输入文字，按 **Enter** 发送。自己的消息会作为普通公屏消息上滚。暂未发送的文字只显示在输入框中。详见 [模拟器说明](../capture/README-simulator.md)。

测试真实翻译时，先调整窗口位置和尺寸，然后在另一个 PowerShell 窗口单独启动下方的实时模式。手动框选聊天历史区时避开输入框和发送按钮。发送后，自己的回复同样可能被外部 OCR 识别。测试完成后请单独关闭实时翻译服务。

离屏检查可运行 `.\capture\.venv\Scripts\python.exe integration/smoke_simulator.py`。它使用 Qt 按键和输入法事件验证独立播放器、消息位置和本地发送，输出 `preview.png` 和 `report.json`。

仅使用历史固定识别框检查采集桥和服务，不打开窗口。旧输入测试宿主仅在显式传入 `--ui host` 时启用。

```powershell
.\start.ps1 --ui none
```

### 2. 真实 OCR 与 DeepSeek

进程环境已设置 `DEEPSEEK_API_KEY` 后，运行：

```powershell
.\start.ps1 --source live --model deepseek --native-ime --ocr-languages "base,ko" --timings
```

先框选屏幕聊天区域，随后启动服务、实时 OCR、悬浮窗和控制栏。用“恢复悬浮窗”找回窗口。这个模式会把识别文字发送到 DeepSeek。密钥仅从环境读取，不写入运行配置。`DEEPSEEK_MODEL` 可覆盖已有默认模型。母语默认 `zh-CN`，可用 `--native-language ja` 等修改。

上述命令会把当前 Java 会话提供给 [原生 Mix 输入法](../interaction/README.md)。切换到 Mix，按 Ctrl+F7 开启暂存。选词后按一次 Ctrl+F8，等待自动显示玩家名、语言和译文。确认后按 Ctrl+F10 上屏，手动按 Enter 发送。只看公屏译文时可省略 `--native-ime`。普通拼音不提交草稿。

启动器通过 Windows 登录会话内的共享内存发布会话，保留带租约的 JSON 供旧版兼容。启动时会核对已安装后台读取的实例、会话、端口、母语和模型。状态记录在 `run.json` 的 `native_ime_status` 中。控制栏单独显示输入法连接状态。若提示需更新，请先切换到其他输入法，再从项目根目录执行 `.\interaction\native_ime.ps1 Update`。握手失败时仍可使用公屏译文。

实时选区绑定该次运行的目标窗口。遮挡或最小化会暂停识别，窗口重新可见后继续。重新启动目标程序或改变聊天框位置后需要重新框选。模拟器的“我”默认跳过回译，实际游戏中可通过 `MIX_SELF_AUTHORS` 设置本人昵称。跳过回译时仍有 OCR 观察记录，单条接口返回 204，批量接口对应位置为 null。

已有选区可以复用：

```powershell
.\start.ps1 --source live --model deepseek --region .\capture\diagnostics\c\verified-region.json
```

上面选区文件仅是已有路径示例；显示器、分辨率或聊天位置变化后应重新框选。交互端根据选区中的显示器名称和物理尺寸换算 Qt 坐标，将悬浮窗排除在采集区之外；无法可靠映射时隐藏悬浮窗并提示。

### 实时识别与卡顿排查

默认每秒抓取 2 次，实时采集会自动选用 `balanced`。回放或低于 1 fps 的实时采集默认用 `full`。项目默认只启用中英日基础模型。下面的命令额外添加韩语，按需再加俄语，使用 `base,ko,ru`。每多启用一个识别器，都需要处理整批文字行。

```powershell
.\start.ps1 --source live --model deepseek --ocr-languages "base,ko" --timings
```

在框选快照上按住鼠标左键拖选聊天历史，按 Enter 确认。只包含公共聊天文字，避免框入输入光标、动画表情和悬浮窗。测试小字时，在同一选区加 `--ocr-mode full` 对照。

统一启动器默认 `--chat-parallelism 3`，同时控制每批公屏条数和 Java 公屏工作线程数。采集桥取出首条后最多等 12 毫秒凑批，满批立即提交。只有一条时使用原单条接口。每条可翻译的新消息仍单独调用模型，遇到 API 限流可调到 2 或 1。设为 1 时公屏逐条提交，跳过凑批等待。草稿始终独立调度。

`--timings` 会在本次运行目录新增 `ocr-metrics.jsonl` 和 `bridge-timings.jsonl`，正常停止后生成 `latency-summary.json`。前者可能包含选区、图片路径及评测信息。分段汇总只显示统计值和说明。历史运行可用以下命令重算，将路径换成本次运行目录。

```powershell
.\interaction\.venv\Scripts\python.exe -m integration.analyze_latency .\integration\runs\20261101-151952-9f86cbf4
```

重点看 `ocr_timings.warm_ocr_ms`、`bridge_timings.queue_wait_ms`、`bridge_timings.post_ms`。三项分别统计热运行模型耗时、等待提交的时间、请求至响应校验完成的时间。只有开启计时后才有这些分项。实时运行的 `capture_to_translated.p95_s` 截止 Java 创建译文，包含失败回执，未计悬浮窗绘制。录制回放的采集时间可能比本次运行早很多，因此自动略去依赖采集时间的两项。完整分析见 [OCR 实测记录](../capture/diagnostics/realtime/REVIEW.md)。

`bridge_timings.events_by_batch_size` 统计各批大小对应的消息数。值 `{"1":0,"2":2,"3":6}` 表示一批两条和两批三条，共 8 条消息。排队时间包括凑批等待，同批事件共享一次 POST 耗时。创建译文后还可能等待更早的译文按序发布。

已有图片序列也能导入：

```powershell
.\start.ps1 --source replay --manifest .\capture\samples\manifest.json --model deepseek
```

真实聊天文字通常不在 mock 小词典中。选择 mock 后出现 `MODEL_ERROR` 可能是词典不支持，并不表示通信失败；真实文本使用 DeepSeek。

### 3. 外部输入框

先获取并明确选择目标窗口 HWND，再启动，例如将 `123456` 替换为真实句柄：

```powershell
.\start.ps1 --source live --model deepseek --ui external --target-hwnd 123456
```

在目标输入框按 `Ctrl+Alt+F6` 验证 UIA 控件，然后用 `Ctrl+Alt+F8` 翻译、`Ctrl+Alt+F9` 恢复。只有原交互模块能验证的编辑控件才能自动回填；这次接通通信不等于所有游戏已兼容。控件不提供可用 UIA、输入法状态不明或窗口发生变化时仍会拒绝自动写入。`--english-non-ime` 沿用交互模块已有的显式非输入法选项，按实际环境选择。

原外部适配器仍限制受支持的记事本应用族，默认只允许系统目录的 `notepad.exe`。商店版记事本等需要追加 `--allow-exe "完整的已验证可执行文件路径"`（可重复）；该参数不会解除应用族或控件验证。游戏输入适配需要另行开发，当前可先用宿主验证三模块通信。

## 独立接入与端点

独立启动 Java：

```powershell
java -jar .\agent-java\target\agent-java-0.1.0.jar --serve --port=8765
```

| 端点 | 用途 |
| --- | --- |
| `GET /health` | 返回 `status`、`schema_version`、`instance_id` |
| `POST /events` | 单个 v1 JSON 事件；成功返回一个译文/提案 JSON，无输出时 204 |
| `POST /events/batch` | `{"events":[...]}`，限同一会话 1 至 3 条观察。返回 `{"results":[...]}`，按位置对应，空项为 `null` |
| `GET /translations?session_id=...&after=0` | 返回 `{events,cursor,instance_id}`；只含指定会话的公屏译文 |

后续查询带上前次 `cursor` 与 `instance_id`。游标过期或服务重启返回 409；交互端明确提示后重新读取保留的消息。HTTP 不开放 CORS，只绑定 IPv4 回环地址。它是本机单用户服务，没有远程用户鉴权，不应代理到公网。

独立运行采集桥时默认逐条提交。下方示例为本地新版 Java 开启每批最多 3 条的传输。

```powershell
.\interaction\.venv\Scripts\python.exe -m integration.capture_bridge --backend-url http://127.0.0.1:8765/events --batch-size 3 --session-id demo-001 --journal .\integration\runs\manual\observed.jsonl --capture-python .\capture\.venv\Scripts\python.exe --capture-args .\capture\run.py fixture .\integration\fixtures\demo-boxes.jsonl --session-id demo-001
```

如果单独调试旧版受控窗口，可以手动连接已有的 Java 服务。

```powershell
.\interaction\run.ps1 --backend-url http://127.0.0.1:8765/events --translations-url http://127.0.0.1:8765/translations --session demo-001 --timeout 45 --network-timeout 40
```

所有生产者和消费者必须使用同一个 `session_id`。独立 Java 命令保留原始模型超时；统一启动器主动设置每个模型步骤 10 秒、只尝试一次，草稿 HTTP 等待 40 秒、本地保护截止 45 秒。模型或排队超时只会保留原文并报告失败，不延长旧请求的写入权限。

## 日志、恢复与停止

每次统一启动生成 `integration/runs/<时间-编号>/`：

- `run.json`、`java-ready.json`：会话、服务地址、模型模式和进程身份，不含密钥。
- `observed.jsonl`：上传前 fsync 保存的原始观察事件。
- `translated.jsonl`：采集 POST 返回的译文或失败事件。
- `interaction-events.jsonl`：草稿请求及本地实际操作结果。
- `capture-summary.json`、Java 日志：传输计数和诊断。

这些事件文件包含聊天原文和草稿，保留在本地运行目录。目录已加入 integration 的 Git 忽略配置。

桥的队列有界，按序上传，每次等待一批。队列满时向采集端施加背压。网络错误或 Java 过载返回 503 时，桥停止并保留已记录消息。`pending` 是日志中未得到成功确认的条数，网络断开时其中一些可能已经到达 Java。恢复时使用原会话和事件 ID 显式重放，并选择新的日志输出路径。

```powershell
.\interaction\.venv\Scripts\python.exe -m integration.capture_bridge --backend-url http://127.0.0.1:8765/events --session-id demo-001 --input .\integration\runs\manual\observed.jsonl --journal .\integration\runs\recovery\observed.jsonl
```

Java 缓存最近 2048 个 HTTP 结果，同进程内重复事件复用结果。超出缓存的已见事件可能只返回 204 或批内 `null`。每个会话保留最近 512 条公屏显示记录，最多缓存 128 个会话的显示记录。核心上下文按修订存储，历史和去重索引仍随进程运行增长。重启后需要重新导入聊天日志。

同一会话按顺序发布译文，先到的慢消息会拖延后面的显示，通信桥也要等最慢的一条完成才提交下一批。快捷键草稿可独立处理。目标语言还在检测时，自动回复可能要求手动选择。见 [翻译调度实测](../agent-java/verification/SCHEDULER.md)。

## 验证

```powershell
.\agent-java\mvnw.ps1 -q verify
.\interaction\.venv\Scripts\python.exe -m pytest interaction\tests integration\tests -q -p no:cacheprovider
.\interaction\.venv\Scripts\python.exe integration\smoke.py
.\interaction\.venv\Scripts\python.exe integration\smoke.py --real-ocr
```

最后一项使用 Pillow 生成英文/日文文字图片，调用真实 RapidOCR，再经实际 Java HTTP、Python HTTP 客户端、Qt 草稿框与悬浮窗走完整流程。检查公屏只显示、重试不重复发布、回复对象选择、受保护回填、原文恢复、歧义选择、迟到响应拒绝与零发送。测试 UI 为 Qt offscreen，仅在测试中绕过系统前台窗口判断；不把它表述为真实游戏或原生热键验证。

2026-11-01：Java 构建通过 101 项测试，Python 交互与通信桥联合回归通过 289 项测试。固定识别框与真实 OCR 两种跨进程验证均通过 6 组检查，统一启动器的无界面启动与退出也通过。报告在对应 `integration/runs/smoke-*/report.json`。真实 DeepSeek 沿用原有适配器，本轮新增通信测试未调用收费 API。

## 悬浮窗不可见的排查

模拟器本身没有悬浮窗。若单独启动了实时采集，点击控制栏的“恢复悬浮窗”。若采集区占满屏幕或无法确认显示器位置，请缩小选区或重新框选。

2026-11-01 修复了一处真实桌面问题：DXcam 使用 `\\.\DISPLAY1` 作为设备名，而 Qt 可能报告显示器型号，例如 `G27M7Pro`。直接比较两者会误把整块屏幕设为排除区域。现通过 Windows 显示设备身份、位置和缩放后的尺寸进行唯一匹配；不靠分辨率猜测同尺寸的多块屏幕。更新后重启交互窗口即可，原选区在显示配置未改变时可以复用。
