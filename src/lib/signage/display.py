"""X11 helpers: output layout, screen blanking, window placement (ported from the 2026-11-18 hotfix)."""
import re
import subprocess


def _run(args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def x_ready():
    return _run(["xset", "q"], timeout=5)[0] == 0


def no_blanking():
    for a in (["s", "off"], ["-dpms"], ["s", "noblank"]):
        _run(["xset"] + a)


def outputs():
    """{name: {"connected": bool, "active": bool}} from xrandr."""
    rc, out = _run(["xrandr", "--query"])
    res, cur = {}, None
    for line in out.splitlines():
        m = re.match(r"^(\S+) (connected|disconnected)", line)
        if m:
            cur = m.group(1)
            res[cur] = {"connected": m.group(2) == "connected", "active": bool(re.search(r"\d+x\d+\+\d+\+\d+", line))}
        elif cur and "*" in line:
            res[cur]["active"] = True
    return res


def enable(left_output, right_output, mode="1920x1080"):
    _run(["xrandr", "--output", left_output, "--mode", mode, "--pos", "0x0", "--primary"])
    _run(["xrandr", "--output", right_output, "--mode", mode, "--right-of", left_output])


def disable(*names):
    for n in names:
        _run(["xrandr", "--output", n, "--off"])


def find_window(wm_class=None, pid=None):
    for args in ((["--class", wm_class] if wm_class else None), (["--pid", str(pid)] if pid else None)):
        if not args:
            continue
        rc, out = _run(["xdotool", "search", "--onlyvisible"] + args)
        ids = out.split()
        if ids:
            return ids[-1]
    return None


def window_x(win):
    rc, out = _run(["xdotool", "getwindowgeometry", win])
    m = re.search(r"Position:\s*(-?\d+),", out)
    return int(m.group(1)) if m else None


def place(win, x):
    """Move a window to x (y=0) only if it is misplaced; re-apply fullscreen. Returns True if moved."""
    cur = window_x(win)
    if cur == x:
        return False
    _run(["wmctrl", "-i", "-r", win, "-b", "remove,fullscreen"])
    _run(["xdotool", "windowmove", win, str(x), "0"])
    _run(["wmctrl", "-i", "-r", win, "-b", "add,fullscreen"])
    return True
