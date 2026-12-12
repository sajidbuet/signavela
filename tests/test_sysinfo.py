from signage_admin import sysinfo


def test_collect_never_fails_and_has_basics():
    info = sysinfo.collect()
    assert info["hostname"] and info["python"]
    assert info["memory"]["total_mb"] is None or info["memory"]["total_mb"] > 0


def test_throttled_bits(monkeypatch):
    monkeypatch.setattr(sysinfo.glob, "glob", lambda p: ["/x/get_throttled"])
    monkeypatch.setattr(sysinfo, "_read", lambda p, limit=4096: "50005")
    t = sysinfo.throttled()
    assert t["now"] == ["under-voltage", "throttled"]
    assert t["past"] == ["under-voltage", "throttled"]
    monkeypatch.setattr(sysinfo, "_read", lambda p, limit=4096: "0x0")
    assert sysinfo.throttled() == {"now": [], "past": []}


def test_throttled_from_launcher_report(monkeypatch):
    monkeypatch.setattr(sysinfo.glob, "glob", lambda p: [])
    assert sysinfo.throttled("0x0") == {"now": [], "past": []}
    assert sysinfo.throttled("0x50000") == {"now": [], "past": ["under-voltage", "throttled"]}
    assert sysinfo.throttled("garbage") is None and sysinfo.throttled(None) is None


def test_missing_files_give_none(monkeypatch):
    monkeypatch.setattr(sysinfo, "_read", lambda p, limit=4096: None)
    monkeypatch.setattr(sysinfo.glob, "glob", lambda p: [])
    assert sysinfo.model() is None and sysinfo.temperature_c() is None and sysinfo.throttled() is None
    assert sysinfo.memory()["total_mb"] is None and sysinfo.uptime() == (None, None)
    assert sysinfo.storage_device() is None


from test_app import client, login  # noqa: E402,F401  (fixture)


def test_system_tab(client):
    login(client)
    html = client.get("/system").get_data(as_text=True)
    for label in ("Raspberry Pi", "Operating system", "Memory", "CPU temperature", "Power", "Software and processor"):
        assert label in html
    dash = client.get("/").get_data(as_text=True)
    assert "CPU temperature" not in dash and 'href="/system"' in dash


def test_screenshot_preview(client, monkeypatch):
    import os
    from signage import jsonio, paths, schedule
    login(client)
    assert client.get("/screenshot/left.jpg").status_code == 404
    assert client.get("/screenshot/../x.jpg").status_code == 404
    os.makedirs(paths.RUN_DIR, exist_ok=True)
    jsonio.atomic_write_bytes(paths.screenshot_file("left"), b"\xff\xd8fakejpeg", mode=0o640)
    r = client.get("/screenshot/left.jpg")
    assert r.status_code == 200 and r.data.startswith(b"\xff\xd8")
    monkeypatch.setattr(schedule, "decide", lambda cfg, *a, **k: {"state": "on", "reason": "weekly"})
    html = client.get("/").get_data(as_text=True)
    assert "/screenshot/left.jpg?v=" in html and "/screenshot/right.jpg" not in html
    client.cookie_jar.clear()
    assert client.get("/screenshot/left.jpg").status_code in (302, 401)
