"""Offline cache builder: download each screen's URL with its page requisites into a new build
folder, verify it, and only then swap cache/current to it (atomic symlink rename).

Run by signage-cache-build.service (oneshot; systemd guarantees one at a time). Reads the
launcher-validated config (state/config-good.json). Progress: /run/signage/cache-build.json + .log.
Verification is static: the entry HTML exists and is non-trivial, every local script/stylesheet/image
it references exists in the build, and no script/stylesheet still points at another host (except a
known-unavailable allow-list). A headless-browser render check is a future improvement.
"""
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import time
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from . import SCREENS, jsonio, paths
from .configcheck import default_config, validate

EXTRA_DOMAINS = ["cdn.jsdelivr.net", "cdnjs.cloudflare.com", "fonts.googleapis.com",
                 "fonts.gstatic.com", "unpkg.com", "code.jquery.com", "api.qrserver.com"]
KNOWN_UNAVAILABLE = ("weatherwidget.org", "weatherwidget.io", "rawgit.com")
MIN_FREE_BYTES = 1024 ** 3
MIN_HTML_BYTES = 2048
KEEP_BUILDS = 3
WGET_TIMEOUT = 900

SAVED_RE = re.compile(r'URL:\s*(\S+)\s+\[[^\]]*\]\s+->\s+"([^"]+)"')


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class RefParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []  # (kind, url) kind in script|style|img

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("src"):
            self.refs.append(("script", a["src"]))
        elif tag == "link" and a.get("href") and "stylesheet" in (a.get("rel") or "").lower():
            self.refs.append(("style", a["href"]))
        elif tag in ("img", "source") and a.get("src"):
            self.refs.append(("img", a["src"]))


def verify(entry_abs, build_root):
    """Return (problems, warnings) for one downloaded entry page."""
    problems, warnings = [], []
    try:
        size = os.path.getsize(entry_abs)
    except OSError:
        return ["entry page missing"], warnings
    if size < MIN_HTML_BYTES:
        problems.append("entry page is only %d bytes" % size)
    p = RefParser()
    with open(entry_abs, encoding="utf-8", errors="replace") as f:
        p.feed(f.read())
    base = os.path.dirname(entry_abs)
    root = os.path.realpath(build_root)
    for kind, ref in p.refs:
        ref = ref.strip()
        if not ref or ref.startswith(("data:", "blob:", "#")):
            continue
        parts = urlsplit(ref)
        if parts.scheme in ("http", "https") or ref.startswith("//"):
            host = (parts.hostname or "").lower()
            if host.endswith(KNOWN_UNAVAILABLE):
                warnings.append("known-unavailable %s" % ref)
            elif kind in ("script", "style"):
                problems.append("%s still loads from the internet: %s" % (kind, ref))
            else:
                warnings.append("image from the internet: %s" % ref)
            continue
        if parts.scheme:
            continue
        path = unquote(parts.path)
        if path.startswith("/"):
            problems.append("%s with site-root path was not downloaded: %s" % (kind, ref))
            continue
        local = os.path.realpath(os.path.join(base, path))
        if not local.startswith(root + os.sep) or not os.path.isfile(local):
            (problems if kind in ("script", "style") else warnings).append("missing %s %s" % (kind, path))
    return problems, warnings


def run_wget(url, dest, logf):
    host = urlsplit(url).hostname
    args = ["wget", "-nv", "--page-requisites", "--convert-links", "--adjust-extension", "--span-hosts",
            "--domains=" + ",".join([host] + EXTRA_DOMAINS), "-e", "robots=off", "--timeout=20",
            "--tries=3", "--no-hsts", "--user-agent=EEE-Signage/5", "--directory-prefix", dest, "--", url]
    logf.write("$ wget ... %s\n" % url)
    logf.flush()
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           timeout=WGET_TIMEOUT, errors="replace")
    except subprocess.TimeoutExpired:
        logf.write("wget timed out after %d s\n" % WGET_TIMEOUT)
        return 124, None
    logf.write(p.stdout)
    logf.flush()
    entry = None
    for line in p.stdout.splitlines():
        m = SAVED_RE.search(line)
        if m:
            entry = m.group(2)
            break
    if entry and not os.path.isabs(entry):
        entry = os.path.abspath(entry)
    if entry and not os.path.isfile(entry):
        alt = entry + ".html"
        entry = alt if os.path.isfile(alt) else None
    return p.returncode, entry


