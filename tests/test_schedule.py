import datetime as dt

from signage import schedule
from signage.configcheck import default_config

TZ = dt.timezone(dt.timedelta(hours=6))


def t(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=TZ)


def test_weekly_default():
    c = default_config()
    assert schedule.state_at(c, t("2026-12-12T10:00"))[0] == "on"     # Saturday
    assert schedule.state_at(c, t("2026-12-12T07:59"))[0] == "off"
    assert schedule.state_at(c, t("2026-12-12T18:59"))[0] == "on"
    assert schedule.state_at(c, t("2026-12-12T19:00"))[0] == "off"     # off-time is exclusive
    assert schedule.state_at(c, t("2026-12-10T10:00"))[0] == "off"     # Thursday
    assert schedule.state_at(c, t("2026-12-11T10:00"))[0] == "off"     # Friday


def test_on_exception_with_and_without_hours():
    c = default_config()
    c["schedule"]["exceptions"] = [{"date": "2026-12-17", "type": "on", "hours": ["09:00", "17:00"], "note": "Convocation"},
                                   {"date": "2026-12-18", "type": "on", "hours": None, "note": ""}]
    assert schedule.state_at(c, t("2026-12-17T08:30"))[0] == "off"
    assert schedule.state_at(c, t("2026-12-17T09:00")) == ("on", "exception", "Convocation")
    assert schedule.state_at(c, t("2026-12-17T17:00"))[0] == "off"
    assert schedule.state_at(c, t("2026-12-18T08:00"))[0] == "on"      # default 08-19


def test_off_exception():
    c = default_config()
    c["schedule"]["exceptions"] = [{"date": "2026-12-14", "type": "off", "hours": None, "note": "Holiday"}]
    assert schedule.state_at(c, t("2026-12-14T10:00")) == ("off", "exception", "Holiday")  # Monday


def test_override_precedence_and_expiry():
    c = default_config()
    c["schedule"]["exceptions"] = [{"date": "2026-12-11", "type": "off", "hours": None, "note": ""}]
    c["schedule"]["override"] = {"state": "on", "until": "2026-12-11T11:00:00+06:00",
                                 "set_at": "2026-12-11T09:00:00+06:00", "note": ""}
    assert schedule.state_at(c, t("2026-12-11T10:59"))[:2] == ("on", "override")
    assert schedule.state_at(c, t("2026-12-11T11:00"))[:2] == ("off", "exception")
    d = schedule.decide(c, t("2026-12-11T10:00"))
    assert d["next_change"] == "2026-12-11T11:00+06:00"


def test_next_change_skips_off_days_and_24h():
    c = default_config()
    assert schedule.decide(c, t("2026-12-10T10:00"))["next_change"] == "2026-12-12T08:00+06:00"
    c["schedule"]["weekly"]["sat"] = ["08:00", "24:00"]
    c["schedule"]["weekly"]["sun"] = ["00:00", "19:00"]
    assert schedule.state_at(c, t("2026-12-12T23:59"))[0] == "on"
    # Saturday 08:00-24:00 runs into Sunday 00:00-19:00: no change at midnight
    assert schedule.decide(c, t("2026-12-12T20:00"))["next_change"] == "2026-12-13T19:00+06:00"


def test_fake_now(monkeypatch):
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-17T10:00:00+06:00")
    assert schedule.now() == t("2026-12-17T10:00")
