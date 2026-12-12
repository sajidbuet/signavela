"""Onboarding from kiosk.txt: parsing, validation, password erasure, applying settings."""
import importlib.util
import json
import os
import pwd
import subprocess
import sys

import pytest

HERE = os.path.dirname(__file__)
REPO = os.path.abspath(os.path.join(HERE, ".."))
spec = importlib.util.spec_from_file_location("onboard", os.path.join(REPO, "onboard", "onboard.py"))
onboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(onboard)

ME = pwd.getpwuid(os.getuid()).pw_name


@pytest.fixture
def settings(tmp_path, monkeypatch):
    p = tmp_path / "kiosk.txt"
    monkeypatch.setattr(onboard, "SETTINGS", str(p))
    monkeypatch.setattr(onboard, "LOGS", [str(tmp_path / "log.txt")])
    return p


def test_template_parses_and_validates(settings):
    tpl = open(os.path.join(REPO, "kiosk.txt"), encoding="utf-8").read()
    settings.write_text(tpl.replace("KIOSK_USER =", "KIOSK_USER = %s" % ME), encoding="utf-8")
    s = onboard.read_settings()
    assert s["LEFT_URL"].startswith("https://") and s["ON_FROM"] == "08:00"
    c = onboard.check_settings(s)
    assert c["days"] == ["sat", "sun", "mon", "tue", "wed"]
    assert c["holidays"] is False and c["reboot"] is True and c["nets"] == []


def test_bom_crlf_comments_and_password_with_hash(settings):
    settings.write_bytes(("﻿ADMIN_PASSWORD = abc #def 12345\r\nON_DAYS = Sun, mon  # weekdays\r\n"
                          "KIOSK_USER = %s\r\nALLOW_NETWORKS = 10.1.2.0/24, 192.168.5.7\r\n" % ME).encode("utf-8"))
    s = onboard.read_settings()
    assert s["ADMIN_PASSWORD"] == "abc #def 12345"   # passwords keep everything after '='
    c = onboard.check_settings(s)
    assert c["days"] == ["sun", "mon"]
    assert c["nets"] == ["10.1.2.0/24", "192.168.5.7/32"]


def test_blank_days_keep_schedule(settings):
    settings.write_text("ON_DAYS =\nKIOSK_USER = %s\n" % ME, encoding="utf-8")
    assert onboard.check_settings(onboard.read_settings())["days"] is None


def test_errors_are_collected(settings):
    settings.write_text("LEFT_URL = ftp://x\nON_DAYS = sat funday\nON_FROM = 8am\n"
                        "ADMIN_PASSWORD = short\nALLOW_NETWORKS = nonsense\nHOLIDAYS = maybe\n"
                        "KIOSK_USER = no-such-user-xyz\n", encoding="utf-8")
    with pytest.raises(onboard.Fail) as e:
        onboard.check_settings(onboard.read_settings())
    msg = str(e.value)
    for part in ("LEFT_URL", "funday", "ON_FROM", "ADMIN_PASSWORD", "nonsense", "maybe", "no-such-user-xyz"):
        assert part in msg


def test_same_passwords_rejected(settings):
    settings.write_text("ADMIN_PASSWORD = 0123456789\nMAINTENANCE_PASSWORD = 0123456789\n"
                        "KIOSK_USER = %s\n" % ME, encoding="utf-8")
    with pytest.raises(onboard.Fail, match="different"):
        onboard.check_settings(onboard.read_settings())


def test_erase_secrets_keeps_other_lines(settings):
    settings.write_text("# comment\nADMIN_PASSWORD = secret-one-123\nMAINTENANCE_PASSWORD =\n"
                        "LEFT_URL = https://example.org/\n", encoding="utf-8")
    onboard.erase_secrets(["ADMIN_PASSWORD", "MAINTENANCE_PASSWORD"])
    text = settings.read_text(encoding="utf-8")
    assert "secret-one-123" not in text
    assert "# comment" in text and "LEFT_URL = https://example.org/" in text
    s = onboard.read_settings()
    assert s["ADMIN_PASSWORD"] == "" and s["MAINTENANCE_PASSWORD"] == ""


def apply(want):
    env = dict(os.environ, PYTHONPATH=os.path.join(REPO, "src", "lib"))
    return subprocess.run([sys.executable, "-c", onboard.APPLY], input=json.dumps(want), env=env,
                          text=True, capture_output=True)


def test_apply_settings_to_config():
    from signage_admin import storage
    r = apply({"left": "https://example.org/a", "right": None, "days": ["sun", "mon"],
               "hours": ["09:00", None], "holidays": True, "holiday_url": "https://example.org/h.ics"})
    assert r.returncode == 0, r.stderr
    cfg = storage.load_config()
    assert cfg["screens"]["left"]["url"] == "https://example.org/a"
    assert cfg["screens"]["right"]["url"].startswith("https://eee.buet.ac.bd/")
    assert cfg["schedule"]["weekly"]["sun"] == ["09:00", "19:00"]
    assert cfg["schedule"]["weekly"]["sat"] is None
    assert cfg["holidays"] == dict(cfg["holidays"], enabled=True, url="https://example.org/h.ics")


def test_apply_rejects_bad_hours():
    r = apply({"days": ["sun"], "hours": ["19:00", "08:00"], "holidays": False})
    assert r.returncode != 0 and "settings rejected" in r.stderr
