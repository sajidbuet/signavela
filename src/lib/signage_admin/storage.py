"""Config and gallery storage for the web admin.

signage.json is the single commit point. Every change holds one exclusive lock (config/.lock) across
read -> revision check -> validate -> write. The lock is not re-entrant: public functions take it,
_private ones expect the caller to hold it.
"""
import copy
import datetime as dt
import json
import os

from signage import SCREENS, jsonio, paths, schedule
from signage.configcheck import default_config, validate

HISTORY_KEEP = 20
EXCEPTION_KEEP_DAYS = 90
DELETE_GRACE = dt.timedelta(minutes=10)
MAX_LIBRARY_IMAGES = 500
MAX_LIBRARY_BYTES = 2 * 1024 ** 3
MIN_FREE_BYTES = 1024 ** 3


class Conflict(Exception):
    """The config changed since the form was loaded."""


class Invalid(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


class Refused(Exception):
    """A request that is understood but not allowed (library full, duplicate, ...)."""


def now():
    return schedule.now()


def lock():
    return jsonio.file_lock(paths.CONFIG_LOCK)


def config_problem():
    """None if signage.json is readable and valid, else a short description."""
    try:
        cfg = jsonio.read_json(paths.CONFIG_FILE)
    except Exception as e:
        return "signage.json cannot be read (%s)" % type(e).__name__
    if cfg is None:
        return None
    errs = validate(cfg)
    return "; ".join(errs[:3]) if errs else None


def load_config():
    """The saved configuration. If signage.json is unreadable or invalid (e.g. a hand edit), fall
    back to the newest valid history copy, then to the defaults, so the admin keeps working and the
    next save or restore repairs the file."""
    try:
        cfg = jsonio.read_json(paths.CONFIG_FILE)
    except Exception:
        cfg = False
    if cfg is None:
        return default_config()
    if cfg is not False and not validate(cfg):
        return cfg
    for h in history_list():
        try:
            old = history_get(h["revision"])
        except Exception:
            continue
        if old is not None and not validate(old):
            return old
    return default_config()


def ensure_initial():
    """Create signage.json with today's deployed settings if it does not exist yet."""
    for d in (paths.CONFIG_DIR, paths.HISTORY_DIR, paths.IMAGES_DIR, paths.THUMBS_DIR,
              paths.REQUESTS_DIR, paths.ADMIN_DIR):
        os.makedirs(d, exist_ok=True)
    with lock():
        if not os.path.exists(paths.CONFIG_FILE):
            cfg = default_config()
            cfg["revision"] = 1
            cfg["updated_at"] = now().isoformat(timespec="seconds")
            jsonio.atomic_write_json(paths.CONFIG_FILE, cfg)


def prune_exceptions(cfg, today=None):
    today = today or now().date()
    cutoff = (today - dt.timedelta(days=EXCEPTION_KEEP_DAYS)).isoformat()
    ex = cfg["schedule"]["exceptions"]
    cfg["schedule"]["exceptions"] = sorted((e for e in ex if e.get("date", "") >= cutoff),
                                           key=lambda e: e.get("date", ""))


def _save_locked(mutate, expected_revision, own_ips=()):
    cur = load_config()
    if expected_revision is not None and cur.get("revision") != expected_revision:
        raise Conflict()
    new = copy.deepcopy(cur)
    res = mutate(new)
    if res is not None:
        new = res
    prune_exceptions(new)
    new["revision"] = int(cur.get("revision", 0)) + 1
    new["updated_at"] = now().isoformat(timespec="seconds")
    errs = validate(new, own_ips)
    if errs:
        raise Invalid(errs)
    os.makedirs(paths.HISTORY_DIR, exist_ok=True)
    if os.path.exists(paths.CONFIG_FILE):
        jsonio.atomic_write_json(os.path.join(paths.HISTORY_DIR, "%08d.json" % cur["revision"]), cur)
        names = sorted(n for n in os.listdir(paths.HISTORY_DIR) if n.endswith(".json"))
        for n in names[:-HISTORY_KEEP]:
            os.unlink(os.path.join(paths.HISTORY_DIR, n))
    jsonio.atomic_write_json(paths.CONFIG_FILE, new)
    return new, cur


def save(mutate, expected_revision, own_ips=()):
    """Apply mutate(cfg) atomically. Returns (new, old). Raises Conflict or Invalid."""
    with lock():
        return _save_locked(mutate, expected_revision, own_ips)


# --- history ---------------------------------------------------------------------------------

def history_list():
    out = []
    try:
        names = sorted((n for n in os.listdir(paths.HISTORY_DIR) if n.endswith(".json")), reverse=True)
    except FileNotFoundError:
        return out
    for n in names:
        try:
            c = jsonio.read_json(os.path.join(paths.HISTORY_DIR, n), {}) or {}
        except Exception:
            continue
        if not isinstance(c, dict) or not isinstance(c.get("revision"), int):
            continue
        out.append({"revision": c.get("revision"), "updated_at": c.get("updated_at")})
    return out


def history_get(rev):
    return jsonio.read_json(os.path.join(paths.HISTORY_DIR, "%08d.json" % int(rev)))


def diff_summary(a, b, prefix=""):
    """List of 'path: old -> new' lines between two configs (ignores revision/updated_at)."""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if not prefix and k in ("revision", "updated_at"):
                continue
            out += diff_summary(a.get(k), b.get(k), prefix + ("." if prefix else "") + str(k))
    elif a != b:
        fmt = lambda v: json.dumps(v, ensure_ascii=False)[:120]
        out.append("%s: %s -> %s" % (prefix, fmt(a), fmt(b)))
    return out


def restore(rev, expected_revision, own_ips=()):
    old = history_get(rev)
    if old is None:
        raise Refused("That saved configuration no longer exists.")
    with lock():
        active = {e["file"] for e in _load_index()["images"] if not e.get("deleted_at")}
        dropped = []

        def mutate(cfg):
            new = copy.deepcopy(old)
            for s in SCREENS:
                imgs = new["screens"][s]["gallery"]["images"]
                dropped.extend(i for i in imgs if i not in active)
                new["screens"][s]["gallery"]["images"] = [i for i in imgs if i in active]
            return new

        new, cur = _save_locked(mutate, expected_revision, own_ips)
    return new, sorted(set(dropped))


# --- gallery ---------------------------------------------------------------------------------

def _load_index():
    idx = jsonio.read_json(paths.GALLERY_INDEX)
    return idx if isinstance(idx, dict) and isinstance(idx.get("images"), list) else {"images": []}


def load_index():
    return _load_index()


def active_images():
    return [e for e in _load_index()["images"] if not e.get("deleted_at")]


def add_image(jpeg, thumb, width, height, original_name):
    import hashlib
    import shutil
    name = hashlib.sha256(jpeg).hexdigest()[:12] + ".jpg"
    with lock():
        idx = _load_index()
        active = [e for e in idx["images"] if not e.get("deleted_at")]
        for e in idx["images"]:
            if e["file"] == name:
                if not e.get("deleted_at"):
                    raise Refused("This image is already in the library.")
                idx["images"].remove(e)
                break
        if len(active) >= MAX_LIBRARY_IMAGES:
            raise Refused("The library is full (%d images). Delete some images first." % MAX_LIBRARY_IMAGES)
        if sum(e.get("bytes", 0) for e in active) + len(jpeg) > MAX_LIBRARY_BYTES:
            raise Refused("The library is full (2 GB). Delete some images first.")
        if shutil.disk_usage(paths.GALLERY_DIR).free - len(jpeg) - len(thumb) < MIN_FREE_BYTES:
            raise Refused("Not enough free disk space on the Pi (must keep 1 GB free).")
        jsonio.atomic_write_bytes(os.path.join(paths.IMAGES_DIR, name), jpeg)
        jsonio.atomic_write_bytes(os.path.join(paths.THUMBS_DIR, name), thumb)
        idx["images"].append({"file": name, "original_name": original_name[:200],
                              "uploaded_at": now().isoformat(timespec="seconds"),
                              "width": width, "height": height, "bytes": len(jpeg), "deleted_at": None})
        jsonio.atomic_write_json(paths.GALLERY_INDEX, idx)
    return name


def screens_using(cfg, name):
    return [s for s in SCREENS if name in cfg["screens"][s]["gallery"]["images"]]


def delete_image(name, expected_revision, own_ips=()):
    """Commit the config without the image first, then mark it deleted; files go at cleanup()."""
    with lock():
        idx = _load_index()
        entry = next((e for e in idx["images"] if e["file"] == name and not e.get("deleted_at")), None)
        if entry is None:
            raise Refused("That image is not in the library.")
        cfg = load_config()
        if screens_using(cfg, name):
            def mutate(c):
                for s in SCREENS:
                    g = c["screens"][s]["gallery"]
                    g["images"] = [i for i in g["images"] if i != name]
            _save_locked(mutate, expected_revision, own_ips)
        entry["deleted_at"] = now().isoformat(timespec="seconds")
        jsonio.atomic_write_json(paths.GALLERY_INDEX, idx)


def _remove_files(name):
    for d in (paths.IMAGES_DIR, paths.THUMBS_DIR):
        try:
            os.unlink(os.path.join(d, name))
        except FileNotFoundError:
            pass


def cleanup():
    """Remove files of images deleted more than 10 minutes ago."""
    t = now()
    with lock():
        idx = _load_index()
        keep = []
        for e in idx["images"]:
            d = e.get("deleted_at")
            if d and t - dt.datetime.fromisoformat(d) > DELETE_GRACE:
                _remove_files(e["file"])
            else:
                keep.append(e)
        if len(keep) != len(idx["images"]):
            idx["images"] = keep
            jsonio.atomic_write_json(paths.GALLERY_INDEX, idx)


def reconcile(own_ips=()):
    """Repair partial writes at admin start. Returns a list of human-readable fixes."""
    fixes = []
    with lock():
        idx = _load_index()
        try:
            files = set(n for n in os.listdir(paths.IMAGES_DIR) if not n.startswith("."))
        except FileNotFoundError:
            files = set()
        known = {e["file"] for e in idx["images"]}
        for n in sorted(files - known):
            _remove_files(n)
            fixes.append("removed unindexed file %s" % n)
        kept = [e for e in idx["images"] if e["file"] in files or e.get("deleted_at")]
        for e in idx["images"]:
            if e not in kept:
                fixes.append("dropped index entry without file %s" % e["file"])
        if len(kept) != len(idx["images"]):
            idx["images"] = kept
            jsonio.atomic_write_json(paths.GALLERY_INDEX, idx)
        active = {e["file"] for e in kept if not e.get("deleted_at")}
        cfg = load_config()
        missing = sorted({i for s in SCREENS for i in cfg["screens"][s]["gallery"]["images"] if i not in active})
        if missing:
            def mutate(c):
                for s in SCREENS:
                    g = c["screens"][s]["gallery"]
                    g["images"] = [i for i in g["images"] if i in active]
            _save_locked(mutate, None, own_ips)
            fixes.append("removed missing images from selections: %s" % ", ".join(missing))
    return fixes


# --- cache rebuild request -------------------------------------------------------------------

def request_rebuild():
    os.makedirs(paths.REQUESTS_DIR, exist_ok=True)
    if not os.path.exists(paths.REBUILD_REQUEST):
        jsonio.atomic_write_bytes(paths.REBUILD_REQUEST, b"", mode=0o660)


def request_file(path):
    """Drop an (empty) request file for the launcher or a path unit."""
    os.makedirs(paths.REQUESTS_DIR, exist_ok=True)
    if not os.path.exists(path):
        jsonio.atomic_write_bytes(path, b"", mode=0o660)


def rebuild_pending():
    return os.path.exists(paths.REBUILD_REQUEST)
