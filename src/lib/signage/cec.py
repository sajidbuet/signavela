"""HDMI-CEC through the kernel CEC framework (cec-ctl only; cec-client/libcec is not used because it
grabs /dev/cec0 and releases its logical address on exit -- see hotfix 2026-11-18)."""
import re
import subprocess
import time

OSD_NAME = "EEE-Signage"


def _run(args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def ensure(dev):
    """An adapter without a logical address transmits nothing; (re)register as playback device."""
    out = _run(["cec-ctl", "-d", dev])
    if re.search(r"Logical Address Mask\s*:\s*0x0000", out):
        _run(["cec-ctl", "-d", dev, "--playback", "--osd-name", OSD_NAME])
        time.sleep(1)
        return True
    return False


def physical_address(dev):
    m = re.search(r"Physical Address\s*:\s*([0-9a-f.]+)", _run(["cec-ctl", "-d", dev]))
    return m.group(1) if m else None


def parse_power(out):
    m = re.search(r"pwr-state:\s*(.+?)\s*\(0x", out)
    if not m:
        return "no-reply"
    s = m.group(1)
    if "standby to on" in s:
        return "to-on"
    if "on to standby" in s:
        return "to-standby"
    if s in ("on", "standby"):
        return s
    return s.replace(" ", "-")


def power_state(dev):
    return parse_power(_run(["cec-ctl", "-d", dev, "--to", "0", "--give-device-power-status"], timeout=8))


def wake(dev):
    ensure(dev)
    _run(["cec-ctl", "-d", dev, "--to", "0", "--image-view-on"])
    pa = physical_address(dev)
    if pa and pa != "f.f.f.f":
        _run(["cec-ctl", "-d", dev, "--active-source", "phys-addr=" + pa])


def standby(dev):
    ensure(dev)
    _run(["cec-ctl", "-d", dev, "--to", "0", "--standby"])
