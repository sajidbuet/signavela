#!/usr/bin/python3
"""Set up Signavela on a fresh Raspberry Pi OS (Desktop) from the folder on the boot partition.

Run as root:  sudo bash /boot/firmware/signavela/onboard/onboard.sh [--no-reboot]
Reads ../kiosk.txt, then: waits for the network, switches the desktop to X11 with auto-login,
runs install/install.sh, applies the screen/schedule/holiday settings, sets the web admin
passwords (and erases them from kiosk.txt), and restarts the Pi. Safe to run again.
Progress goes to /var/log/signavela-onboard.log and to onboard-log.txt next to kiosk.txt.
"""
import datetime as dt
import ipaddress
import json
import os
import pwd
import re
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                      # the signavela folder (on the boot partition)
SETTINGS = os.path.join(ROOT, "kiosk.txt")
LOGS = ["/var/log/signavela-onboard.log", os.path.join(ROOT, "onboard-log.txt")]
DONE = "/var/lib/signage/onboarded"
SERVICE = "signavela-onboard.service"
DAYS = ("sat", "sun", "mon", "tue", "wed", "thu", "fri")
KEYS = {"ADMIN_PASSWORD", "MAINTENANCE_PASSWORD", "LEFT_URL", "RIGHT_URL", "ON_DAYS", "ON_FROM",
        "ON_TO", "HOLIDAYS", "HOLIDAY_URL", "KIOSK_USER", "ALLOW_NETWORKS", "REBOOT_WHEN_DONE"}
SECRET = ("ADMIN_PASSWORD", "MAINTENANCE_PASSWORD")
NETWORK_WAIT = 15 * 60


class Fail(Exception):
    pass


