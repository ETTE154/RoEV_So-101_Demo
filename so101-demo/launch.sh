#!/bin/sh
set -eu
cd /home/tae/.local/share/so101-demo
mkdir -p /home/tae/.local/state/so101-demo/logs
exec /usr/bin/python3 /home/tae/.local/share/so101-demo/app.py "$@" >>/home/tae/.local/state/so101-demo/logs/launcher.log 2>&1
