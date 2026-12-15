# 中英日韩俄连续聊天样例

图片由项目使用 Pillow 在本地绘制，不是游戏截图，不含用户聊天。画布为 1320×650，文字为 36px。字体直接读取 Windows 的 `msyh.ttc`（中文）、`meiryo.ttc`（日文）、`malgun.ttf`（韩文）和 `arial.ttf`（英文、俄文）；仓库不分发字体文件。重新生成：

```powershell
& capture/.venv/Scripts/python.exe capture/tools/generate_multilingual_samples.py
```

可用 `--chinese-font`、`--japanese-font`、`--korean-font`、`--latin-font` 指定其他本地字体。字体版本变化会影响像素与标注框。没有韩文字形的字体不能用于替代韩文字体。

真实 OCR 回放需要启用韩语、俄语识别模型：

```powershell
& capture/.venv/Scripts/python.exe capture/run.py replay capture/samples/multilingual/manifest.json `
  --ocr-languages base,ko,ru `
  --output capture/output/multilingual.jsonl `
  --metrics capture/output/multilingual.metrics.jsonl `
  --trace capture/output/multilingual.trace.jsonl

& capture/.venv/Scripts/python.exe capture/run.py stats capture/output/multilingual.jsonl `
  --trace capture/output/multilingual.trace.jsonl `
  --expected capture/samples/multilingual/manifest.json
```

`manifest.json` 标注每帧完整消息及逐行边界；`logical_id` 仅供后处理评价，不能参与运行时识别或跟踪。作者昵称仅是保留在文本中的视觉内容，不代表已验证玩家身份。

| 帧 | 场景 | 预期可见消息 | 理想 fixture 新事件 |
| --- | --- | ---: | ---: |
| 0 | 简中、英文、日文、韩文、俄文各一条，随后两条独立 OK | 7 | 7 |
| 1 | 完全相同画面 | 7 | 0 |
| 2 | 全体上滚 144px，前两条离开；追加韩文两行消息及一条俄文消息 | 7 | 2 |

九条独立消息的预期文字如下；两条 `OK` 对应不同 `logical_id`，不能按全局文本哈希合并。

| ID | 文字 |
| --- | --- |
| ml1 | `小明: 我准备好了` |
| ml2 | `Alice: Meet at the north gate.` |
| ml3 | `Yuki: こんにちは` |
| ml4 | `Min: 안녕하세요` |
| ml5 | `Ivan: Привет всем` |
| ml6 | `OK` |
| ml7 | `OK` |
| ml8 | 第一行 `Min: 파란 열쇠를 가져오세요`，缩进第二行 `동쪽 문에서 기다리세요`；合为一条，保留换行 |
| ml9 | `Ivan: Я готов` |

`fixture_boxes.jsonl` 为同样文字和几何框的管道输入。`expectations.json` 记录理想的 7/0/2 事件数、九个消息 ID 和两条独立 OK。此 fixture 已验证消息边界和跟踪，不执行 OCR，不能当作韩文或俄文识别准确率证据；真实结果以独立的回放输出、trace、metrics 及验证记录为准。

本机真实 CPU OCR 最终结果保存在 `capture/diagnostics/multilingual/real-final.*`（`real-v1.*` 为初次记录）：三帧导出事件为 **7/0/2**，共 **9 个消息 ID**，**21/21 次可见观察关联成功**，无 ID 切换或身份合并，两条 `OK` 保持不同 ID，韩语两行保留为一条消息。韩文、俄文正文字符均完整；按未修改的原始标注，最终消息精确匹配为 **6/9**，另三条只有以下明确差异：

| 原始标注 | 实际 OCR 差异 |
| --- | --- |
| `Yuki: こんにちは` | `Yuki：こんにちは`，冒号变全角且后续空格消失 |
| `Min: 안녕하세요` | `Min:안녕하세요`，冒号后空格消失 |
| `Min: 파란 열쇠를 가져오세요`（两行消息首行） | `Min:파란 열쇠를 가져오세요`，冒号后空格消失；第二行不变 |

真实测试只允许上述三个已观测差异，其他字符仍逐字比较，并保留精确匹配 6、未精确匹配 3 的统计断言。没有把标注改成 OCR 输出，也不把这三处文字差异描述为漏采三条消息。

覆盖限制：固定字体、清晰大字、平整背景、单列从左到右、整数滚动。此样例不证明细小字、花体昵称、任意混合文字行、半透明游戏背景、复杂遮挡或真实游戏采集的准确率。

另有 `short-replies.json`、`nicknames.json` 可使用相同命令回放，分别由 `capture/tools/generate_short_replies_sample.py`、`capture/tools/generate_nickname_sample.py` 重现。它们保留真实短字形失败：独立 `Я/Нет` 分别识别为 `B/HeT`；带昵称的 `Ivan: Нет` 仍包含拉丁 H。原生昵称 `민수`、`Иван` 与短回复 `Min:예`、`Ivan: Да` 已识别出来。逐项原真值、输出、统计和限制见 [实际验证记录](../../diagnostics/multilingual/VALIDATION.md)，不要把挑战误认为全字正确。
