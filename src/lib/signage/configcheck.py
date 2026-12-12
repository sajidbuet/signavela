"""Validation of signage.json. Used by the web admin before saving and by the launcher before
applying (the launcher never trusts what the admin wrote).

CLI:  python3 -m signage.configcheck FILE   -> exit 0 if valid, else 1 with reasons on stderr.
"""
import copy
import datetime as dt
import ipaddress
import json
import re
import socket
import sys
from urllib.parse import urlsplit

from . import SCREENS

DAYS = ("sat", "sun", "mon", "tue", "wed", "thu", "fri")
MAX_URL = 2048
MAX_IMAGES_PER_SCREEN = 500
MAX_EXCEPTIONS = 400
MAX_NOTE = 200
MAX_OVERRIDE_DAYS = 7
MAX_WINDOW_DAYS = 366  # scheduled slideshow: longest start-to-end span
SLIDE_MIN, SLIDE_MAX = 3, 120
DEFAULT_ON_HOURS = ["08:00", "19:00"]

IMAGE_NAME_RE = re.compile(r"^[0-9a-f]{12}\.jpg$")
HM_RE = re.compile(r"^([01]\d|2[0-4]):(00|15|30|45)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DEFAULT_CONFIG = {
    "version": 1,
    "revision": 0,
    "updated_at": None,
    "screens": {
        "left": {"mode": "web", "url": "https://eee.buet.ac.bd/people/faculty-slideshow",
                 "gallery": {"images": [], "slide_seconds": 10}},
        "right": {"mode": "web", "url": "https://eee.buet.ac.bd/about/event-showcase",
                  "gallery": {"images": [], "slide_seconds": 10}},
    },
    "schedule": {
        "weekly": {d: (None if d in ("thu", "fri") else list(DEFAULT_ON_HOURS)) for d in DAYS},
        "exceptions": [],
        "override": None,
    },
    "cache": {"auto": "manual", "time": "03:00", "weekday": "fri", "monthday": 1, "set_at": None},
    "holidays": {"enabled": False, "observances": False,
                 "url": "https://calendar.google.com/calendar/ical/en.bd%23holiday%40group.v.calendar.google.com/public/basic.ics"},
}


def default_config():
    return copy.deepcopy(DEFAULT_CONFIG)


def hm_to_min(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def parse_iso(s):
    """Parse an ISO-8601 timestamp that must carry a UTC offset."""
    t = dt.datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise ValueError("timestamp without UTC offset")
    return t


_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]*|[0-9]+)$")


def _ip_forbidden(ip, own_ips):
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return "URL must not point at a local or special address"
    if str(ip) in set(own_ips):
        return "URL must not point at the Pi itself"
    return None


def url_problem(url, own_ips=()):
    """Return None if the URL is allowed, else a human-readable reason (no network access).
    Policy (decision 2026-12-11): any http(s) site, except loopback, link-local, unspecified,
    multicast addresses and the Pi's own addresses. Host names whose last label is numeric or hex
    (127.1, 2130706433, 0x7f000001, 0) are rejected unless they are a standard IP address, because
    browsers interpret them as IPv4 addresses."""
    if not isinstance(url, str) or not url.strip():
        return "URL is empty"
    if len(url) > MAX_URL:
        return "URL is longer than %d characters" % MAX_URL
    if any(c.isspace() for c in url) or any(ord(c) < 32 for c in url):
        return "URL must not contain spaces or control characters"
    try:
        parts = urlsplit(url)
        port = parts.port  # raises ValueError on a bad port
    except ValueError:
        return "URL is not valid"
    if parts.scheme not in ("http", "https"):
        return "URL must start with http:// or https://"
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        return "URL has no host name"
    if host == "localhost" or host.endswith(".localhost"):
        return "URL must not point at the Pi itself"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return _ip_forbidden(ip, own_ips)
    if _NUMERIC_LABEL.match(host.rsplit(".", 1)[-1]):
        return "URL has a numeric host that is not a standard IP address"
    del port
    return None


def resolved_problem(url, own_ips=(), timeout=5):
    """url_problem() plus a DNS check: every address the host resolves to must be allowed.
    Returns None if allowed or if the name does not resolve (reachability is checked elsewhere)."""
    p = url_problem(url, own_ips)
    if p:
        return p
    parts = urlsplit(url)
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(timeout)
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return None
    finally:
        socket.setdefaulttimeout(old)
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        except ValueError:
            continue
        p = _ip_forbidden(ip, own_ips)
        if p:
            return p + " (the name resolves to %s)" % ip
    return None


def _check_hours(v, where, errs):
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)):
        errs.append("%s: hours must be [\"HH:MM\", \"HH:MM\"]" % where)
        return
    for x in v:
        if not HM_RE.fullmatch(x) or hm_to_min(x) > 1440:
            errs.append("%s: time %r must be 00:00-24:00 in 15-minute steps" % (where, x))
            return
    if hm_to_min(v[0]) >= hm_to_min(v[1]):
        errs.append("%s: on-time must be before off-time" % where)


def validate(cfg, own_ips=()):
    """Return a list of problems (empty list = valid). Never raises, whatever the input."""
    try:
        return _validate(cfg, own_ips)
    except Exception as e:  # defensive: malformed input must never crash a caller
        return ["config could not be checked (%s)" % type(e).__name__]


