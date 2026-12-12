"""Emergency SSH/VNC windows (root helper) and brute-force protections."""
import json
import os
import re

import pytest

from signage import jsonio, paths, remote
from signage_admin import auth


class FakeSystemd:
    def __init__(self, installed=("ssh.service",), active=()):
        self.installed, self.on, self.calls = set(installed), set(active), []

    def exists(self, u):
        return u in self.installed

    def active(self, u):
        return u in self.on

    def start(self, u):
        self.calls.append(("start", u)); self.on.add(u); return True

    def stop(self, u):
        self.calls.append(("stop", u)); self.on.discard(u); return True

    def enable_now(self, u):
        self.calls.append(("enable", u)); self.on.add(u); return True

    def disable_now(self, u):
        self.calls.append(("disable", u)); self.on.discard(u); return True


class Clock:
    def __init__(self, t=1_800_000_000):
        self.t = t

    def __call__(self):
        return self.t


def request(**kw):
    os.makedirs(paths.REQUESTS_DIR, exist_ok=True)
    body = {"id": "abcdef1234567890", "action": "enable", "service": "ssh", "minutes": 60,
            "password": "maint-secret-1", "ip": "10.0.0.5"}
    body.update(kw)
    jsonio.atomic_write_json(paths.REMOTE_REQUEST, body, mode=0o600)


def helper(sysd, clock, good="maint-secret-1"):
    return remote.Helper(conf=remote.load_conf(), sysd=sysd, clock=clock,
                         verify=lambda pw: pw == good)


def run(sysd, clock, **kw):
    h = helper(sysd, clock, **kw)
    h.run()
    return h


def test_enable_then_expire_restores_previous_state():
    sysd, clock = FakeSystemd(), Clock()
    request()
    h = run(sysd, clock)
    assert not os.path.exists(paths.REMOTE_REQUEST)  # password never left on disk
    assert h.state["last_result"]["ok"] and "ssh.service" in sysd.on
    st = jsonio.read_json(paths.REMOTE_STATUS)
    assert st["services"]["ssh"]["active"] and st["services"]["ssh"]["until"]
    assert "password" not in json.dumps(jsonio.read_json(paths.REMOTE_STATE))
    clock.t += 59 * 60
    run(sysd, clock)
    assert "ssh.service" in sysd.on
    clock.t += 2 * 60
    run(sysd, clock)
    assert "ssh.service" not in sysd.on  # was inactive before the window


def test_already_running_service_is_left_running_after_window():
    sysd, clock = FakeSystemd(active=("ssh.service",)), Clock()
    request()
    run(sysd, clock)
    clock.t += 3600 + 1
    run(sysd, clock)
    assert "ssh.service" in sysd.on and ("stop", "ssh.service") not in sysd.calls


def test_window_restarts_after_reboot_inside_window():
    sysd, clock = FakeSystemd(), Clock()
    request()
    run(sysd, clock)
    sysd.on.clear()  # reboot
    clock.t += 600
    run(sysd, clock)
    assert "ssh.service" in sysd.on


def test_wrong_passwords_lock_and_lockout_doubles():
    sysd, clock = FakeSystemd(), Clock()
    for i in range(3):
        request(password="wrong", id="req%013d" % i)
        h = run(sysd, clock)
    assert "locked" in h.state["last_result"]["message"]
    first = h.state["locked_until"] - clock.t
    request()  # right password while locked
    h = run(sysd, clock)
    assert not h.state["last_result"]["ok"] and "ssh.service" not in sysd.on
    clock.t += first + 1
    for i in range(3):
        request(password="wrong", id="again%011d" % i)
        h = run(sysd, clock)
    assert h.state["locked_until"] - clock.t == 2 * first


def test_disable_needs_no_password_and_works_when_locked():
    sysd, clock = FakeSystemd(), Clock()
    request()
    run(sysd, clock)
    request(action="disable", password=None, id="disable123456789")
    h = run(sysd, clock)
    assert h.state["last_result"]["ok"] and "ssh.service" not in sysd.on


@pytest.mark.parametrize("bad", [
    {"service": "telnet"}, {"minutes": 9999}, {"minutes": "60"}, {"action": "shell"}, {"id": "../x"},
])
def test_invalid_requests_refused(bad):
    sysd, clock = FakeSystemd(), Clock()
    request(**bad)
    h = run(sysd, clock)
    assert not h.state["last_result"]["ok"] and not sysd.calls


def test_not_installed_and_baseline_off():
    sysd, clock = FakeSystemd(installed=()), Clock()
    request(service="vnc")
    h = run(sysd, clock)
    assert "not installed" in h.state["last_result"]["message"]
    os.makedirs(paths.ETC_DIR, exist_ok=True)
    jsonio.atomic_write_json(paths.REMOTE_CONF, {"services": {"ssh": {"baseline": "off"}}})
    sysd = FakeSystemd(active=("ssh.service",))
    run(sysd, clock)
    assert ("disable", "ssh.service") in sysd.calls


def test_progressive_web_lockout(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: t[0])
    lim = auth.RateLimiter()
    for _ in range(5):
        lim.fail("1.2.3.4")
    first = lim.blocked_for("1.2.3.4")
    assert first == auth.LOCKOUT
    t[0] += first + 1
    for _ in range(5):
        lim.fail("1.2.3.4")
    assert lim.blocked_for("1.2.3.4") == 2 * auth.LOCKOUT
    assert lim.blocked_for("5.6.7.8") == 0


def test_emergency_page_forwards_request(client):
    from test_app import login
    login(client)
    html = client.get("/emergency").get_data(as_text=True)
    assert "hasn't reported" in html
    jsonio.atomic_write_json(paths.REMOTE_STATUS, remote.Helper(sysd=FakeSystemd(), clock=Clock()).status())
    html = client.get("/emergency").get_data(as_text=True)
    csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    r = client.post("/emergency/enable", data={"csrf": csrf, "service": "ssh", "minutes": "60",
                                               "maintenance_password": "pw-123456789", "note": "fix wifi"})
    assert r.status_code == 302 and "req=" in r.headers["Location"]
    req = json.load(open(paths.REMOTE_REQUEST))
    assert req["password"] == "pw-123456789" and req["service"] == "ssh" and req["minutes"] == 60
    assert oct(os.stat(paths.REMOTE_REQUEST).st_mode & 0o777) == "0o600"
    assert client.post("/emergency/enable", data={"csrf": csrf, "service": "bash", "minutes": "60"}).status_code == 400


from test_app import client  # noqa: E402,F401  (fixture)
