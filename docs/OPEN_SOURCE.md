# 开源发布与源码安装

本仓库包含平台前后端完整源码、测试、路线和点位知识、YuNet 人脸模型、Astribot S1 运行所需模型、Three.js 浏览器依赖、技术文档与界面展示。自有代码采用根目录 MIT 许可；第三方代码和模型保留原许可。

## 从源码安装

推荐 Ubuntu 22.04/24.04 桌面、Linux x86_64、Python 3.13，摄像头及支持 PulseAudio 的扬声器和麦克风。系统自带 Python 可能低于要求，请预先安装兼容 Python；下述脚本不会替换系统 Python。

```bash
git clone https://github.com/EllenGong331/redbird-robot-tour.git
cd redbird-robot-tour
# 已有兼容 Python 时安装系统图形、音频和 GUI 库：
bash setup_source.sh --system-deps
# 使用其他兼容 Python 可指定绝对路径：
# PYTHON_BIN=/path/to/python3.13 bash setup_source.sh
.venv/bin/python check_install.py --smoke-test
.venv/bin/python -m unittest discover -v
bash start_platform.sh
```

打开 http://127.0.0.1:8092/ 。首次启动在本机配置窗口输入自己的 DeepSeek API Key；也可使用 `DEEPSEEK_API_KEY` 环境变量。Key 不在仓库中。讲解、问答、语音合成和识别需要账户额度、联网和可用的云端接口；云端模型或语音 API 的可用性不由此源码保证。

源码安装使用 PyPI 和上游地图下载，**不是离线安装**。`setup_ubuntu.sh` 以及 `docs/MIGRATION.md` 面向带 Python 运行时与 wheelhouse 的历史离线迁移包；从 GitHub 克隆请使用 `setup_source.sh`。锁定依赖以历史已验证的 Python 3.13 环境为基线，其他 Python/CPU 平台需自行验证 wheel 可用性。未安装 Python Tk 支持时需按所用发行版补装对应版本的 Tk。

## 地图依赖与授权边界

USTValley 上游检出版本 `d41dbeb742ce6fca964ef39da4ee96ce6cba6502` 未附独立 LICENSE。为避免替上游授予权利，本仓库不重新分发地图数据。`scripts/fetch_assets.py` 从上游公开地址取得两个运行必需文件，并核对固定 SHA-256；保留现有正确文件，遇到不同版本则停止而不会覆盖。下载脚本不改变原地图的权利状况，若需再分发或其他授权用途，请联系上游作者。

文档中地图界面图仅用于说明系统集成效果，其中第三方地图与机器人外观不因根目录 MIT 许可而被重新授权。平台没有学校或 Astribot 官方背书。

DeepSeek chat-demo 是参考入口，平台运行直接调用云 API；不需要启动该示例网站，也不包含其模型权重。上游参考链接见第三方说明。浏览器端 Three.js 运行必需的三个 JS 文件及 MIT LICENSE 已随仓库保存，无需安装 Node.js。

## 隐私与发布内容

`runtime/`、`outputs/`、录音、对话日志、摄像头预览、API Key、个人标定、原虚拟环境、迁移压缩包及 node_modules 不纳入 Git。仓库中的 `audio/` 是固定演示音频，不含现场录音。实际运行时产生的录音与文本可能存储在本机，使用者应自行管理。

## 验证范围

单元测试覆盖跟随门控、地图与路线、导览状态机、语言输出约束和语音打断逻辑；本机冒烟检查实际加载 MuJoCo 模型并请求网页接口，不消耗云 API。它们不证明其他机器的摄像头、音频设备、回声消除模块或云端账户均可用。完整原理、参数、已验证结果与局限见根目录 README。
