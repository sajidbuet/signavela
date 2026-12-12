import os
import threading
import time

from signage import jsonio, launcher, paths


class FakeScreen:
    def __init__(self, name, port):
        self.name, self.port = name, port

    def alive(self):
        return True


class ImmediatePool:
    def submit(self, fn):
        fn()


def make_launcher(monkeypatch):
    L = object.__new__(launcher.Launcher)
    L.screens = {"left": FakeScreen("left", 9222), "right": FakeScreen("right", 9223)}
    L.cec = launcher.CecWorker({"left": "/dev/cec0", "right": "/dev/cec1"})
    L.pool = ImmediatePool()
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    return L


def request(screen, action):
    os.makedirs(paths.REQUESTS_DIR, exist_ok=True)
    jsonio.atomic_write_json(paths.control_request(screen), {"action": action})


def test_power_button_holds_and_schedule_change_clears(monkeypatch):
    L = make_launcher(monkeypatch)
    request("right", "tv-off")
    L.handle_controls()
    assert not os.path.exists(paths.control_request("right"))
    assert L.cec.hold == {"right": "off"} and L.cec.q.get_nowait() == ("tv-off", "right")
    # enforce-on skips the held TV
    calls = []
    monkeypatch.setattr(launcher.cec, "power_state", lambda dev: "standby")
    monkeypatch.setattr(launcher.cec, "wake", lambda dev: calls.append(("wake", dev)))
    monkeypatch.setattr(launcher.cec, "standby", lambda dev: calls.append(("standby", dev)))
    L.cec.put("enforce-on")
    L.cec.put(("tv-on", "left"))
    t = threading.Thread(target=L.cec.run, daemon=True)
    t.start()
    deadline = time.time() + 5
    while L.cec.q.unfinished_tasks and time.time() < deadline and len(calls) < 4:
        time.sleep(0.01)
    time.sleep(0.2)
    assert ("wake", "/dev/cec1") not in calls          # held right TV left alone
    assert ("wake", "/dev/cec0") in calls               # left: enforce + manual on
    # a scheduled change ends the manual setting
    L.applied, L.sched, L.conf = "on", {"reason": "weekly"}, {"outputs": {"left": "HDMI-1", "right": "HDMI-2"}}
    monkeypatch.setattr(launcher.display, "disable", lambda *a: None)
    L.apply_state("off")
    assert L.cec.hold == {}


def test_reload_and_picture(monkeypatch):
    L = make_launcher(monkeypatch)
    done = []
    monkeypatch.setattr(launcher.cdp, "reload", lambda port: done.append(("reload", port)))
    monkeypatch.setattr(launcher.cdp, "screenshot", lambda port: b"\xff\xd8pic%d" % port)
    request("left", "reload")
    request("right", "picture")
    L.handle_controls()
    assert ("reload", 9222) in done
    assert open(paths.screenshot_file("left"), "rb").read() == b"\xff\xd8pic9222"
    assert open(paths.screenshot_file("right"), "rb").read() == b"\xff\xd8pic9223"


def test_bad_request_ignored(monkeypatch):
    L = make_launcher(monkeypatch)
    request("left", "rm -rf")
    L.handle_controls()
    assert not os.path.exists(paths.control_request("left")) and L.cec.q.empty()


from test_app import client, login, csrf_of  # noqa: E402,F401  (fixture)


def test_dashboard_buttons_and_route(client):
    login(client)
    html = client.get("/").get_data(as_text=True)
    assert "Turn TV on" in html and "Reload page" in html and "Refresh preview" in html
    tok = csrf_of(client)
    r = client.post("/screens/left/control", data={"csrf": tok, "action": "reload"})
    assert r.status_code == 302 and "soon=1" in r.headers["Location"]
    assert jsonio.read_json(paths.control_request("left"))["action"] == "reload"
    assert client.post("/screens/left/control", data={"csrf": tok, "action": "shutdown"}).status_code == 400
    assert client.post("/screens/middle/control", data={"csrf": tok, "action": "reload"}).status_code == 400
    assert client.post("/screens/left/control", data={"action": "reload"}).status_code == 403
