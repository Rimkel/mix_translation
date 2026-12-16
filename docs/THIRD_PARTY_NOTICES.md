# Mix Desktop 随包组件

下列路径相对于完整 Windows ZIP 的解压目录。各第三方组件保留其上游著作权和许可。本文用于定位版本、来源与声明。

## 输入法和拼音数据

- PIME 中的 `librime.py` 和 `rime_ime.py` 保留原作者声明，随附 [GNU LGPL 2.1](licenses/LGPL-2.1.txt)。
- [PIME 2.0.0-beta6](https://github.com/EasyIME/PIME/releases/tag/v2.0.0-beta6) 提供 Windows 输入法 DLL 与启动器。Python 后端、OpenCC、librime 等来自 [PIME 固定源码快照](https://github.com/EasyIME/PIME/tree/cb496f0c7ba3d953000d012e3f9f0240cbdf1fcf)。上游作者与组件说明在 `interaction/.ime-runtime/LICENSE.txt`，另附 [GNU Library GPL 2.0](licenses/LGPL-2.0.txt)。
- [Rime brise 拼音数据](https://github.com/rime/brise/tree/82655de2df90b85b4fe7ea30b2ade238ed181035) 使用的方案与词表见 `interaction/.ime-runtime/python/input_methods/rime/data/`，同目录保留原始 `LICENSE`。

## 桌面端与识别组件

- [CPython](https://www.python.org/downloads/source/) 的许可位于 `desktop/runtime/LICENSE.txt` 与 `desktop/ocr/LICENSE.txt`。
- [Qt 6.10.2](https://download.qt.io/archive/qt/6.10/6.10.2/) 和 [Qt 6.12.0](https://download.qt.io/archive/qt/6.12/6.12.0/) 的桌面组件以动态库随附。Qt for Python 的 [PySide6 / Shiboken 6.10.2](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.10.2) 与 [6.12.0](https://code.qt.io/cgit/pyside/pyside-setup.git/tree/?h=v6.12.0) 分别用于主界面和 OCR 选区。附 [GNU LGPL 3.0 及 GPL 3.0 正文](licenses/LGPL-3.0.txt)。许可文本取自 [SPDX License List](https://github.com/spdx/license-list-data/tree/main/text)。
- Python 依赖的版本与原包随附的声明位于对应运行时的 `Lib/site-packages/*.dist-info/`，包括 comtypes、DXcam、OpenCV、NumPy、ONNX Runtime 与 RapidOCR。
- [RapidOCR 3.10.0](https://github.com/RapidAI/RapidOCR) 的源码许可和默认模型声明位于 `desktop/ocr/Lib/site-packages/rapidocr-3.10.0.dist-info/licenses/`。三个默认 ONNX 模型的权重来自 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)，详见其中的 `MODEL_LICENSES.md`。
- 额外的[韩语 PP-OCRv5 识别模型](https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/korean_PP-OCRv5_rec_mobile.onnx) 使用 RapidOCR 3.10.0 模型目录中的单独条目，SHA-256 为 `cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b`。四个模型均位于 `desktop/ocr/Lib/site-packages/rapidocr/models/`。

## Java 服务

- 使用 [Eclipse Temurin 21](https://github.com/adoptium/temurin21-binaries/releases) 的 jlink 创建运行环境，所选模块的许可及例外条款保留在 `desktop/jre/legal/`。构建信息见 `desktop/jre/release`。
- Spring Boot、Spring AI、Jackson 和 JSON Schema Validator 等 Java 组件位于 `desktop/agent.jar` 的 `BOOT-INF/lib/`。各依赖 JAR 保留其随附的 `META-INF` 及许可文件。构建清单位于项目的 `agent-java/pom.xml`。
