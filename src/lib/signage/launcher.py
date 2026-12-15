"""EEE signage launcher (v5). Single owner of Chromium, the HDMI outputs and HDMI-CEC.

Loop: every 5 s check signage.json for changes; every 30 s ("tick") decide the schedule, drive the
per-screen state machines, enforce CEC and write /run/signage/status.json.
Settings come from the web admin's signage.json, re-validated here (never trusted).
"""
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import threading
import time
import queue
import urllib.request
from urllib.parse import quote

from . import SCREENS, cdp, cec, display, holidays, jsonio, paths, schedule
from .configcheck import default_config, resolved_problem, validate

DEFAULTS = {
    "outputs": {"left": "HDMI-1", "right": "HDMI-2"},
    "cec": {"left": "/dev/cec0", "right": "/dev/cec1"},
    "ports": {"left": 9222, "right": 9223},
    "x": {"left": 0, "right": 1920},
    "mode": "1920x1080",
    "http_base": "http://127.0.0.1:8090",
    "tick_seconds": 30,
    "config_poll_seconds": 5,
    "splash_seconds": 60,
    "refresh_hours": 3,
    "cec_enforce_minutes": 15,
    "tv_poll_minutes": 5,
    "off_method": "cec",            # "cec", or "cec+blank" (after standby, also switch HDMI outputs off)
    "clock_grace_minutes": 10,
    "probe_timeout": 10,
    "chromium_extra_flags": ["--ozone-platform-hint=x11", "--use-gl=egl"],
    "profile_dir": "~/.cache/signage-chromium",
    "admin_port": 8443,
    "screenshot_seconds": 60,       # dashboard preview of each screen while on; 0 = off
}


