import pytest

from signage.configcheck import default_config, url_problem, validate


def test_default_is_valid():
    assert validate(default_config()) == []


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:9222/json", "http://localhost:8090/", "http://[::1]/", "http://169.254.1.1/",
    "file:///etc/passwd", "javascript:alert(1)", "ftp://x/", "http:///nohost", "https://a b.com/",
    "http://0.0.0.0/", "http://x.localhost/", "https://" + "a" * 2050 + ".com/", "http://x:99999/",
])
def test_bad_urls(url):
    assert url_problem(url) is not None


@pytest.mark.parametrize("url", ["https://eee.buet.ac.bd/about/event-showcase", "http://10.15.1.2/x?a=1&b=2#f",
                                 "https://example.org"])
def test_good_urls(url):
    assert url_problem(url) is None


def test_own_ip_rejected():
    assert url_problem("http://10.20.30.40/", own_ips=["10.20.30.40"]) is not None


def test_schedule_rules():
    c = default_config()
    c["schedule"]["weekly"]["mon"] = ["19:00", "08:00"]
    c["schedule"]["weekly"]["tue"] = ["08:10", "19:00"]
    c["schedule"]["exceptions"] = [{"date": "2026-12-14", "type": "off", "hours": ["08:00", "09:00"], "note": ""},
                                   {"date": "2026-02-30", "type": "on", "hours": None, "note": ""}]
    errs = " | ".join(validate(c))
    assert "weekly.mon: on-time must be before off-time" in errs
    assert "08:10" in errs
    assert "off exception has no hours" in errs
    assert "date must be YYYY-MM-DD" in errs


def test_override_limits():
    c = default_config()
    c["schedule"]["override"] = {"state": "on", "until": "2026-12-20T10:00:00+06:00",
                                 "set_at": "2026-12-11T10:00:00+06:00", "note": ""}
    assert any("at most 7 days" in e for e in validate(c))
    c["schedule"]["override"]["until"] = "2026-12-18T10:00:00"
    assert any("ISO timestamps with offset" in e for e in validate(c))


def test_gallery_names_and_slide_seconds():
    c = default_config()
    c["screens"]["left"]["gallery"] = {"images": ["../etc/passwd"], "slide_seconds": 2}
    errs = " | ".join(validate(c))
    assert "invalid name" in errs and "slide_seconds" in errs
