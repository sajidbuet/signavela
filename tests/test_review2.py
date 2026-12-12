"""Regression tests for Goldfish round-2 findings."""
import io
import json
import os

import pytest

from signage import configcheck, jsonio, paths
from signage.configcheck import default_config, url_problem, validate
from test_app import client  # noqa: F401  (fixture)


@pytest.mark.parametrize("url", [
    "http://127.1:9222/", "http://2130706433:9222/", "http://0x7f000001/", "http://0/",
    "http://[::ffff:127.0.0.1]:9222/", "http://[::ffff:7f00:1]/", "http://localhost./",
])
def test_url_bypasses_rejected(url):
    assert url_problem(url)


@pytest.mark.parametrize("url", ["https://eee.buet.ac.bd/", "http://10.1.2.3/x", "https://a1.example.com/"])
def test_normal_urls_allowed(url):
    assert url_problem(url) is None


def test_resolved_problem_catches_dns_to_loopback(monkeypatch):
    monkeypatch.setattr(configcheck.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 80))])
    assert configcheck.resolved_problem("http://evil.example/")


@pytest.mark.parametrize("mut", [
    lambda c: c["schedule"]["exceptions"].append({"date": {}, "type": "on"}),
    lambda c: c["screens"]["left"]["gallery"].__setitem__("images", [[1]]),
    lambda c: c["schedule"].__setitem__("weekly", {1: None}),
    lambda c: c["screens"]["left"]["gallery"].__setitem__("images", ["abcdef123456.jpg\n"]),
])
def test_validate_never_raises(mut):
    c = default_config()
    mut(c)
    assert validate(c)


def test_admin_survives_corrupt_config(client):
    from test_app import login
    login(client)
    with open(paths.CONFIG_FILE, "w") as f:
        f.write("{not json")
    r = client.get("/")
    assert r.status_code == 200 and b"damaged" in r.data
    from signage_admin import storage
    cfg = storage.load_config()
    assert not validate(cfg)


def test_large_png_memory_path():
    from PIL import Image
    from signage_admin import images
    im = Image.new("RGBA", (4000, 3000), (255, 0, 0, 128))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    jpeg, thumb, w, h = images.ingest(buf.getvalue())
    assert (w, h) == (1440, 1080)
