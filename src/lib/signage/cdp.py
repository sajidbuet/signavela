"""Minimal Chrome DevTools Protocol client (standard library only; no python3-websocket needed).

Only what the launcher needs: list page targets, Page.navigate, Page.reload, liveness check.
DevTools listens on 127.0.0.1 only (--remote-debugging-address=127.0.0.1).
"""
import base64
import json
import os
import socket
import struct
import urllib.request
from urllib.parse import urlsplit

HOST = "127.0.0.1"


class CDPError(Exception):
    pass


def http_json(port, path, timeout=5, method="GET"):
    req = urllib.request.Request("http://%s:%d%s" % (HOST, port, path), method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def alive(port, timeout=5):
    try:
        http_json(port, "/json/version", timeout)
        return True
    except Exception:
        return False


def page_targets(port, timeout=5):
    return [t for t in http_json(port, "/json/list", timeout) if t.get("type") == "page"]


def current_url(port):
    t = page_targets(port)
    return t[0].get("url", "") if t else ""


# --- WebSocket (RFC 6455) client, text frames only ---------------------------------------

def encode_frame(payload, opcode=0x1, mask_key=None):
    mask_key = mask_key if mask_key is not None else os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack("!H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack("!Q", n)
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return head + mask_key + masked


class WebSocket:
    def __init__(self, url, timeout=10):
        u = urlsplit(url)
        if u.hostname not in ("127.0.0.1", "localhost"):
            raise CDPError("refusing non-local DevTools socket %s" % url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + ("?" + u.query if u.query else "")
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n") % (path, u.hostname, u.port or 80, key)
        self.sock.sendall(req.encode())
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("DevTools closed during handshake")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CDPError("DevTools handshake failed: %r" % head[:80])

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CDPError("DevTools socket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text):
        self.sock.sendall(encode_frame(text.encode("utf-8")))

    def recv_text(self):
        parts = []
        while True:
            b0, b1 = self._read(2)
            opcode, fin = b0 & 0x0F, b0 & 0x80
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise CDPError("DevTools closed the socket")
            if opcode == 0x9:  # ping -> pong
                self.sock.sendall(encode_frame(data, opcode=0xA))
                continue
            if opcode in (0x1, 0x0):
                parts.append(data)
                if fin:
                    return b"".join(parts).decode("utf-8")

    def close(self):
        try:
            self.sock.sendall(encode_frame(b"", opcode=0x8))
        except OSError:
            pass
        self.sock.close()


def call(port, method, params=None, timeout=10):
    targets = page_targets(port)
    if not targets:
        raise CDPError("no page target on port %d" % port)
    ws = WebSocket(targets[0]["webSocketDebuggerUrl"], timeout=timeout)
    try:
        ws.send_text(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(ws.recv_text())
            if msg.get("id") == 1:
                if "error" in msg:
                    raise CDPError("%s failed: %s" % (method, msg["error"]))
                return msg.get("result", {})
    finally:
        ws.close()


def screenshot(port, scale=0.25, quality=60):
    """JPEG bytes of what the page currently shows, scaled down (0.25 -> 480x270 for 1080p)."""
    params = {"format": "jpeg", "quality": quality}
    try:
        vv = call(port, "Page.getLayoutMetrics").get("cssVisualViewport") or {}
        if vv.get("clientWidth") and vv.get("clientHeight"):
            params["clip"] = {"x": vv.get("pageX", 0), "y": vv.get("pageY", 0), "width": vv["clientWidth"],
                              "height": vv["clientHeight"], "scale": scale}
    except CDPError:
        pass  # full-size capture instead
    res = call(port, "Page.captureScreenshot", params, timeout=15)
    return base64.b64decode(res["data"])


def navigate(port, url):
    res = call(port, "Page.navigate", {"url": url})
    if res.get("errorText"):
        raise CDPError("navigate %s: %s" % (url, res["errorText"]))
    return res


def reload(port):
    return call(port, "Page.reload", {"ignoreCache": True})
