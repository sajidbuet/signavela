"""Atomic JSON files and an exclusive file lock."""
import contextlib
import json
import os
import tempfile

try:
    import fcntl
except ImportError:  # Windows dev machines: locking becomes a no-op
    fcntl = None


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def atomic_write_bytes(path, data, mode=0o640):
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    if hasattr(os, "O_DIRECTORY"):
        dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def atomic_write_json(path, obj, mode=0o640):
    data = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False).encode("utf-8") + b"\n"
    atomic_write_bytes(path, data, mode)


@contextlib.contextmanager
def file_lock(path):
    """Exclusive advisory lock held for the duration of the block (process- and thread-safe
    when every thread opens its own descriptor, which this does)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    f = open(path, "a+")
    try:
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        f.close()
