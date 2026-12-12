"""Emergency remote access (SSH / VNC) for a limited time, requested from the web admin.

Runs as root (signage-remote-access.service, started by a path unit when a request appears and by a
timer every minute). The web admin is NOT trusted: it only forwards the operator's request,
including the maintenance password, in a 0600 file. This helper alone can read the maintenance
password hash (/etc/signage/maintenance-password, root 0600), so a compromised web admin cannot open
SSH or VNC. Failed maintenance passwords are counted here, in root-only state, and lock the feature.

Windows always end: at "until" the service goes back to its previous state (or to the configured
baseline), including after a reboot."""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

from . import jsonio, paths

DURATIONS = (30, 60, 120, 240, 480)  # minutes offered in the UI
DEFAULT_CONF = {
    "services": {
        "ssh": {"label": "SSH (remote terminal)", "units": ["ssh.service", "ssh.socket"], "port": 22,
                "baseline": "unchanged"},
        "vnc": {"label": "VNC (remote desktop)", "units": ["vncserver-x11-serviced.service", "wayvnc.service"],
                "port": 5900, "baseline": "unchanged"},
    },
    "max_minutes": 480,
    "fail_limit": 3,          # wrong maintenance passwords ...
    "fail_window": 3600,      # ... within this many seconds ...
    "lockout": 3600,          # ... lock the feature for this long (doubles on each repeat, max 24 h)
}
ID_RE = re.compile(r"^[A-Za-z0-9-]{8,40}$")
MAX_REQUEST_BYTES = 8192


def log(msg):
    print("[remote-access] " + msg, flush=True)


def iso(epoch):
    return dt.datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def load_conf():
    conf = json.loads(json.dumps(DEFAULT_CONF))
    try:
        user = jsonio.read_json(paths.REMOTE_CONF) or {}
    except Exception as e:
        log("ignoring unreadable %s: %s" % (paths.REMOTE_CONF, e))
        user = {}
    for k, v in user.items():
        if k == "services" and isinstance(v, dict):
            for name, sv in v.items():
                if isinstance(sv, dict) and re.match(r"^[a-z]{2,10}$", name):
                    conf["services"].setdefault(name, {}).update(sv)
        elif k in conf and isinstance(v, int):
            conf[k] = v
    for sv in conf["services"].values():
        if sv.get("baseline") not in ("on", "off", "unchanged"):
            sv["baseline"] = "unchanged"
    return conf


class Systemd:
    """Thin wrapper so tests can substitute a fake."""

    def _run(self, *args):
        return subprocess.run(["systemctl"] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, check=False)

    def exists(self, unit):
        r = self._run("list-unit-files", "--no-legend", unit)
        return r.returncode == 0 and bool(r.stdout.strip())

    def active(self, unit):
        return self._run("is-active", "--quiet", unit).returncode == 0

    def start(self, unit):
        return self._run("start", unit).returncode == 0

    def stop(self, unit):
        return self._run("stop", unit).returncode == 0

    def enable_now(self, unit):
        return self._run("enable", "--now", unit).returncode == 0

    def disable_now(self, unit):
        return self._run("disable", "--now", unit).returncode == 0


def pick_unit(sv, sysd):
    """First installed unit of the service, or None if none is installed."""
    for u in sv.get("units", []):
        if sysd.exists(u):
            return u
    return None


def verify_maintenance(password):
    from signage_admin import auth  # same scrypt format as the admin password
    try:
        with open(paths.MAINT_PASSWORD_FILE, encoding="ascii") as f:
            stored = f.read().strip()
    except FileNotFoundError:
        return None
    return auth.verify_password(password or "", stored)


