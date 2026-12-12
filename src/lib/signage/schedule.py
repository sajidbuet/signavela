"""Schedule decision shared by the launcher and the web admin, so both always agree.

Precedence: an override whose `until` is in the future -> an exception for today -> weekly rule.
A period [on, off] is "on" while on <= now < off. Times are local system time (Asia/Dhaka).

CLI:  python3 -m signage.schedule --now [--config FILE]   prints one JSON line.
SIGNAGE_FAKE_NOW=2026-12-17T10:00:00+06:00 overrides the current time (tests).
"""
import argparse
import datetime as dt
import json
import os
import sys

from .configcheck import DEFAULT_ON_HOURS, hm_to_min, parse_iso

# date.weekday(): Monday=0 ... Sunday=6
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def now():
    fake = os.environ.get("SIGNAGE_FAKE_NOW")
    if fake:
        return parse_iso(fake)
    return dt.datetime.now().astimezone()


def _exception_for(sched, day):
    iso = day.isoformat()
    for e in sched.get("exceptions") or []:
        if e.get("date") == iso:
            return e
    return None


def period_for(sched, day, holidays=None):
    """Return (on_minutes, off_minutes, reason, note) for a date; on/off are None for an off day.
    holidays: {iso_date: name} (see signage.holidays.load); an exception for the date wins."""
    e = _exception_for(sched, day)
    if e is not None:
        if e.get("type") == "off":
            return None, None, "exception", e.get("note", "")
        h = e.get("hours") or DEFAULT_ON_HOURS
        return hm_to_min(h[0]), hm_to_min(h[1]), "exception", e.get("note", "")
    if holidays and day.isoformat() in holidays:
        return None, None, "holiday", holidays[day.isoformat()]
    w = (sched.get("weekly") or {}).get(WEEKDAY_KEYS[day.weekday()])
    if not w:
        return None, None, "weekly", ""
    return hm_to_min(w[0]), hm_to_min(w[1]), "weekly", ""


def _active_override(sched, t):
    ov = sched.get("override")
    if not ov:
        return None
    try:
        if parse_iso(ov["until"]) > t:
            return ov
    except (KeyError, TypeError, ValueError):
        pass
    return None


def state_at(cfg, t, holidays=None):
    """Return (state 'on'|'off', reason, note) at aware datetime t."""
    sched = cfg["schedule"]
    ov = _active_override(sched, t)
    if ov:
        return ov["state"], "override", ov.get("note", "")
    on, off, reason, note = period_for(sched, t.date(), holidays)
    m = t.hour * 60 + t.minute
    if on is not None and on <= m < off:
        return "on", reason, note
    return "off", reason, note


def _at(day, minutes, tz):
    return dt.datetime.combine(day, dt.time(0), tzinfo=tz) + dt.timedelta(minutes=minutes)


def next_change(cfg, t, horizon_days=9, holidays=None):
    """First time after t at which state_at() differs from its value at t, or None."""
    cur = state_at(cfg, t, holidays)[0]
    sched = cfg["schedule"]
    cands = set()
    ov = _active_override(sched, t)
    if ov:
        cands.add(parse_iso(ov["until"]).astimezone(t.tzinfo))
    for i in range(horizon_days):
        day = t.date() + dt.timedelta(days=i)
        cands.add(_at(day, 0, t.tzinfo))
        on, off, _, _ = period_for(sched, day, holidays)
        if on is not None:
            cands.add(_at(day, on, t.tzinfo))
            cands.add(_at(day, off, t.tzinfo))
    for c in sorted(x for x in cands if x > t):
        if state_at(cfg, c, holidays)[0] != cur:
            return c
    return None


def window_state(sc, t):
    """'active', 'upcoming', 'ended' or None for a screen's scheduled slideshow at time t."""
    w = sc.get("slideshow_window")
    if not w:
        return None
    try:
        a, b = parse_iso(w["start"]), parse_iso(w["end"])
    except (KeyError, TypeError, ValueError):
        return None
    return "active" if a <= t < b else ("upcoming" if t < a else "ended")


def effective_mode(sc, t=None):
    """What a screen shows at time t: its slideshow during a scheduled slideshow window,
    otherwise its normal mode ("web" or "gallery")."""
    return "gallery" if window_state(sc, t or now()) == "active" else sc["mode"]


def decide(cfg, t=None, holidays=None):
    """holidays: {iso_date: name}; None = read the stored calendar (if enabled in cfg)."""
    t = t or now()
    if holidays is None:
        from .holidays import load
        holidays = load(cfg)
    state, reason, note = state_at(cfg, t, holidays)
    nc = next_change(cfg, t, holidays=holidays)
    out = {"state": state, "reason": reason, "note": note,
           "next_change": nc.isoformat(timespec="minutes") if nc else None}
    if reason == "override":
        out["until"] = cfg["schedule"]["override"]["until"]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", action="store_true", required=True)
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    from . import paths
    with open(a.config or paths.CONFIG_GOOD, encoding="utf-8") as f:
        cfg = json.load(f)
    print(json.dumps(decide(cfg)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
