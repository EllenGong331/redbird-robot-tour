# 第三方资源来源

## GitHub 源码发布版（2026-12-03）

根目录 MIT 许可仅适用于本平台自有代码和文档，不替换第三方授权。`robot/astribot_descriptions/` 保留 Astribot Apache-2.0 许可；`models/` 保留 YuNet 模型原许可；`platform/vendor/three/` 包含 Three.js 0.187.0 的运行依赖子集及 MIT 许可。

USTValley 检出版本 `d41dbeb742ce6fca964ef39da4ee96ce6cba6502` 未附独立 LICENSE，故 GitHub 仓库不纳入 `maps/`，以固定地址与哈希校验的下载脚本获取运行资源，不授予地图再分发权。界面截图中的第三方地图及机器人外观仍遵循原权利边界。

GitHub 源码版不含 CPython 运行时、wheelhouse 或 DeepSeek chat-demo 的完整副本；使用在线安装和直接云 API。下面的“本包”“BUILD_INFO”“python-runtime”等说明是历史离线迁移包的资源清单，不应理解为源码仓库已包含这些目录。

## 历史离线迁移包资源清单

- Astribot descriptions：<https://github.com/Astribot-Dev/astribot_descriptions>。本包保留 `robot/astribot_descriptions/LICENSE` 和原模型资源。
- USTValley：<https://github.com/JStone2934/USTValley>。保留地图源码、README、地图数据和图像；具体检出版本见 `BUILD_INFO.json`。本次检出根目录未包含独立 LICENSE 文件。
- DeepSeek chat-demo：<https://github.com/deepseek-ai/chat-demo>。保留官方源码和 `vendor/chat-demo/LICENSE`（MIT）。平台通过云 API 调用，不包含 DeepSeek 模型权重。
- Three.js：<https://github.com/mrdoob/three.js>。版本 0.187.0，MIT；许可证位于 `platform/vendor/three/LICENSE`。
- YuNet 人脸模型：<https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet>。本包附模型原许可与项目说明于 `models/`。
- CPython：包内 CPython 3.13.18 为当前 uv 管理的 Astral python-build-standalone Linux x86_64 发行运行时，来源 <https://github.com/astral-sh/python-build-standalone>。Python 许可位于 `python-runtime/lib/python3.13/LICENSE.txt`；第三方构建许可补充文件见 `python-runtime/PYTHON_STANDALONE_LICENSES.txt`。
- Python 依赖：固定版本见 `requirements-lock.txt`，各 wheel 的 `.dist-info` 目录保留包作者提供的许可信息。离线依赖仅适用于对应 Python/CPU/系统架构。

上述文件为保留来源与许可信息，并不改变原资源的授权条款。
