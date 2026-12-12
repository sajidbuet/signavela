"""Signavela web admin (Flask). Run with Gunicorn + TLS: see systemd/signage-admin.service.

Writes only validated files (signage.json, gallery, rebuild request, its own admin data) and reads the
launcher's status. Never runs system commands.
"""
import datetime as dt
import hmac
import json
import os
import re
import secrets
import sys
import time
import urllib.parse

from flask import Flask, abort, g, jsonify, redirect, render_template, request, send_from_directory, url_for

from signage import SCREENS, cacheauto, holidays, jsonio, paths, remote, schedule
from signage.configcheck import DAYS, SLIDE_MAX, SLIDE_MIN, MAX_NOTE, url_problem
from signage.launcher import probe

from . import auth, images, storage, sysinfo

PUBLIC_ENDPOINTS = {"login", "static"}
DAY_NAMES = {"sat": "Saturday", "sun": "Sunday", "mon": "Monday", "tue": "Tuesday",
             "wed": "Wednesday", "thu": "Thursday", "fri": "Friday"}
TIMES = ["%02d:%02d" % (m // 60, m % 60) for m in range(0, 24 * 60 + 1, 15)]
SHOWING_TEXT = {"live": "Live website", "cache": "Offline copy (site unreachable)", "gallery": "Gallery",
                "placeholder": "Placeholder: no content available", "starting": "Starting…",
                "browser-down": "Browser restarting"}
TV_TEXT = {"on": "On", "standby": "Standby", "to-on": "Turning on", "to-standby": "Turning off",
           "unknown": "Not checked yet",
           "no-reply": "No answer from TV (check the TV's HDMI-CEC setting, or use its remote)"}
REASON_TEXT = {"weekly": "Normal weekly schedule", "exception": "Exception date", "override": "Temporary override",
               "holiday": "Public holiday",
               "clock-unsynced": "Clock not synced yet: keeping last state", "starting": "Starting",
               "config-error": "Settings rejected: keeping last good settings"}
AUDIT_MAX_BYTES, AUDIT_KEEP = 1024 * 1024, 5


def create_app(testing=False):
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=25 * 1024 * 1024, TESTING=testing)
    sessions, limiter, maint_limiter = auth.Sessions(), auth.RateLimiter(), auth.RateLimiter()
    app.extensions["signage_sessions"] = sessions

    storage.ensure_initial()
    for fix in storage.reconcile(_own_ips()):
        _audit("startup", "system", "reconcile: " + fix)
    storage.cleanup()

    # --- helpers --------------------------------------------------------------------------
    def flash(msg, kind="ok"):
        if g.get("session") is not None:
            g.session["flash"].append((kind, msg))

    def back(endpoint, **kw):
        return redirect(url_for(endpoint, **kw))

    def form_revision():
        try:
            return int(request.form.get("revision", ""))
        except ValueError:
            abort(400)

    def save(mutate, what):
        try:
            new, old = storage.save(mutate, form_revision(), _own_ips())
        except storage.Conflict:
            flash("Someone else changed the settings since this page was loaded. Please reload and try again.", "error")
            return None
        except storage.Invalid as e:
            for err in e.errors[:5]:
                flash(err, "error")
            return None
        _audit(what, request.remote_addr, "; ".join(storage.diff_summary(old, new))[:2000])
        flash("Saved. The screens update within about a minute.")
        return new

    # --- request hooks --------------------------------------------------------------------
    @app.before_request
    def check_auth():
        # Automatic refreshes (dashboard/cache pages, status polling) must not count as activity,
        # or an unattended tab would never reach the 30-minute idle timeout.
        auto = request.args.get("auto") == "1" or request.path.startswith("/api/status")
        g.session = sessions.get(request.cookies.get("sid"), touch=not auto)
        if request.endpoint in PUBLIC_ENDPOINTS:
            return None
        if g.session is None:
            if request.path.startswith("/api/"):
                return jsonify(error="not logged in"), 401
            return redirect(url_for("login"))
        if request.method == "POST":
            # Browsers send "Origin: null" for form posts in some cases (e.g. strict referrer
            # policies); then the CSRF token below is the check. Any real other origin is refused.
            origin = request.headers.get("Origin")
            if origin and origin != "null" and urllib.parse.urlsplit(origin).netloc != request.host:
                abort(403)
            token = request.form.get("csrf") or request.headers.get("X-CSRF-Token")
            if not token or not hmac.compare_digest(token.encode(), g.session["csrf"].encode()):
                abort(403)
        return None

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' blob:; object-src 'none'; "
                                                   "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"  # "no-referrer" makes form posts send Origin: null
        resp.headers["X-Frame-Options"] = "DENY"
        if request.endpoint != "static":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def inject():
        msgs = []
        if g.get("session") is not None:
            msgs, g.session["flash"] = g.session["flash"], []
        return {"csrf": g.session["csrf"] if g.get("session") else "", "messages": msgs,
                "endpoint": request.endpoint,
                "SCREENS": SCREENS, "logged_in": g.get("session") is not None}

    # --- auth -----------------------------------------------------------------------------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        stored = auth.read_hash()
        if stored is None:
            return render_template("setup_required.html"), 503
        error = None
        if request.method == "POST":
            ip = request.remote_addr or "?"
            wait = limiter.blocked_for(ip)
            if wait:
                error = "Too many wrong passwords. Try again in %d minutes." % (wait // 60 + 1)
            else:
                time.sleep(limiter.delay())
                if auth.verify_password(request.form.get("password", ""), stored):
                    limiter.success(ip)
                    old = request.cookies.get("sid")
                    if old:
                        sessions.drop(old)
                    sid = sessions.create()
                    _audit("login", ip, "ok")
                    resp = redirect(url_for("dashboard"))
                    resp.set_cookie("sid", sid, secure=True, httponly=True, samesite="Strict", path="/")
                    return resp
                limiter.fail(ip)
                _audit("login-failed", ip, "")
                error = "Wrong password."
        status = jsonio.read_json(paths.STATUS_FILE, {}) or {}
        return render_template("login.html", error=error, fingerprint=status.get("cert_fingerprint"))

    @app.post("/logout")
    def logout():
        sessions.drop(request.cookies.get("sid"))
        resp = redirect(url_for("login"))
        resp.delete_cookie("sid", path="/")
        return resp

    @app.route("/password", methods=["GET", "POST"])
    def password():
        if request.method == "POST":
            stored = auth.read_hash()
            new = request.form.get("new", "")
            ip = request.remote_addr or "?"
            wait = limiter.blocked_for(ip)
            if wait:
                flash("Too many wrong passwords. Try again in %d minutes." % (wait // 60 + 1), "error")
            elif not auth.verify_password(request.form.get("current", ""), stored or ""):
                limiter.fail(ip)
                _audit("password-change-failed", ip, "wrong current password")
                flash("The current password is wrong.", "error")
            elif len(new) < auth.MIN_PASSWORD:
                flash("The new password must have at least %d characters." % auth.MIN_PASSWORD, "error")
            elif new != request.form.get("confirm", ""):
                flash("The two new passwords do not match.", "error")
            else:
                auth.write_hash(auth.hash_password(new))
                sessions.drop_others(request.cookies.get("sid"))
                _audit("password-changed", request.remote_addr, "other sessions ended")
                flash("Password changed. Everyone else has been logged out.")
                return back("dashboard")
        return render_template("password.html", min_len=auth.MIN_PASSWORD)

    # --- dashboard ------------------------------------------------------------------------
    @app.get("/")
    def dashboard():
        cfg = storage.load_config()
        st = jsonio.read_json(paths.STATUS_FILE, {}) or {}
        stale = True
        try:
            stale = dt.datetime.now().astimezone() - dt.datetime.fromisoformat(st["heartbeat_at"]) > dt.timedelta(minutes=3)
        except (KeyError, TypeError, ValueError):
            pass
        decision = schedule.decide(cfg)
        applied = st.get("schedule") if isinstance(st.get("schedule"), dict) and not stale else None
        now = schedule.now()
        week = []
        hol = holidays.load(cfg)
        for i in range(7):
            day = now.date() + dt.timedelta(days=i)
            on, off, why, note = schedule.period_for(cfg["schedule"], day, hol)
            week.append({"name": day.strftime("%a"), "date": day.strftime("%d %b"), "today": i == 0,
                         "on": on, "off": off, "exception": why == "exception", "holiday": why == "holiday",
                         "note": note,
                         "hours": ("%s–%s" % (_hm(on), _hm(off))) if on is not None else "Off"})
        active = {e["file"] for e in storage.active_images()}
        first = {s: next((i for i in cfg["screens"][s]["gallery"]["images"] if i in active), None) for s in SCREENS}
        eff = {s: schedule.effective_mode(cfg["screens"][s], now) for s in SCREENS}
        windows = {s: schedule.window_state(cfg["screens"][s], now) for s in SCREENS}
        return render_template("dashboard.html", cfg=cfg, st=st, stale=stale, decision=decision,
                               keep_default=_keep_default(decision, now),
                               week=week, now_min=now.hour * 60 + now.minute, first_image=first,
                               eff=eff, windows=windows,
                               host=lambda u: urllib.parse.urlsplit(u).hostname or u,
                               path=lambda u: urllib.parse.urlsplit(u).path.strip("/") or "",
                               applied=applied, config_problem=storage.config_problem(),
                               build=_build_status(), auto=_cache_auto(cfg), shots=_screenshots(),
                               pending=storage.rebuild_pending(), SHOWING_TEXT=SHOWING_TEXT,
                               TV_TEXT=TV_TEXT, REASON_TEXT=REASON_TEXT, fmt=_fmt_time)

    @app.get("/system")
    def system():
        st = jsonio.read_json(paths.STATUS_FILE, {}) or {}
        return render_template("system.html", st=st, sys=sysinfo.collect(st), fmt=_fmt_time)

    @app.get("/screenshot/<screen>.jpg")
    def screenshot(screen):
        if screen not in SCREENS:
            abort(404)
        resp = send_from_directory(paths.RUN_DIR, os.path.basename(paths.screenshot_file(screen)),
                                   mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "private, max-age=300"  # the URL carries the capture time
        return resp

    @app.get("/api/status")
    def api_status():
        return jsonify(status=jsonio.read_json(paths.STATUS_FILE, {}),
                       build=_build_status(), pending=storage.rebuild_pending())

    # --- screens --------------------------------------------------------------------------
    @app.get("/screens")
    def screens():
        cfg = storage.load_config()
        lib = storage.active_images()
        ordered = {}
        for s in SCREENS:
            sel = cfg["screens"][s]["gallery"]["images"]
            by = {e["file"]: e for e in lib}
            ordered[s] = [by[i] for i in sel if i in by] + [e for e in lib if e["file"] not in sel]
        st = jsonio.read_json(paths.STATUS_FILE, {}) or {}
        now = schedule.now()
        windows = {s: schedule.window_state(cfg["screens"][s], now) for s in SCREENS}
        return render_template("screens.html", cfg=cfg, ordered=ordered, st=st, windows=windows,
                               min_dt=now.strftime("%Y-%m-%dT%H:%M"), fmt=_fmt_time, MAX_NOTE=MAX_NOTE,
                               slide_min=SLIDE_MIN, slide_max=SLIDE_MAX)

    @app.post("/screens/<screen>/window")
    def screen_window(screen):
        if screen not in SCREENS:
            abort(404)
        now = schedule.now()
        try:
            start = dt.datetime.fromisoformat(request.form.get("start", "")).replace(tzinfo=now.tzinfo)
            end = dt.datetime.fromisoformat(request.form.get("end", "")).replace(tzinfo=now.tzinfo)
        except ValueError:
            flash("Please choose both a start and an end date and time.", "error")
            return back("screens", _anchor=screen + "-window")
        if end <= now:
            flash("The end time must be in the future.", "error")
            return back("screens", _anchor=screen + "-window")

        def mutate(cfg):
            cfg["screens"][screen]["slideshow_window"] = {
                "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes"),
                "note": request.form.get("note", "").strip()}
        new = save(mutate, "slideshow-window-%s" % screen)
        if new is not None and not new["screens"][screen]["gallery"]["images"]:
            flash("No images are ticked for the %s slideshow yet; pick some below, or the screen will "
                  "show an empty slideshow during that time." % screen, "error")
        return back("screens", _anchor=screen + "-window")

    CONTROL_TEXT = {"tv-on": "Turning the %s TV on. It can take up to 15 seconds.",
                    "tv-off": "Turning the %s TV off. It stays off until the next scheduled change.",
                    "reload": "Reloading the page on the %s screen.",
                    "picture": "Refreshing the preview of the %s screen."}

    @app.post("/screens/<screen>/control")
    def screen_control(screen):
        action = request.form.get("action")
        if screen not in SCREENS or action not in paths.CONTROL_ACTIONS:
            abort(400)
        os.makedirs(paths.REQUESTS_DIR, exist_ok=True)
        jsonio.atomic_write_json(paths.control_request(screen), {
            "action": action, "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}, mode=0o660)
        _audit("control-%s" % action, request.remote_addr, screen)
        flash(CONTROL_TEXT[action] % screen)
        return redirect(url_for("dashboard", soon=1) + "#" + screen)

    @app.post("/screens/<screen>/window/clear")
    def screen_window_clear(screen):
        if screen not in SCREENS:
            abort(404)

        def mutate(cfg):
            cfg["screens"][screen]["slideshow_window"] = None
        save(mutate, "slideshow-window-%s-clear" % screen)
        return back("screens", _anchor=screen + "-window")

    @app.post("/screens/<screen>")
    def screen_save(screen):
        if screen not in SCREENS:
            abort(404)
        mode = request.form.get("mode")
        url = request.form.get("url", "").strip()

        def mutate(cfg):
            sc = cfg["screens"][screen]
            if mode in ("web", "gallery"):
                sc["mode"] = mode
            sc["url"] = url
        new = save(mutate, "screen-%s" % screen)
        if new is not None and request.form.get("rebuild") == "1":
            storage.request_rebuild()
            flash("An offline copy rebuild has been queued.")
        return back("screens", _anchor=screen)

    @app.post("/screens/<screen>/gallery")
    def screen_gallery(screen):
        if screen not in SCREENS:
            abort(404)
        chosen = request.form.getlist("images")
        try:
            sec = int(request.form.get("slide_seconds", "10"))
        except ValueError:
            sec = -1
        active = {e["file"] for e in storage.active_images()}

        def mutate(cfg):
            g_ = cfg["screens"][screen]["gallery"]
            g_["images"] = [i for i in dict.fromkeys(chosen) if i in active]
            g_["slide_seconds"] = sec
        save(mutate, "gallery-selection-%s" % screen)
        return back("screens", _anchor=screen + "-gallery")

    @app.post("/api/check-url")
    def check_url():
        url = (request.get_json(silent=True) or {}).get("url", "")
        problem = url_problem(url, _own_ips())
        if problem:
            return jsonify(ok=False, message=problem)
        ok = probe(url, timeout=8, own_ips=tuple(_own_ips()))  # policy re-checked per redirect + DNS
        return jsonify(ok=ok, message="Reachable" if ok else "Not reachable right now")

    # --- gallery --------------------------------------------------------------------------
    @app.get("/gallery")
    def gallery():
        storage.cleanup()
        cfg = storage.load_config()
        lib = sorted(storage.active_images(), key=lambda e: e["uploaded_at"], reverse=True)
        used = {e["file"]: storage.screens_using(cfg, e["file"]) for e in lib}
        return render_template("gallery.html", lib=lib, used=used, cfg=cfg,
                               max_mb=images.MAX_BYTES // 2 ** 20)

    @app.post("/gallery/upload")
    def upload():
        files = request.files.getlist("files")
        results = []
        for f in files:
            name = os.path.basename(f.filename or "image")[:200]
            try:
                jpeg, thumb, w, h = images.ingest(f.read(images.MAX_BYTES + 1))
                stored = storage.add_image(jpeg, thumb, w, h, name)
                _audit("image-upload", request.remote_addr, "%s -> %s" % (name, stored))
                results.append({"name": name, "ok": True, "message": "Added"})
            except (images.Rejected, storage.Refused) as e:
                results.append({"name": name, "ok": False, "message": str(e)})
        if not files:
            results.append({"name": "", "ok": False, "message": "No file was chosen."})
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(results=results)
        for r in results:
            flash("%s: %s" % (r["name"], r["message"]), "ok" if r["ok"] else "error")
        return back("gallery")

    @app.post("/gallery/<name>/delete")
    def delete(name):
        cfg = storage.load_config()
        using = storage.screens_using(cfg, name)
        if using and request.form.get("confirm") != "1":
            return render_template("confirm_delete.html", name=name, using=using, cfg=cfg)
        try:
            storage.delete_image(name, cfg["revision"] if not using else form_revision(), _own_ips())
            _audit("image-delete", request.remote_addr, name)
            flash("Image deleted.")
        except storage.Conflict:
            flash("Settings changed meanwhile. Please try again.", "error")
        except (storage.Refused, storage.Invalid) as e:
            flash(str(e), "error")
        return back("gallery")

    @app.get("/thumbs/<name>")
    def thumb(name):
        return _image(paths.THUMBS_DIR, name)

    @app.get("/images/<name>")
    def image(name):
        return _image(paths.IMAGES_DIR, name)

    # --- schedule -------------------------------------------------------------------------
    @app.get("/schedule")
    def schedule_page():
        cfg = storage.load_config()
        now = schedule.now()
        return render_template("schedule.html", cfg=cfg, DAYS=DAYS, DAY_NAMES=DAY_NAMES, TIMES=TIMES,
                               decision=schedule.decide(cfg), today=now.date().isoformat(),
                               max_until=(now + dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M"),
                               min_until=now.strftime("%Y-%m-%dT%H:%M"), fmt=_fmt_time, MAX_NOTE=MAX_NOTE,
                               hol=_holiday_view(cfg, now.date()))

    @app.post("/schedule/holidays")
    def holidays_save():
        f = request.form
        url = f.get("url", "").strip() or holidays.DEFAULT_URL

        def mutate(cfg):
            cfg["holidays"] = {"enabled": f.get("enabled") == "1", "url": url,
                               "observances": f.get("observances") == "1"}
        if save(mutate, "holidays") is not None:
            storage.request_file(paths.HOLIDAYS_REQUEST)
        return back("schedule_page", _anchor="holidays")

    @app.post("/schedule/holidays/refresh")
    def holidays_refresh():
        storage.request_file(paths.HOLIDAYS_REQUEST)
        _audit("holidays-refresh", request.remote_addr, "")
        flash("The Pi will download the holiday calendar within a minute.")
        return back("schedule_page", _anchor="holidays")

    @app.post("/schedule/weekly")
    def schedule_weekly():
        def mutate(cfg):
            w = {}
            for d in DAYS:
                if request.form.get(d + "_on") == "1":
                    w[d] = [request.form.get(d + "_from", ""), request.form.get(d + "_to", "")]
                else:
                    w[d] = None
            cfg["schedule"]["weekly"] = w
        save(mutate, "schedule-weekly")
        return back("schedule_page")

    @app.post("/schedule/exceptions")
    def exception_add():
        date = request.form.get("date", "")
        typ = request.form.get("type")
        custom = request.form.get("custom_hours") == "1" and typ == "on"
        hours = [request.form.get("from", ""), request.form.get("to", "")] if custom else None
        note = request.form.get("note", "").strip()

        def mutate(cfg):
            ex = [e for e in cfg["schedule"]["exceptions"] if e["date"] != date]
            ex.append({"date": date, "type": typ, "hours": hours, "note": note})
            cfg["schedule"]["exceptions"] = ex
        if date and date < schedule.now().date().isoformat():
            flash("The date is in the past.", "error")
        else:
            save(mutate, "exception-add")
        return back("schedule_page", _anchor="exceptions")

    @app.post("/schedule/exceptions/<date>/delete")
    def exception_delete(date):
        def mutate(cfg):
            cfg["schedule"]["exceptions"] = [e for e in cfg["schedule"]["exceptions"] if e["date"] != date]
        save(mutate, "exception-delete")
        return back("schedule_page", _anchor="exceptions")

    @app.post("/schedule/override")
    def override_set():
        now = schedule.now()
        try:
            until = dt.datetime.fromisoformat(request.form.get("until", "")).replace(tzinfo=now.tzinfo)
        except ValueError:
            flash("Please choose a date and time.", "error")
            return back("schedule_page", _anchor="override")
        if until <= now:
            flash("The end time must be in the future.", "error")
            return back("schedule_page", _anchor="override")
        state = request.form.get("state")

        def mutate(cfg):
            cfg["schedule"]["override"] = {"state": state, "until": until.isoformat(timespec="minutes"),
                                           "set_at": now.isoformat(timespec="seconds"),
                                           "note": request.form.get("note", "").strip()}
        save(mutate, "override-set")
        return back("schedule_page", _anchor="override")

    @app.post("/schedule/override/cancel")
    def override_cancel():
        def mutate(cfg):
            cfg["schedule"]["override"] = None
        save(mutate, "override-cancel")
        if request.form.get("return") == "dashboard":
            return back("dashboard")
        return back("schedule_page", _anchor="override")

    @app.post("/keep-on")
    def keep_on():
        """Dashboard shortcut: keep both screens on until a time (today, or tomorrow if it has
        passed). Stored as a temporary override, so it shows on the Schedule page too."""
        now = schedule.now()
        m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", request.form.get("until", ""))
        if not m:
            flash("Please choose a time, such as 21:00.", "error")
            return back("dashboard")
        until = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if until <= now:
            until += dt.timedelta(days=1)

        def mutate(cfg):
            cfg["schedule"]["override"] = {"state": "on", "until": until.isoformat(timespec="minutes"),
                                           "set_at": now.isoformat(timespec="seconds"),
                                           "note": "Kept on from the dashboard"}
        if save(mutate, "keep-on"):
            flash("The screens stay on until %s." % _fmt_time(until.isoformat()))
        return back("dashboard")

    # --- cache ----------------------------------------------------------------------------
    @app.get("/cache")
    def cache():
        log = ""
        try:
            with open(paths.BUILD_LOG, encoding="utf-8", errors="replace") as f:
                log = "".join(f.readlines()[-30:])
        except FileNotFoundError:
            pass
        st = jsonio.read_json(paths.STATUS_FILE, {}) or {}
        cfg = storage.load_config()
        return render_template("cache.html", build=_build_status(), cfg=cfg, auto=_cache_auto(cfg),
                               days=[(d, cacheauto.DAY_NAMES[d]) for d in DAYS],
                               pending=storage.rebuild_pending(), log=log, st=st, fmt=_fmt_time)

    @app.post("/cache/schedule")
    def cache_schedule():
        f = request.form
        mode = f.get("auto", "")
        if mode not in cacheauto.MODES:
            abort(400)
        try:
            monthday = int(f.get("monthday", "1"))
        except ValueError:
            monthday = 0  # rejected by validation with a readable message

        def mutate(cfg):
            cur = cacheauto.settings(cfg)
            cur.update(auto=mode)
            if mode != "manual":  # keep the other fields as they were when switching to manual
                cur.update(time=f.get("time", ""), weekday=f.get("weekday", cur["weekday"]),
                           monthday=monthday)
            cur["set_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
            cfg["cache"] = cur
        save(mutate, "cache-schedule")
        return back("cache", _anchor="auto")

    @app.post("/cache/rebuild")
    def cache_rebuild():
        build = _build_status()
        if storage.rebuild_pending() or build.get("state") == "running":
            flash("A rebuild is already in progress.", "error")
        else:
            storage.request_rebuild()
            _audit("cache-rebuild", request.remote_addr, "")
            flash("Rebuild queued. It usually takes a few minutes.")
        return back("cache")

    # --- emergency remote access (SSH / VNC) -----------------------------------------------
    # The admin cannot check the maintenance password: it forwards it to the root helper
    # (signage.remote), which holds the only copy of its hash and counts failures itself.
    def remote_status():
        try:
            return jsonio.read_json(paths.REMOTE_STATUS, {}) or {}
        except Exception:
            return {}

    @app.get("/emergency")
    def emergency():
        rs = remote_status()
        rid = request.args.get("req", "")
        last = rs.get("last_result") or {}
        waiting = bool(rid) and last.get("id") != rid and os.path.exists(paths.REMOTE_REQUEST)
        result = last if rid and last.get("id") == rid else None
        if result and not result.get("ok") and "Wrong maintenance password" in result.get("message", ""):
            counted = g.session.setdefault("counted", [])
            if rid not in counted:  # count each refused attempt once against this IP
                counted.append(rid)
                maint_limiter.fail(request.remote_addr or "?")
                _audit("maintenance-password-failed", request.remote_addr, result.get("service") or "")
        return render_template("emergency.html", rs=rs, waiting=waiting, result=result, rid=rid,
                               durations=rs.get("durations") or list(remote.DURATIONS), fmt=_fmt_time)

    def remote_request(body):
        if os.path.exists(paths.REMOTE_REQUEST):
            flash("Another request is still being processed. Try again in a few seconds.", "error")
            return None
        rid = secrets.token_hex(8)
        body = dict(body, id=rid, ip=request.remote_addr or "?", requested_at=dt.datetime.now().astimezone().isoformat())
        jsonio.atomic_write_json(paths.REMOTE_REQUEST, body, mode=0o600)
        return rid

    @app.post("/emergency/enable")
    def emergency_enable():
        ip = request.remote_addr or "?"
        wait = maint_limiter.blocked_for(ip)
        service = request.form.get("service", "")
        try:
            minutes = int(request.form.get("minutes", ""))
        except ValueError:
            minutes = -1
        if wait:
            flash("Too many wrong maintenance passwords from this computer. Try again in %d minutes."
                  % (wait // 60 + 1), "error")
            return back("emergency")
        if service not in ("ssh", "vnc") or minutes not in remote.DURATIONS:
            abort(400)
        rid = remote_request({"action": "enable", "service": service, "minutes": minutes,
                              "password": request.form.get("maintenance_password", ""),
                              "note": request.form.get("note", "")[:200]})
        if rid is None:
            return back("emergency")
        _audit("emergency-enable-requested", ip, "%s for %d min: %s" % (service, minutes, request.form.get("note", "")[:200]))
        return redirect(url_for("emergency", req=rid))

    @app.post("/emergency/disable")
    def emergency_disable():
        service = request.form.get("service", "")
        if service not in ("ssh", "vnc"):
            abort(400)
        rid = remote_request({"action": "disable", "service": service})
        if rid is None:
            return back("emergency")
        _audit("emergency-disable", request.remote_addr, service)
        return redirect(url_for("emergency", req=rid))

    # --- history & audit ------------------------------------------------------------------
    @app.get("/history")
    def history():
        cfg = storage.load_config()
        items = storage.history_list()
        for it in items:
            old = storage.history_get(it["revision"]) or {}
            it["changes"] = storage.diff_summary(old, cfg)
        return render_template("history.html", cfg=cfg, items=items, fmt=_fmt_time)

    @app.post("/history/<int:rev>/restore")
    def history_restore(rev):
        try:
            new, dropped = storage.restore(rev, form_revision(), _own_ips())
            _audit("restore", request.remote_addr, "revision %d -> new revision %d" % (rev, new["revision"]))
            flash("Restored settings #%d as #%d." % (rev, new["revision"]))
            if dropped:
                flash("These images were deleted since then and were left out: %s" % ", ".join(dropped), "error")
        except storage.Conflict:
            flash("Settings changed meanwhile. Please reload and try again.", "error")
        except (storage.Refused, storage.Invalid) as e:
            flash(str(e), "error")
        return back("history")

    @app.get("/audit")
    def audit():
        lines = []
        try:
            with open(paths.AUDIT_LOG, encoding="utf-8") as f:
                for line in f.readlines()[-200:]:
                    try:
                        lines.append(json.loads(line))
                    except ValueError:
                        pass
        except FileNotFoundError:
            pass
        return render_template("audit.html", lines=list(reversed(lines)))

    return app


def _image(directory, name):
    if not storage_name_ok(name):
        abort(404)
    resp = send_from_directory(directory, name, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def storage_name_ok(name):
    from signage.configcheck import IMAGE_NAME_RE
    return bool(IMAGE_NAME_RE.match(name))


def _hm(m):
    return "%02d:%02d" % (m // 60, m % 60)


def _build_status():
    """cache-build.json; a "running" build older than the service timeout (40 min) was killed
    (timeout, OOM, reboot) and is reported as failed so a new rebuild can be queued."""
    try:
        b = jsonio.read_json(paths.BUILD_STATUS, {}) or {}
    except Exception:
        return {}
    if b.get("state") == "running":
        try:
            age = dt.datetime.now().astimezone() - dt.datetime.fromisoformat(b["started_at"])
            if age > dt.timedelta(minutes=45):
                b = dict(b, state="failed", error="the build was interrupted")
        except (KeyError, TypeError, ValueError):
            pass
    return b


def _cache_auto(cfg):
    """The automatic offline-copy schedule for the templates."""
    s = cacheauto.settings(cfg)
    nxt = cacheauto.next_slot(s, schedule.now())
    return dict(s, text=cacheauto.describe(s), next=nxt.isoformat(timespec="seconds") if nxt else None)


def _holiday_view(cfg, today):
    """Holiday settings, download status and upcoming dates for the Schedule page."""
    s = holidays.settings(cfg)
    st = (jsonio.read_json(paths.STATUS_FILE, {}) or {}).get("holidays") or {}
    data = holidays.stored(cfg)
    excs = {e.get("date"): e for e in cfg["schedule"].get("exceptions") or []}
    upcoming = []
    for d in data.get("days") or []:
        if d.get("date", "") < today.isoformat() or not (d.get("public") or s["observances"]):
            continue
        e = excs.get(d["date"])
        upcoming.append({"date": d["date"], "day": dt.date.fromisoformat(d["date"]).strftime("%a %d %b %Y"),
                         "name": d.get("name"), "kept_on": bool(e and e.get("type") == "on")})
        if len(upcoming) >= 12:
            break
    return dict(s, is_default=s["url"] == holidays.DEFAULT_URL, updated_at=data.get("updated_at"),
                status=st if st.get("url") == s["url"] else {}, upcoming=upcoming)


SCREENSHOT_MAX_AGE = 300  # seconds; older pictures are not shown (launcher stopped capturing)


def _screenshots():
    out = {}
    for s in SCREENS:
        try:
            mtime = os.stat(paths.screenshot_file(s)).st_mtime
        except OSError:
            continue
        if time.time() - mtime <= SCREENSHOT_MAX_AGE:
            out[s] = {"v": int(mtime), "hm": dt.datetime.fromtimestamp(mtime).strftime("%H:%M")}
    return out


def _own_ips():
    st = jsonio.read_json(paths.STATUS_FILE, {}) or {}
    return tuple(st.get("ip") or ())


def _keep_default(decision, now):
    """Suggested 'keep on until' time: about two hours after the screens would go off today
    (or after now, if they are off already), on the hour."""
    base = now
    if decision.get("state") == "on" and decision.get("next_change"):
        try:
            t = dt.datetime.fromisoformat(decision["next_change"])
            if now < t < now + dt.timedelta(hours=24):
                base = t
        except (TypeError, ValueError):
            pass
    return (base + dt.timedelta(hours=2)).strftime("%H:00")


def _fmt_time(iso):
    if not iso:
        return "—"
    try:
        t = dt.datetime.fromisoformat(iso)
        return t.strftime("%a %d %b %Y, %H:%M")
    except (TypeError, ValueError):
        return str(iso)


FAIL2BAN_ACTIONS = {"login-failed": "login failed", "password-change-failed": "login failed",
}  # maintenance failures are logged by the root helper (signage-remote-access)


def _audit(action, ip, detail):
    if action in FAIL2BAN_ACTIONS:  # one plain line in the journal, matched by install/fail2ban/
        print("signage-admin: %s from %s" % (FAIL2BAN_ACTIONS[action], ip), file=sys.stderr, flush=True)
    rec = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "ip": ip,
           "action": action, "detail": detail}
    try:
        os.makedirs(paths.ADMIN_DIR, exist_ok=True)
        if os.path.exists(paths.AUDIT_LOG) and os.path.getsize(paths.AUDIT_LOG) > AUDIT_MAX_BYTES:
            for i in range(AUDIT_KEEP - 1, 0, -1):
                src = "%s.%d" % (paths.AUDIT_LOG, i)
                if os.path.exists(src):
                    os.replace(src, "%s.%d" % (paths.AUDIT_LOG, i + 1))
            os.replace(paths.AUDIT_LOG, paths.AUDIT_LOG + ".1")
        with open(paths.AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass
