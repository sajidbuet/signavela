import datetime as dt
import re

from signage import configcheck, jsonio, paths, schedule

TZ = dt.timezone(dt.timedelta(hours=6))


def T(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=TZ)


def sc(start="2026-12-14T09:00+06:00", end="2026-12-14T17:00+06:00", mode="web"):
    return {"mode": mode, "url": "https://example.org/", "gallery": {"images": [], "slide_seconds": 10},
            "slideshow_window": {"start": start, "end": end, "note": ""}}


def test_effective_mode_follows_window():
    s = sc()
    assert schedule.window_state(s, T("2026-12-14T08:59")) == "upcoming"
    assert schedule.effective_mode(s, T("2026-12-14T08:59")) == "web"
    assert schedule.effective_mode(s, T("2026-12-14T09:00")) == "gallery"
    assert schedule.effective_mode(s, T("2026-12-14T16:59")) == "gallery"
    assert schedule.effective_mode(s, T("2026-12-14T17:00")) == "web"      # reverts at the end
    assert schedule.window_state(s, T("2026-12-15T00:00")) == "ended"
    assert schedule.effective_mode(dict(s, slideshow_window=None), T("2026-12-14T10:00")) == "web"
    assert schedule.effective_mode(sc(mode="gallery"), T("2026-12-20T10:00")) == "gallery"


def test_validation():
    cfg = configcheck.default_config()
    assert configcheck.validate(cfg) == []
    cfg["screens"]["left"]["slideshow_window"] = None
    assert configcheck.validate(cfg) == []
    for bad in ({"start": "2026-12-14T17:00+06:00", "end": "2026-12-14T09:00+06:00"},
                {"start": "2026-12-14T09:00", "end": "2026-12-14T17:00"},          # no offset
                {"start": "2026-01-01T00:00+06:00", "end": "2027-06-01T00:00+06:00"},  # > 366 days
                {"start": "2026-12-14T09:00+06:00", "end": "2026-12-14T17:00+06:00", "note": "x" * 500},
                "tomorrow"):
        cfg["screens"]["left"]["slideshow_window"] = bad
        assert configcheck.validate(cfg), bad


from test_app import client, login  # noqa: E402,F401  (fixture)


def _page(client):
    html = client.get("/screens").get_data(as_text=True)
    return (html, re.search(r'name="csrf" value="([^"]+)"', html).group(1),
            re.search(r'name="revision" value="(\d+)"', html).group(1))


def test_admin_schedule_and_cancel(client, monkeypatch):
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-14T10:00:00+06:00")
    login(client)
    html, tok, rev = _page(client)
    assert "Scheduled slideshow" in html
    r = client.post("/screens/right/window", data={"csrf": tok, "revision": rev, "start": "2026-12-14T09:30",
                                                   "end": "2026-12-14T18:00", "note": "Convocation"})
    assert r.status_code == 302
    w = jsonio.read_json(paths.CONFIG_FILE)["screens"]["right"]["slideshow_window"]
    assert w == {"start": "2026-12-14T09:30+06:00", "end": "2026-12-14T18:00+06:00", "note": "Convocation"}
    html, tok, rev = _page(client)
    assert "Showing the slideshow now" in html
    dash = client.get("/").get_data(as_text=True)
    assert "Scheduled slideshow until" in dash and "Convocation" in dash
    # end before start is refused by validation; end in the past refused before saving
    client.post("/screens/right/window", data={"csrf": tok, "revision": rev, "start": "2026-12-14T19:00", "end": "2026-12-14T18:00"})
    client.post("/screens/right/window", data={"csrf": tok, "revision": rev, "start": "2026-12-13T09:00", "end": "2026-12-13T18:00"})
    assert jsonio.read_json(paths.CONFIG_FILE)["screens"]["right"]["slideshow_window"] == w
    client.post("/screens/right/window/clear", data={"csrf": tok, "revision": rev})
    assert jsonio.read_json(paths.CONFIG_FILE)["screens"]["right"]["slideshow_window"] is None
