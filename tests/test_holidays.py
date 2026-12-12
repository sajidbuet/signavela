import datetime as dt
import os
import re

from signage import configcheck, holidays, jsonio, paths, schedule

TZ = dt.timezone(dt.timedelta(hours=6))

ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261216\r\nDTEND;VALUE=DATE:20261217\r\n"
    "SUMMARY:Victory Day\r\nDESCRIPTION:Public holiday\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20261225\r\n"
    "SUMMARY:Christmas Eve\r\nDESCRIPTION:Observance\\nTo hide observances\\, go to Google Calendar Setting\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20270310\r\nDTEND;VALUE=DATE:20270313\r\n"
    "SUMMARY:Eid ul-Fitr (tentative\r\n )\r\nDESCRIPTION:Public holiday\\nDate is tentative and may change.\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261201\r\nDTEND;VALUE=DATE:20270301\r\nSUMMARY:Too long\r\nEND:VEVENT\r\n"
    "END:VCALENDAR\r\n")


def test_parse_ics_google_style():
    items = holidays.parse(ICS.encode())
    got = {(i["date"], i["name"], i["public"]) for i in items}
    assert ("2026-12-16", "Victory Day", True) in got
    assert ("2026-12-24", "Christmas Eve", False) in got
    # multi-day event expands, folded SUMMARY is unfolded, over-long events are ignored
    assert {d for d, n, p in got if n == "Eid ul-Fitr (tentative)"} == {"2027-03-10", "2027-03-11", "2027-03-12"}
    assert not any(n == "Too long" for _, n, _ in got)


def test_parse_json_and_bad_input():
    items = holidays.parse(b'[{"date":"2026-02-21","localName":"x","name":"Language Day"}]')
    assert items == [{"date": "2026-02-21", "name": "Language Day", "public": True}]
    for bad in (b"<html>not a calendar</html>", b'{"a": 1}'):
        try:
            holidays.parse(bad)
            assert False, bad
        except ValueError:
            pass


def test_merge_window_and_same_day():
    today = dt.date(2026, 12, 12)
    items = [{"date": "2026-12-16", "name": "A", "public": True}, {"date": "2026-12-16", "name": "B", "public": False},
             {"date": "2025-01-01", "name": "old", "public": True}, {"date": "2029-01-01", "name": "far", "public": True}]
    assert holidays.merge(items, today) == [{"date": "2026-12-16", "name": "A, B", "public": True}]


def _cfg(enabled=True, url=holidays.DEFAULT_URL, observances=False):
    cfg = configcheck.default_config()
    cfg["holidays"] = {"enabled": enabled, "url": url, "observances": observances}
    return cfg


def _store(url=holidays.DEFAULT_URL):
    os.makedirs(paths.HOLIDAYS_DIR, exist_ok=True)
    jsonio.atomic_write_json(paths.HOLIDAYS_FILE, {"url": url, "updated_at": "2026-12-01T00:00:00+06:00", "days": [
        {"date": "2026-12-16", "name": "Victory Day", "public": True},
        {"date": "2026-12-14", "name": "Some observance", "public": False}]})


def test_schedule_precedence():
    _store()
    wed = dt.datetime(2026, 12, 16, 10, 0, tzinfo=TZ)   # Wednesday: normally on 08-19
    mon = dt.datetime(2026, 12, 14, 10, 0, tzinfo=TZ)
    assert schedule.decide(_cfg(), wed)["state"] == "off"
    assert schedule.decide(_cfg(), wed)["reason"] == "holiday"
    assert schedule.decide(_cfg(), wed)["note"] == "Victory Day"
    assert schedule.decide(_cfg(), mon)["state"] == "on"                      # observance ignored
    assert schedule.decide(_cfg(observances=True), mon)["state"] == "off"
    assert schedule.decide(_cfg(enabled=False), wed)["state"] == "on"          # disabled
    assert schedule.decide(_cfg(url="https://example.org/x.ics"), wed)["state"] == "on"  # other URL's data
    cfg = _cfg()
    cfg["schedule"]["exceptions"] = [{"date": "2026-12-16", "type": "on", "hours": None, "note": "Event"}]
    assert schedule.decide(cfg, wed)["state"] == "on"                          # exception wins
    # next change from Tuesday evening skips the holiday
    tue = dt.datetime(2026, 12, 15, 12, 0, tzinfo=TZ)
    assert schedule.decide(_cfg(), tue)["next_change"] == "2026-12-15T19:00+06:00"
    assert schedule.decide(_cfg(), dt.datetime(2026, 12, 15, 20, 0, tzinfo=TZ))["next_change"] == "2026-12-19T08:00+06:00"


def test_damaged_store_means_no_holidays():
    os.makedirs(paths.HOLIDAYS_DIR, exist_ok=True)
    with open(paths.HOLIDAYS_FILE, "w") as f:
        f.write("{not json")
    assert holidays.load(_cfg()) == {}


def test_refresh_writes_only_on_change(monkeypatch):
    monkeypatch.setattr(holidays, "fetch", lambda url, own_ips=(), timeout=20: ICS.encode())
    today = dt.date(2026, 12, 12)
    ok, msg = holidays.refresh(holidays.DEFAULT_URL, today)
    assert ok and os.path.exists(paths.HOLIDAYS_FILE)
    m1 = os.stat(paths.HOLIDAYS_FILE).st_mtime_ns
    first = jsonio.read_json(paths.HOLIDAYS_FILE)
    ok, _ = holidays.refresh(holidays.DEFAULT_URL, today)
    assert ok and jsonio.read_json(paths.HOLIDAYS_FILE) == first and os.stat(paths.HOLIDAYS_FILE).st_mtime_ns == m1

    def boom(*a, **k):
        raise OSError("network down")
    monkeypatch.setattr(holidays, "fetch", boom)
    ok, msg = holidays.refresh(holidays.DEFAULT_URL, today)
    assert not ok and "network down" in msg and jsonio.read_json(paths.HOLIDAYS_FILE) == first


def test_validation():
    assert configcheck.validate(_cfg()) == []
    assert configcheck.validate(_cfg(url="http://127.0.0.1/cal.ics"))
    assert configcheck.validate(_cfg(url="file:///etc/passwd"))
    cfg = _cfg()
    cfg["holidays"]["enabled"] = "yes"
    assert configcheck.validate(cfg)


from test_app import client, login  # noqa: E402,F401  (fixture)


def test_admin_holiday_settings(client, monkeypatch):
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-12T10:00:00+06:00")
    login(client)
    html = client.get("/schedule").get_data(as_text=True)
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    rev = re.search(r'name="revision" value="(\d+)"', html).group(1)
    r = client.post("/schedule/holidays", data={"csrf": tok, "revision": rev, "enabled": "1", "url": ""})
    assert r.status_code == 302
    cfg = jsonio.read_json(paths.CONFIG_FILE)
    assert cfg["holidays"] == {"enabled": True, "url": holidays.DEFAULT_URL, "observances": False}
    assert os.path.exists(paths.HOLIDAYS_REQUEST)        # launcher downloads at once
    _store()
    html = client.get("/schedule").get_data(as_text=True)
    assert "Victory Day" in html and "Some observance" not in html
    dash = client.get("/").get_data(as_text=True)
    assert "Public holiday: Victory Day" in dash
    rev = re.search(r'name="revision" value="(\d+)"', html).group(1)
    client.post("/schedule/holidays", data={"csrf": tok, "revision": rev, "enabled": "1", "url": "http://127.0.0.1/x.ics"})
    assert jsonio.read_json(paths.CONFIG_FILE)["holidays"]["url"] == holidays.DEFAULT_URL  # refused
