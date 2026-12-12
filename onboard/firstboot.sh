#!/usr/bin/env bash
# Called once by cloud-init (a runcmd line in the boot partition's user-data) on the Pi's first
# start. It installs a one-shot service that runs onboard.py once the network is up. The service
# runs again at every start until onboarding succeeds; onboard.py then disables it.
set -eu
HERE="$(dirname "$(readlink -f "$0")")"
cat > /etc/systemd/system/signavela-onboard.service <<UNIT
[Unit]
Description=Signavela onboarding (settings: $(dirname "$HERE")/kiosk.txt)
Wants=network-online.target
After=network-online.target cloud-final.service
ConditionPathExists=!/var/lib/signage/onboarded

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $HERE/onboard.py
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable signavela-onboard.service
systemctl start --no-block signavela-onboard.service
echo "signavela: onboarding service queued"