class Helper:
    def __init__(self, conf=None, sysd=None, clock=time.time, verify=verify_maintenance):
        self.conf = conf or load_conf()
        self.sysd = sysd or Systemd()
        self.clock = clock
        self.verify = verify
        try:
            st = jsonio.read_json(paths.REMOTE_STATE) or {}
        except Exception:
            st = {}
        self.state = {"windows": st.get("windows") if isinstance(st.get("windows"), dict) else {},
                      "fails": [x for x in st.get("fails", []) if isinstance(x, (int, float))],
                      "locked_until": st.get("locked_until") or 0,
                      "lockouts": [x for x in st.get("lockouts", []) if isinstance(x, (int, float))],
                      "last_result": st.get("last_result")}

    # --- results -------------------------------------------------------------------------
    def result(self, rid, ok, message, service=None):
        self.state["last_result"] = {"id": rid, "ok": ok, "message": message, "service": service,
                                     "at": iso(self.clock())}
        log("%s: %s" % ("ok" if ok else "refused", message))

    # --- request handling ----------------------------------------------------------------
    def read_request(self):
        p = paths.REMOTE_REQUEST
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            return None
        try:
            if not os.path.isfile(p) or os.path.islink(p) or st.st_size > MAX_REQUEST_BYTES:
                return {}
            with open(p, encoding="utf-8") as f:
                req = json.load(f)
            return req if isinstance(req, dict) else {}
        except Exception:
            return {}
        finally:
            try:
                os.unlink(p)  # never leave the password on disk
            except OSError:
                pass

    def handle(self, req):
        now = self.clock()
        rid = req.get("id") if isinstance(req.get("id"), str) and ID_RE.match(req.get("id")) else None
        action, name = req.get("action"), req.get("service")
        svcs = self.conf["services"]
        if rid is None or action not in ("enable", "disable") or name not in svcs:
            return self.result(rid, False, "Invalid request.")
        sv = svcs[name]
        if action == "disable":
            if name in self.state["windows"]:
                self.end_window(name, "turned off from the admin page")
            return self.result(rid, True, "%s turned off." % sv["label"], name)

        if self.state["locked_until"] > now:
            return self.result(rid, False, "Emergency access is locked after wrong maintenance passwords. "
                                           "Try again after %s." % iso(self.state["locked_until"]), name)
        ok = self.verify(req.get("password"))
        if ok is None:
            return self.result(rid, False, "No maintenance password is set on the Pi "
                                           "(sudo signage-admin-passwd --maintenance).", name)
        if not ok:
            fails = [t for t in self.state["fails"] if now - t < self.conf["fail_window"]] + [now]
            self.state["fails"] = fails
            left = self.conf["fail_limit"] - len(fails)
            print("signage-remote-access: maintenance password failed from %s" % _clean_ip(req.get("ip")),
                  file=sys.stderr, flush=True)
            if left <= 0:
                recent = [t for t in self.state["lockouts"] if now - t < 86400] + [now]
                self.state["lockouts"] = recent
                span = min(86400, self.conf["lockout"] * 2 ** (len(recent) - 1))
                self.state["locked_until"] = now + span
                self.state["fails"] = []
                return self.result(rid, False, "Wrong maintenance password. Emergency access is now locked "
                                               "until %s." % iso(now + span), name)
            return self.result(rid, False, "Wrong maintenance password (%d attempt%s left)."
                               % (left, "" if left == 1 else "s"), name)
        self.state["fails"] = []

        minutes = req.get("minutes")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes not in DURATIONS \
                or minutes > self.conf["max_minutes"]:
            return self.result(rid, False, "Invalid duration.", name)
        unit = pick_unit(sv, self.sysd)
        if unit is None:
            return self.result(rid, False, "%s is not installed on the Pi." % sv["label"], name)
        win = self.state["windows"].get(name)
        prior = win["prior"] if win else ("active" if self.sysd.active(unit) else "inactive")
        if not self.sysd.start(unit):
            return self.result(rid, False, "%s could not be started (see journalctl -u %s)." % (sv["label"], unit), name)
        until = now + minutes * 60
        self.state["windows"][name] = {"unit": unit, "until": until, "prior": prior, "since": now,
                                       "ip": _clean_ip(req.get("ip")), "note": str(req.get("note") or "")[:200]}
        return self.result(rid, True, "%s is on until %s." % (sv["label"], iso(until)), name)

    # --- windows -------------------------------------------------------------------------
    def end_window(self, name, why):
        win = self.state["windows"].pop(name, None)
        sv = self.conf["services"].get(name, {})
        unit = (win or {}).get("unit") or pick_unit(sv, self.sysd)
        if unit is None:
            return
        base = sv.get("baseline", "unchanged")
        if base == "on":
            self.sysd.enable_now(unit)
        elif base == "off" or (win and win.get("prior") == "inactive"):
            self.sysd.stop(unit)
            if base == "off":
                self.sysd.disable_now(unit)
        log("%s window ended (%s)" % (name, why))

    def reconcile(self):
        now = self.clock()
        for name in list(self.state["windows"]):
            win = self.state["windows"][name]
            if name not in self.conf["services"] or not isinstance(win.get("until"), (int, float)) \
                    or win["until"] <= now:
                self.end_window(name, "time is up")
            elif not self.sysd.active(win["unit"]):  # e.g. after a reboot inside the window
                self.sysd.start(win["unit"])
        for name, sv in self.conf["services"].items():
            if name in self.state["windows"] or sv["baseline"] == "unchanged":
                continue
            unit = pick_unit(sv, self.sysd)
            if unit is None:
                continue
            if sv["baseline"] == "off" and self.sysd.active(unit):
                self.sysd.disable_now(unit)
                log("%s stopped (baseline off)" % name)
            elif sv["baseline"] == "on" and not self.sysd.active(unit):
                self.sysd.enable_now(unit)
                log("%s started (baseline on)" % name)

    def status(self):
        now = self.clock()
        out = {"updated_at": iso(now), "services": {}, "last_result": self.state["last_result"],
               "locked_until": iso(self.state["locked_until"]) if self.state["locked_until"] > now else None,
               "durations": [m for m in DURATIONS if m <= self.conf["max_minutes"]],
               "maintenance_password_set": os.path.exists(paths.MAINT_PASSWORD_FILE)}
        for name, sv in self.conf["services"].items():
            unit = pick_unit(sv, self.sysd)
            win = self.state["windows"].get(name)
            out["services"][name] = {
                "label": sv["label"], "installed": unit is not None, "port": sv.get("port"),
                "active": bool(unit and self.sysd.active(unit)), "baseline": sv["baseline"],
                "until": iso(win["until"]) if win else None, "opened_from": win.get("ip") if win else None}
        return out

    def save(self):
        jsonio.atomic_write_json(paths.REMOTE_STATE, self.state, mode=0o600)
        try:
            jsonio.atomic_write_json(paths.REMOTE_STATUS, self.status(), mode=0o640)
        except OSError as e:
            log("cannot write status: %s" % e)

    def run(self):
        req = self.read_request()
        if req is not None:
            self.handle(req)
        self.reconcile()
        self.save()


def _clean_ip(ip):
    return ip if isinstance(ip, str) and re.match(r"^[0-9a-fA-F:.]{2,45}$", ip) else "?"


def main(argv=None):
    if os.geteuid() != 0:
        print("must run as root", file=sys.stderr)
        return 1
    with jsonio.file_lock(paths.REMOTE_STATE + ".lock"):
        Helper().run()
    return 0
