"""Admin password (scrypt), in-memory sessions with CSRF tokens, and login rate limiting."""
import base64
import collections
import hashlib
import hmac
import os
import secrets
import threading
import time

from signage import paths

N, R, P, DKLEN = 2 ** 15, 8, 1, 32
MIN_PASSWORD = 10
IDLE_TIMEOUT = 30 * 60
ABSOLUTE_TIMEOUT = 12 * 3600
PER_IP_FAILS, PER_IP_WINDOW, LOCKOUT = 5, 15 * 60, 15 * 60
MAX_LOCKOUT, LOCKOUT_MEMORY = 24 * 3600, 24 * 3600  # repeat lockouts double, up to 24 h
GLOBAL_FREE, GLOBAL_WINDOW, MAX_DELAY = 30, 15 * 60, 2.0


def _b64(b):
    return base64.b64encode(b).decode("ascii")


def hash_password(pw):
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=N, r=R, p=P, maxmem=64 * 1024 * 1024, dklen=DKLEN)
    return "scrypt$%d$%d$%d$%s$%s" % (N, R, P, _b64(salt), _b64(h))


def verify_password(pw, stored):
    try:
        alg, n, r, p, salt, h = stored.strip().split("$")
        if alg != "scrypt":
            return False
        want = base64.b64decode(h)
        got = hashlib.scrypt(pw.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=64 * 1024 * 1024, dklen=len(want))
        return hmac.compare_digest(got, want)
    except (ValueError, TypeError):
        return False


def read_hash():
    try:
        with open(paths.PASSWORD_FILE, encoding="ascii") as f:
            return f.read().strip() or None
    except FileNotFoundError:
        return None


def write_hash(stored):
    from signage import jsonio
    os.makedirs(paths.ADMIN_DIR, exist_ok=True)
    jsonio.atomic_write_bytes(paths.PASSWORD_FILE, (stored + "\n").encode("ascii"), mode=0o600)


class Sessions:
    def __init__(self):
        self._s = {}
        self._lock = threading.Lock()

    def create(self):
        sid = secrets.token_urlsafe(32)
        t = time.monotonic()
        with self._lock:
            self._s[sid] = {"created": t, "last": t, "csrf": secrets.token_urlsafe(32), "flash": []}
        return sid

    def get(self, sid, touch=True):
        if not sid:
            return None
        t = time.monotonic()
        with self._lock:
            s = self._s.get(sid)
            if s is None:
                return None
            if t - s["last"] > IDLE_TIMEOUT or t - s["created"] > ABSOLUTE_TIMEOUT:
                del self._s[sid]
                return None
            if touch:
                s["last"] = t
            return s

    def drop(self, sid):
        with self._lock:
            self._s.pop(sid, None)

    def drop_others(self, keep_sid):
        with self._lock:
            for k in [k for k in self._s if k != keep_sid]:
                del self._s[k]


class RateLimiter:
    """Per-IP lockout after PER_IP_FAILS wrong passwords in PER_IP_WINDOW. Each further lockout of
    the same IP within 24 h doubles (15 min, 30 min, 1 h, ... 24 h). Globally, many failures only
    slow logins down (never a global lockout, which would let an attacker lock out the operators).
    Firewall-level bans for persistent attackers come from fail2ban (install/fail2ban/)."""

    def __init__(self):
        self._fails = collections.defaultdict(collections.deque)
        self._locked = {}
        self._lockouts = collections.defaultdict(collections.deque)
        self._global = collections.deque()
        self._lock = threading.Lock()

    @staticmethod
    def _trim(dq, window, t):
        while dq and t - dq[0] > window:
            dq.popleft()

    def blocked_for(self, ip):
        """Seconds until this IP may try again (0 = allowed)."""
        with self._lock:
            until = self._locked.get(ip, 0)
            return max(0, int(until - time.monotonic()))

    def delay(self):
        """Global slow-down (never a global lockout)."""
        t = time.monotonic()
        with self._lock:
            self._trim(self._global, GLOBAL_WINDOW, t)
            extra = len(self._global) - GLOBAL_FREE
        return min(MAX_DELAY, 0.1 * extra) if extra > 0 else 0.0

    def fail(self, ip):
        t = time.monotonic()
        with self._lock:
            dq = self._fails[ip]
            dq.append(t)
            self._trim(dq, PER_IP_WINDOW, t)
            self._global.append(t)
            if len(dq) >= PER_IP_FAILS:
                lk = self._lockouts[ip]
                self._trim(lk, LOCKOUT_MEMORY, t)
                lk.append(t)
                self._locked[ip] = t + min(MAX_LOCKOUT, LOCKOUT * 2 ** (len(lk) - 1))
                dq.clear()

    def success(self, ip):
        with self._lock:
            self._fails.pop(ip, None)
            self._locked.pop(ip, None)
