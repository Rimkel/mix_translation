# 对话内容获取模块

## Mix 智能会话

普通拼音和快捷翻译不加载识别组件。启动 Mix 管理器后，可从托盘开启智能会话，也可按默认 **Ctrl+Alt+O**。首次开启会说明屏幕快照和模型处理范围。确认后，在当前屏幕快照上拖选同一个窗口内完整的聊天记录，避开输入框、头像和其他隐私内容。按 Enter 确认选区后才开始持续识别，按 Esc 取消。框选快照只保留在进程内存里。

- 默认每秒最多抓取 2 次，使用 balanced 模式和中英日基础识别。设置中的本人昵称和韩语识别选项在下次确认选区时生效。识别出的本人前缀会被过滤，漏识别或误识别仍可能导致回译。
- 遮挡或最小化时暂停，恢复可见后继续。目标窗口关闭后请按默认 **Ctrl+Alt+R** 重新框选。重选前暂停原采集，取消重选会恢复原会话，确认新选区则创建独立会话。窗口内部广告、动画或部分透明浮层仍可能进入选区。
- 默认 **Ctrl+Alt+H** 隐藏或找回悬浮窗，隐藏期间仍会采集。再次按 **Ctrl+Alt+O** 或点击控制栏的“停止智能会话”结束采集。停止后仍可快译，管理器重启不会自动采集。
- 使用 DeepSeek 时，选区识别文字和主动提交的草稿会发给模型。桌面管理器用私有管道传递选区和识别事件，默认不写截图、选区文件、聊天正文或译文日志。已有开发脚本仍会把联调记录写入 `integration/runs`，可能包含正文、选区和草稿。调试后可清理对应的运行目录。

### 构建可选识别组件

在仓库根目录准备 64 位 Python 3.13、基础桌面构建依赖和识别环境。基础快译包不要求安装识别组件。打包前联网准备韩语模型，随后使用本地校验后的模型构建。

```powershell
py -3.13 -m venv capture/.venv
.\capture\.venv\Scripts\python.exe -m pip install -r capture/requirements-live-lock.txt
.\capture\.venv\Scripts\python.exe -B capture/run.py prepare-models --ocr-languages base,ko
.\interaction\.venv\Scripts\python.exe -B -m integration.bundle --ocr
```

默认输出到 `release/MixDesktop`。包中的 `desktop/ocr/python.exe` 运行 `desktop/capture/run.py`，包含独立解释器、锁定的 OCR 依赖和 4 份校验 SHA-256 的模型。构建会离屏验证 Qt 和基础、韩语识别器能否加载，不抓取桌面。可在没有开发环境的目录用样例图测试构建产物。

```powershell
.\release\MixDesktop\desktop\ocr\python.exe -I -B .\release\MixDesktop\desktop\capture\run.py image .\capture\samples\frame_001.png --ocr-mode balanced --ocr-languages base,ko
```

## 实时 OCR 模式

正常速度的 `live` 默认用 `balanced`。它限制检测长边、按行识别、复用像素完全相同的选区，并对部分低分短片段再读一次。图像、回放和裸 `CaptureConfig()` 默认用 `full`。指定 `--ocr-mode full` 可对照原检测和逐帧推理设置，布局和跟踪修复对两种模式都生效。数据和已知误读见 [评审与基准](diagnostics/realtime/REVIEW.md)。

```powershell
& .\capture\.venv\Scripts\python.exe capture/tools/benchmark_ocr.py --scenario scroll-video --mode full balanced
```

## 功能与版本记录

本版本完成 A：本地图片/有序截图回放 → **真实 CPU OCR** → 消息边界 → UTF-8 JSONL；并完成 B 的有界连续帧跟踪：滚动对齐、短期遮挡恢复、重复消息区分、低分退化保留与修正事件。全部文件位于 `capture/`；不调用大模型、不翻译、不推断回复对象或玩家身份、不操作聊天输入框、不实现悬浮窗。

已加入 C 的显示器快照框选、选区保存、DXcam 实时采集。D 提供变化检测、周期复检、最小识别间隔和单槽最新待处理帧。实时默认启用 D，独立回放默认仍逐帧识别，可显式启用采样比较。公共事件协议未变。

项目根目录运行 `.\start.ps1` 或双击 `dist/ChatSimulator/ChatSimulator.exe` 可打开独立聊天模拟器。左侧居中显示公屏，按 Enter 将自己的消息追加到公屏。模拟器不内置 OCR 或翻译。要测试实时翻译，请另开 `--source live` 并手动框选，详见 [模拟器说明](README-simulator.md)。

v0.7 修复实际手动采集中的滚动重复、无缩进换行和跨模型残缺候选误选。该版 **267 项测试通过**。原 39 帧真实 OCR 轨迹重处理由 46 条降为 21 条（20 句聊天与 1 条原始非聊天画面文字）；另对 20 张视频抽帧实际运行 CPU OCR，得到 20 个消息 ID、两个独立 OK、一个完整长句。详见 [滚动修复验证](diagnostics/scroll-fix/VALIDATION.md)。直接重新使用原采集命令即可生效，测试播放器无需替换。

