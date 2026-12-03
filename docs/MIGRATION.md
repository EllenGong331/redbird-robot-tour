# 红鸟机器人导览平台：完整迁移包

本包包含当前平台全部前后端源码、MuJoCo 机器人模型、USTValley 地图、P1–P6 路线和讲解资料、摄像头模型、Three.js、CPython 3.13 运行时和固定版本的 Python 离线安装包。平台不需要另行启动 Node.js、Vite、8090 或 8091 服务。

## 1. 目标电脑要求

- **推荐 Ubuntu 22.04 / 24.04 桌面版，x86_64 / AMD64。** 包内二进制与离线依赖按此架构提供；不是 Windows、macOS、ARM 通用安装包。其他 Linux 发行版需自行安装等效系统库。
- 建议至少 8 GB 内存、4 GB 可用磁盘空间，支持 WebGL 2 的现代浏览器，能正常使用的摄像头、扬声器和麦克风。
- 桌面会话须能使用 PulseAudio，或带 PulseAudio 兼容层的 PipeWire。语音打断还需要音频服务支持 WebRTC 回声消除模块。
- 地图、仿真、页面和人脸判断都在本机运行；**讲解、问答、语音合成和语音识别需要联网调用 DeepSeek 云 API**，并需要你自己的有效 API Key、可用额度和网络。这不是模型权重离线部署包。
- Python、Python 依赖和网页三维库已打包；系统音频/图形库仍可能需通过 Ubuntu 软件源安装。不能承诺任意硬件、任意 Linux 系统完全免安装运行。

## 2. 解压与安装

把整个压缩包复制到新电脑，**完整解压到用户可写的本地磁盘**。可以换用户名、换目录；不要在压缩包内直接运行，也不要只复制几个 `.py` 文件。建议目录名简单，勿放在只读目录。

```bash
tar -xzf redbird-tour-linux-x86_64.tar.gz
cd redbird-tour-linux-x86_64

# 第一次安装：系统库从 Ubuntu 软件源安装，Python 依赖从包内离线安装。
bash setup_ubuntu.sh --system-deps

# 已有系统库的电脑可只运行离线 Python 安装：
# bash setup_ubuntu.sh

# 实际加载机器人、地图，检查路线起点和网页接口；不需要 API Key，不调用云 API。
.venv/bin/python check_install.py --smoke-test
```

`setup_ubuntu.sh` 用本包的 Python 重新创建 `.venv`，再从 `wheelhouse/` 安装固定版本依赖，**不复制原电脑的虚拟环境**。系统库安装需要管理员权限和 Ubuntu 软件源网络；Python 安装阶段不访问 PyPI。

若解压 ZIP 后脚本失去可执行权限，使用上面的 `bash ...` 命令即可，安装脚本也会修复启动脚本权限。完成安装后不要直接移动目录；如果必须移动，先把 `.venv` 改名备份，再重新运行 `bash setup_ubuntu.sh`，并重新安装自启动。

## 3. 第一次启动和配置 DeepSeek

```bash
bash start_platform.sh
```

首次启动会出现本机配置窗口：填写你自己的 DeepSeek 开放平台 API Key，点击“测试连接并开始”。想使用登录自启动时，勾选“记住 Key”。Key 保存于 `runtime/deepseek_config.json`，文件权限为仅当前用户可读。

等待终端出现 `Local robot platform: http://127.0.0.1:8092`，浏览器打开：

**http://127.0.0.1:8092/**

首次编译地图和加载高精度模型通常需要几十秒。服务默认只绑定本机，不是手机或其他电脑可直接访问的公网网站。

也可以在当前终端设置 `DEEPSEEK_API_KEY`、可选的 `DEEPSEEK_MODEL` 后运行启动脚本；不要把真实 Key 写进共享脚本或源码。登录自启动使用本机保存的配置文件，不依赖临时终端变量。

本包刻意不含原电脑的 API Key、历史录音、摄像头截图、对话日志、旧运行状态或旧输出 XML。地图 XML 会在新电脑依据当前解压目录重新生成，不依赖原电脑绝对路径。

## 4. 使用流程

1. 每次打开或刷新页面都会重置本次仿真，回到路线起点并清空点位/对话进度；点击“开始导览”后出发，走到 P1 再讲解。
2. 摄像头中人脸宽度达到画面宽度约 10% 并持续 0.3 秒后允许行走；低于约 8% 或消失持续 1 秒后停车。是免标定的近远粗略判断，不是精确测距；电脑摄像头不会跟随虚拟机器人移动。
3. 到 P1–P6 后自动停车讲解，DeepSeek 同时生成讲解文字和上肢关键帧/右手轨迹；本地控制器校验范围、计算关节运动，在 MuJoCo 中执行。
4. “语音打断已开启”时，讲解中直接说“简短讲一下”“直接去下一个点吧”或提出问题即可。先停播，再等待识别与新的回答；说完稍作停顿。也能随时输入文字打断。
5. 明确离站后，告别播报和手臂归位完成，底盘才继续沿路线移动；摄像头的跟随判断仍然有效。
6. 当前导航实现按既定路线去下一站；**自然语言返回起点、任意点导航尚未实现**。需要重开一轮时刷新页面。

P1 打印工坊、P2 机器人调试、P3 科研演示、P4 演播室、P5 工位与红鸟标志、P6 红鸟硕士项目。P3 当前为用户授权的虚构演示案例，后续可替换为真实项目资料。

## 5. 摄像头、音频检查和备用方式

先关闭其他占用摄像头的程序，再执行：