def swap_current(build_name):
    tmp = os.path.join(paths.CACHE_DIR, ".current.new")
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(os.path.join("builds", build_name), tmp)
    os.replace(tmp, paths.CACHE_CURRENT)


def prune_builds(keep_name):
    names = sorted(n for n in os.listdir(paths.CACHE_BUILDS) if not n.startswith("."))
    for n in names[:-KEEP_BUILDS]:
        if n != keep_name:
            shutil.rmtree(os.path.join(paths.CACHE_BUILDS, n), ignore_errors=True)


def build():
    os.makedirs(paths.CACHE_BUILDS, exist_ok=True)
    started = time.monotonic()
    status = {"state": "running", "started_at": now_iso(), "finished_at": None, "duration_s": None,
              "urls": [], "error": None, "pid": os.getpid()}
    prev = jsonio.read_json(paths.BUILD_STATUS, {}) or {}
    with open(paths.BUILD_LOG, "w", encoding="utf-8") as logf:
        if prev.get("state") == "running":
            logf.write("note: the previous build (started %s) was interrupted\n" % prev.get("started_at"))
        jsonio.atomic_write_json(paths.BUILD_STATUS, status)

        def finish(state, error=None):
            status.update(state=state, error=error, finished_at=now_iso(),
                          duration_s=round(time.monotonic() - started))
            jsonio.atomic_write_json(paths.BUILD_STATUS, status)
            logf.write("result: %s%s\n" % (state, (" - " + error) if error else ""))
            return 0 if state == "passed" else 1

        # The newest saved settings (a rebuild is often queued together with a URL change, before
        # the launcher has picked it up), re-validated here; else the launcher's last good copy.
        cfg = None
        for src in (paths.CONFIG_FILE, paths.CONFIG_GOOD):
            try:
                c = jsonio.read_json(src)
            except Exception:
                c = None
            if c is not None and not validate(c):
                cfg = c
                break
            if c is not None:
                logf.write("note: %s is invalid; skipped\n" % src)
        if cfg is None:
            cfg = default_config()
            logf.write("note: no valid config yet; using built-in URLs\n")
        free = shutil.disk_usage(paths.CACHE_DIR).free
        if free < MIN_FREE_BYTES:
            return finish("failed", "not enough disk space (%d MB free, need 1024 MB)" % (free // 2 ** 20))

        name = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        bdir = os.path.join(paths.CACHE_BUILDS, name)
        manifest = {"built_at": now_iso(), "screens": {}}
        problems = []
        for s in SCREENS:  # decision 2026-12-11: cache both screens' URLs, even in gallery mode
            url = cfg["screens"][s]["url"]
            status["urls"].append(url)
            jsonio.atomic_write_json(paths.BUILD_STATUS, status)
            dest = os.path.join(bdir, s)
            rc, entry = run_wget(url, dest, logf)
            if entry is None:
                problems.append("%s: page download failed (wget exit %s)" % (s, rc))
                continue
            if rc != 0:  # 4/8: some requisite failed; verify() decides whether that matters
                logf.write("warning %s: wget exit %s (some files failed); checking the result\n" % (s, rc))
            probs, warns = verify(entry, bdir)
            for w in warns:
                logf.write("warning %s: %s\n" % (s, w))
            problems += ["%s: %s" % (s, p) for p in probs]
            manifest["screens"][s] = {"url": url, "entry": s + "/" + os.path.relpath(entry, dest).replace(os.sep, "/")}
        if problems:
            for p in problems:
                logf.write("problem %s\n" % p)
            shutil.rmtree(bdir, ignore_errors=True)
            return finish("failed", "%d problem(s), first: %s" % (len(problems), problems[0]))
        jsonio.atomic_write_json(os.path.join(bdir, "manifest.json"), manifest)
        swap_current(name)
        prune_builds(name)
        return finish("passed")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--if-due"]:  # signage-cache-auto.timer: only queue a build when one is scheduled
        from .cacheauto import check_and_request
        print(check_and_request())
        return 0
    if argv:
        print("usage: signage-cache-builder [--if-due]", file=sys.stderr)
        return 2
    try:
        return build()
    except Exception as e:  # always leave a final state for the dashboard
        jsonio.atomic_write_json(paths.BUILD_STATUS, {"state": "failed", "error": repr(e), "finished_at": now_iso()})
        raise


if __name__ == "__main__":
    sys.exit(main())