v0.8 增加正式的内存 SDK 与直接 HTTP 投递：下游翻译/大模型适配器可直接收到完整事件，无需读取结果文件。接入、停止、失败接管和调用示例见 [实时接口调用说明](API.md)。当前 **305 项测试通过**，包含真实 CPU OCR。真实 capture→Java HTTP 联调已使用显式 mock 验证 8 条事件、两个独立 OK 和同一消息的 revision 更新；这验证接口传递，不代表翻译质量，详见 [接口验证记录](diagnostics/api/VALIDATION.md)。

## 接入翻译模块

Java 服务先启动其 `/events` 接口后，在项目根目录运行：

```powershell
& capture/.venv/Scripts/python.exe capture/run.py live `
  --region capture/config/region.json --ocr-languages base,ko,ru `
  --post-url http://127.0.0.1:8765/events
```

此模式默认直接投递，不创建结果文件。识别/采集命令的 `--output`、`--metrics`、`--trace`、`--save-frames` 仅在显式指定时启用，供测试和诊断使用；下文写入识别结果、指标、轨迹或截图的用法属于测试/录制示例。选区配置和 OCR 模型缓存是启动输入，下游不用读取它们。

Python 宿主可调用 `CaptureSession.process_frame()` 取得内存中的 `FrameResult.events`，或调用 `run_live(region, on_event)` 逐事件回调。其他语言也可直接消费子进程 stdout 的匿名管道：不传 `--post-url` 和 `--output` 时，默认逐事件输出并 flush UTF-8 JSONL，日志写 stderr。接入方取 `payload.raw_text` 作为文本，并保留完整事件的 ID/revision 以管理上下文；具体代码见 [API.md](API.md)。

HTTP 使用有界 FIFO 和独立发送线程。队列满时等待下游，不覆盖已识别消息；超时/错误保留原 ID 的未确认事件并明确失败，调用方需接管，不能忽略退出码和错误流。内存队列不提供进程崩溃后的持久恢复。

## 环境与安装

本机实际验证：Windows 11 x64、CPython **3.13.2**、RapidOCR **3.10.0**、ONNX Runtime **1.31.1 CPU**、NumPy **2.5.4**、OpenCV headless **5.0.0.93**、Pillow **13.0.0**。`pip check` 通过。当前锁定依赖要求 Python 3.12～3.13；只实测 3.13.2，不声称其他版本已验证。Pillow 用于重新生成样例，正常识别不需要自行调用它。

在 `E:\mix_translation` 的 PowerShell 运行（已提供本次验证用的 `capture/.venv`）：

```powershell
py -3.13 -m venv capture/.venv
& capture/.venv/Scripts/python.exe -m pip install -r capture/requirements-lock.txt
& capture/.venv/Scripts/python.exe capture/run.py doctor
```

新机器安装需要能访问 PyPI；不要把本机虚拟环境复制到其他机器。`requirements-lock.txt` 固定本次成功安装的全部运行依赖；不包含字体或 GPU 包。也可安装包和命令入口：

```powershell
& capture/.venv/Scripts/python.exe -m pip install -e "./capture[samples]"
& capture/.venv/Scripts/chat-capture.exe --help
```

无需 editable 安装即可使用下列 `run.py` 命令。基础中英日模型包含在本次 RapidOCR wheel 中，默认在虚拟环境的 `rapidocr/models/`；韩语和俄语需额外下载识别模型。`--model-dir` 可指定其他缓存，但空缓存可能触发联网下载。首次推理会加载模型，计入第一帧 OCR 耗时。CPU 线程设为 2，未启用 CUDA/DirectML。

