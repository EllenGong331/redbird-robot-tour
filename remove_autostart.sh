#!/usr/bin/env bash
set -euo pipefail
systemctl --user disable --now redbird-tour.service
echo '已停止平台并关闭登录自启动，服务文件和项目文件仍保留。'
