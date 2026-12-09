#!/bin/sh
set -eu

cd "$(dirname "$0")"
app=$(pwd)
mkdir -p "$app/runtime/bt"

units="$HOME/.config/systemd/user"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
mkdir -p "$units"
cat > "$units/141-bt-service.service" <<EOF
[Unit]
Description=141 Bluetooth BlueZ and PipeWire Manager
After=bluetooth.target pipewire.service

[Service]
ExecStart=/usr/bin/python3 $app/network/bt_daemon.py $app/runtime/bt/bt.sock
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable 141-bt-service.service
systemctl --user restart 141-bt-service.service
sleep 1
systemctl --user is-active 141-bt-service.service
