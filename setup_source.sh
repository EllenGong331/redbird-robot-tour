#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1
if [[ ${1:-} == --system-deps ]]; then
  sudo apt-get update
  sudo apt-get install -y python3-venv python3-tk libgl1 libegl1 libglib2.0-0 \
    libx11-6 libxext6 libxrender1 libsm6 libice6 libxcb1 libxkbcommon0 \
    libglfw3 pulseaudio-utils libpulse0 espeak-ng libespeak-ng1 fonts-noto-cjk
fi
redbird_python="${PYTHON_BIN:-python3.13}"
"$redbird_python" -c 'import sys; assert sys.version_info >= (3, 12), "Python >= 3.12 required; Python 3.13 recommended"'
"$redbird_python" -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt
.venv/bin/python scripts/fetch_assets.py
mkdir -p runtime outputs
chmod 700 runtime
.venv/bin/python check_install.py
echo 'Source installation complete. Run: bash start_platform.sh'
