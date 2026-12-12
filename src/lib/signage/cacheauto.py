"""Automatic offline-copy schedule (config key "cache").

  {"auto": "manual" | "daily" | "weekly" | "monthly",
   "time": "HH:MM",            # 15-minute steps, 00:00-23:45
   "weekday": "sat".."fri",    # weekly only
   "monthday": 1..28,          # monthly only (28 so every month has it)
   "set_at": ISO timestamp}    # when the schedule was last saved

A missing "cache" key means manual (configs written before this feature stay valid).

signage-cache-auto.timer runs `signage-cache-builder --if-due` every 15 minutes. When the most
recent scheduled time has passed and nothing has been built or requested since then, it drops the
same request file the web admin uses, so signage-cache-build.path starts the build. A run missed
while the Pi was off is caught up once at the next check (not repeated, and never for a slot
before the schedule was saved).
"""
import datetime as dt
import os

from . import jsonio, paths
from .configcheck import DAYS, parse_iso

MODES = ("manual", "daily", "weekly", "monthly")
DEFAULT = {"auto": "manual", "time": "03:00", "weekday": "fri", "monthday": 1, "set_at": None}
# Python weekday(): Monday=0 ... Sunday=6
_PY_WEEKDAY = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DAY_NAMES = {"sat": "Saturday", "sun": "Sunday", "mon": "Monday", "tue": "Tuesday",
             "wed": "Wednesday", "thu": "Thursday", "fri": "Friday"}


def settings(cfg):
    """The cache schedule of a (validated) config, with defaults filled in."""
    out = dict(DEFAULT)
    c = (cfg or {}).get("cache") if isinstance(cfg, dict) else None
    if isinstance(c, dict):
        out.update({k: v for k, v in c.items() if k in DEFAULT})
    return out


def problems(c):
    """Validation of the "cache" object (used by configcheck)."""
    from .configcheck import HM_RE, hm_to_min
    if not isinstance(c, dict):
        return ["cache must be an object"]
    errs = []
    if c.get("auto") not in MODES:
        errs.append("cache.auto must be one of %s" % ", ".join(MODES))
    t = c.get("time", DEFAULT["time"])
    if not isinstance(t, str) or not HM_RE.fullmatch(t) or hm_to_min(t) >= 1440:
        errs.append("cache.time must be 00:00-23:45 in 15-minute steps")
    if c.get("weekday", DEFAULT["weekday"]) not in DAYS:
        errs.append("cache.weekday must be one of %s" % ", ".join(DAYS))
    md = c.get("monthday", DEFAULT["monthday"])
    if not isinstance(md, int) or isinstance(md, bool) or not 1 <= md <= 28:
        errs.append("cache.monthday must be 1-28")
    sa = c.get("set_at")
    if sa is not None:
        try:
            parse_iso(sa)
        except (TypeError, ValueError):
            errs.append("cache.set_at must be an ISO timestamp with offset")
    return errs


def _at(day, hm, tz):
    h, m = map(int, hm.split(":"))
    return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def _month_add(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return d.replace(year=d.year + y, month=m + 1, day=1)


def last_slot(s, now):
    """The most recent scheduled time at or before now (None for manual)."""
    tz = now.tzinfo
    if s["auto"] == "daily":
        t = _at(now.date(), s["time"], tz)
        return t if t <= now else t - dt.timedelta(days=1)
    if s["auto"] == "weekly":
        back = (now.weekday() - _PY_WEEKDAY[s["weekday"]]) % 7
        t = _at(now.date() - dt.timedelta(days=back), s["time"], tz)
        return t if t <= now else t - dt.timedelta(days=7)
    if s["auto"] == "monthly":
        t = _at(now.date().replace(day=s["monthday"]), s["time"], tz)
        return t if t <= now else _at(_month_add(now.date(), -1).replace(day=s["monthday"]), s["time"], tz)
    return None


def next_slot(s, now):
    """The next scheduled time after now (None for manual)."""
    last = last_slot(s, now)
    if last is None:
        return None
    if s["auto"] == "daily":
        return last + dt.timedelta(days=1)
    if s["auto"] == "weekly":
        return last + dt.timedelta(days=7)
    return _at(_month_add(last.date(), 1).replace(day=s["monthday"]), s["time"], now.tzinfo)


def describe(s):
    """Plain-language summary for the admin pages."""
    if s["auto"] == "daily":
        return "Every day at %s" % s["time"]
    if s["auto"] == "weekly":
        return "Every %s at %s" % (DAY_NAMES[s["weekday"]], s["time"])
    if s["auto"] == "monthly":
        return "On day %d of every month at %s" % (s["monthday"], s["time"])
    return "Manual only"


def _ts(iso):
    try:
        return parse_iso(iso)
    except (TypeError, ValueError):
        return None


def due(s, now, last_started=None, last_requested=None):
    """Return the slot to build for, or None. last_started: start of the latest build (manual or
    automatic); last_requested: the slot of the latest automatic request."""
    slot = last_slot(s, now)
    if slot is None:
        return None
    for t in (_ts(s.get("set_at")), _ts(last_started), _ts(last_requested)):
        if t is not None and t >= slot:
            return None
    return slot


def check_and_request(now=None):
    """Entry point of `signage-cache-builder --if-due`. Returns a short message."""
    from .configcheck import validate
    from .schedule import now as clock
    now = now or clock()
    cfg = None
    for src in (paths.CONFIG_FILE, paths.CONFIG_GOOD):
        try:
            c = jsonio.read_json(src)
        except Exception:
            continue
        if c is not None and not validate(c):
            cfg = c
            break
    s = settings(cfg)
    if s["auto"] == "manual":
        return "manual: nothing to do"
    build = jsonio.read_json(paths.BUILD_STATUS, {}) or {}
    if build.get("state") == "running" or os.path.exists(paths.REBUILD_REQUEST):
        return "a build is already queued or running"
    state = jsonio.read_json(paths.CACHE_AUTO_STATE, {}) or {}
    slot = due(s, now, build.get("started_at"), state.get("last_slot"))
    if slot is None:
        return "not due (next %s)" % next_slot(s, now).isoformat(timespec="minutes")
    os.makedirs(paths.REQUESTS_DIR, exist_ok=True)
    jsonio.atomic_write_json(paths.CACHE_AUTO_STATE, {
        "last_slot": slot.isoformat(timespec="seconds"),
        "requested_at": now.isoformat(timespec="seconds")})
    jsonio.atomic_write_bytes(paths.REBUILD_REQUEST, b"", mode=0o660)
    return "requested a build for the %s slot" % slot.isoformat(timespec="minutes")
