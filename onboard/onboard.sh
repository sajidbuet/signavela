#!/usr/bin/env bash
# Set up Signavela from this folder. Run on the Pi:
#   sudo bash /boot/firmware/signavela/onboard/onboard.sh [--no-reboot]
# Settings: ../kiosk.txt. Log: /var/log/signavela-onboard.log and ../onboard-log.txt
exec /usr/bin/python3 "$(dirname "$(readlink -f "$0")")/onboard.py" "$@"
