from signage import launcher

XRANDR_DARK = """Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 7680 x 7680
HDMI-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 575mm x 323mm
   1920x1080     60.00*+  60.00    50.00
HDMI-2 connected (normal left inverted right x axis y axis)
   1920x1080     60.00 +  60.00    50.00
"""
XRANDR_OK = XRANDR_DARK.replace("HDMI-2 connected (", "HDMI-2 connected 1920x1080+1920+0 (")
XRANDR_OFF = XRANDR_DARK.replace("HDMI-2 connected (", "HDMI-2 disconnected (")


def run_check(monkeypatch, xrandr_out):
    calls = []
    monkeypatch.setattr(launcher.display, "_run", lambda a, timeout=10: (0, xrandr_out))
    monkeypatch.setattr(launcher.display, "enable", lambda *a: calls.append(a))
    L = object.__new__(launcher.Launcher)
    L.conf = {"outputs": {"left": "HDMI-1", "right": "HDMI-2"}, "mode": "1920x1080"}
    L.last_place = L.last_outputs = 0.0
    L.check_outputs()
    return calls, L


def test_connected_output_without_mode_is_reenabled(monkeypatch):
    calls, L = run_check(monkeypatch, XRANDR_DARK)
    assert calls == [("HDMI-1", "HDMI-2", "1920x1080")]
    assert L.last_place != 0.0 and L.last_outputs > L.last_place  # placement due again in ~5 s


def test_active_or_disconnected_outputs_left_alone(monkeypatch):
    assert run_check(monkeypatch, XRANDR_OK)[0] == []
    assert run_check(monkeypatch, XRANDR_OFF)[0] == []
