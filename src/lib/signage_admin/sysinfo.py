"""Read-only system diagnostics for the dashboard's System panel.

Everything comes from /proc, /sys and /etc/os-release (readable inside the admin's sandbox); no
commands are run. Each value is None when the file is missing (e.g. not a Raspberry Pi), and the
page shows "Not available" instead.
"""
import datetime as dt
import glob
import os
import platform
import shutil
import socket

# Bits of the firmware's get_throttled value (same meaning as `vcgencmd get_throttled`).
THROTTLE_NOW = {0: "under-voltage", 1: "CPU speed capped", 2: "throttled", 3: "soft temperature limit"}
THROTTLE_PAST = {16: "under-voltage", 17: "CPU speed capped", 18: "throttled", 19: "soft temperature limit"}
THROTTLE_GLOBS = ("/sys/devices/platform/soc/soc:firmware/get_throttled",
                  "/sys/devices/platform/*/*firmware*/get_throttled",
                  "/sys/devices/platform/*firmware*/get_throttled")
TEMP_WARN_C = 80.0  # the Pi firmware starts to throttle around 80-85 °C


def _read(path, limit=4096):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace").strip("\x00 \n\t")
    except OSError:
        return None


def _kv(text, sep=":"):
    out = {}
    for line in (text or "").splitlines():
        if sep in line:
            k, v = line.split(sep, 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def _mb(kb):
    return None if kb is None else round(kb / 1024)


def model():
    return (_read("/proc/device-tree/model") or _read("/sys/firmware/devicetree/base/model")
            or _kv(_read("/proc/cpuinfo", 65536)).get("Model"))


def os_name():
    rel = _kv(_read("/etc/os-release"), "=")
    return rel.get("PRETTY_NAME") or None


def memory():
    m = {}
    for k, v in _kv(_read("/proc/meminfo", 16384)).items():
        try:
            m[k] = int(v.split()[0])
        except (ValueError, IndexError):
            pass
    total, avail = m.get("MemTotal"), m.get("MemAvailable")
    return {"total_mb": _mb(total), "available_mb": _mb(avail),
            "available_pct": round(100 * avail / total) if total and avail is not None else None,
            "swap_total_mb": _mb(m.get("SwapTotal")), "swap_free_mb": _mb(m.get("SwapFree"))}


def temperature_c():
    t = _read("/sys/class/thermal/thermal_zone0/temp")
    try:
        return round(int(t) / 1000, 1)
    except (TypeError, ValueError):
        return None


def _throttle_bits(n):
    return {"now": [t for b, t in THROTTLE_NOW.items() if n >> b & 1],
            "past": [t for b, t in THROTTLE_PAST.items() if n >> b & 1]}


def throttled(reported=None):
    """{'now': [...], 'past': [...]} or None if the firmware value cannot be read.
    reported: `vcgencmd get_throttled` value from the launcher's status (e.g. "0x50000"), used when
    the kernel has no sysfs file (Raspberry Pi OS trixie, kernel 6.12 on a Pi 4 has none)."""
    if reported:
        try:
            return _throttle_bits(int(str(reported), 16))
        except ValueError:
            pass
    for pattern in THROTTLE_GLOBS:
        for p in glob.glob(pattern):
            v = _read(p)
            try:
                n = int(v, 16)
            except (TypeError, ValueError):
                continue
            return _throttle_bits(n)
    return None


def uptime():
    u = _read("/proc/uptime")
    try:
        sec = int(float(u.split()[0]))
    except (AttributeError, ValueError, IndexError):
        return None, None
    boot = dt.datetime.now().astimezone() - dt.timedelta(seconds=sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    text = ("%d day%s, " % (d, "" if d == 1 else "s") if d else "") + "%d h %d min" % (h, rem // 60)
    return text, boot.isoformat(timespec="seconds")


def cpu():
    freq = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    try:
        load = tuple(round(x, 2) for x in os.getloadavg())
    except OSError:
        load = None
    return {"cores": os.cpu_count(), "arch": platform.machine() or None,
            "mhz": round(int(freq) / 1000) if freq and freq.isdigit() else None, "load": load}


def _root_disk():
    """Block device holding / (e.g. mmcblk0 for /dev/mmcblk0p2), or None."""
    for line in (_read("/proc/mounts", 65536) or "").splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[1] == "/" and parts[0].startswith("/dev/"):
            name = os.path.basename(os.path.realpath(parts[0]))
            disk = os.path.basename(os.path.dirname(os.path.realpath("/sys/class/block/%s" % name)))
            return disk if disk and disk != "block" and os.path.exists("/sys/block/%s" % disk) else (
                name if os.path.exists("/sys/block/%s" % name) else None)
    return None


def storage_device():
    """The boot disk's (normally the SD card's) name and size, from /sys/block."""
    root = _root_disk()
    for dev in ([root] if root else ["mmcblk0", "nvme0n1"]):
        size = _read("/sys/block/%s/size" % dev)
        if size and size.isdigit():
            gb = int(size) * 512 / 1e9
            name = _read("/sys/block/%s/device/name" % dev) or _read("/sys/block/%s/device/model" % dev)
            kind = ("SD card" if dev.startswith("mmcblk") else "NVMe drive" if dev.startswith("nvme")
                    else "USB drive" if dev.startswith("sd") else "Disk")
            return "%s%s, %.0f GB" % (kind, " " + name if name else "", gb)
    return None


def disk(path="/"):
    try:
        u = shutil.disk_usage(path)
    except OSError:
        return None
    return {"total_gb": round(u.total / 1e9, 1), "free_gb": round(u.free / 1e9, 1),
            "used_pct": round(100 * u.used / u.total) if u.total else None}


def collect(status=None):
    """status: the launcher's status.json (for values only the launcher can read)."""
    up, boot = uptime()
    return {"model": model(), "os": os_name(), "kernel": platform.release() or None,
            "hostname": socket.gethostname(), "python": platform.python_version(),
            "memory": memory(), "temp_c": temperature_c(), "temp_warn": TEMP_WARN_C,
            "throttled": throttled((status or {}).get("throttled")), "uptime": up, "boot": boot, "cpu": cpu(),
            "storage": storage_device(), "disk": disk("/")}
