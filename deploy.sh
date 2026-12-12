#!/usr/bin/env bash
# Copy this release to the Pi and run the installer there (Git Bash on Windows, or any POSIX shell).
#   ./deploy.sh user@pi-address            e.g. ./deploy.sh pi@192.168.1.50
# You will be asked for the Pi login password (ssh) and for sudo if it needs one.
set -euo pipefail
PI="${1:?usage: ./deploy.sh user@pi-address}"
cd "$(dirname "$0")"
REL="signage-v5-$(date +%Y%m%d-%H%M%S)"
tar --exclude='__pycache__' --exclude='*.pyc' -czf - src install | \
  ssh "$PI" "rm -rf ~/$REL && mkdir -p ~/$REL && tar -xzf - -C ~/$REL"
ssh -t "$PI" "sudo bash ~/$REL/install/install.sh"