兼容性选择依据：[RapidOCR 官方安装说明](https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/install/)推荐 `rapidocr`，旧的 `rapidocr_onnxruntime` 系列正在退役；[ONNX Runtime 官方 Python 文档](https://onnxruntime.ai/docs/get-started/with-python)提供 Windows CPU 后端。使用 headless OpenCV 避免与未来 PySide6 界面争用 Qt；不要同时安装两种 OpenCV 包。

实时依赖已实测：**DXcam 0.3.0、PySide6/Essentials 6.12.0、comtypes 1.4.17、shiboken6 6.12.0**，Python 3.13.2。本机真实桌面为 3840×2160、175% 缩放，已完成实际鼠标框选、选区保存、真实 DXGI 采集和 OCR。DXcam 的接口依据[官方说明](https://github.com/ra1nty/DXcam)，坐标处理参考 [Qt 高 DPI 文档](https://doc.qt.io/qtforpython-6/overviews/qtdoc-highdpi.html)。多屏、旋转和其他 DPI 尚未实机验证。

## 韩语、俄语与混合聊天

`image`、`replay`、`live` 均接受 `--ocr-languages`，用逗号分隔：

| 参数值 | 识别模型 |
| --- | --- |
| `base`（默认） | PP-OCRv6 small，中英日、繁体中文及其支持的拉丁文字语言 |
| `ko` | PP-OCRv5 mobile Korean，韩语识别 |
| `ru` | PP-OCRv5 mobile Cyrillic，含俄语的西里尔文字识别 |
| `base,ko,ru` | 在同一画面中启用上述三个识别模型 |

显式选择 `ko` / `ru` 会只运行对应识别器；共享的文字检测和方向分类仍使用基础模型。要同时保留中英日能力请包含 `base`。`ru` 是本模块的选项，内部映射为 RapidOCR 的 `cyrillic`，不是把玩家标为俄语用户。模型路由依据 [RapidOCR 官方模型表](https://rapidai.github.io/RapidOCRDocs/main/model_list/)，依赖版本未变。

先准备模型，再运行图片或回放；这些命令不访问桌面：

```powershell
# 下载缺少的文件并逐个核对官方 SHA256；stdout 为单个 JSON 报告，日志为 stderr
& capture/.venv/Scripts/python.exe capture/run.py prepare-models --ocr-languages base,ko,ru

# 真实 CPU OCR 三帧：中英日韩俄、重复 OK、滚动及韩语多行
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/multilingual/manifest.json `
  --ocr-languages base,ko,ru --output capture/output/multilingual.jsonl `
  --metrics capture/output/multilingual.metrics.jsonl --trace capture/output/multilingual.trace.jsonl
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/multilingual.jsonl `
  --expected capture/samples/multilingual/manifest.json --trace capture/output/multilingual.trace.jsonl

# 已有选区时启用五种语言聊天采集；Ctrl+C 停止
& capture/.venv/Scripts/python.exe capture/run.py live --region capture/config/region.json `
  --ocr-languages base,ko,ru --output capture/output/live-multilingual.jsonl
```

默认使用 wheel 的模型缓存，也可在上述准备和识别命令中同时指定 `--model-dir capture/models`。准备命令会下载该目录缺少的全部共享/选中模型；模型就绪后可以断网识别。下载失败会报告模型、路径和原因，保留输入与部分产物，不会静默退回不支持韩俄的模型。新机器仍需运行准备命令。本次模型来源、文件大小和 SHA256 见 [模型下载诊断](diagnostics/multilingual/model-download.json)。

多模型模式只检测和分类一次，然后将同一批文字行裁剪交给选中的识别器。按文字系统和分数选择整行候选，分数完全相等时偏向基础模型，并对整段视觉同形的 `OK` / `ОК` 等作保守保护。基础结果为空或未启用时，优先考虑距最高分不超过 0.05 且包含该专用文字系统的候选，避免将 `привет` 换成另一个识别器的 `npnBeT`。分差属于启发式参数。原始框保留低分结果，balanced 对部分短片段延后确认。`payload.metadata.lines[].boxes[].ocr` 与 trace 保存候选原文、分数、选中 profile 和选择依据。该信息只用于识别诊断。metrics 另记识别器、检测、分类耗时与总 `ocr_ms`。

跨模型分数没有校准，选择仍是启发式；一句中同时包含中日韩俄文字、复杂跨语言昵称可能没有任何模型能完整读出，当前选择整行，不拼接各模型猜测。俄语短词和西里尔/拉丁同形字仍会混淆，独立 `Я`、`Нет` 的样例尚未识别正确，不能据长句测试声称短回复全覆盖。多模型会增加 CPU 时延和内存，默认仍用 `base`；变化检测/采样策略继续适用。样例及真实结果见 [样例说明](samples/multilingual/README.md) 与 [验证记录](diagnostics/multilingual/VALIDATION.md)。

## 实时框选与采集（Windows 10/11）

安装实时可选依赖（图像回放仍可仅安装基础依赖）：

```powershell
& capture/.venv/Scripts/python.exe -m pip install -r capture/requirements-live-lock.txt
# 或：python -m pip install -e "./capture[live]"

# 查看设备/显示器编号及实际像素尺寸
& capture/.venv/Scripts/python.exe capture/run.py outputs

# 打开当前输出的快照，鼠标拖动框选；回车/按钮确认，Esc 取消
& capture/.venv/Scripts/python.exe capture/run.py select-region --output capture/config/region.json

# 用保存的区域连续采集；Ctrl+C 完成当前帧导出后停止
& capture/.venv/Scripts/python.exe capture/run.py live --region capture/config/region.json `
  --output capture/output/live.jsonl --metrics capture/output/live.metrics.jsonl `
  --trace capture/output/live.trace.jsonl --fps 2

# 有限时长并存档采集帧，便于再次识别；存档目录必须尚不存在
& capture/.venv/Scripts/python.exe capture/run.py live --region capture/config/region.json `
  --duration 30 --max-frames 50 --fps 2 --output capture/output/live-short.jsonl `
  --save-frames capture/output/live-frames
& capture/.venv/Scripts/python.exe capture/run.py replay capture/output/live-frames/manifest.json `
  --output capture/output/live-replayed.jsonl
```

选择其他显示器用 `select-region --device-idx 0 --output-idx 1`。框选在**刚获取的整屏快照**上进行；这是一次性选区界面，不是持续覆盖聊天的悬浮窗。图像随窗口等比缩放，反向拖动、留白区域和调整窗口大小都按实际图像比例换算，避免把 Qt 逻辑坐标直接当物理坐标。界面关闭后才运行 `live`，因此不会把框选界面录入聊天。

配置是本模块私有 JSON：`config_version=1`、`coordinate_space=output_pixels`，含设备/输出编号、输出名/尺寸、区域 `left/top/width/height` 和带时区创建时间。坐标相对单个显示器输出，不是整个桌面坐标；不支持跨屏选区。显示器断开、尺寸/旋转或可用输出名变化时会失败并要求重新选择。默认不覆盖配置，明确加 `--overwrite` 才替换；取消不写文件。保存通过同目录原子提交，默认无覆盖提交要求文件系统支持硬链接（本机 NTFS 已验证）。旧版手写图片裁剪 JSON 仍用于 `image/replay --region`，不能当作 `live` 的屏幕配置。

**遮挡时自动暂停。** `select-region` 在框选器出现前记录可见的顶层窗口，选区须完全位于一个窗口内。v1 选区新增本地字段 `target_window`，保存句柄与进程号，不写入 OCR 事件和帧存档。旧 v1 配置仍能使用，启动 `live` 时需先露出聊天区，程序会绑定当时覆盖整个选区的窗口。目标程序重启或聊天区域移动后请重新框选。

实时采集在每次抓帧前后检查遮挡。其他窗口盖住选区、目标最小化或消失时，stderr 输出 `capture paused`，暂停采集并清除像素缓存。目标重新可见后，程序等待桌面重绘，用新帧恢复采集并输出 `capture resumed`。暂停期间不会保存遮挡画面，也不计入无帧超时。原有消息继续按位置和文本匹配，避免长时间暂停后把整屏历史重新发送。可在结束汇总 `live.visibility` 中查看暂停次数 `interruptions`、遮挡轮询次数 `paused_polls` 和恢复次数 `resumes`。

`live` 默认使用 `--sampling adaptive`。独立采集线程使用同步 DXcam `grab(new_frame_only=True)`，静止时仅复用通过可见性检查的最近帧。尚未识别的待处理槽最多保存一帧，OCR、跟踪和导出在主线程执行。不开启 DXcam 自带环形缓冲。`--fps` 控制抓取目标频率，实际频率受抓取和可选截图写盘成本限制。`--duration` 和 `--max-frames` 的 0 均表示不限。adaptive 的帧数上限计**成功采集帧**，自然到限后处理最后一个最新待处理候选。`--sampling all` 保留 C 的串行模式，帧数上限计处理帧。

Ctrl+C 等当前 OCR/所有已识别事件 flush 完成后停止，只丢弃尚未识别的待处理像素，并统计数量。默认 `--capture-timeout 5` 防止一直等待不可用帧；采集错误在当前帧和最后成功候选处理后抛出，已写出的文件保留。设备在其所属采集线程中创建/抓取/释放；关闭时等待线程退出。极端驱动调用若阻塞超过 5 秒，会明确报错，不能承诺强制释放该驱动线程。

请在已登录、未锁定的交互桌面运行。后台服务、受限执行环境、显示驱动或权限问题可能阻止 DXGI 访问。`doctor` 仅报告依赖，不测试屏幕权限。遮挡判断依据顶层窗口矩形，排除整体透明度为零的分层窗口及带穿透标志的分层或不可激活浮层。普通置顶窗口仍会触发暂停。异形窗口可能误触暂停。穿透浮层上实际绘制的内容、游戏自绘菜单和两次检查之间瞬间出现的内容可能仍被识别。请避免在聊天区显示隐私信息。

可选 `--save-frames` 只保存所选区域：PNG 与追加式 `frames.jsonl`，`manifest.json` 通过 `frame_list` 指向它，可直接交给 `replay`。adaptive 会存档**全部成功采集帧**，包含未进入 OCR 或随后被覆盖的帧，便于诊断；这会增加写盘成本。写入逐帧 flush，不在内存中积累截图列表。屏幕帧的 `captured_at` 为本次抓取完成时刻；静止画面的缓存像素不代表该时间重新绘制了一遍。

实时框的调试坐标为 `capture_region_pixels`，`metadata.capture` 保留选区/输出来源，`output_bbox` 给出相对输出的物理像素框。公共事件字段不变。实时计时另含 `archive_ms`，`capture_ms` 为实际抓取耗时；未计轮询等待，不应拿 `total_ms` 当采样间隔。帧列表回放不使用 live 选区再次裁剪，存档已是裁剪结果。

完整实测见 [C 验证记录](diagnostics/c/VALIDATION.md)。自制桌面测试窗口可用 `capture/tools/desktop_chat_demo.py --stay-on-top` 打开，支持 `--advance-seconds 3` 自动轮播；它只显示本项目样例。真实 C 动态测试中仍观察到高分空格差异造成重复 ID，详见记录，不能据静态测试宣称任意游戏零重复。

## D：变化检测与采样

```powershell
# 实时默认即为 adaptive；提高抓取频率，文字变化时尽快取最新帧
& capture/.venv/Scripts/python.exe capture/run.py live --region capture/config/region.json `
  --sampling adaptive --fps 8 --refresh-seconds 2 --ocr-interval 0.1 `
  --duration 30 --output capture/output/d-live.jsonl --metrics capture/output/d-live.metrics.jsonl

# 不需要桌面：按 manifest 的采集时间模拟采样决策，实际运行 CPU OCR
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/d/manifest.json `
  --sampling adaptive --output capture/output/d-adaptive.jsonl `
  --metrics capture/output/d-adaptive.metrics.jsonl --trace capture/output/d-adaptive.trace.jsonl
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/d/manifest.json `
  --sampling all --output capture/output/d-all.jsonl --metrics capture/output/d-all.metrics.jsonl
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/d-adaptive.jsonl `
  --expected capture/samples/d/manifest.json
```

检测对比的是**上一次完成 OCR、跟踪及事件写出的画面**；跳过帧不会更新基准或推迟复检，避免慢慢累积的变化被相邻帧比较吞掉。默认取完整分辨率每像素 BGR 最大通道差，达到 18 计为变化；至少 2 个变化像素，且全局变化比例达到 0.001 或某个 16×16 局部网格达到 0.03，则触发 OCR。四组半格错位网格覆盖网格交界处的小字变化；不缩小图像，不按全局哈希或文字去重。参数分别为 `--pixel-threshold`、`--change-ratio`、`--tile-size`、`--tile-ratio`。

`--refresh-seconds 2` 在画面未明显改变时也周期复检，帮助发现低于阈值的变化。balanced 对像素完全相同的画面可以复用上次识别框，到上次真实推理满 10 秒后首次处理时重跑。`--ocr-interval 0.1` 是完成写出后的最小冷却间隔，须不大于复检间隔。实时采样用单调时钟，离线用带时区的 `captured_at`。复检还受抓取频率、OCR 耗时和桌面可用性影响。`fixture` 没有像素，不能开启 adaptive。

待处理槽始终跟随最新采集画面，即使画面从 A 变为 B 又回到 A，也不会错误处理留在槽里的旧 B。只有**未识别像素**可以覆盖；已识别事件从不放入可覆盖槽，主线程逐条 flush 后才 ACK 基准。自然到限时，最后变化帧即使仍在冷却期，也会保留到可处理时再判断；外部停止则在当前帧写出后退出，不强迫识别待处理帧。完整参考图独立拷贝，帧槽/基准/计时汇总保持有界。

metrics 中，处理帧含 `sampling` 的触发原因、原始 `capture_index`、比较比例、局部变化、检测耗时和排队年龄；离线跳过帧为 `record_type=sample`、`ocr_calls=0`，不会伪造 OCR 文本或可见跟踪记录。实时 summary 含采集/处理/覆盖/跳过/停止丢弃数、待处理峰值、线程是否仍活跃，以及采集/检测总耗时。处理帧的总耗时不包含排队等待；`queue_age_ms` 单独记录。离线 summary 的 `timings_ms` 汇总进入 OCR 的帧，跳过帧成本另在 `sampling.skipped_timings_ms`。采样 trace 的缺帧不能拿去当作“每帧均完成 OCR”的身份精度成绩。

本次真实 D 样例：全帧 14 次 OCR 与采样 8 次 OCR 均导出相同顺序的 9 条消息，三个 OK 有各自 ID，OCR 调用减少 42.9%。真实桌面静止样例 8 秒抓取 57 帧、执行 3 次 OCR（初始+两次复检），导出 6 条消息，采集线程退出。见 [D 验证记录](diagnostics/d/VALIDATION.md) 和 [样例说明](samples/d/README.md)。

变化不等于新消息：动画、光标、透明背景及较大噪声会增加 OCR 次数；低于阈值的细小变化可能等到复检。最新帧策略是**有损的未识别画面采样**，处理期间闪过后消失的文字可能没进入 OCR；减少 OCR 调用不等于证明真实游戏零漏采。C/D 阶段记录的高分空格变体重复问题在 v0.7 增加针对性修复，仍不能制造可靠游戏消息身份。

## 图片识别与导出

```powershell
# stdout 每行只输出一个完整的 chat.observed 事件；运行日志在 stderr
& capture/.venv/Scripts/python.exe capture/run.py image capture/samples/frame_001.png

# 直接写 UTF-8 无 BOM 文件；输出文件必须尚不存在，避免误覆盖
& capture/.venv/Scripts/python.exe capture/run.py image capture/samples/frame_001.png `
  --session-id demo-001 --output capture/output/image.jsonl `
  --metrics capture/output/image.metrics.jsonl --trace capture/output/image.trace.jsonl

# 按 manifest 的顺序和采集时间回放，实际执行 OCR
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/manifest.json `
  --output capture/output/replay.jsonl --metrics capture/output/replay.metrics.jsonl `
  --trace capture/output/replay.trace.jsonl

# 小字、纹理背景挑战
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/challenge_manifest.json `
  --output capture/output/challenge.jsonl --metrics capture/output/challenge.metrics.jsonl

# 统计最终修订、重复事件/修订、与标注的文字多重集差异
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/replay.jsonl `
  --expected capture/samples/manifest.json
```

多图片也可直接按时间顺序传给 `image first.png second.png third.png`；参数顺序就是帧顺序，不按文件名重新排序。若几张图片来自互不相关的聊天，请分开运行，避免跟踪关联。`image` 的 `captured_at` 为读取该帧时的本机带时区时间；`replay` 使用 manifest 中的带时区时间。历史文件本身不能证明真正截图时间；请在采集时写入 manifest。

manifest 格式见 [samples/manifest.json](samples/manifest.json)。`image` 相对 manifest 所在目录解析；`messages` 是可选测试标注，不送入 OCR/跟踪决策。仅统计时使用的 `logical_id` 与运行时本地 `message_id` 无关。

可选预处理：默认 `--scale 2 --preprocess none`；`--scale 1` 可减少耗时，`--preprocess clahe` 提高局部对比，但可能放大纹理噪声，需要对自己的聊天画面比较。8-bit 灰度/BGR/BGRA 图片可读取；BGRA 明确合成到深色 `(24,24,24)` 背景，不猜测透明像素中的原始 RGB。拒绝 16-bit 等输入而非隐式截断。

手写裁剪配置形如 `{"left": 10, "top": 20, "width": 800, "height": 400}`，用 `--region path/to/region.json` 读取。坐标是**输入图片**中的像素，不是桌面或逻辑 DPI 坐标；超出范围会报错。导出的调试文字框会映射回完整输入图片坐标。

## 消息边界与连续画面

- 同一视觉行内按从左到右合并文字框；中日文相邻框避免强行插入空格。保留低分文本，模型 `text_score=0`，不自行按置信度删除候选。
- 同左边界的不同行默认分开；明确缩进的续行可合并。若已知画面右边界，首行具有名字/冒号形状、前行贴近右边界且未结束句子、下一行同左且接近/无新标签/非短回复，也可合并软换行，保留 `\n`。CLI 自动传区域右边界和顶部坐标，图片裁剪偏移保持源坐标。没有证据时仍分开；`author_hint` 始终为 `null`。
- 跟踪利用有序文字锚点和纵向位移对齐；当前可见且非裁剪片段的记录决定滚动。匹配键仅用于关联：NFKC 兼容宽度和去空白可容忍 `小明:文字` / `小明： 文字` 等波动，输出 `raw_text` 不改写。相同文字按几何位置、顺序及出现次数一对一区分，**不使用全局文本哈希**；新出现的相同 `OK` 或长句仍有不同 ID。
- 缺失记录在有界缓存中保留，随可信滚动位移更新预测坐标；遮挡或漏框后恢复可沿用 ID。默认 `--max-missed-frames 3 --max-gap-seconds 10`：最多桥接 3 个缺失帧，另按距该记录最后一次实际出现的秒数过期。两种限制任意一个触发即忘记，超期恢复使用新 ID。`--max-missed-frames 0` 禁用跨缺失帧恢复；最多允许 120。输入采集时间必须带时区且不递减。
- 修正需同时满足位置/顺序/相似文字，以及旧 OCR 分数低于 0.90、新分数至少增加 0.05；保持 `message_id` 并递增 `revision`。短于 5 个字符的变化不作模糊修正。明确数值冲突（12→13）或双方可见标签不同，不作模糊修订/退化；低分且分数明显改善的 `l→1`、`O→0` 字形修正仍保留原有 revision 路径。高置信度相似新正文保留新 ID；分数不是身份凭据，依据写入 metadata。
- 已接受文字与当帧原始 OCR 分开保留。低分相似错字/部分前后缀在上下两侧都有精确锚点、至少两个锚点且存在非重复锚点、位置一致、分数下降至少 0.05 且当前分数低于 0.90 时，作为 `degraded` 保留原文，不降级或制造修订。部分前后缀还须至少 5 个字符且覆盖原文一半。每帧都重新检查证据，不能把低分错字注册为永久别名；高分新正文或失去锚点会保守输出新 ID。原始候选不会从 trace 消失。
- 极高相似的长句轻微错字只在前后至少两个新鲜的非模糊锚点、预测位置/顺序相符、规范化长度至少 24、相似度≥0.97、当前分数<0.97且较已接受分数下降≥0.01时抑制；数值/可见标签冲突受保护。真实底部新追加的相同或相似文字不能复用旧位置 ID。指标 `equivalent_observations`、`suppressed_similar_observations` 记录抑制依据。
- 已跟踪多行消息滚出首行时，只有已知行后缀原文、预测坐标、顶部裁剪和滚动锚点同时支持，才沿用完整消息 ID；三行以上余下的裸行可基于这份历史重组，不盲目合并无标签新行。只缓存该记录一个可见后缀键及行偏移，受原有保留期限约束，支持静止/继续滚动/反向恢复；`clipped_observations` 和 trace 保存当前可见原文。纯文字原地替换仍可能无法判断。
- 多模型均值分数不代表文字覆盖：若完整高分候选比高分碎片多至少 5 个字母/数字、长度≥6、碎片≤35%、分数≥0.90且差值≤0.05，则保守选择完整候选，避免整句日文被单个 `그` 覆盖。所有候选原文、分数与选中依据继续保存，不自动纠正文案。
- 隐藏记录的预测位置被另一条观察占据时会退役，避免旧记录复活抢走新消息的 ID。长期非重叠输入的缓存按保留期限有界；没有全局已见文字集合。
- 滚动对齐有歧义时偏向导出新 ID，清除不可靠旧关联，并标注 `alignment_ambiguous=true`，可能重复但不直接吞掉潜在新消息。短暂空 OCR 帧计入保留期限，trace 的当前可见记录仍为空，不伪造仍然可见的消息。
- `--sampling all` 回放逐帧同步处理；adaptive 明确统计跳过/覆盖的未识别画面。每个已形成的事件立即 flush，失败返回非零并保留已写出的 JSONL。无论何种模式，已识别事件不能进入可覆盖的帧槽。

## 导出协议

手动采集轨迹的无屏幕重处理可用以下命令。它重用已记录的真实 OCR 框/候选，不运行新的 OCR，也不读取真实游戏；每个事件 metadata 明确 `reprocessed.new_inference=false`。原始输出不会覆盖。

```powershell
& capture/.venv/Scripts/python.exe capture/tools/reprocess_capture_trace.py `
  capture/samples/manual-scroll/recorded-ocr.jsonl --reselect-ocr `
  --output capture/output/manual-reprocessed.jsonl `
  --trace capture/output/manual-reprocessed.trace.jsonl `
  --metrics capture/output/manual-reprocessed.metrics.jsonl

# 另一个独立验证：真正对20张小字滚动图片运行CPU OCR
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/scroll-video/manifest.json `
  --ocr-languages base,ko --output capture/output/scroll-video-real.jsonl `
  --trace capture/output/scroll-video-real.trace.jsonl --metrics capture/output/scroll-video-real.metrics.jsonl
```

UTF-8，无 BOM，JSONL，每行一个完整对象；stdout 为 JSONL 时日志只写 stderr。不要使用旧版 Windows PowerShell 的 `>` 来决定导出编码，优先使用程序的 `--output`。程序设置 stdout 为 UTF-8，但外层 shell 仍可能重编码文本管道。

```json
{"schema_version":"1.0","type":"chat.observed","event_id":"独立的UUID","session_id":"demo-001","created_at":"2026-10-31T10:00:01.123+08:00","request_id":null,"payload":{"message_id":"local-本地UUID","revision":1,"raw_text":"OK","author_hint":null,"channel_hint":null,"source":"ocr","captured_at":"2026-10-31T10:00:00+08:00","ocr_confidence":0.98}}
```

`event_id` 每次导出重新生成；`message_id` 是本地观察记录 ID，不是游戏 ID，跨进程重跑不保证稳定。`created_at` 总由程序生成。修正事件有新的 `event_id`、相同 `message_id` 和加一的 `revision`。`source` 只取 `ocr` / `fixture`。置信度为各框文字长度加权均值，不是校准概率；后端无法提供或给出非有限值时为 `null`。作者正文无法可靠拆分时完整保留，不删除昵称。

可选 `payload.metadata` 包含输入路径、帧编号、原图坐标、原始行/框与分数、分行策略、对齐和修正依据。调试信息可能包含本地路径和聊天原文，外发时可删除整个 metadata。计时与标注评价另写 metrics 文件，不向公共事件外层增加字段。A～D 初始实现时公共目录尚不存在；v0.5 已只读核对现有 `contracts/v1/`，继续遵守相同的 `chat.observed` 格式，未修改公共协议或其他模块；记录见 [PROTOCOL_NOTES.md](PROTOCOL_NOTES.md)。

## 测试与统计

B 的九帧样例与逐帧预期见 [samples/b/README.md](samples/b/README.md)。完整实际结果见 [diagnostics/b/VALIDATION.md](diagnostics/b/VALIDATION.md)。原 A 样例及历史验证记录仍保留。

```powershell
# 真实 OCR：遮挡、滚动、三条独立 OK、低对比多行、相似新消息
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/b/manifest.json `
  --output capture/output/b-real.jsonl --metrics capture/output/b-real.metrics.jsonl `
  --trace capture/output/b-real.trace.jsonl --max-missed-frames 3 --max-gap-seconds 10

# 后处理才读取标注：身份关联按框位置/顺序评价，不把 OCR 错字当 ID 切换
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/b-real.jsonl `
  --trace capture/output/b-real.trace.jsonl --expected capture/samples/b/manifest.json

# 控制分数的 fixture：独立验证低分退化和 revision，不执行 OCR
& capture/.venv/Scripts/python.exe capture/run.py fixture capture/samples/b/fixture_boxes.jsonl `
  --output capture/output/b-fixture.jsonl --trace capture/output/b-fixture.trace.jsonl
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/b-fixture.jsonl `
  --trace capture/output/b-fixture.trace.jsonl --expected capture/samples/b/fixture_manifest.json
```

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'capture/src')
& capture/.venv/Scripts/python.exe -m unittest discover -s capture/tests -v

# 启用真实 OCR 集成测试（默认跳过，避免把纯单测当成 OCR 已验证）
$env:CAPTURE_REAL_OCR = '1'
& capture/.venv/Scripts/python.exe -m unittest discover -s capture/tests -v

# 理想框 fixture：只验证管道，不执行 OCR
& capture/.venv/Scripts/python.exe capture/run.py fixture capture/samples/fixture_boxes.jsonl `
  --output capture/output/fixture.jsonl --metrics capture/output/fixture.metrics.jsonl
& capture/.venv/Scripts/python.exe capture/run.py fixture capture/samples/correction_boxes.jsonl `
  --output capture/output/corrections.jsonl
```

v0.5 **200 项测试全部通过**（需设置 `CAPTURE_REAL_OCR=1`），包含原单图、B 九帧、D 全帧/采样对比，以及新增韩俄混合、短回复和原生昵称真实 CPU OCR。结果与明确保留的识别错误见 [韩俄验证记录](diagnostics/multilingual/VALIDATION.md)。Qt 控件测试使用离屏事件，DXcam 边界与管道生命周期使用模拟后端，不代表本轮实际桌面验证；实际 DXGI 结果单独记录在 C/D 历史验证记录。B 原回放仍得到 9 条消息，52 次可见观察匹配，无 ID 切换或错误合并；fixture 共 9 个 ID、10 个事件，包含一次 revision 2。A 历史记录保存在 [diagnostics/VALIDATION.md](diagnostics/VALIDATION.md)。标注样例均为自制图片，来源和生成方法见样例目录说明。

`--metrics` 每帧记录 `capture_ms`（目前是读取/解码图片）、`preprocess_ms`、`ocr_ms`、`layout_ms`、`tracking_ms`、`export_ms`、`total_ms`，末行输出汇总均值/最大/总计。第一次 `ocr_ms` 包含引擎初始化和模型加载，`engine_init_ms` 单列为其中一部分，不能重复相加。计时包含导出 flush，但不含调试 trace/metrics 写盘成本，也不是游戏端到端时延。

漏识别/重复识别的统计入口是每帧 `evaluation` 和 `stats --expected`：`expected_messages`、`observed_messages`、`exact_matches`、`missed_exact_messages`、`excess_or_inexact_messages`；仅规范化空白，标点全半角差异仍计为不精确。文字按多重集比较，两次 `OK` 不能合成一次。**未精确匹配可能是识别错字、边界错误或漏框，不能直接称为漏采；多余/不精确候选也不一定是重复消息。** `stats` 另统计重复 event_id、重复 message_id/revision、无效修订顺序及修正次数。`--trace` 提供具体文本和框，供人工归因。

B 的 metrics 另含当帧滚动量、锚点数、保留隐藏记录数和过期数；summary 含恢复、退化抑制、歧义帧、峰值记录数等计数。trace 的 `tracking_records` 只记录实际可见观察的当前框、ID/revision/status、已接受 `raw_text` 和本次 `observed_text`/分数，隐藏记录不算可见。被抑制的低分原文也可检查。

`stats --trace ... --expected ...` 增加 `tracking_evaluation`：可见观察匹配/缺失/多余、未曾观察的逻辑消息、ID 切换、身份合并和多余运行时 ID。按几何重叠及阅读顺序一对一匹配标注；重复“OK”各算一条；缺 trace 帧或空记录不会误记为成功。`matched_text_exact` 比较 trace 中已接受文本；原始 OCR 文字精度仍查逐帧 `evaluation`。这些指标依赖标注正确，不能证明真实游戏玩家身份。标注与 `logical_id` 只在测试/后处理读取，不能驱动跟踪。

安装失败或模型不可用时，先运行 `doctor`，保留原始输入、manifest、完整 stderr、已写出的部分事件以及依赖列表。当前环境首次创建 venv 遇到临时目录权限限制，随后在允许的执行环境中完成安装；初始网络环境还设置了禁用索引和无效代理，实际安装时仅对该安装进程移除这些环境值，未修改系统设置。完整安装日志保留在 `diagnostics/install.log`。

## 当前限制与下一步

只支持单列从左到右聊天；竖排、RTL、聊天气泡/头像、复杂昵称、多列及复杂字形遮挡尚无可靠边界策略。同左软换行需要明确右边界等证据；没有上下文的裸行不能可靠还原整句。短期整行缺失和有强锚点的低分前后缀可恢复，不保证任意部分遮挡。模型能在样例中读出中英日韩俄，不等于覆盖任意字体、语言或游戏。背景和遮挡样例均为合成素材，不代表真实透明悬浮区域已验证。

相同文字在相同位置被新消息替换、且没有可见锚点变化时，仅凭截图无法区分；全是“OK”的歧义滚动、超出有界缓存后反向滚回历史、长时间漏帧和无重叠跳屏仍可能产生重复或错误关联。默认期限内的空白后同位置同文字会尝试恢复，无法证明它是否为新聊天；不相关画面应分会话运行。新消息本身也可能低分且与旧文相似，置信度启发式不能彻底消除误关联。目前没有持久化跟踪状态、全历史索引或崩溃恢复，重跑会生成新本地 ID。

下一步扩充实际游戏、其他 DPI/多屏、动画背景、混合脚本与更复杂遮挡的采样评估，继续检验近似关联的误合并风险。已识别事件必须始终有独立可靠的写出路径。桌面验证结束后应检查本轮采集、演示进程和桌面验证辅助进程的退出状态。
