import io
import re

import pytest
from PIL import Image

from signage_admin import auth
from signage_admin.app import create_app

PW = "correct horse battery"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "N", 2 ** 10)  # fast hashing in tests
    auth.write_hash(auth.hash_password(PW))
    app = create_app(testing=True)
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = "10.0.0.5"
    return c


def login(c, pw=PW):
    return c.post("/login", data={"password": pw})


def csrf_of(c):
    html = c.get("/screens").get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_requires_login(client):
    assert client.get("/").status_code == 302
    assert client.get("/api/status").status_code == 401


def test_login_and_cookie_flags(client):
    r = login(client)
    assert r.status_code == 302
    sc = r.headers["Set-Cookie"]
    assert "Secure" in sc and "HttpOnly" in sc and "SameSite=Strict" in sc
    assert client.get("/").status_code == 200


def test_csrf_required(client):
    login(client)
    assert client.post("/schedule/override/cancel", data={"revision": "1"}).status_code == 403
    tok = csrf_of(client)
    assert client.post("/schedule/override/cancel", data={"revision": "1", "csrf": tok}).status_code == 302


def test_lockout_after_five_failures(client):
    for _ in range(5):
        login(client, "wrong")
    r = login(client)
    assert "Too many wrong passwords" in r.get_data(as_text=True)


def test_save_url_and_rebuild_request(client):
    from signage_admin import storage
    login(client)
    tok = csrf_of(client)
    r = client.post("/screens/left", data={"csrf": tok, "revision": "1", "mode": "web",
                                           "url": "https://example.org/x", "rebuild": "1"})
    assert r.status_code == 302
    assert storage.load_config()["screens"]["left"]["url"] == "https://example.org/x"
    assert storage.rebuild_pending()
    # stale form -> conflict, nothing saved
    client.post("/screens/left", data={"csrf": tok, "revision": "1", "mode": "web", "url": "https://other.org/"})
    assert storage.load_config()["screens"]["left"]["url"] == "https://example.org/x"
    # loopback refused
    client.post("/screens/left", data={"csrf": tok, "revision": "2", "mode": "web", "url": "http://127.0.0.1:9222/"})
    assert storage.load_config()["revision"] == 2


def test_upload_and_select(client):
    from signage_admin import storage
    login(client)
    tok = csrf_of(client)
    b = io.BytesIO()
    Image.new("RGB", (640, 480), (1, 2, 3)).save(b, "PNG")
    r = client.post("/gallery/upload", data={"files": (io.BytesIO(b.getvalue()), "a.png")},
                    headers={"X-CSRF-Token": tok, "X-Requested-With": "fetch"}, content_type="multipart/form-data")
    assert r.get_json()["results"][0]["ok"]
    name = storage.active_images()[0]["file"]
    client.post("/screens/right/gallery", data={"csrf": tok, "revision": "1", "images": [name, "bogus.jpg"],
                                                "slide_seconds": "7"})
    g = storage.load_config()["screens"]["right"]["gallery"]
    assert g == {"images": [name], "slide_seconds": 7}
    assert client.get("/thumbs/" + name).status_code == 200
    assert client.get("/thumbs/..%2F..%2Fadmin%2Fpassword").status_code == 404


def test_schedule_exception_and_override(client, monkeypatch):
    from signage_admin import storage
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-11T10:00:00+06:00")
    login(client)
    tok = csrf_of(client)
    client.post("/schedule/exceptions", data={"csrf": tok, "revision": "1", "date": "2026-12-17", "type": "on",
                                              "custom_hours": "1", "from": "09:00", "to": "17:00", "note": "Convocation"})
    client.post("/schedule/override", data={"csrf": tok, "revision": "2", "state": "on", "until": "2026-12-11T19:00"})
    s = storage.load_config()["schedule"]
    assert s["exceptions"][0]["hours"] == ["09:00", "17:00"]
    assert s["override"]["until"] == "2026-12-11T19:00+06:00"
    html = client.get("/").get_data(as_text=True)
    assert "Temporary override" in html


def test_security_headers(client):
    r = client.get("/login")
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_form_post_with_null_origin_is_accepted_but_foreign_origin_refused(client):
    """Regression: browsers send "Origin: null" for form posts under strict referrer policies;
    with that, every button form (delete, save...) got 403 on the real Pi."""
    login(client)
    tok = csrf_of(client)
    data = {"revision": "1", "csrf": tok}
    assert client.post("/schedule/override/cancel", data=data, headers={"Origin": "null"}).status_code == 302
    assert client.post("/schedule/override/cancel", data=data, headers={"Origin": "https://localhost"}).status_code == 302
    assert client.post("/schedule/override/cancel", data=data, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/schedule/override/cancel", data={"revision": "1"}, headers={"Origin": "null"}).status_code == 403
    assert client.get("/").headers["Referrer-Policy"] == "same-origin"


def test_keep_on_until_from_dashboard(client, monkeypatch):
    from signage_admin import storage
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-12T19:10:00+06:00")
    login(client)
    html = client.get("/").get_data(as_text=True)
    assert "Keep the screens on until" in html
    tok = csrf_of(client)
    rev = storage.load_config()["revision"]
    r = client.post("/keep-on", data={"csrf": tok, "revision": str(rev), "until": "21:00"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    ov = storage.load_config()["schedule"]["override"]
    assert ov["state"] == "on" and ov["until"] == "2026-12-12T21:00+06:00"
    html = client.get("/").get_data(as_text=True)
    assert "Kept on until" in html and "End now" in html
    # a time that has passed today means tomorrow
    rev = storage.load_config()["revision"]
    client.post("/keep-on", data={"csrf": tok, "revision": str(rev), "until": "07:30"})
    assert storage.load_config()["schedule"]["override"]["until"] == "2026-12-13T07:30+06:00"
    # bad input changes nothing
    rev = storage.load_config()["revision"]
    client.post("/keep-on", data={"csrf": tok, "revision": str(rev), "until": "9pm"})
    assert storage.load_config()["revision"] == rev
    # End now returns to the dashboard and clears the override
    r = client.post("/schedule/override/cancel", data={"csrf": tok, "revision": str(rev), "return": "dashboard"})
    assert r.headers["Location"].endswith("/")
    assert storage.load_config()["schedule"]["override"] is None
