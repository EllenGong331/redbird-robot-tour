#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1
if [[ ! -x .venv/bin/python ]]; then
  echo '请先在本目录运行：bash setup_ubuntu.sh' >&2
  exit 1
fi
exec .venv/bin/python platform_runtime.py "$@"
