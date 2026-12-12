import datetime as dt
import os
import re

import pytest

from signage import cacheauto, configcheck, jsonio, paths
from signage.cachebuild import main as builder_main

TZ = dt.timezone(dt.timedelta(hours=6))


def T(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=TZ)


def S(**kw):
    s = dict(cacheauto.DEFAULT)
    s.update(kw)
    return s


def test_slots_daily_weekly_monthly():
    # 2026-12-12 is a Saturday
    now = T("2026-12-12T10:00")
    assert cacheauto.last_slot(S(auto="daily", time="03:00"), now) == T("2026-12-12T03:00")
    assert cacheauto.last_slot(S(auto="daily", time="23:45"), now) == T("2026-12-11T23:45")
    assert cacheauto.next_slot(S(auto="daily", time="03:00"), now) == T("2026-12-13T03:00")
    assert cacheauto.last_slot(S(auto="weekly", weekday="fri", time="03:00"), now) == T("2026-12-11T03:00")
    assert cacheauto.last_slot(S(auto="weekly", weekday="sat", time="11:00"), now) == T("2026-12-05T11:00")
    assert cacheauto.next_slot(S(auto="weekly", weekday="sat", time="11:00"), now) == T("2026-12-12T11:00")
    assert cacheauto.last_slot(S(auto="monthly", monthday=15, time="03:00"), now) == T("2026-11-15T03:00")
    assert cacheauto.next_slot(S(auto="monthly", monthday=15, time="03:00"), now) == T("2026-12-15T03:00")
    # across the year boundary
    jan = T("2027-01-05T00:00")
    assert cacheauto.last_slot(S(auto="monthly", monthday=10, time="03:00"), jan) == T("2026-12-10T03:00")
    assert cacheauto.next_slot(S(auto="monthly", monthday=1, time="03:00"), T("2026-12-20T00:00")) == T("2027-01-01T03:00")
    assert cacheauto.last_slot(S(auto="manual"), now) is None


def test_due_rules():
    s = S(auto="daily", time="03:00", set_at="2026-12-01T00:00:00+06:00")
    now = T("2026-12-12T03:10")
    assert cacheauto.due(s, now) == T("2026-12-12T03:00")
    # already built (manually or automatically) after the slot
    assert cacheauto.due(s, now, last_started="2026-12-12T03:05:00+06:00") is None
    # already requested for this slot
    assert cacheauto.due(s, now, last_requested="2026-12-12T03:00:00+06:00") is None
    # a schedule saved after the slot does not trigger an immediate build
    assert cacheauto.due(dict(s, set_at="2026-12-12T03:05:00+06:00"), now) is None
    # a slot missed while the Pi was off is caught up later the same period
    assert cacheauto.due(s, T("2026-12-12T09:00"), last_started="2026-12-11T03:01:00+06:00") == T("2026-12-12T03:00")


def test_validation():
    cfg = configcheck.default_config()
    assert configcheck.validate(cfg) == []
    del cfg["cache"]  # older configs stay valid
    assert configcheck.validate(cfg) == []
    for bad in ({"auto": "hourly"}, {"auto": "daily", "time": "24:00"}, {"auto": "daily", "time": "03:10"},
                {"auto": "weekly", "weekday": "monday"}, {"auto": "monthly", "monthday": 31},
                {"auto": "monthly", "monthday": True}, {"auto": "daily", "set_at": "yesterday"}, "daily"):
        cfg["cache"] = bad
        assert configcheck.validate(cfg), bad


def _write_cfg(cache):
    cfg = configcheck.default_config()
    cfg["cache"] = cache
    os.makedirs(os.path.dirname(paths.CONFIG_FILE), exist_ok=True)
    jsonio.atomic_write_json(paths.CONFIG_FILE, cfg)


def test_check_and_request_writes_request_once(monkeypatch):
    os.makedirs(paths.CACHE_DIR, exist_ok=True)
    _write_cfg(S(auto="weekly", weekday="sat", time="03:00", set_at="2026-12-01T00:00:00+06:00"))
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-12T03:15:00+06:00")
    assert builder_main(["--if-due"]) == 0
    assert os.path.exists(paths.REBUILD_REQUEST)
    os.remove(paths.REBUILD_REQUEST)  # the build service consumes it
    assert "requested" not in cacheauto.check_and_request()  # same slot: not again
    assert not os.path.exists(paths.REBUILD_REQUEST)


def test_check_and_request_manual_and_busy(monkeypatch):
    os.makedirs(paths.CACHE_DIR, exist_ok=True)
    _write_cfg(S(auto="manual"))
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-12T03:15:00+06:00")
    cacheauto.check_and_request()
    assert not os.path.exists(paths.REBUILD_REQUEST)
    _write_cfg(S(auto="daily", time="03:00"))
    jsonio.atomic_write_json(paths.BUILD_STATUS, {"state": "running", "started_at": "2026-12-12T02:00:00+06:00"})
    assert "already" in cacheauto.check_and_request()
    assert not os.path.exists(paths.REBUILD_REQUEST)


def test_builder_rejects_unknown_args():
    assert builder_main(["--bogus"]) == 2


from test_app import client, login  # noqa: E402,F401  (fixture)


def test_cache_schedule_page_and_save(client):
    login(client)
    html = client.get("/cache").get_data(as_text=True)
    assert "Manual only" in html and "wears out the SD card" in html
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    rev = re.search(r'name="revision" value="(\d+)"', html).group(1)
    r = client.post("/cache/schedule", data={"csrf": tok, "revision": rev, "auto": "weekly",
                                             "weekday": "fri", "time": "03:30", "monthday": "1"})
    assert r.status_code == 302
    cfg = jsonio.read_json(paths.CONFIG_FILE)
    assert cfg["cache"]["auto"] == "weekly" and cfg["cache"]["time"] == "03:30" and cfg["cache"]["set_at"]
    dash = client.get("/").get_data(as_text=True)
    assert "Every Friday at 03:30" in dash and "Pi Web Kiosk" in dash
    # invalid values are refused with a message, not saved
    rev2 = re.search(r'name="revision" value="(\d+)"', client.get("/cache").get_data(as_text=True)).group(1)
    client.post("/cache/schedule", data={"csrf": tok, "revision": rev2, "auto": "monthly",
                                         "weekday": "fri", "time": "03:30", "monthday": "31"})
    assert jsonio.read_json(paths.CONFIG_FILE)["cache"]["auto"] == "weekly"
    assert client.post("/cache/schedule", data={"csrf": tok, "revision": rev2, "auto": "hourly"}).status_code == 400