```bash
.venv/bin/python check_install.py --devices

# 摄像头不是默认设备时：
bash start_platform.sh --camera 1

# 无摄像头，只查看仿真和导览（关闭人脸停走门控）：
bash start_platform.sh --no-camera

# 端口冲突时使用其他端口，并在浏览器使用相同端口：
bash start_platform.sh --port 8093
```

`--devices` 会检查当前真实设备以及回声消除，不会将测试录音上传云端。系统声音设置中选择正确的默认输入/输出设备，解除静音，并先使用页面“播放测试语音”。

若语音打断未开启，页面会显示原因；仍可使用文字打断、讲解结束后的普通语音问答。回声消除使用系统提供的模块，平台不会替你更换系统音频服务。

没有配置 Key 或无网络时，可以运行 `--smoke-test`、测试或纯路线演示；完整云端语音导览需要有效 Key。可用下列命令查看纯地图行走：

```bash
.venv/bin/python user_tour.py --no-camera
```

## 6. 可选：登录桌面后自动启动

先手动运行一次，填写 Key 并勾选记住。然后在原终端按 Ctrl+C 退出，避免占用相同端口，再执行：

```bash
bash install_autostart.sh
systemctl --user status redbird-tour.service

# 以后重启 / 停止：
systemctl --user restart redbird-tour.service
systemctl --user stop redbird-tour.service

# 查看后台日志：
journalctl --user -u redbird-tour.service -n 80 --no-pager

# 关闭自启动并停止平台，不删除项目：
bash remove_autostart.sh
```

脚本根据**新电脑实际解压路径**生成用户级服务，不含原电脑的用户名或路径。只对当前登录用户生效；重启电脑并登录桌面后等待模型加载，再访问网页。不要同时运行手动启动和自启动两份平台。

## 7. 文件说明与修改入口

| 文件 / 目录 | 内容 |
|---|---|
| `platform/dist/` | 页面、样式、Three.js 场景与交互代码 |
| `platform/vendor/three/` | 已打包的三维库完整发行目录及许可证 |
| `platform_runtime.py` | HTTP 后端、仿真线程、页面刷新重置和控制接口 |
| `platform_scene.py`, `platform_audio.py` | 三维场景导出、音频设备与音量状态 |
| `voice_interrupt.py`, `tour_speech.py` | 回声消除、持续收音、语音打断和播报调度 |
| `tour_dialogue.py`, `guide_core.py`, `tour_ui.py` | DeepSeek 调用、意图/动作格式校验、Key 配置 |
| `llm_upper.py`, `follow_sim.py`, `user_tour.py` | 上肢轨迹、逆运动学、底盘控制及到站交互 |
| `follower.py`, `models/` | YuNet 摄像头人脸模型和停走判断 |
| `w1_map.py`, `w1_tour.py`, `w1_patrol.py` | 地图裁剪、碰撞、路线编译和行走 |
| `routes/w1_user_tour.json` | 当前路线及六个点位定义 |
| `exhibits/tour/` | 每个点位的知识内容和动作要求 |
| `robot/astribot_descriptions/` | 机器人 XML、STL 网格等全部递归资源 |
| `maps/USTValley/` | 原地图源码、数据和图像，未携带其开发用 node_modules |
| `vendor/chat-demo/` | 用户指定的 DeepSeek 官方聊天演示源码、构建产物和锁文件；不是当前平台运行的必需服务 |
| `python-runtime/`, `wheelhouse/`, `requirements-lock.txt` | Linux x86_64 Python 和固定版本离线依赖 |
| `test_*.py`, `check_install.py` | 自动测试和迁移检查 |
| `README_开发说明.md` | 原开发记录；启动和迁移以本 README 为准 |
| `BUILD_INFO.json`, `VALIDATION.json`, `SHA256SUMS.txt` | 来源版本、迁移验证记录和文件校验值 |

修改平台页面不需要重新构建 Node 项目；改完刷新网页即可。只有独立修改 USTValley 游戏或官方 chat-demo 时，才需在对应目录按其 README 安装 Node 依赖并构建。

## 8. 验收与常见问题

```bash
# 所有自动测试不要求 Key，也不调用 DeepSeek：
.venv/bin/python -m unittest discover -q

# 校验解压后的文件是否完整（安装前执行更方便）：
sha256sum -c SHA256SUMS.txt
```

- **网页拒绝连接**：先看启动终端或 systemd 日志，确认模型加载完成、8092 端口正常监听。只刷新浏览器不会启动已停止的后台服务。
- **提示缺少 libGL / libglib / paplay / pactl**：运行 `bash setup_ubuntu.sh --system-deps`。离线安装 Python 不会安装系统软件包。
- **403、401、余额或网络错误**：检查自己的 Key、额度、DeepSeek 网络；API 模型可通过 `DEEPSEEK_MODEL` 配置，默认沿用当前测试的 `deepseek-flash`。
- **机器人不走**：先点开始，确认摄像头有新鲜的人脸信号；靠近并正对镜头。若无摄像头，可按第 5 节关闭门控做演示。
- **听不到 / 无法识别**：检查 Ubuntu 默认设备、静音、音量和麦克风电平，运行 `--devices`。云端识别失败时可先用文字。
- **权限或端口冲突**：项目目录必须可写；已启用服务时不要重复手动启动。摄像头被浏览器或会议软件占用时先关闭占用程序。
- **从其他目录运行失败**：通过包内脚本启动；它会自动切到项目目录。不要复制旧 `.venv` 或旧 `outputs/` 到新电脑。

第三方源码和资源保留原目录及可用的许可证；来源见 `BUILD_INFO.json` 和 `THIRD_PARTY_NOTICES.md`。
