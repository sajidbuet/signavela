"""Public holidays from an online calendar: the screens stay off on those dates.

Config key (optional; missing = disabled):
  "holidays": {"enabled": bool, "url": "https://...", "observances": bool}

The launcher downloads the calendar once a day (hourly retry after a failure, at once after the
address changes or the admin asks for it), keeps dates from 30 days ago to 400 days ahead, and
writes them to HOLIDAYS_FILE only when they changed (no daily SD-card write). The last good list is
kept when a download fails, so holidays still apply while the Pi is offline.

Formats:
  * iCalendar (.ics), e.g. Google's public "Holidays in Bangladesh" calendar (DEFAULT_URL). Google
    marks each event "Public holiday" or "Observance" in DESCRIPTION; observances count only when
    "observances" is true. Events in other .ics feeds count as holidays.
  * JSON: a list of {"date": "YYYY-MM-DD", "name"/"localName": ...} (Nager.Date style), or
    {"holidays": [...]} with the same items.

Precedence in the schedule: override > exception > holiday (off) > weekly. An "on" exception for
a date makes the screens run on that holiday after all.
"""
import datetime as dt
import json
import os
import re
import urllib.request

from . import jsonio, paths

DEFAULT_URL = ("https://calendar.google.com/calendar/ical/"
               "en.bd%23holiday%40group.v.calendar.google.com/public/basic.ics")
MAX_BYTES = 2 * 1024 * 1024
KEEP_PAST_DAYS, KEEP_FUTURE_DAYS = 30, 400
MAX_SPAN_DAYS = 31  # a single event longer than this is ignored (not a holiday listing)
REFRESH_OK, REFRESH_FAIL = 24 * 3600, 3600
DEFAULT = {"enabled": False, "url": DEFAULT_URL, "observances": False}


def settings(cfg):
    out = dict(DEFAULT)
    h = cfg.get("holidays") if isinstance(cfg, dict) else None
    if isinstance(h, dict):
        out.update({k: v for k, v in h.items() if k in DEFAULT})
    return out


def problems(h, own_ips=()):
    from .configcheck import url_problem
    if not isinstance(h, dict):
        return ["holidays must be an object"]
    errs = []
    if not isinstance(h.get("enabled"), bool):
        errs.append("holidays.enabled must be true or false")
    if not isinstance(h.get("observances", False), bool):
        errs.append("holidays.observances must be true or false")
    p = url_problem(h.get("url"), own_ips)
    if p:
        errs.append("holidays.url: %s" % p)
    return errs


# --- parsing --------------------------------------------------------------------------------
def _ics_unescape(s):
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), s).strip()


def _ics_date(v):
    m = re.match(r"(\d{4})(\d{2})(\d{2})", v)
    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def parse_ics(text):
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold continuation lines
    out = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        props = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            props.setdefault(k.split(";", 1)[0].upper(), v)
        if "STATUS" in props and props["STATUS"].strip().upper() == "CANCELLED":
            continue
        start = _ics_date(props.get("DTSTART", ""))
        if start is None:
            continue
        end = _ics_date(props.get("DTEND", "")) or start + dt.timedelta(days=1)
        if end <= start:
            end = start + dt.timedelta(days=1)
        if (end - start).days > MAX_SPAN_DAYS:
            continue
        name = _ics_unescape(props.get("SUMMARY", "")) or "Holiday"
        desc = _ics_unescape(props.get("DESCRIPTION", "")).lower()
        public = not desc.startswith("observance")
        d = start
        while d < end:
            out.append({"date": d.isoformat(), "name": name[:120], "public": public})
            d += dt.timedelta(days=1)
    return out


def parse_json(data):
    items = data.get("holidays") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("JSON is not a list of holidays")
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            d = dt.date.fromisoformat(str(it.get("date", ""))[:10])
        except ValueError:
            continue
        name = str(it.get("name") or it.get("localName") or "Holiday")[:120]
        out.append({"date": d.isoformat(), "name": name, "public": True})
    return out


def parse(body):
    text = body.decode("utf-8-sig", "replace")
    if "BEGIN:VCALENDAR" in text[:2000]:
        return parse_ics(text)
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("not an iCalendar (.ics) or JSON holiday list")
    return parse_json(data)


def merge(items, today):
    """Sorted list of distinct dates in the kept window; names of the same date joined."""
    lo, hi = today - dt.timedelta(days=KEEP_PAST_DAYS), today + dt.timedelta(days=KEEP_FUTURE_DAYS)
    by = {}
    for it in items:
        d = dt.date.fromisoformat(it["date"])
        if not lo <= d <= hi:
            continue
        e = by.setdefault(it["date"], {"date": it["date"], "names": [], "public": False})
        if it["name"] not in e["names"]:
            e["names"].append(it["name"])
        e["public"] = e["public"] or it["public"]
    out = []
    for k in sorted(by):
        e = by[k]
        out.append({"date": k, "name": ", ".join(e["names"])[:200], "public": e["public"]})
    return out


# --- download (launcher) ----------------------------------------------------------------------
def fetch(url, own_ips=(), timeout=20):
    """Download with the same URL policy as the screens (no local addresses, checked redirects)."""
    from .configcheck import resolved_problem
    from .launcher import _CheckedRedirect
    p = resolved_problem(url, own_ips)
    if p:
        raise ValueError(p)
    opener = urllib.request.build_opener(_CheckedRedirect(own_ips))
    req = urllib.request.Request(url, headers={"User-Agent": "Pi-Web-Kiosk/5"})
    with opener.open(req, timeout=timeout) as r:
        body = r.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("calendar is larger than %d MB" % (MAX_BYTES // 1024 // 1024))
    return body


def refresh(url, today, own_ips=()):
    """Download and store. Returns (ok, message). Writes HOLIDAYS_FILE only when it changed."""
    try:
        items = merge(parse(fetch(url, own_ips)), today)
    except Exception as e:
        return False, str(getattr(e, "reason", None) or e)[:200]
    if not items:
        return False, "the calendar has no dates near today"
    old = _read_stored()
    if old.get("url") != url or old.get("days") != items:
        os.makedirs(paths.HOLIDAYS_DIR, exist_ok=True)
        jsonio.atomic_write_json(paths.HOLIDAYS_FILE, {
            "url": url, "updated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "days": items})
    return True, "%d dates" % len(items)


# --- use (launcher and admin) -------------------------------------------------------------------
def _read_stored():
    try:
        data = jsonio.read_json(paths.HOLIDAYS_FILE, {}) or {}
    except Exception:  # damaged file: behave as if there were no holidays
        return {}
    return data if isinstance(data, dict) else {}


def load(cfg):
    """{iso_date: name} of the holidays that switch the screens off; {} when disabled."""
    s = settings(cfg)
    if not s["enabled"]:
        return {}
    data = _read_stored()
    if not isinstance(data, dict) or data.get("url") != s["url"]:
        return {}
    out = {}
    for d in data.get("days") or []:
        try:
            if d["public"] or s["observances"]:
                out[str(d["date"])] = str(d.get("name") or "Holiday")
        except (KeyError, TypeError):
            continue
    return out


def stored(cfg):
    """The stored calendar (all dates, with the public flag) when it matches the configured URL."""
    s = settings(cfg)
    data = _read_stored()
    return data if isinstance(data, dict) and data.get("url") == s["url"] else {}
