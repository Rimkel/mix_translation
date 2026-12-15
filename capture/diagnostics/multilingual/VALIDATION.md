# 韩语与俄语接入实际验证 · 2026-11-01

仅修改 `capture/`，只读核对现有 `contracts/v1/README.md` 与 Schema。未改公共事件字段，不调用大模型、翻译或玩家身份判断。本轮所有 OCR 输入均为本地自制 PNG；未启动桌面工具、框选、屏幕采集或演示窗口。

## 环境、模型与运行

Windows x64，Python 3.13.2，RapidOCR 3.10.0，ONNX Runtime 1.31.1 CPU，NumPy 2.5.4，OpenCV headless 5.0.0.93。`pip check` 通过，无新增 Python 依赖，包版本改为 0.5.0。

- `base`：PP-OCRv6 small 识别，保留原有中英日能力。
- `ko`：PP-OCRv5 mobile Korean。
- `ru`：PP-OCRv5 mobile Cyrillic，应用层把 `ru` 映射到官方 `cyrillic` 路由。
- 检测/方向分类共享一次，专用识别器批量处理同一裁剪；基础结果为空时也不删除检测框。

韩语模型 13,488,748 字节，俄语模型 8,074,092 字节。实际下载后，共享检测、方向分类和三个识别模型共五个文件均通过官方固定 SHA256 核对；来源、路径、散列见 `model-download.json`。初次继承的无效本地代理阻断下载，完整诊断见 `model-download.stderr.txt`；重试只移除下载子进程的代理变量，未改系统设置。模型现在已缓存，再次运行准备命令成功；新机器仍需下载。

在项目根运行：

```powershell
& capture/.venv/Scripts/python.exe capture/run.py prepare-models --ocr-languages base,ko,ru
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/multilingual/manifest.json `
  --ocr-languages base,ko,ru --output capture/output/multilingual.jsonl `
  --metrics capture/output/multilingual.metrics.jsonl --trace capture/output/multilingual.trace.jsonl
& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/multilingual.jsonl `
  --expected capture/samples/multilingual/manifest.json --trace capture/output/multilingual.trace.jsonl
```

`image` 和 `live` 接受相同语言参数；默认仍为 `base`。本轮没有重新做实际屏幕采集。JSONL stdout 与 stderr 日志分离，失败返回非零，不静默回退到缺少所选语言的模型。

## 最终真实 CPU OCR

主三帧最终产物为 `real-final.jsonl`、`real-final.trace.jsonl`、`real-final.metrics.jsonl`、`real-final.stats.json` 和 stderr。早期 `real-v1.*` 为初次成功回放，保留供比较。

| 帧 | OCR 框 | 消息 | 新事件 | 本帧精确文字 | OCR 耗时 | 总处理耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 初始五语画面 | 7 | 7 | 7 | 5/7 | 1614.0 ms | 1628.8 ms |
| 静止 | 7 | 7 | 0 | 5/7 | 456.7 ms | 464.5 ms |
| 上滚并追加 | 8 | 7 | 2 | 4/7 | 640.3 ms | 649.1 ms |

最终 **9 条独立消息、9 个事件，原真值精确匹配 6/9**。21/21 次可见观察关联成功，零缺失/额外关联、零 ID 切换/合并；两条 `OK` 的 message_id 不同。韩语两行保留为一条消息。韩俄正文均逐字正确。三处不精确分别是 `Yuki: こんにちは` 变为 `Yuki：こんにちは`，以及两条 `Min:` 韩文消息冒号后空格丢失；不将这些差异称为漏采三条。

首次耗时包含约 458.2 ms 引擎构造及模型首次加载。三帧平均总耗时约 914.1 ms；这只是固定样例的本机测量，不是实际游戏帧率承诺。每模型识别、共享检测/分类耗时均保留在 metrics 的 `ocr_models`，原管道的各阶段计时继续保留。

补充挑战不合并到上述精度结论：

| 输入与产物 | 原真值精确率 | 实际结果与限制 |
| --- | ---: | --- |
| `samples/multilingual/short-replies.json` → `short-replies.*` | 2/4 | 原文 `Я / Нет / привет / 예`，输出 `B / HeT / привет / 예`。修复基础候选为空时误选 `npnBeT` 的问题，`привет` 现选中 ru。前两项仍错。 |
| `samples/multilingual/nicknames.json` → `nicknames.*` | 2/6 | 输出 `Min:네 / Min:예 / Ivan: Да / Ivan: Hет / 민수:안녕하세요 / Иван: Привет`。三处韩文空格缺失，`Hет` 首字是拉丁 H，仍属错字；原生韩俄昵称均完整。 |

短回复补测还修复了通用的基础模型分差保护吞掉 `Min:예`、`Ivan: Да` 正文的问题。现在仅对整段可映射为视觉同形的俄文/拉丁候选施加保护，其余按专用脚本证据及最高分选择；严格平分优先基础模型。所有原始候选仍可审查，不按语言词典、国籍或昵称制造事实，也不将拉丁 H 自动改成西里尔 Н。

`nickname-probe.*` 为收窄规则前的诊断，当前正确行为以 `nicknames.*` 为准。样例原真值没有改成 OCR 输出，真实测试只允许明确记录的标点/空格/已知短字形差异，不宣称这些挑战全部识别准确。

## 回归、编码与清理

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'capture/src')
$env:CAPTURE_REAL_OCR = '1'
& capture/.venv/Scripts/python.exe -m unittest discover -s capture/tests -v
```

**200 项全部通过，31.307 秒，无跳过**，日志 `tests.log`。包含原 A/B/D 的真实 CPU OCR，新的混合韩俄、短俄语选择和原生昵称真实回放；其余路由/数量异常/空框/候选/下载损坏等使用模拟结果，只能证明管道。原滚动、重复消息、修正、采样、stdout 及生命周期测试继续通过。没有把“测试通过”当作 OCR 文字全部正确。

实际事件以 UTF-8 无 BOM 写出，每行完整 JSON 对象；事件保持 `schema_version=1.0`、`type=chat.observed`、`request_id=null`、`source=ocr` 与本地 message_id/revision。候选诊断仅位于可选 metadata。`stats` 记录事件重复、修订、精确文字与几何关联评价。未安装额外 JSON Schema 校验器，因此本轮不声称执行了完整 Draft 2020-12 Schema 验证。

所有测试/回放子进程均已等待退出，临时测试目录按绝对路径检查后清理。最终进程检查未发现本项目回放、采集、演示或测试 Python 进程，见 `cleanup.json`。未启动或重启桌面辅助进程。

## 当前限制与下一步

同一行含多种脚本时，可能没有单个模型能完整读取；当前选整行候选，不拼接猜测。分数跨模型未校准，脚本证据与同形保护只是启发式；基础为空且专用候选分数接近时仍可能选错。短俄语、文字旋转分类、特殊昵称、小字及透明游戏背景仍需更多实测。下一步优先提高 `Я/Нет` 等短回复的字形/方向鲁棒性，再收集实际游戏字体样例，不能靠改写 raw_text 掩盖错误。