def log(*a):
    print(dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def load_conf():
    conf = json.loads(json.dumps(DEFAULTS))
    try:
        with open(paths.LAUNCHER_CONF, encoding="utf-8") as f:
            over = json.load(f)
        for k, v in over.items():
            if k in conf:
                conf[k] = v
    except FileNotFoundError:
        pass
    except ValueError as e:
        log("[conf] ignoring invalid %s: %s" % (paths.LAUNCHER_CONF, e))
    return conf


def own_ips():
    try:
        return subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout.split()
    except (OSError, subprocess.TimeoutExpired):
        return []


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """Follow at most 5 redirects, re-applying the URL policy (incl. DNS) to every hop."""
    max_redirections = 5

    def __init__(self, own_ips):
        super().__init__()
        self.own_ips = own_ips

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if resolved_problem(newurl, self.own_ips):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def probe(url, timeout=10, own_ips=()):
    """Live check: final status 2xx after at most 5 redirects, every hop allowed by the URL policy
    (same rule as the admin's reachability check). Never raises."""
    try:
        if resolved_problem(url, own_ips):
            return False
        opener = urllib.request.build_opener(_CheckedRedirect(own_ips))
        req = urllib.request.Request(url, headers={"User-Agent": "EEE-Signage/5"})
        with opener.open(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def cert_fingerprint():
    try:
        with open(paths.TLS_CERT, encoding="ascii") as f:
            der = ssl.PEM_cert_to_DER_cert(f.read())
        h = hashlib.sha256(der).hexdigest().upper()
        return ":".join(h[i:i + 2] for i in range(0, len(h), 2))
    except (OSError, ValueError):
        return None


def placeholder_url(base, screen, reason, url=""):
    q = "screen=%s&reason=%s" % (screen, reason)
    if url:
        q += "&url=" + quote(url, safe="")
    return base + "/player/placeholder.html?" + q


def web_target(kind, for_url, ups, url, error_page, cache_url, placeholder):
    """Pure decision for a screen in web mode.
    kind/for_url: what the screen shows now and for which configured URL.
    ups: consecutive successful probes (0 = last probe failed).
    Returns (kind, navigation URL)."""
    fallback = ("cache", cache_url) if cache_url else ("placeholder", placeholder)
    if for_url != url or kind not in ("live", "cache", "placeholder"):
        # First decision for this URL (boot, URL change, back from gallery).
        return ("live", url) if ups >= 1 else fallback
    if kind == "live":
        # A loaded live page stays (it is in memory) unless Chromium shows its error page.
        return fallback if error_page else ("live", url)
    if ups >= 2:
        return "live", url
    return fallback


class Screen:
    def __init__(self, name, conf):
        self.name = name
        self.port = conf["ports"][name]
        self.x = conf["x"][name]
        self.output = conf["outputs"][name]
        self.cec_dev = conf["cec"][name]
        self.profile = os.path.join(os.path.expanduser(conf["profile_dir"]), name)
        self.extra = list(conf["chromium_extra_flags"])
        self.proc = None
        self.kind, self.nav_url, self.for_url = "starting", None, None
        self.ups = 0
        self.last_nav = 0.0
        self.dead_checks = 0

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def launch(self, url):
        exe = shutil.which("chromium") or shutil.which("chromium-browser")
        if not exe:
            log("[%s] chromium not found" % self.name)
            return
        os.makedirs(self.profile, exist_ok=True)
        for f in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            try:
                os.unlink(os.path.join(self.profile, f))
            except FileNotFoundError:
                pass
        args = [exe, "--kiosk", "--noerrdialogs", "--disable-infobars", "--no-first-run",
                "--password-store=basic", "--disable-session-crashed-bubble", "--hide-crash-restore-bubble",
                "--disable-features=Translate", "--autoplay-policy=no-user-gesture-required",
                "--check-for-update-interval=31536000",
                "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=%d" % self.port,
                "--user-data-dir=%s" % self.profile, "--class=signage-%s" % self.name,
                "--window-position=%d,0" % self.x, "--window-size=1920,1080"] + self.extra + [url]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
        self.kind, self.nav_url, self.for_url, self.ups = "starting", url, None, 0
        self.last_nav = time.monotonic()
        self.dead_checks = 0
        log("[%s] chromium started pid=%d" % (self.name, self.proc.pid))

    def kill(self):
        if self.proc is None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.proc = None


class CecWorker(threading.Thread):
    """Serializes all cec-ctl use. Actions: wake, standby, enforce-on, enforce-off, poll, and
    ("tv-on" | "tv-off", screen) from the dashboard's power button. A screen in `hold` (set by that
    button) is skipped by enforce-on/enforce-off until the launcher clears it at the next
    scheduled change."""

    def __init__(self, devs, blank=None):
        super().__init__(daemon=True)
        self.devs = devs  # {screen: dev}
        self.blank = blank  # callable run after "standby" (off_method cec+blank)
        self.q = queue.Queue()
        self.state = {s: "unknown" for s in devs}
        self.hold = {}  # {screen: "on" | "off"} set by hand from the dashboard

    def put(self, action):
        self.q.put(action)

    def _poll(self, s):
        st = cec.power_state(self.devs[s])
        if st != self.state[s]:
            log("[cec] %s TV (%s): %s -> %s" % (s, self.devs[s], self.state[s], st))
        self.state[s] = st
        return st

    def run(self):
        while True:
            a = self.q.get()
            try:
                if isinstance(a, tuple):  # one TV, by hand
                    act, s = a
                    dev = self.devs[s]
                    log("[cec] %s TV: %s requested from the dashboard" % (s, act))
                    if act == "tv-on":
                        for attempt in range(3):
                            cec.wake(dev)
                            time.sleep(5)
                            if self._poll(s) in ("on", "to-on"):
                                break
                    else:
                        cec.standby(dev)
                        time.sleep(5)
                        self._poll(s)
                    continue
                for s, dev in self.devs.items():
                    if a in ("enforce-on", "enforce-off") and s in self.hold:
                        continue
                    if a == "wake":
                        for attempt in range(3):
                            cec.wake(dev)
                            time.sleep(5)
                            if self._poll(s) in ("on", "to-on"):
                                break
                    elif a == "enforce-on" and self._poll(s) in ("standby", "to-standby", "no-reply"):
                        cec.wake(dev)  # one attempt per enforce interval (no-reply TVs may still listen)
                        time.sleep(5)
                        self._poll(s)
                    elif a == "standby" or (a == "enforce-off" and self._poll(s) in ("on", "to-on")):
                        cec.standby(dev)
                        time.sleep(5)
                        self._poll(s)
                    elif a == "poll":
                        self._poll(s)
                if a == "standby" and self.blank:
                    self.blank()  # outputs off only after every TV got its standby
            except Exception as e:  # never let the worker die
                log("[cec] error during %s: %s" % (a, e))


class Launcher:
    def __init__(self):
        self.conf = load_conf()
        self.base = self.conf["http_base"]
        self.screens = {s: Screen(s, self.conf) for s in SCREENS}
        o = self.conf["outputs"]
        blank = (lambda: display.disable(o["left"], o["right"])) if "blank" in self.conf["off_method"] else None
        self.cec = CecWorker({s: self.conf["cec"][s] for s in SCREENS}, blank)
        self.cfg = default_config()
        self.cfg_mtime = None
        self.cfg_error = None
        self.ips = own_ips()
        self.t0 = time.monotonic()
        self.applied = None
        self.sched = {"state": "unknown", "reason": "starting"}
        self.clock_synced = None
        self.last_enforce = self.last_tv_poll = self.last_place = self.last_outputs = 0.0
        self.last_shot = 0.0
        self.shot_job = None
        self.hol_url, self.hol_next, self.hol_job, self.hol_status = None, 0.0, None, None
        self.throttled, self.last_throttle = None, 0.0
        self.images_mtime = None
        self.fingerprint = cert_fingerprint()
        self.browser_version = None  # from Chromium's /json/version, for the admin's System page
        self.stop = False
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)  # 2 probes + screenshots + holidays

    # --- config -------------------------------------------------------------------------
    def load_config(self, initial=False):
        try:
            mtime = os.stat(paths.CONFIG_FILE).st_mtime_ns
        except FileNotFoundError:
            mtime = None
        if not initial and mtime == self.cfg_mtime:
            return False
        self.cfg_mtime = mtime
        data, errs = None, ["signage.json missing"]
        if mtime is not None:
            try:
                data = jsonio.read_json(paths.CONFIG_FILE)
                errs = validate(data, self.ips)
            except Exception as e:
                errs = ["signage.json cannot be read (%s)" % e]
        if not errs:
            self.cfg, self.cfg_error = data, None
            try:
                jsonio.atomic_write_json(paths.CONFIG_GOOD, data)
            except OSError as e:
                log("[config] cannot save last good copy: %s" % e)
            log("[config] applied revision %s" % data.get("revision"))
            return True
        self.cfg_error = "; ".join(errs[:3])
        log("[config] rejected: %s" % self.cfg_error)
        if initial:
            try:
                good = jsonio.read_json(paths.CONFIG_GOOD)
            except Exception as e:
                log("[config] last good copy unreadable: %s" % e)
                good = None
            if good is not None and not validate(good, self.ips):
                self.cfg = good
                log("[config] using last good copy, revision %s" % good.get("revision"))
            else:
                self.cfg = default_config()
                log("[config] using built-in defaults")
        return initial

    def write_playlists(self):
        try:
            existing = set(os.listdir(paths.IMAGES_DIR))
        except FileNotFoundError:
            existing = set()
        for s in SCREENS:
            g = self.cfg["screens"][s]["gallery"]
            obj = {"revision": self.cfg.get("revision"), "slide_seconds": g["slide_seconds"],
                   "images": [i for i in g["images"] if i in existing]}
            try:
                jsonio.atomic_write_json(paths.playlist_file(s), obj)
            except OSError as e:
                log("[gallery] cannot write playlist %s: %s" % (s, e))

    def images_changed(self):
        try:
            m = os.stat(paths.IMAGES_DIR).st_mtime_ns
        except FileNotFoundError:
            m = None
        changed = m != self.images_mtime
        self.images_mtime = m
        return changed

    def manifest(self):
        return jsonio.read_json(os.path.join(paths.CACHE_CURRENT, "manifest.json"), {}) or {}

    def cache_url(self, s, url, man):
        e = (man.get("screens") or {}).get(s) or {}
        if e.get("url") == url and e.get("entry"):
            # ?v= changes with every build, so a screen showing the cache re-navigates after a swap.
            return self.base + "/cache/" + quote(e["entry"]) + "?v=" + quote(str(man.get("built_at", "")), safe="")
        return None

    # --- schedule & TVs -----------------------------------------------------------------
    def clock_ok(self):
        if os.environ.get("SIGNAGE_FAKE_NOW"):
            return True
        try:
            out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            return out == "yes"
        except (OSError, subprocess.TimeoutExpired):
            return False

    def decide(self):
        d = schedule.decide(self.cfg)
        self.clock_synced = self.clock_ok()
        if not self.clock_synced and time.monotonic() - self.t0 < self.conf["clock_grace_minutes"] * 60:
            last = jsonio.read_json(paths.LAST_SCHEDULE, {}) or {}
            return {"state": self.applied or last.get("state") or "unknown", "reason": "clock-unsynced",
                    "note": "", "next_change": None, "hold": True}
        return d

    def apply_state(self, state):
        if state == self.applied or state not in ("on", "off"):
            return
        log("[schedule] screens %s -> %s (%s)" % (self.applied or "boot", state, self.sched.get("reason")))
        if self.cec.hold:
            log("[schedule] manual TV power settings end: %s" % self.cec.hold)
            self.cec.hold.clear()
        o = self.conf["outputs"]
        if state == "on":
            display.enable(o["left"], o["right"], self.conf["mode"])
            self.last_place = 0.0
            self.cec.put("wake")
        else:
            self.cec.put("standby")
        self.applied = state
        self.last_enforce = time.monotonic()
        try:
            jsonio.atomic_write_json(paths.LAST_SCHEDULE, {"state": state, "at": dt.datetime.now().astimezone().isoformat()})
        except OSError:
            pass

    # --- screens ------------------------------------------------------------------------
    def place_windows(self):
        for s in self.screens.values():
            if s.alive():
                w = display.find_window("signage-" + s.name, s.proc.pid)
                if w and display.place(w, s.x):
                    log("[display] moved %s window to x=%d" % (s.name, s.x))
        self.last_place = time.monotonic()

    def check_outputs(self):
        """Re-enable an HDMI output whose TV was off at boot or switched off and on again.

        X leaves an output without a mode when its TV gives no hotplug at start-up; the TV then
        shows "no signal" even after it comes on, and the right window cannot be placed."""
        self.last_outputs = time.monotonic()
        o = self.conf["outputs"]
        state = display.outputs()
        dark = [n for n in (o["left"], o["right"]) if state.get(n, {}).get("connected") and not state[n]["active"]]
        if dark:
            log("[display] %s connected without a picture: re-enabling outputs" % ", ".join(dark))
            display.enable(o["left"], o["right"], self.conf["mode"])
            self.last_place = time.monotonic() - 295  # place the windows again in ~5 s

    def navigate(self, s, kind, url, for_url):
        try:
            cdp.navigate(s.port, url)
        except Exception as e:
            log("[%s] navigate to %s failed: %s" % (s.name, url, e))
            s.kind, s.nav_url, s.for_url = "error", None, None
            return
        log("[%s] %s -> %s %s" % (s.name, s.kind, kind, url))
        s.kind, s.nav_url, s.for_url = kind, url, for_url
        s.last_nav = time.monotonic()

    def tick_screens(self):
        splash = time.monotonic() - self.t0 < self.conf["splash_seconds"]
        man = self.manifest()
        t = schedule.now()
        modes = {n: schedule.effective_mode(self.cfg["screens"][n], t) for n in SCREENS}
        web = {n: self.cfg["screens"][n]["url"] for n in SCREENS if modes[n] == "web"}
        futs = {n: self.pool.submit(probe, u, self.conf["probe_timeout"], tuple(self.ips)) for n, u in web.items()}
        for n, s in self.screens.items():
            sc = self.cfg["screens"][n]
            ok = futs[n].result() if n in futs else False
            if not s.alive():
                log("[%s] browser not running; relaunching" % n)
                s.launch(placeholder_url(self.base, n, "starting"))
                self.last_place = 0.0
                continue
            if not cdp.alive(s.port):
                s.dead_checks += 1
                if s.dead_checks >= 2:
                    log("[%s] DevTools not answering twice; restarting browser" % n)
                    s.kill()
                    s.launch(placeholder_url(self.base, n, "starting"))
                    self.last_place = 0.0
                continue
            s.dead_checks = 0
            if splash:
                continue
            try:
                cur = cdp.current_url(s.port)
            except Exception:
                cur = ""
            error_page = cur.startswith("chrome-error://")
            if error_page and s.kind != "live":
                # A cache/gallery/placeholder page failed to load (e.g. local server restarting): re-decide.
                log("[%s] error page while showing %s; re-navigating" % (n, s.kind))
                s.kind, s.nav_url, s.for_url = "error", None, None
            if modes[n] == "gallery":
                target = ("gallery", self.base + "/player/index.html?screen=" + n, None)
            else:
                url = sc["url"]
                s.ups = s.ups + 1 if ok else 0
                kind, nav = web_target(s.kind, s.for_url, s.ups, url, error_page,
                                       self.cache_url(n, url, man), placeholder_url(self.base, n, "no-cache", url))
                target = (kind, nav, url)
            kind, nav, for_url = target
            if (kind, nav) != (s.kind, s.nav_url) or for_url != s.for_url:
                self.navigate(s, kind, nav, for_url)
            elif kind == "live" and ok and time.monotonic() - s.last_nav > self.conf["refresh_hours"] * 3600:
                try:
                    cdp.reload(s.port)
                    s.last_nav = time.monotonic()
                    log("[%s] periodic reload" % n)
                except Exception as e:
                    log("[%s] reload failed: %s" % (n, e))

    # --- status ---------------------------------------------------------------------------
    def write_status(self):
        man = self.manifest()
        scr = {}
        for n, s in self.screens.items():
            sc = self.cfg["screens"][n]
            showing = s.kind if s.alive() else "browser-down"
            scr[n] = {"mode": schedule.effective_mode(sc), "base_mode": sc["mode"],
                      "window": schedule.window_state(sc, schedule.now()), "showing": showing, "url": sc["url"],
                      "images": len(sc["gallery"]["images"]),
                      "browser_pid": s.proc.pid if s.alive() else None,
                      "cache_matches_url": self.cache_url(n, sc["url"], man) is not None}
        if shutil.which("vcgencmd") and time.monotonic() - self.last_throttle > 300:
            # Firmware power/throttle flags; the admin cannot run vcgencmd (no video group, PrivateDevices).
            self.last_throttle = time.monotonic()
            try:
                out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5).stdout
                self.throttled = out.strip().split("=", 1)[1] if out.startswith("throttled=") else None
            except (OSError, subprocess.SubprocessError):
                self.throttled = None
        if self.browser_version is None:
            for scrn in self.screens.values():
                if scrn.alive():
                    try:
                        self.browser_version = str(cdp.http_json(scrn.port, "/json/version", 2).get("Browser") or "")[:80] or None
                    except Exception:
                        pass
                    break
        try:
            free = shutil.disk_usage(paths.VAR_DIR).free // (1024 * 1024)
        except OSError:
            free = None
        host = socket.gethostname()
        st = {
            "heartbeat_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "hostname": host, "ip": self.ips,
            "admin_url": "https://%s.local:%d/" % (host, self.conf["admin_port"]),
            "cert_fingerprint": self.fingerprint,
            "schedule": {k: self.sched.get(k) for k in ("state", "reason", "note", "next_change", "until")},
            "applied_state": self.applied,
            "clock_synced": self.clock_synced,
            "config_revision": self.cfg.get("revision"), "config_error": self.cfg_error,
            "screens": scr, "tv": dict(self.cec.state),
            "disk_free_mb": free, "cache": {"built_at": man.get("built_at")},
            "browser_version": self.browser_version,
            "holidays": self.hol_status,
            "throttled": self.throttled,
            "tv_hold": dict(self.cec.hold),
        }
        try:
            jsonio.atomic_write_json(paths.STATUS_FILE, st)
        except OSError as e:
            log("[status] cannot write: %s" % e)

    # --- main -----------------------------------------------------------------------------
    def handle_controls(self):
        """Dashboard buttons: TV power for one screen, reload its page, or take a new picture."""
        for n, s in self.screens.items():
            p = paths.control_request(n)
            if not os.path.exists(p):
                continue
            try:
                req = jsonio.read_json(p, {}) or {}
            except Exception:
                req = {}
            try:
                os.remove(p)
            except OSError:
                pass
            act = req.get("action") if isinstance(req, dict) else None
            if act not in paths.CONTROL_ACTIONS:
                log("[%s] ignored control request %r" % (n, req))
                continue
            log("[%s] dashboard: %s" % (n, act))
            if act in ("tv-on", "tv-off"):
                self.cec.hold[n] = "on" if act == "tv-on" else "off"
                self.cec.put((act, n))
            elif act == "reload" and s.alive():
                port = s.port
                self.pool.submit(lambda port=port, n=n: self._reload(n, port))
            elif act == "picture" and s.alive():
                port = s.port
                self.pool.submit(lambda port=port, n=n: self._capture(n, port))

    def _reload(self, n, port):
        try:
            cdp.reload(port)
            log("[%s] page reloaded from the dashboard" % n)
        except Exception as e:
            log("[%s] reload failed: %s" % (n, e))
        time.sleep(5)  # let the page draw, then refresh the dashboard picture
        self._capture(n, port)

    def _capture(self, n, port):
        try:
            jsonio.atomic_write_bytes(paths.screenshot_file(n), cdp.screenshot(port), mode=0o640)
        except Exception as e:  # preview only: never affects the screens
            log("[%s] screenshot failed: %s" % (n, e))

    def picture_soon(self, delay=10):
        """Retake the dashboard pictures `delay` seconds from now (after a settings change),
        instead of waiting for the regular interval."""
        every = self.conf["screenshot_seconds"]
        if every:
            self.last_shot = min(self.last_shot, time.monotonic() - every + delay)

    def capture_screens(self, now):
        """Preview pictures for the dashboard, taken in the worker pool so a slow capture never
        delays the main loop. Skipped while the screens are off and during the start-up splash."""
        every = self.conf["screenshot_seconds"]
        if (not every or self.applied != "on" or now - self.last_shot < every
                or now - self.t0 < self.conf["splash_seconds"]
                or (self.shot_job is not None and not self.shot_job.done())):
            return
        self.last_shot = now
        ports = {n: s.port for n, s in self.screens.items() if s.alive()}

        def job():
            for n, port in ports.items():
                self._capture(n, port)
        self.shot_job = self.pool.submit(job)

    def tick_holidays(self, now):
        """Download the holiday calendar daily (hourly after a failure; at once when the address
        changes or the admin asks). Runs in the worker pool; the schedule reads the stored file."""
        s = holidays.settings(self.cfg)
        asked = os.path.exists(paths.HOLIDAYS_REQUEST)
        if not s["enabled"]:
            self.hol_status, self.hol_url = None, None
            if asked:
                try:
                    os.remove(paths.HOLIDAYS_REQUEST)
                except OSError:
                    pass
            return
        if self.hol_job is not None and not self.hol_job.done():
            return
        if not (asked or s["url"] != self.hol_url or now >= self.hol_next):
            return
        if asked:
            try:
                os.remove(paths.HOLIDAYS_REQUEST)
            except OSError:
                pass
        url, ips = s["url"], tuple(self.ips)
        self.hol_url, self.hol_next = url, now + holidays.REFRESH_FAIL

        def job():
            ok, msg = holidays.refresh(url, schedule.now().date(), ips)
            log("[holidays] %s: %s" % ("updated" if ok else "download failed", msg))
            self.hol_status = {"checked_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                               "ok": ok, "message": msg, "url": url}
            self.hol_next = time.monotonic() + (holidays.REFRESH_OK if ok else holidays.REFRESH_FAIL)
        self.hol_job = self.pool.submit(job)

    def tick(self):
        self.ips = own_ips() or self.ips
        display.no_blanking()  # the desktop session may re-enable blanking after start-up
        self.tick_holidays(time.monotonic())
        self.sched = self.decide()
        if not self.sched.get("hold"):
            self.apply_state(self.sched["state"])
        now = time.monotonic()
        if self.applied and now - self.last_enforce > self.conf["cec_enforce_minutes"] * 60:
            self.cec.put("enforce-on" if self.applied == "on" else "enforce-off")
            self.last_enforce = now
        elif now - self.last_tv_poll > self.conf["tv_poll_minutes"] * 60:
            self.cec.put("poll")
            self.last_tv_poll = now
        self.tick_screens()
        self.capture_screens(now)
        if self.applied == "on" and now - self.last_outputs > 60:
            self.check_outputs()
        if self.applied != "off" and now - self.last_place > 300:
            self.place_windows()
        self.write_status()

    def run(self):
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, "stop", True))
        log("[launcher] starting v5")
        for _ in range(90):
            if display.x_ready():
                break
            time.sleep(2)
        else:
            log("[launcher] X display not ready after 180 s; continuing")
        display.no_blanking()
        if shutil.which("unclutter"):
            subprocess.Popen(["unclutter", "-idle", "1", "-root"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        o = self.conf["outputs"]
        display.enable(o["left"], o["right"], self.conf["mode"])
        self.load_config(initial=True)
        self.write_playlists()
        self.images_changed()
        self.cec.start()
        for n, s in self.screens.items():
            s.launch(placeholder_url(self.base, n, "starting"))
        self.write_status()
        time.sleep(8)
        self.place_windows()
        next_tick = 0.0
        while not self.stop:
            force = False
            try:
                if self.load_config():
                    self.write_playlists()
                    force = True
                    self.picture_soon()
                if self.images_changed():
                    self.write_playlists()
                    self.picture_soon()
                self.handle_controls()
                self.capture_screens(time.monotonic())  # cheap check; takes pictures when due
            except Exception as e:  # never let the loop die
                log("[launcher] config/playlist/control error: %r" % e)
            if force or time.monotonic() >= next_tick:
                try:
                    self.tick()
                except Exception as e:
                    log("[launcher] tick error: %r" % e)
                next_tick = time.monotonic() + self.conf["tick_seconds"]
            time.sleep(self.conf["config_poll_seconds"])
        log("[launcher] stopping")
        for s in self.screens.values():
            s.kill()


def main():
    Launcher().run()
