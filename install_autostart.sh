#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -x .venv/bin/python ]]; then
  echo '请先运行 bash setup_ubuntu.sh' >&2; exit 1
fi
# A desktop credential dialog cannot block a background service on first use.
if [[ ! -s runtime/deepseek_config.json ]]; then
  echo '请先手动运行 bash start_platform.sh，填写 Key 并勾选记住，退出后再安装自启动。' >&2
  exit 1
fi
# Generate quoted systemd paths from the actual extraction location, including spaces.
.venv/bin/python - <<'PY'
from pathlib import Path
root=Path.cwd()
def quoted(value):
    return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('%','%%')+'"'
unit=Path.home()/'.config/systemd/user/redbird-tour.service'
unit.parent.mkdir(parents=True,exist_ok=True)
unit.write_text('[Unit]\nDescription=Red Bird local robot tour platform\nAfter=pulseaudio.service\n\n'
    '[Service]\nType=simple\nWorkingDirectory='+quoted(root)+'\nExecStart=/bin/bash '+quoted(root/'start_platform.sh')+' --from-start\n'
    'Environment=PYTHONUNBUFFERED=1\nRestart=on-failure\nRestartSec=5\nTimeoutStopSec=15\nKillSignal=SIGINT\n\n'
    '[Install]\nWantedBy=default.target\n')
print('已生成当前目录对应的服务：',unit)
PY
systemctl --user daemon-reload
systemctl --user enable --now redbird-tour.service
echo '已启用登录后自动启动。更新解压目录后需重新运行本脚本。'
