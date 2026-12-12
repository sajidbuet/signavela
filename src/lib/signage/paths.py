"""Filesystem locations. Every path can be overridden by an environment variable (tests, dev)."""
import os

OPT_DIR = os.environ.get("SIGNAGE_OPT_DIR", "/opt/signage")
VAR_DIR = os.environ.get("SIGNAGE_VAR_DIR", "/var/lib/signage")
RUN_DIR = os.environ.get("SIGNAGE_RUN_DIR", "/run/signage")
ETC_DIR = os.environ.get("SIGNAGE_ETC_DIR", "/etc/signage")

CONFIG_DIR = os.path.join(VAR_DIR, "config")
CONFIG_FILE = os.path.join(CONFIG_DIR, "signage.json")
CONFIG_LOCK = os.path.join(CONFIG_DIR, ".lock")
HISTORY_DIR = os.path.join(CONFIG_DIR, "history")

GALLERY_DIR = os.path.join(VAR_DIR, "gallery")
IMAGES_DIR = os.path.join(GALLERY_DIR, "images")
THUMBS_DIR = os.path.join(GALLERY_DIR, "thumbs")
GALLERY_INDEX = os.path.join(GALLERY_DIR, "index.json")

REQUESTS_DIR = os.path.join(VAR_DIR, "requests")
REBUILD_REQUEST = os.path.join(REQUESTS_DIR, "rebuild-cache")

ADMIN_DIR = os.path.join(VAR_DIR, "admin")
PASSWORD_FILE = os.path.join(ADMIN_DIR, "password")
AUDIT_LOG = os.path.join(ADMIN_DIR, "audit.log")

STATE_DIR = os.path.join(VAR_DIR, "state")
CONFIG_GOOD = os.path.join(STATE_DIR, "config-good.json")
LAST_SCHEDULE = os.path.join(STATE_DIR, "last-schedule.json")

CACHE_DIR = os.path.join(VAR_DIR, "cache")
CACHE_BUILDS = os.path.join(CACHE_DIR, "builds")
CACHE_CURRENT = os.path.join(CACHE_DIR, "current")
CACHE_AUTO_STATE = os.path.join(CACHE_DIR, "auto.json")  # last automatic request
HOLIDAYS_DIR = os.path.join(VAR_DIR, "holidays")          # written by the launcher, read by the admin
HOLIDAYS_FILE = os.path.join(HOLIDAYS_DIR, "holidays.json")
HOLIDAYS_REQUEST = os.path.join(REQUESTS_DIR, "refresh-holidays")

STATUS_FILE = os.path.join(RUN_DIR, "status.json")
BUILD_STATUS = os.path.join(RUN_DIR, "cache-build.json")
BUILD_LOG = os.path.join(RUN_DIR, "cache-build.log")


CONTROL_ACTIONS = ("tv-on", "tv-off", "reload", "picture")


def control_request(screen):
    """Dashboard button request for one screen (written by the admin, consumed by the launcher)."""
    return os.path.join(REQUESTS_DIR, "control-%s.json" % screen)


def screenshot_file(screen):
    """Latest preview picture of a screen (tmpfs: no SD-card writes)."""
    return os.path.join(RUN_DIR, "screenshot-%s.jpg" % screen)


def playlist_file(screen):
    return os.path.join(RUN_DIR, "playlist-%s.json" % screen)


PLAYER_DIR = os.path.join(OPT_DIR, "player")
TLS_CERT = os.path.join(ETC_DIR, "tls", "cert.pem")
TLS_KEY = os.path.join(ETC_DIR, "tls", "key.pem")
LAUNCHER_CONF = os.path.join(ETC_DIR, "launcher.json")
ADMIN_ALLOW = os.path.join(ETC_DIR, "admin-allow.conf")

# Emergency remote access (SSH/VNC). The request is written by the web admin (mode 0600, holds the
# maintenance password for a second or two) and consumed by the root helper, which alone can read
# the maintenance password hash and change system services.
REMOTE_REQUEST = os.path.join(REQUESTS_DIR, "remote-access.json")
REMOTE_STATUS = os.path.join(RUN_DIR, "remote-access.json")
REMOTE_STATE = os.path.join(VAR_DIR, "remote-access-state.json")   # root-only
REMOTE_CONF = os.path.join(ETC_DIR, "remote-access.json")
MAINT_PASSWORD_FILE = os.path.join(ETC_DIR, "maintenance-password")  # root-only (0600)
