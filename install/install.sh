#!/usr/bin/env bash
# Install / upgrade EEE Signage v5 (launcher + web admin) on the Pi. Run as root from the unpacked
# release:   sudo bash install/install.sh [--no-apt] [--no-restart]
# Idempotent. Backs up replaced system files to /var/backups/signage/<timestamp>/.
# Does NOT remove the old ~/signage-system files and does NOT change sudo rules (see README).
set -Eeuo pipefail

LAUNCH_USER="${LAUNCH_USER:-bueteee123}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
TS="$(date +%Y%m%d-%H%M%S)"
BACKUP="/var/backups/signage/$TS"
DO_APT=1; DO_RESTART=1
for a in "$@"; do
  case "$a" in
    --no-apt) DO_APT=0 ;;
    --no-restart) DO_RESTART=0 ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done

log() { echo "[install] $*"; }
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
id "$LAUNCH_USER" >/dev/null 2>&1 || { echo "user $LAUNCH_USER missing" >&2; exit 1; }

if [ "$DO_APT" -eq 1 ]; then
  log "installing packages"
  apt-get -o DPkg::Lock::Timeout=600 update -q
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q --no-install-recommends \
    python3 python3-flask python3-pil gunicorn avahi-daemon nftables wget xdotool wmctrl \
    v4l-utils x11-xserver-utils openssl fail2ban python3-systemd
  # optional (cursor hiding); the package name differs between Debian releases
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q --no-install-recommends unclutter 2>/dev/null \
    || DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q --no-install-recommends unclutter-xfixes 2>/dev/null \
    || log "unclutter not installed (cursor stays visible)"
fi
log "OS: $(. /etc/os-release && echo "$PRETTY_NAME"), $(python3 --version), kernel $(uname -r), model: $(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo ?)"
for c in cec-ctl gunicorn nft wget xdotool wmctrl xrandr openssl fail2ban-client; do
  command -v "$c" >/dev/null || { echo "required command '$c' is missing" >&2; exit 1; }
done
python3 - <<'EOF'
import sys
if sys.version_info < (3, 9):
    sys.exit("Python 3.9 or newer is required, found %s" % sys.version.split()[0])
EOF

log "users and groups"
getent group signage >/dev/null || groupadd --system signage
for u in signage-admin signage-http; do
  getent group "$u" >/dev/null || groupadd --system "$u"
  id "$u" >/dev/null 2>&1 || useradd --system -g "$u" --no-create-home --home-dir /nonexistent \
    --shell /usr/sbin/nologin "$u"
  usermod -aG signage "$u"
done
usermod -aG signage "$LAUNCH_USER"