def log(msg):
    line = "%s %s" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    for p in LOGS:
        try:
            with open(p, "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        except OSError:
            pass


def run(cmd, env=None, stdin=None, quiet=False):
    """Run a command; its output goes to the log. stdin is never logged (it may be a password)."""
    e = dict(os.environ)
    e.update(env or {})
    r = subprocess.run(cmd, input=stdin, env=e, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, check=False, cwd="/")
    if not quiet:
        for line in r.stdout.splitlines():
            log("    " + line)
    if r.returncode != 0:
        raise Fail("%s failed (exit %d)" % (cmd[0] if cmd[0] not in ("bash", "env") else " ".join(cmd[:2]),
                                             r.returncode))
    return r.stdout


# --- settings ---------------------------------------------------------------------------------

def read_settings():
    if not os.path.exists(SETTINGS):
        raise Fail("settings file not found: %s" % SETTINGS)
    raw = open(SETTINGS, "rb").read().decode("utf-8-sig", errors="replace")  # Notepad may add a BOM
    s = {}
    for n, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise Fail("kiosk.txt line %d has no '=': %s" % (n, line[:60]))
        k, v = (x.strip() for x in line.split("=", 1))
        k = k.upper()
        if k not in KEYS:
            log("note: kiosk.txt line %d: unknown setting %s (ignored)" % (n, k))
            continue
        if k not in SECRET and " #" in v:      # allow a trailing comment, except in passwords
            v = v.split(" #", 1)[0].strip()
        s[k] = v
    return s


def yes(v, default):
    v = (v or "").strip().lower()
    if not v:
        return default
    if v in ("yes", "y", "true", "on", "1"):
        return True
    if v in ("no", "n", "false", "off", "0"):
        return False
    raise Fail("expected yes or no, got %r" % v)


def check_settings(s):
    errs = []
    user = s.get("KIOSK_USER")
    if not user:
        try:
            user = pwd.getpwuid(1000).pw_name
        except KeyError:
            errs.append("KIOSK_USER is blank and there is no user with id 1000")
    if user:
        try:
            pwd.getpwnam(user)
        except KeyError:
            errs.append("KIOSK_USER: user %r does not exist" % user)
    for k in ("LEFT_URL", "RIGHT_URL", "HOLIDAY_URL"):
        v = s.get(k, "")
        if v and not re.match(r"^https?://[^\s]+$", v):
            errs.append("%s must start with http:// or https:// and contain no spaces" % k)
    days = [d for d in re.split(r"[\s,]+", s.get("ON_DAYS", "").lower()) if d]
    bad = [d for d in days if d[:3] not in DAYS]
    if bad:
        errs.append("ON_DAYS: unknown day(s) %s; use sat sun mon tue wed thu fri" % ", ".join(bad))
    for k in ("ON_FROM", "ON_TO"):
        v = s.get(k, "")
        if v and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", v):
            errs.append("%s must look like 08:00 (24-hour)" % k)
    a, m = s.get("ADMIN_PASSWORD", ""), s.get("MAINTENANCE_PASSWORD", "")
    if a and len(a) < 10:
        errs.append("ADMIN_PASSWORD must have at least 10 characters")
    if m and len(m) < 10:
        errs.append("MAINTENANCE_PASSWORD must have at least 10 characters")
    if a and m and a == m:
        errs.append("MAINTENANCE_PASSWORD must be different from ADMIN_PASSWORD")
    nets = []
    for part in (x.strip() for x in s.get("ALLOW_NETWORKS", "").split(",")):
        if part:
            try:
                n = ipaddress.ip_network(part, strict=False)
                if n.version != 4:
                    raise ValueError
                nets.append(str(n))
            except ValueError:
                errs.append("ALLOW_NETWORKS: %r is not an IPv4 network such as 192.168.1.0/24" % part)
    try:
        holidays_on = yes(s.get("HOLIDAYS"), False)
        reboot = yes(s.get("REBOOT_WHEN_DONE"), True)
    except Fail as e:
        errs.append("HOLIDAYS / REBOOT_WHEN_DONE: %s" % e)
        holidays_on = reboot = False
    if errs:
        raise Fail("please fix kiosk.txt:\n  - " + "\n  - ".join(errs))
    return {"user": user, "days": sorted({d[:3] for d in days}, key=DAYS.index) if days else None,
            "nets": nets, "holidays": holidays_on, "reboot": reboot}


def erase_secrets(names):
    """Blank the given password lines in kiosk.txt, keeping everything else as it was."""
    raw = open(SETTINGS, "rb").read().decode("utf-8-sig", errors="replace")
    stamp = dt.date.today().isoformat()
    out = []
    for line in raw.splitlines():
        k = line.split("=", 1)[0].strip().upper() if "=" in line and not line.lstrip().startswith("#") else ""
        if k in names and line.split("=", 1)[1].strip():
            line = "%s =\n# %s was set on %s and erased from this file." % (k, k, stamp)
        out.append(line)
    with open(SETTINGS, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
        f.flush()
        os.fsync(f.fileno())


# --- steps ------------------------------------------------------------------------------------

def wait_for_network():
    deadline = time.monotonic() + NETWORK_WAIT
    while True:
        for host in ("archive.raspberrypi.com", "deb.debian.org"):
            try:
                socket.create_connection((host, 80), timeout=5).close()
                log("network is up (%s reachable)" % host)
                return
            except OSError:
                pass
        if time.monotonic() > deadline:
            raise Fail("no internet connection after %d minutes; check the network cable or Wi-Fi "
                       "settings, then restart the Pi to try again" % (NETWORK_WAIT // 60))
        time.sleep(10)


def desktop(user):
    if not os.path.exists("/etc/init.d/lightdm") or not os.path.exists("/etc/lightdm/lightdm.conf"):
        raise Fail("no desktop (LightDM) found: use 'Raspberry Pi OS (64-bit)' with desktop, not Lite")
    env = {"SUDO_USER": user}
    run(["raspi-config", "nonint", "do_boot_behaviour", "B4"], env=env)   # desktop, auto-login
    run(["raspi-config", "nonint", "do_wayland", "W1"], env=env)          # X11 (Openbox)
    conf = open("/etc/lightdm/lightdm.conf", encoding="utf-8", errors="replace").read()
    if not re.search(r"^autologin-user=%s\s*$" % re.escape(user), conf, re.M):
        raise Fail("auto-login was not set in /etc/lightdm/lightdm.conf")
    if not re.search(r"^user-session=\S*-x\s*$", conf, re.M):
        raise Fail("the X11 desktop session was not set in /etc/lightdm/lightdm.conf")
    log("desktop: X11 session, auto-login as %s" % user)
    if not any(os.path.exists(p) for p in ("/usr/bin/chromium", "/usr/bin/chromium-browser")):
        log("installing Chromium")
        run(["apt-get", "install", "-y", "-q", "chromium"], env={"DEBIAN_FRONTEND": "noninteractive"})


APPLY = r"""
import json, sys
sys.path.insert(0, "/opt/signage/lib")
from signage_admin import storage
want = json.loads(sys.stdin.read())
storage.ensure_initial()
def mutate(cfg):
    for side in ("left", "right"):
        if want.get(side):
            cfg["screens"][side]["url"] = want[side]
    if want.get("days") is not None or want.get("hours"):
        cur = cfg["schedule"]["weekly"]
        hours = want.get("hours")
        for d in cur:
            on = (cur[d] is not None) if want.get("days") is None else (d in want["days"])
            base = cur[d] or ["08:00", "19:00"]
            cur[d] = [hours[0] or base[0], hours[1] or base[1]] if on else None
    h = cfg.setdefault("holidays", {})
    h["enabled"] = bool(want["holidays"])
    if want.get("holiday_url"):
        h["url"] = want["holiday_url"]
try:
    new, old = storage.save(mutate, None)
except storage.Invalid as e:
    sys.exit("settings rejected: " + "; ".join(e.args[0] if e.args and isinstance(e.args[0], list) else map(str, e.args)))
print("settings saved as version %d" % new["revision"])
"""


def apply_settings(s, c):
    want = {"left": s.get("LEFT_URL"), "right": s.get("RIGHT_URL"), "days": c["days"],
            "hours": [s.get("ON_FROM") or None, s.get("ON_TO") or None]
            if (s.get("ON_FROM") or s.get("ON_TO")) else None,
            "holidays": c["holidays"], "holiday_url": s.get("HOLIDAY_URL")}
    run(["runuser", "-u", "signage-admin", "--", "python3", "-c", APPLY], stdin=json.dumps(want))


def allow_networks(nets):
    if not nets:
        return
    with open("/etc/signage/admin-allow.conf", "w", encoding="utf-8") as f:
        f.write("# Networks allowed to open the web admin, SSH and VNC (set from kiosk.txt on %s).\n"
                "# One IPv4 CIDR per line. Apply changes with: sudo systemctl restart signage-firewall\n"
                % dt.date.today().isoformat())
        f.write("".join(n + "\n" for n in nets))
    log("allow-list: %s" % ", ".join(nets))


def passwords(s):
    done = []
    if s.get("ADMIN_PASSWORD"):
        run(["/usr/local/sbin/signage-admin-passwd", "--stdin"], stdin=s["ADMIN_PASSWORD"] + "\n")
        done.append("ADMIN_PASSWORD")
    if s.get("MAINTENANCE_PASSWORD"):
        run(["/usr/local/sbin/signage-admin-passwd", "--maintenance", "--stdin"],
            stdin=s["MAINTENANCE_PASSWORD"] + "\n")
        done.append("MAINTENANCE_PASSWORD")
    if done:
        erase_secrets(done)
        log("passwords set and erased from kiosk.txt: %s" % ", ".join(done))
    if not os.path.exists("/var/lib/signage/admin/password") or \
            not os.path.getsize("/var/lib/signage/admin/password"):
        log("WARNING: no web admin password yet. Put one in ADMIN_PASSWORD and run onboarding again, "
            "or run: sudo signage-admin-passwd")


def address():
    try:
        ip = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()[0]
    except (IndexError, OSError):
        ip = "<pi-address>"
    return "https://%s:8443/  (or https://%s.local:8443/)" % (ip, socket.gethostname())


def main(argv):
    if os.geteuid() != 0:
        print("Run as root: sudo bash %s/onboard.sh" % HERE, file=sys.stderr)
        return 1
    no_reboot = "--no-reboot" in argv
    log("=== Signavela onboarding (from %s) ===" % ROOT)
    try:
        s = read_settings()
        c = check_settings(s)
        reboot = c["reboot"] and not no_reboot
        log("kiosk user: %s" % c["user"])
        wait_for_network()
        desktop(c["user"])
        log("running the installer (this takes several minutes)")
        cmd = ["bash", os.path.join(ROOT, "install", "install.sh")]
        if reboot:
            cmd.append("--no-restart")
        run(cmd, env={"LAUNCH_USER": c["user"]})
        allow_networks(c["nets"])
        apply_settings(s, c)
        passwords(s)
        if reboot and not os.path.exists("/var/lib/signage/cache/current"):
            run(["runuser", "-u", "signage-admin", "--", "touch", "/var/lib/signage/requests/rebuild-cache"])
            log("first offline copy queued (starts after the restart)")
    except Fail as e:
        log("FAILED: %s" % e)
        log("Fix the problem, then restart the Pi (automatic setup retries at every start until it "
            "succeeds), or run: sudo bash %s/onboard.sh" % HERE)
        return 1
    with open(DONE, "w", encoding="utf-8") as f:
        f.write(dt.datetime.now().isoformat(timespec="seconds") + "\n")
    subprocess.run(["systemctl", "disable", SERVICE], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=False)
    log("DONE. Web admin: %s" % address())
    if reboot:
        log("restarting the Pi in 10 seconds")
        time.sleep(10)
        subprocess.run(["systemctl", "reboot"], check=False)
    else:
        log("restart the Pi to switch to the X11 desktop and start the screens: sudo reboot")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
