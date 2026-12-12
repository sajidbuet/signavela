"""Local read-only HTTP server for the kiosk browsers (127.0.0.1:8090). Fixed path map, no listings:

  /player/...          -> /opt/signage/player/
  /images/<file>       -> /var/lib/signage/gallery/images/
  /playlist/<s>.json   -> /run/signage/playlist-<s>.json
  /status.json         -> /run/signage/status.json   (startup splash: hostname, IP, admin URL)
  /cache/...           -> /var/lib/signage/cache/current/   (symlink resolved per request)
"""
import mimetypes
import os
import posixpath
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from . import SCREENS, paths

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("font/woff2", ".woff2")


def resolve(url_path):
    """Map a request path to a file on disk, or None. Never escapes the mapped roots."""
    path = posixpath.normpath(unquote(url_path))
    if path in ("/status.json",):
        return paths.STATUS_FILE
    if path.startswith("/playlist/"):
        name = path[len("/playlist/"):]
        for s in SCREENS:
            if name == s + ".json":
                return paths.playlist_file(s)
        return None
    for prefix, root in (("/player/", paths.PLAYER_DIR), ("/images/", paths.IMAGES_DIR),
                         ("/cache/", paths.CACHE_CURRENT)):
        if path.startswith(prefix):
            rel = path[len(prefix):]
            if not rel or rel.startswith("/") or "\x00" in rel:
                return None
            root_real = os.path.realpath(root)
            full = os.path.realpath(os.path.join(root_real, *rel.split("/")))
            if full == root_real or not full.startswith(root_real + os.sep):
                return None
            return full
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "signage-http"
    sys_version = ""

    def log_message(self, fmt, *args):  # quiet; errors only
        pass

    def _send(self, head_only):
        target = resolve(urlsplit(self.path).path)
        if not target or not os.path.isfile(target):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(target)[0] or "application/octet-stream"
        try:
            with open(target, "rb") as f:
                data = f.read()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if target.endswith(".json") or "/player/" in target.replace(os.sep, "/"):
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def do_GET(self):
        self._send(False)

    def do_HEAD(self):
        self._send(True)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    port = int(argv[0]) if argv else 8090
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()