log "code -> /opt/signage (root-owned, read-only for services)"
install -d -m 0755 -o root -g root /opt/signage
rm -rf /opt/signage.new
mkdir -p /opt/signage.new
cp -r "$SRC/src/lib" "$SRC/src/bin" "$SRC/src/player" /opt/signage.new/
[ -d "$SRC/src/share" ] && cp -r "$SRC/src/share" /opt/signage.new/
find /opt/signage.new -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root /opt/signage.new
find /opt/signage.new -type d -exec chmod 0755 {} +
find /opt/signage.new -type f -exec chmod 0644 {} +
chmod 0755 /opt/signage.new/bin/*
if [ -d /opt/signage/lib ]; then mkdir -p "$BACKUP"; cp -a /opt/signage "$BACKUP/opt-signage"; fi
rm -rf /opt/signage.old
[ -d /opt/signage ] && mv /opt/signage /opt/signage.old
mv /opt/signage.new /opt/signage
rm -rf /opt/signage.old
install -m 0755 -o root -g root "$SRC/src/bin/signage-admin-passwd" /usr/local/sbin/signage-admin-passwd
python3 -m compileall -q /opt/signage/lib >/dev/null || true

log "data directories"
V=/var/lib/signage
install -d -m 0755 -o root -g root "$V"
install -d -m 2750 -o signage-admin -g signage "$V/config" "$V/config/history" "$V/gallery" \
  "$V/gallery/images" "$V/gallery/thumbs"
install -d -m 2770 -o signage-admin -g signage "$V/requests"
install -d -m 0700 -o signage-admin -g signage-admin "$V/admin"
install -d -m 2750 -o "$LAUNCH_USER" -g signage "$V/state" "$V/cache" "$V/cache/builds" "$V/holidays"
install -m 0644 "$SRC/install/tmpfiles/signage.conf" /etc/tmpfiles.d/signage.conf
sed -i "s/bueteee123/$LAUNCH_USER/" /etc/tmpfiles.d/signage.conf
systemd-tmpfiles --create /etc/tmpfiles.d/signage.conf

log "TLS certificate and firewall allow-list"
install -d -m 0755 -o root -g root /etc/signage /etc/signage/tls
if [ ! -f /etc/signage/tls/cert.pem ] || [ ! -f /etc/signage/tls/key.pem ]; then
  H="$(hostname)"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
    -subj "/CN=$H.local" -addext "subjectAltName=DNS:$H.local,DNS:$H" \
    -keyout /etc/signage/tls/key.pem -out /etc/signage/tls/cert.pem 2>/dev/null
fi
chown root:signage-admin /etc/signage/tls/key.pem; chmod 0640 /etc/signage/tls/key.pem
chmod 0644 /etc/signage/tls/cert.pem
[ -f /etc/signage/admin-allow.conf ] || install -m 0644 "$SRC/install/etc/admin-allow.conf" /etc/signage/admin-allow.conf
[ -f /etc/signage/remote-access.json ] || install -m 0644 "$SRC/install/etc/remote-access.json" /etc/signage/remote-access.json
# The firewall limits SSH to the allow-list too: never cut off an SSH session in progress
# (e.g. this install, run over SSH) - add its address to the allow-list first.
python3 - /etc/signage/admin-allow.conf <<'PYEOF'
import ipaddress, subprocess, sys
conf = sys.argv[1]
nets = []
for line in open(conf, encoding="utf-8"):
    line = line.split("#", 1)[0].strip()
    if line:
        try:
            nets.append(ipaddress.ip_network(line, strict=False))
        except ValueError:
            pass
out = subprocess.run(["ss", "-Htn", "state", "established", "( sport = :22 )"],
                     stdout=subprocess.PIPE, text=True, check=False).stdout
add = set()
for row in out.splitlines():
    peer = row.split()[-1].rsplit(":", 1)[0].strip("[]")
    if peer.startswith("::ffff:"):
        peer = peer[7:]
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        continue
    if ip.version == 4 and not ip.is_loopback and not any(ip in n for n in nets):
        add.add(str(ip))
if add:
    with open(conf, "a", encoding="utf-8") as f:
        for ip in sorted(add):
            f.write("%s/32   # added by the installer: SSH session in progress during install\n" % ip)
            print("[install] allow-list: added %s (current SSH session)" % ip)
PYEOF

log "brute-force protection: SSH hardening and fail2ban"
install -d -m 0755 /etc/fail2ban/jail.d /etc/fail2ban/filter.d
install -m 0644 "$SRC/install/fail2ban/jail.d/signage.conf" /etc/fail2ban/jail.d/signage.conf
install -m 0644 "$SRC/install/fail2ban/filter.d/signage-admin.conf" /etc/fail2ban/filter.d/signage-admin.conf
if [ -d /etc/ssh/sshd_config.d ]; then
  install -m 0644 "$SRC/install/ssh/sshd-signage.conf" /etc/ssh/sshd_config.d/50-signage.conf
  if sshd -t 2>/dev/null; then
    systemctl is-active --quiet ssh.service && systemctl reload ssh.service || true
  else
    log "sshd rejected the hardening drop-in; removed it (SSH unchanged)"
    rm -f /etc/ssh/sshd_config.d/50-signage.conf
  fi
fi

log "pre-v5 backup (kept once, for rollback) and old autostart"
PRE=/var/backups/signage/pre-v5
mkdir -p "$PRE"
if [ -f /etc/systemd/system/signage.service ] && [ ! -f "$PRE/signage.service" ] \
   && ! grep -q '/opt/signage/bin/signage-launcher' /etc/systemd/system/signage.service; then
  cp -a /etc/systemd/system/signage.service "$PRE/signage.service"
fi
# The old openbox autostart also starts the old launcher (outside systemd). It is normally unused
# under the rpd-x session, but must never run next to v5: comment the line out (backup kept).
OB="/home/$LAUNCH_USER/.config/openbox/autostart"
if [ -f "$OB" ] && grep -qE '^[^#]*start-signage\.sh' "$OB"; then
  [ -f "$PRE/openbox-autostart" ] || cp -a "$OB" "$PRE/openbox-autostart"
  sed -i -E 's|^([^#]*start-signage\.sh.*)$|# disabled by signage v5 installer: \1|' "$OB"
fi

log "desktop wallpaper (Signavela; set SET_WALLPAPER=0 to keep the current one)"
WP=/opt/signage/share/signavela-wallpaper.png
UH="$(getent passwd "$LAUNCH_USER" | cut -d: -f6)"
if [ "${SET_WALLPAPER:-1}" = 1 ] && [ -f "$WP" ] && [ -n "$UH" ]; then
  PM="$UH/.config/pcmanfm/default"
  if ! ls "$PM"/desktop-items-*.conf >/dev/null 2>&1; then
    install -d -o "$LAUNCH_USER" -g "$LAUNCH_USER" "$UH/.config" "$UH/.config/pcmanfm" "$PM"
    if [ -f /etc/xdg/pcmanfm/default/desktop-items-0.conf ]; then
      install -m 0644 -o "$LAUNCH_USER" -g "$LAUNCH_USER" /etc/xdg/pcmanfm/default/desktop-items-0.conf "$PM/desktop-items-0.conf"
    else
      printf '[*]\n' > "$PM/desktop-items-0.conf"; chown "$LAUNCH_USER:$LAUNCH_USER" "$PM/desktop-items-0.conf"
    fi
  fi
  for c in "$PM"/desktop-items-*.conf; do
    if ! grep -q "^wallpaper=$WP\$" "$c"; then
      mkdir -p "$BACKUP/pcmanfm"; cp -a "$c" "$BACKUP/pcmanfm/"
    fi
    for kv in "wallpaper=$WP" "wallpaper_mode=crop" "desktop_bg=#0E2240" "desktop_shadow=#0E2240"; do
      k="${kv%%=*}"
      if grep -q "^$k=" "$c"; then sed -i "s|^$k=.*|$kv|" "$c"; else printf '%s\n' "$kv" >> "$c"; fi
    done
  done
  # apply now if the desktop is running (it is only visible behind the kiosk windows)
  runuser -u "$LAUNCH_USER" -- env DISPLAY=:0 XAUTHORITY="$UH/.Xauthority" pcmanfm --reconfigure >/dev/null 2>&1 || true
fi

log "systemd units"
mkdir -p "$BACKUP"
for f in "$SRC"/install/systemd/*; do
  n="$(basename "$f")"
  [ -f "/etc/systemd/system/$n" ] && cp -a "/etc/systemd/system/$n" "$BACKUP/"
  install -m 0644 "$f" "/etc/systemd/system/$n"
  sed -i "s/bueteee123/$LAUNCH_USER/g" "/etc/systemd/system/$n"
done
systemctl daemon-reload
systemctl enable signage-http.service signage-admin.service signage-firewall.service \
  signage-cache-build.path signage-cache-auto.timer signage-reboot.timer signage.service avahi-daemon.service \
  signage-remote-access.path signage-remote-access.timer fail2ban.service >/dev/null

if [ "$DO_RESTART" -eq 1 ]; then
  log "starting services"
  systemctl restart signage-firewall.service signage-http.service
  systemctl restart signage-admin.service || true
  systemctl start signage-cache-build.path signage-cache-auto.timer signage-reboot.timer signage-remote-access.path signage-remote-access.timer
  systemctl start signage-remote-access.service || true
  systemctl restart fail2ban.service || log "fail2ban did not start: check 'sudo fail2ban-client -d' and journalctl -u fail2ban"
  systemctl restart signage.service
  if [ ! -e "$V/cache/current" ]; then
    log "queueing the first offline-cache build"
    sudo -u signage-admin touch "$V/requests/rebuild-cache"
  fi
else
  log "--no-restart: run 'sudo systemctl restart signage-firewall signage-http signage-admin signage' to activate"
fi

log "done. Backups (if any): $BACKUP"
if [ ! -s "$V/admin/password" ]; then
  echo
  echo ">>> Set the web admin password now:   sudo signage-admin-passwd"
fi
if [ ! -s /etc/signage/maintenance-password ]; then
  echo ">>> For emergency SSH/VNC from the web page, set a separate maintenance password:"
  echo ">>>                                      sudo signage-admin-passwd --maintenance"
fi
echo ">>> Admin page: https://$(hostname).local:8443/  or  https://$(hostname -I | awk '{print $1}'):8443/"
