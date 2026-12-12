import os
import threading
import urllib.request

from signage import cdp, cec, httpd, jsonio, paths
from signage.cachebuild import verify
from signage.launcher import web_target

PH = "http://127.0.0.1:8090/player/placeholder.html"
CACHE = "http://127.0.0.1:8090/cache/left/x.html?v=1"
U = "https://eee.buet.ac.bd/a"


def test_web_target_first_decision():
    assert web_target("starting", None, 1, U, False, CACHE, PH) == ("live", U)
    assert web_target("starting", None, 0, U, False, CACHE, PH) == ("cache", CACHE)
    assert web_target("starting", None, 0, U, False, None, PH) == ("placeholder", PH)
    assert web_target("gallery", None, 0, U, False, CACHE, PH) == ("cache", CACHE)


def test_web_target_no_flapping():
    assert web_target("live", U, 0, U, False, CACHE, PH) == ("live", U)      # site down, page in memory
    assert web_target("live", U, 0, U, True, CACHE, PH) == ("cache", CACHE)  # error page -> cache
    assert web_target("cache", U, 1, U, False, CACHE, PH) == ("cache", CACHE)
    assert web_target("cache", U, 2, U, False, CACHE, PH) == ("live", U)      # two good probes
    assert web_target("live", "https://old/", 1, U, False, CACHE, PH) == ("live", U)  # URL changed


def test_cec_power_parse():
    assert cec.parse_power("\tpwr-state: on (0x00)") == "on"
    assert cec.parse_power("\tpwr-state: standby (0x01)") == "standby"
    assert cec.parse_power("pwr-state: in transition standby to on (0x02)") == "to-on"
    assert cec.parse_power("Tx, Not Acknowledged") == "no-reply"


def test_ws_frame_encoding():
    f = cdp.encode_frame(b"hi", mask_key=b"\x00\x00\x00\x00")
    assert f == b"\x81\x82\x00\x00\x00\x00hi"
    assert cdp.encode_frame(b"x" * 300, mask_key=b"\0\0\0\0")[1:4] == b"\xfe\x01\x2c"


def test_httpd_mapping_and_traversal():
    os.makedirs(paths.PLAYER_DIR)
    with open(os.path.join(paths.PLAYER_DIR, "index.html"), "w") as f:
        f.write("ok")
    os.makedirs(paths.RUN_DIR, exist_ok=True)
    jsonio.atomic_write_json(paths.playlist_file("left"), {"images": []})
    assert httpd.resolve("/player/index.html").endswith("index.html")
    assert httpd.resolve("/playlist/left.json") == paths.playlist_file("left")
    assert httpd.resolve("/playlist/../../etc.json") is None
    assert httpd.resolve("/player/../../etc/passwd") is None
    assert httpd.resolve("/player/%2e%2e/%2e%2e/etc/passwd") is None
    assert httpd.resolve("/etc/passwd") is None
    srv = httpd.ThreadingHTTPServer(("127.0.0.1", 0), httpd.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = urllib.request.urlopen("http://127.0.0.1:%d/player/index.html" % srv.server_port)
        assert r.read() == b"ok" and r.headers["X-Content-Type-Options"] == "nosniff"
    finally:
        srv.shutdown()


def test_cache_verify(tmp_path):
    root = tmp_path / "b"
    (root / "left/site/css").mkdir(parents=True)
    (root / "left/site/css/a.css").write_text("x")
    page = root / "left/site/index.html"
    body = "<p>" + "x" * 3000 + "</p>"
    page.write_text('<link rel="stylesheet" href="css/a.css"><script src="https://cdn.example/x.js"></script>'
                    '<script src="https://rawgit.com/y.js"></script><img src="img/missing.png">' + body)
    probs, warns = verify(str(page), str(root))
    assert probs == ["script still loads from the internet: https://cdn.example/x.js"]
    assert any("rawgit" in w for w in warns) and any("missing img" in w for w in warns)
