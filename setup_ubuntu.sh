#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1
if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
  echo '本离线包适用于 Linux x86_64；不能在 Windows、macOS 或 ARM 上直接运行。' >&2
  exit 1
fi
if [[ ${1:-} == --system-deps ]]; then
  sudo apt-get update
  sudo apt-get install -y libgl1 libegl1 libglib2.0-0 libx11-6 libxext6 libxrender1 \
    libsm6 libice6 libxcb1 libxkbcommon0 libglfw3 pulseaudio-utils libpulse0 \
    espeak-ng libespeak-ng1 fonts-noto-cjk
fi
if [[ ! -x python-runtime/bin/python3.13 ]]; then
  echo '缺少打包的 Python 运行时，请完整解压迁移包。' >&2
  exit 1
fi
if [[ -e .venv && ! -x .venv/bin/python ]]; then
  echo '.venv 不完整。请先将它改名备份，再重新运行安装脚本。' >&2
  exit 1
fi
python-runtime/bin/python3.13 -I -m venv .venv
.venv/bin/python -I -m pip install --no-index --find-links wheelhouse -r requirements-lock.txt
mkdir -p runtime outputs
chmod 700 runtime
chmod +x start_platform.sh install_autostart.sh remove_autostart.sh
.venv/bin/python check_install.py
echo
echo '安装完成。启动：bash start_platform.sh'
echo '首次启动填写自己的 DeepSeek API Key；然后访问 http://127.0.0.1:8092/'