def _validate(cfg, own_ips=()):
    errs = []
    if not isinstance(cfg, dict):
        return ["config is not a JSON object"]
    if cfg.get("version") != 1:
        errs.append("version must be 1")
    rev = cfg.get("revision")
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 0:
        errs.append("revision must be a non-negative integer")

    screens = cfg.get("screens")
    if not isinstance(screens, dict):
        errs.append("screens missing")
    else:
        for s in SCREENS:
            sc = screens.get(s)
            if not isinstance(sc, dict):
                errs.append("screens.%s missing" % s)
                continue
            if sc.get("mode") not in ("web", "gallery"):
                errs.append("screens.%s.mode must be web or gallery" % s)
            p = url_problem(sc.get("url"), own_ips)
            if p:
                errs.append("screens.%s.url: %s" % (s, p))
            g = sc.get("gallery")
            if not isinstance(g, dict):
                errs.append("screens.%s.gallery missing" % s)
                continue
            imgs = g.get("images")
            if not isinstance(imgs, list) or len(imgs) > MAX_IMAGES_PER_SCREEN:
                errs.append("screens.%s.gallery.images must be a list (max %d)" % (s, MAX_IMAGES_PER_SCREEN))
            else:
                if any(not isinstance(i, str) or not IMAGE_NAME_RE.fullmatch(i) for i in imgs):
                    errs.append("screens.%s.gallery.images has an invalid name" % s)
                elif len(set(imgs)) != len(imgs):
                    errs.append("screens.%s.gallery.images has duplicates" % s)
            w = sc.get("slideshow_window")  # optional: null or {"start", "end", "note"}
            if w is not None:
                if not isinstance(w, dict):
                    errs.append("screens.%s.slideshow_window must be an object or null" % s)
                else:
                    try:
                        a, b = parse_iso(w.get("start")), parse_iso(w.get("end"))
                        if b <= a:
                            errs.append("screens.%s.slideshow_window: the end must be after the start" % s)
                        elif b - a > dt.timedelta(days=MAX_WINDOW_DAYS):
                            errs.append("screens.%s.slideshow_window may last at most %d days" % (s, MAX_WINDOW_DAYS))
                    except (TypeError, ValueError):
                        errs.append("screens.%s.slideshow_window start/end must be ISO timestamps with offset" % s)
                    n = w.get("note", "")
                    if not isinstance(n, str) or len(n) > MAX_NOTE:
                        errs.append("screens.%s.slideshow_window.note must be text up to %d characters" % (s, MAX_NOTE))
            sec = g.get("slide_seconds")
            if not isinstance(sec, int) or isinstance(sec, bool) or not SLIDE_MIN <= sec <= SLIDE_MAX:
                errs.append("screens.%s.gallery.slide_seconds must be %d-%d" % (s, SLIDE_MIN, SLIDE_MAX))

    if "cache" in cfg:  # optional: configs from before the automatic schedule have none
        from .cacheauto import problems
        errs.extend(problems(cfg["cache"]))
    if "holidays" in cfg:  # optional, like "cache"
        from .holidays import problems as holiday_problems
        errs.extend(holiday_problems(cfg["holidays"], own_ips))

    sched = cfg.get("schedule")
    if not isinstance(sched, dict):
        errs.append("schedule missing")
        return errs
    weekly = sched.get("weekly")
    if not isinstance(weekly, dict) or set(map(str, weekly)) != set(DAYS):
        errs.append("schedule.weekly must have exactly the keys %s" % ", ".join(DAYS))
    else:
        for d in DAYS:
            if weekly[d] is not None:
                _check_hours(weekly[d], "schedule.weekly.%s" % d, errs)

    exc = sched.get("exceptions")
    if not isinstance(exc, list) or len(exc) > MAX_EXCEPTIONS:
        errs.append("schedule.exceptions must be a list (max %d)" % MAX_EXCEPTIONS)
    else:
        seen = set()
        for i, e in enumerate(exc):
            w = "schedule.exceptions[%d]" % i
            if not isinstance(e, dict):
                errs.append(w + " is not an object")
                continue
            d = e.get("date")
            try:
                if not isinstance(d, str) or not DATE_RE.fullmatch(d):
                    raise ValueError
                dt.date.fromisoformat(d)
            except ValueError:
                errs.append(w + ": date must be YYYY-MM-DD")
                continue
            if d in seen:
                errs.append(w + ": duplicate date %s" % d)
            seen.add(d)
            t = e.get("type")
            if t not in ("on", "off"):
                errs.append(w + ": type must be on or off")
            h = e.get("hours")
            if t == "off" and h is not None:
                errs.append(w + ": an off exception has no hours")
            elif h is not None:
                _check_hours(h, w, errs)
            n = e.get("note", "")
            if not isinstance(n, str) or len(n) > MAX_NOTE:
                errs.append(w + ": note must be text up to %d characters" % MAX_NOTE)

    ov = sched.get("override")
    if ov is not None:
        if not isinstance(ov, dict):
            errs.append("schedule.override must be an object or null")
        else:
            if ov.get("state") not in ("on", "off"):
                errs.append("schedule.override.state must be on or off")
            try:
                until = parse_iso(ov.get("until"))
                set_at = parse_iso(ov.get("set_at"))
                if until <= set_at:
                    errs.append("schedule.override.until must be after set_at")
                elif until - set_at > dt.timedelta(days=MAX_OVERRIDE_DAYS, minutes=1):
                    errs.append("schedule.override may last at most %d days" % MAX_OVERRIDE_DAYS)
            except (TypeError, ValueError):
                errs.append("schedule.override.until/set_at must be ISO timestamps with offset")
            n = ov.get("note", "")
            if not isinstance(n, str) or len(n) > MAX_NOTE:
                errs.append("schedule.override.note must be text up to %d characters" % MAX_NOTE)
    return errs


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python3 -m signage.configcheck FILE", file=sys.stderr)
        return 2
    try:
        with open(argv[0], encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        print("cannot read config: %s" % e, file=sys.stderr)
        return 1
    errs = validate(cfg)
    for e in errs:
        print(e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
