# EEE Signage Web Admin

- **Author:** Claude, drafting for the EEE signage operator. Written with the Elephant-Goldfish Model (EGM, github.com/google/elephant-goldfish-model): a drafter with full project context writes the spec, and reviewers with no prior context critique it. The review record is in `web-admin.review.md`.
- **Status:** Implemented in `signage-v5/` (revision 3: decisions recorded 2026-12-11; not yet deployed to the Pi)
- **Date:** 2026-12-11

## Overview

A small web application that runs on the signage Raspberry Pi (`eee-signage`). It lets an operator manage the two signage screens from a browser at `https://eee-signage.local:8443/` or `https://<pi-ip>:8443/`. The operator logs in with an admin password that is separate from every Linux account on the Pi. From the web UI the operator can:

1. Rebuild the offline cache and see whether the rebuild passed.
2. Change the live URL shown on each screen.
3. Switch the left screen, the right screen, or both between **web mode** and **gallery mode**. Web mode shows the live site and falls back to the offline cache. Gallery mode shows a slideshow of uploaded images.
4. Upload, delete, select, unselect and reorder gallery images.
5. Edit the weekly on/off schedule, and add exception dates (TVs on, or TVs off) and temporary overrides.

The web admin is a control panel only. The launcher remains the only process that drives Chromium, the HDMI outputs and HDMI-CEC. The launcher is the `signage-launcher.sh` service, restructured by the v5 roadmap; see Prerequisites.

The admin and the launcher communicate only through files:
- The admin writes a validated config file, and the launcher reads it.
- The launcher writes a status file, and the admin reads it.
- A systemd path unit runs cache rebuilds.

### Glossary

- **Launcher:** the long-running script that opens the two full-screen Chromium windows and switches the TVs.
- **Offline cache:** a local copy of each screen's web page, shown when the live site is unreachable.
- **CEC:** HDMI-CEC, the HDMI control channel the Pi uses to turn TVs on and off. It works only if the TV supports it and has it enabled.
- **DHCP:** the Pi gets its IP address automatically, so the address can change.
- **mDNS:** lets other computers on the same network find the Pi by the name `eee-signage.local`.
- **CSRF:** a forged request from another web site. Tokens in every form prevent it.
- **Self-signed certificate:** encrypts the connection, but browsers warn about it because no public authority vouches for it.

## The Problem

Today every change needs SSH access and shell editing on the Pi.

- **URLs and schedule are hard-coded** in the launcher: `URL1`, `URL2`, `ACTIVE_DAYS`, `START_HOUR` and `END_HOUR`. These are at lines 23–24 and 41–43 of `hotfix-2026-11-18-cec/signage-launcher.sh`, the copy deployed on the Pi. On 2026-11-19 the schedule wrongly included all 7 days and kept the TVs on until 18:59. It had to be fixed by hand over SSH.
- **Department images can't be shown directly.** Notices and event posters have to be published on `eee.buet.ac.bd` first.
- **There is no way to make one-off exceptions.** Holidays and special events need the TVs off or on outside the normal schedule. On 2026-12-11, a Friday, the operator wanted the TVs on and could not do it without SSH.
- **Only people with SSH access can run the cache rebuild,** and its result is visible nowhere.
- **The Pi's IP changes** (DHCP).

The operators are department staff, not Linux administrators. The Pi login account (`bueteee123`) has passwordless `sudo`, so giving staff SSH access to it is both a usability and a security problem.

## Prerequisites

This design builds on the v5 roadmap (`docs/designs/roadmap-v5.md`, approved 2026-11-18). On 2026-12-11 the operator approved rewriting the launcher as part of this work, so **P1–P5 are implemented in this release** (`src/lib/signage/launcher.py`, `cachebuild.py`, `httpd.py`, `install/systemd/`). The launcher is now Python, not bash: it shares validation and schedule code with the admin, and JSON handling and per-screen state machines are safer there. The Pi still runs the 2026-11-18 hotfix (plus the 2026-11-19 schedule fix) until this release is deployed. P6 is a manual step that needs the operator's consent (see README). P7 is recorded at deployment.

| # | Prerequisite | Roadmap ref | Why the admin needs it | Done-check |
|---|---|---|---|---|
| P1 | **New launcher loop.** A 30 s tick with no long sleeps, and a per-screen live/cache state machine that navigates only on change, through `lib/cdp.py` `Page.navigate`. A watchdog relaunches a dead browser. Chromium starts with `--remote-debugging-address=127.0.0.1`. | Phase 1.4–1.5, 1.6 | G3: changes take effect within 60 s. Mode switching. A gallery that recovers from a crash. | Log shows ticks ≤ 30 s apart; `kill -9` of one browser relaunches only that screen |
| P2 | **Local HTTP server** on `127.0.0.1:8090`, serving the cache and gallery (see Directory layout) | Phase 1.2 (extended here) | Gallery player; cache over http | `ss -ltn` shows `127.0.0.1:8090` only |
| P3 | **Rewritten cache builder.** Builds, verifies, then swaps atomically; exits non-zero on failure. | Phase 2 | CUJ 7 | A forced failure leaves `cache/current` unchanged |
| P4 | **State-based CEC.** Wake once on entering ON, standby once on entering OFF, with no `xrandr --off`. | Phase 3.4 | Correct behaviour at schedule, exception and override transitions | Fake-time test at 18:59→19:00 sends exactly one standby |
| P5 | **Daily reboot** by a root systemd timer at 07:30. The launcher no longer uses `sudo`. | Phase 5.1 | Least privilege (G5) | `grep sudo signage-launcher.sh` finds nothing |
| P6 | **Remove `NOPASSWD: ALL`** from `bueteee123`, and retire `bin/reinstall-launcher-from-boot.sh` and the `/boot/firmware/signage-*` copies | Phase 7.2, Phase 0.2 | Limits damage if the launcher is compromised; stops a silent rollback to a launcher that ignores the config | `sudo -n true` as `bueteee123` fails |
| P7 | **Hardware facts recorded:** Pi model, RAM, storage size, OS release, Python version, and whether `avahi-daemon` is running | — | Sizing limits, package availability, mDNS | Values written into this doc |

The IP splash (roadmap Phase 4) is included: the start-up placeholder page shows the hostname, IP addresses, admin URL and TLS certificate fingerprint for 60 s after every launcher start.

## Goals

1. **G1 – Self-service:** a non-technical operator can do all five tasks in the Overview without SSH.
2. **G2 – Safe changes:** invalid input never reaches the launcher. The admin rejects it, and the launcher re-validates. Each save commits atomically through one file, `signage.json`, and other files are derived from it or reconciled.
3. **G3 – Visible effect:** after a save, the dashboard shows the launcher's applied config revision and each screen's real state within 60 s. A gallery selection change appears on screen within 60 s + one slide.
4. **G4 – Separate credential:** the admin password is independent of every Linux account, is stored only as a salted scrypt hash, and can be reset over SSH.
5. **G5 – Least privilege:** the web app runs as its own system user with no sudo. It can write only `config/`, `gallery/`, `requests/` and `admin/` under `/var/lib/signage`. It cannot modify code, the launcher's state, or anything under `/home`.
6. **G6 – Persistence:** settings, images, overrides and the audit log survive reboots, including the daily 07:30 reboot.

## Non-Goals

- **Remote access from off campus.** No port forwarding, tunnel or cloud relay.
- **Multiple accounts or roles.** There is one shared admin password.
- **Editing the website's content.**
- **Video, PDF, HTML or animated images in gallery mode.**
- **Fixing TV-side HDMI-CEC behaviour.** In tests on 2026-11-19, the right TV did not answer CEC while in standby, and the left TV ignored CEC standby. The UI reports TV state honestly; see the status table.
- **A publicly trusted TLS certificate.** See TLS and Alternative B.

## Threat Model

- **Who can reach port 8443:** any host on the campus network that can route to the Pi, including untrusted users. A firewall (nftables, own table) limits source addresses to the networks in `/etc/signage/admin-allow.conf` (Decision 5).
- **Protected assets:** what the TVs show (defacement risk), the admin password, and the Pi itself.
- **In scope:**
  - password guessing;
  - CSRF;
  - malicious uploads (decompression bombs, polyglot files);
  - URL injection into the launcher;
  - request forgery from the server (SSRF) through the URL check;
  - escalation from the web app to the launcher or root;
  - lockout as denial of service.
- **Accepted risk:**
  - An attacker on the same network segment who spoofs ARP and whom the operator ignores certificate warnings for could intercept the session. This is mitigated by a stable name and certificate, so the warning appears only once per device.
  - Physical access to the Pi.

## Decisions (operator, 2026-12-11)

1. **Exception types:** both `on` (events on off-days) and `off` (holidays on working days).
2. **Exception hours:** an `on` exception may carry its own hours; otherwise 08:00–19:00. An `off` exception has no hours.
3. **Temporary override:** included, up to 7 days ahead (CUJ 6).
4. **URL policy:** any `http(s)` site, except loopback, link-local, unspecified and multicast addresses and the Pi's own addresses.
5. **Admin source networks:** "all BUET networks". BUET's address ranges could not be verified, so the default allow-list is the private ranges `10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16`. The operator can add BUET's public ranges to `/etc/signage/admin-allow.conf`. **Open:** confirm the ranges with BUET IT.
6. **Port:** 8443.
7. **Cache while in gallery mode:** the builder always caches both screens' `url`.
8. **Delivery:** build everything locally with tests; deploy on a Thursday or Friday once the Pi is reachable.

## Critical User Journeys (CUJs)

### CUJ 1: Log in

- **Given** the operator has the address and the admin password,
- **When** they open `https://eee-signage.local:8443/`, or `https://<ip>:8443/` if mDNS doesn't resolve,
- **And** accept the certificate warning (once per device and browser; the operator guide has screenshots for Chrome, Edge, Firefox and Android Chrome),
- **And** enter the password,
- **Then** they see the dashboard. For each screen it shows:
  - mode, and what is actually showing (live, cache or gallery);
  - URL or number of images;
  - TV power state;
  - whether the cache matches the current URL.
- **And** across the system it shows:
  - the current schedule state with its reason, and the next change;
  - any active override;
  - the last cache build;
  - disk use;
  - clock sync;
  - the applied config revision.
- **And** 5 wrong passwords from one IP within 15 minutes lock that IP out for 15 minutes. Across all IPs, failures beyond 30 in 15 minutes add a growing delay of up to 2 s per attempt (capped low so an attacker can't tie up the 4 server threads); there is no global lockout. `sudo signage-admin-passwd --unlock` clears all lockouts.

### CUJ 2: Change a screen's live URL

- **Given** the operator is logged in,
- **When** they enter a new URL for the left screen and press Save,
- **Then** the URL is validated against the URL policy (Decision 4). It must be `http`/`https`, with a host, at most 2048 characters, and not targeting loopback or link-local addresses.
- **And** the save commits.
- **And** the page then runs a reachability check in the background: a `GET` with a 10 s timeout that follows up to 5 redirects. "Reachable" means a final 2xx, the same rule the launcher uses. The result is shown next to the field as "Reachable" or "Not reachable now". It is a warning only; it doesn't block the save.
- **And** the Save form has a checkbox, on by default: **"Rebuild offline copy now"**. It queues a cache rebuild, because the old cache belongs to the old URL.
- **Then**, within 60 s, the left screen shows:
  - the new URL if it is reachable;
  - otherwise the cache, *if the cache holds this URL*;
  - otherwise the "Content unavailable" slide (department logo and the URL). The dashboard flags "No offline copy for this URL".
- **And** the change is recorded in the audit log.

### CUJ 3: Gallery mode and images

- **Given** the operator is logged in,
- **When** they upload one or more images,
- **Then** the server processes the files one at a time:
  - **Accepted types:** JPEG, PNG or WebP, detected by content, not by file name. Each file is at most 20 MB and at most 24 megapixels.
  - **Orientation:** the photo is rotated according to its EXIF orientation.
  - **Resizing:** it is scaled down to fit within 1920×1080 and never enlarged.
  - **Transparency and animation:** transparency is flattened onto black, and only the first frame of an animated file is kept.
  - **Output:** the file is saved as JPEG, quality 85, with all metadata removed.
  - **Duplicates:** an image identical after processing is reported as "already in library" and not stored twice.
  - **Library full:** above 500 images or 2 GB, or when free disk space would fall below 1 GB, the upload is refused with that reason.
- **When** they open the right screen's gallery panel, tick images, put them in order with ↑/↓ buttons (new ticks go to the end), set the slide duration (3–120 s, default 10 s) and switch the right screen to Gallery,
- **Then**, within 60 s, the right screen shows a full-screen crossfading slideshow of the ticked images in that order, on a black background.
- **When** they untick an image,
- **Then** it stops appearing within 60 s + one slide.
- **When** they delete an image,
- **Then**:
  - if the image is ticked on a screen, the admin asks for confirmation first;
  - it is removed from every selection and from the library;
  - the file itself is deleted at the next cleanup pass, at least 10 minutes later, so the player never loads a missing file.
- **And** a screen in gallery mode with no ticked images shows the "No images selected" slide (department logo), and the dashboard flags it.

### CUJ 4: Weekly schedule

- **Given** the operator is logged in,
- **When** they set, for each weekday, either "Off" or an on-time and off-time, then press Save,
- **Then** the schedule is validated:
  - times use 15-minute steps from 00:00 to 24:00;
  - the on-time must be before the off-time;
  - a single day's period can't run past midnight.
- **And** the launcher applies it within 60 s, and the dashboard shows the next transition.
- **Note:** the 07:30 daily reboot blanks the screens for about 1–2 minutes. The form warns if an on-time is earlier than 07:30.

### CUJ 5: Exception dates

- **Given** the operator is logged in,
- **When** they add 2026-12-17 (a Thursday) as an **On** exception, with optional hours and a note ("Convocation"), or a weekday holiday as an **Off** exception,
- **Then**:
  - on that date the exception replaces the weekly rule;
  - the dates are listed in order;
  - exceptions more than 90 days in the past are removed by the admin whenever it saves and when it starts. The launcher ignores past dates whether or not they have been removed.

### CUJ 6: Temporary override

- **Given** the operator is logged in,
- **When** they choose "Keep TVs **on**" (or **off**) "until" a date and time no more than 7 days ahead,
- **Then**:
  - the override takes precedence over both exceptions and the weekly rule until that time;
  - it survives reboots, because it is stored in the config;
  - the dashboard shows it with a **Cancel** button;
  - when it expires, the screens return to the schedule automatically.

### CUJ 7: Rebuild the offline cache

- **Given** the operator is logged in,
- **When** they press "Rebuild offline copy",
- **Then** a rebuild request is queued, and systemd runs at most one build at a time.
- **And** the page shows the build's progress from `/run/signage/cache-build.json`: queued, running, passed or failed; start time; duration; which URLs were cached; and the last 30 log lines.
- **And** the cache in use is swapped only if the build passes verification (P3). A failed build leaves it unchanged.
- **And** pressing the button again while a build is queued or running only shows "A rebuild is already in progress".

### CUJ 8: Reset or unlock (SSH)

- **Given** someone with SSH access,
- **When** they run `sudo signage-admin-passwd`,
- **Then**:
  - they are asked for a new password (at least 10 characters, which matters because the admin page faces the whole network);
  - the hash is replaced;
  - the admin service restarts, ending all sessions.
- `sudo signage-admin-passwd --unlock` clears the login lockouts without changing the password.
- The installer sets the first password the same way, interactively. No password is ever generated or printed.

### CUJ 9: Undo a bad change

- **Given** the operator saved something wrong,
- **When** they open **History** and choose one of the last 20 saved configurations,
- **Then** a diff summary is shown, and "Restore" saves that configuration as a new revision, recorded in the audit log.
- **And** gallery images that were deleted since then are dropped from the restored selection, with a notice.

## Technical Plan (Architecture)

### Components

```
 Operator browser ──HTTPS:8443──▶ signage-admin.service   (user signage-admin; code /opt/signage, root-owned)
                                    │ writes /var/lib/signage/config/signage.json   (fcntl lock + atomic rename)
                                    │ writes /var/lib/signage/gallery/{images/,index.json}
                                    │ creates /var/lib/signage/requests/rebuild-cache   (atomic rename)
                                    │ reads  /run/signage/status.json, /run/signage/cache-build.json
                                    ▼
 signage.service (user bueteee123, launcher; X session)
   │ every 5 s: stat signage.json mtime; on change → validate → copy to state/config-good.json → apply
   │ every 30 s tick: schedule decision, per-screen state machine, CEC transitions, write status.json
   │ writes /run/signage/playlist-{left,right}.json from the validated config
   ├─▶ Chromium left/right  (DevTools bound to 127.0.0.1:9222/9223; navigation via lib/cdp.py)
   └─▶ cec-ctl, xrandr
 signage-cache-build.path ──(requests/rebuild-cache exists)──▶ signage-cache-build.service (oneshot, user bueteee123)
 signage-http.service (user signage-http) ── 127.0.0.1:8090 serves /opt/signage/player, cache/current, gallery/images, /run/signage/playlist-*
 signage-reboot.timer ── 07:30 daily, root
```

### Directory layout and permissions

All paths are on the Pi. This table supersedes the roadmap's plan to keep `cache/` and `state/` under `/home/bueteee123/signage-system`. The launcher code now also lives in `/opt/signage` (root-owned). Group `signage` contains `signage-admin`, `bueteee123` and `signage-http`.

| Path | Owner:group | Mode | Written by | Read by |
|---|---|---|---|---|
| `/opt/signage/` (admin code, `lib/schedule.py`, `lib/configcheck.py`, `player/`, `assets/logo.png`, `bin/`) | root:root | 0755 / files 0644 | installer only | all |
| `/etc/signage/tls/{cert.pem,key.pem}` | dir root:root 0755; cert 0644; key root:signage-admin 0640 | | installer | admin (key, cert); launcher (cert, for the fingerprint) |
| `/var/lib/signage/config/` (+ `history/`) | signage-admin:signage | 2750 / files 0640 | admin | launcher |
| `/var/lib/signage/gallery/{images/,index.json}` | signage-admin:signage | 2750 / files 0640 | admin | launcher, http |
| `/var/lib/signage/requests/` | signage-admin:signage | 2770 | admin creates; build service deletes | build path unit |
| `/var/lib/signage/admin/` (password hash, audit log) | signage-admin:signage-admin | 0700 | admin | admin |
| `/var/lib/signage/state/` (`config-good.json`) | bueteee123:signage | 2750 | launcher | — |
| `/var/lib/signage/cache/{builds/,current}` | bueteee123:signage | 2750 | build service | http |
| `/run/signage/` (`status.json`, `playlist-*.json`, `cache-build.json`, `cache-build.log`), via `RuntimeDirectory=` of signage.service, preserved | bueteee123:signage | 2750 | launcher, build service | admin, http |

`status.json` lives on tmpfs (`/run`), so it causes no SD-card wear and the admin cannot write it. The launcher rewrites it every tick (30 s); `heartbeat_at` shows freshness. `/run/signage` is created at boot by `/etc/tmpfiles.d/signage.conf` (owner launcher user, group `signage`, mode 2750), so the launcher and the cache-build service can both write there.

### Process and privilege model

- **The web app executes nothing.** It never runs `cec-ctl`, `xrandr`, `systemctl`, `timedatectl` or the cache builder. It only writes files in its own directories.
- **The launcher trusts nothing the admin writes.** It runs `lib/configcheck.py`, which is root-owned code, on every new `signage.json`:
  - it checks the JSON schema, enums, time formats and the URL policy;
  - **URLs are never put on a shell command line.** They are passed only as JSON to `cdp.py` `Page.navigate`, and to the cache builder as a separate argument, without `eval`;
  - if validation fails, the launcher keeps `state/config-good.json` and reports `config_error`.
- **Unit hardening for `signage-admin.service`:**
  - `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateTmp=yes`;
  - `ReadWritePaths=/var/lib/signage/config /var/lib/signage/gallery /var/lib/signage/requests /var/lib/signage/admin`;
  - `ReadOnlyPaths=/run/signage`, `InaccessiblePaths=/var/lib/signage/state /var/lib/signage/cache`;
  - `UMask=0027`, `CapabilityBoundingSet=` (empty), `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`;
  - `MemoryMax=384M`, `Nice=10`, `CPUWeight=20`.
- **Port 8443 without root:** the port is above 1024, so no capability is needed.

### Stack

- **Python 3 with Flask, served by Gunicorn with TLS.** Packages come from Debian: `python3-flask`, `gunicorn`, `python3-pil`. The code is tested against Flask 2.0 / Pillow 9.0 (Ubuntu 22.04) and avoids newer-only APIs.
  - **Gunicorn settings:** `--certfile/--keyfile`, `--workers 1 --threads 4 --timeout 30 --graceful-timeout 10`. A single worker means in-memory sessions and rate-limit counters are shared.
  - **Limits:** Flask `MAX_CONTENT_LENGTH` is 25 MB per request (one file per request; the browser uploads several files in sequence). Image processing is serialized with a lock.
- **UI:** server-rendered Jinja templates and one static JS file. There are no inline scripts, which the CSP below requires.
- **Versions:** the installer records the versions from P7 and refuses to install if Python is older than 3.9 (needed for `ImageOps.exif_transpose` defaults and `zoneinfo`).

### TLS

- **Certificate:** self-signed, generated once by the installer (ECDSA P-256, valid 3650 days, so operators don't see a new warning every year). Its subject names are `DNS:eee-signage.local` and `DNS:eee-signage`. It has no IP entry, because the IP changes.
- **Recommended address:** operators bookmark `https://eee-signage.local:8443/`, served by `avahi-daemon` (presence checked in P7). The address and the certificate then stay the same when DHCP changes the IP, so the warning is accepted only once per device.
- **Fingerprint:** the login page and the IP splash (if present) show the certificate's SHA-256 fingerprint.
- **No HSTS:** HSTS is not set, because it would lock browsers out if the certificate is ever regenerated. There is no plain-HTTP listener on port 80.

### Authentication and sessions

- **Password storage:** `hashlib.scrypt` (n=2^15, r=8, p=1, 16-byte salt) in `admin/password` (mode 0600). Checked with `hmac.compare_digest`.
- **Session cookie:** server-side sessions with a random 32-byte ID, in cookie `sid` with `Secure; HttpOnly; SameSite=Strict; Path=/`. Sessions end after 30 min idle or 12 h in total. They live in memory, so a restart logs everyone out.
- **Password change:** `/password` asks for the current password and a new one of at least 10 characters. It ends all *other* sessions.
- **CSRF:** every state-changing request is a `POST` with a per-session CSRF token. When an `Origin` header is present, it must match the request's host.
- **Login rate limits:** as described in CUJ 1.
- **Response headers:**
  - `Content-Security-Policy: default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`. `blob:` is needed for upload previews before sending.
  - `X-Content-Type-Options: nosniff`.
  - `Referrer-Policy: no-referrer`.
  - `Cache-Control: no-store` on every page that needs a login.
- **Image serving:** gallery images are served to the admin with their detected type only. File names come from the content hash, never from the client.

### Data model

**`/var/lib/signage/config/signage.json`.** This is the single commit point for operator settings. The timezone is not in it: the system timezone (`Asia/Dhaka`) is used, and the launcher logs an error at start if `timedatectl` shows another one.

```json
{
  "version": 1,
  "revision": 42,
  "updated_at": "2026-12-11T10:00:00+06:00",
  "screens": {
    "left":  { "mode": "web", "url": "https://eee.buet.ac.bd/people/faculty-slideshow",
               "gallery": { "images": [], "slide_seconds": 10 } },
    "right": { "mode": "gallery", "url": "https://eee.buet.ac.bd/about/event-showcase",
               "gallery": { "images": ["3fa9c1d2e4b7.jpg", "a1b2c3d4e5f6.jpg"], "slide_seconds": 10 } }
  },
  "schedule": {
    "weekly": {
      "sat": ["08:00","19:00"], "sun": ["08:00","19:00"], "mon": ["08:00","19:00"],
      "tue": ["08:00","19:00"], "wed": ["08:00","19:00"], "thu": null, "fri": null
    },
    "exceptions": [
      { "date": "2026-12-17", "type": "on",  "hours": ["09:00","17:00"], "note": "Convocation" },
      { "date": "2026-12-16", "type": "off", "hours": null, "note": "Victory Day" }
    ],
    "override": { "state": "on", "until": "2026-12-11T19:00:00+06:00",
                  "set_at": "2026-12-11T10:05:00+06:00", "note": "" }
  }
}
```

**Rules:**
- **Precedence**, highest first: an `override` whose `until` is in the future (otherwise it is ignored) → an exception for today's date → the weekly rule.
- **When "on" applies:** a period `[on, off]` is on while `on ≤ now < off`. An `on` exception with `"hours": null` uses `["08:00","19:00"]`. An `off` exception must have `"hours": null`.
- **`images`:** this list is the ordered selection. Each entry is a file name from `index.json`.
- **Revision conflicts:** each form carries the `revision` it was loaded at. A save with an older revision is rejected with "Changed elsewhere — reload".
- **Commit procedure:** the admin takes an exclusive `fcntl` lock on `config/.lock` and holds it across *read, revision check, write*. It writes the new file to `signage.json.tmp`, `fsync`s it, `rename`s it over `signage.json`, then `fsync`s the directory. The previous version is copied to `history/<revision>.json`, and the last 20 are kept.

**Gallery:**
- `gallery/images/<first 12 hex of sha256>.jpg`, plus `gallery/index.json` with an entry per image: `{file, original_name, uploaded_at, width, height, bytes, deleted_at|null}`.
- The upload order is: write the image to a temp file, then rename it; then update `index.json` (under the same lock, with an atomic rename).
- **Delete** is done under the lock in this order: commit `signage.json` without the image → set `deleted_at` in `index.json`. A cleanup pass (at admin start and whenever the Gallery page is opened) removes files whose `deleted_at` is more than 10 minutes old.
- **Reconcile at admin start:**
  - files not in the index are deleted;
  - index entries whose file is missing are dropped;
  - selections pointing at missing entries are removed in a new revision, logged to the audit log.

**Playlists** are derived from the config, not committed separately. The launcher writes `/run/signage/playlist-<screen>.json` from the validated config and the index: `{"revision":42,"slide_seconds":10,"images":["3fa9c1d2e4b7.jpg",…]}`. Because the launcher writes them, the admin cannot make the player load anything else.

**`/run/signage/status.json`** is written by the launcher. Value sets:

| Field | Values | Dashboard text |
|---|---|---|
| `schedule.state` | `on`, `off`, `unknown` | "Screens on", "Screens off", "Waiting for clock sync" |
| `schedule.reason` | `weekly`, `exception`, `override`, `clock-unsynced`, `config-error` | "Normal schedule", "Exception: <note>", "Override until <time>", "Clock not synced: keeping last state", "Settings invalid: using last good settings" |
| `screens.<s>.showing` | `live`, `cache`, `gallery`, `placeholder`, `starting`, `browser-down` | "Live website", "Offline copy (site unreachable)", "Gallery (n images)", "Placeholder: no content", "Starting…", "Browser restarting" |
| `screens.<s>.cache_matches_url` | `true`, `false` | — / "Offline copy is for an old URL — rebuild" |
| `tv.<s>` | `on`, `standby`, `to-on`, `to-standby`, `no-reply` | "On", "Standby", "Turning on", "Turning off", "No answer from TV (check the TV's HDMI-CEC setting or use its remote)" |
| `config_revision`, `config_error` | int, string or null | "Applied settings #42" / the error |
| `clock_synced`, `disk_free_mb`, `ip`, `heartbeat_at` | — | Shown in the footer. If the heartbeat is more than 3 min old: "Display controller not responding" |

**`/run/signage/cache-build.json`** is written by the build service: `{state: queued|running|passed|failed, started_at, finished_at, duration_s, urls:[…], error}`. The log is in `/run/signage/cache-build.log`. If the build service starts and finds `state: running` left from a dead run, it marks that run `failed` with "interrupted".

### Requests

There is only one request: `requests/rebuild-cache`, an empty file the admin creates by writing a temp file and renaming it.
- `signage-cache-build.path` (`PathExists=`) starts `signage-cache-build.service` (`Type=oneshot`). systemd never runs two instances of the same unit at once.
- The service deletes the request file first, then builds both screens' `url`s (Decision 7) and writes the manifest `cache/current/manifest.json` (`{url → entry path}`).
- A request that arrives during a build re-triggers one more build afterwards. The admin hides the button while the build state is queued or running, so this happens only through a race.
- The launcher decides `cache_matches_url` from the manifest.

### Launcher changes (on top of P1–P5)

1. **Config watch:** every 5 s, `stat` `signage.json`. When it changes:
   - run `configcheck.py`;
   - if the check passes, copy the file to `state/config-good.json` and apply it;
   - if it fails, keep the last good copy and set `config_error`.
   - At start: load `config-good.json`. If it doesn't exist, load `signage.json` if it is valid. Otherwise use built-in defaults, which equal today's settings, and set `config_error`.
2. **Schedule:** once per tick, the launcher calls `signage.schedule.decide()` in-process (it honours `SIGNAGE_FAKE_NOW`). The admin uses the same module, so the dashboard and the launcher always agree. `python3 -m signage.schedule --now` gives the same answer from a shell.
   - If NTP is not yet synced after boot (`timedatectl show -p NTPSynchronized`), the launcher keeps the last state recorded in `state/`, sends no CEC transitions, and reports `clock-unsynced`.
3. **Transitions:** the launcher acts on schedule-state *changes* only (P4). At boot it evaluates the schedule before its first CEC action.
4. **Per screen:**
   - `mode=web` → the P1 live/cache state machine with the config's `url`. The cache entry comes from the manifest. If no entry exists, the screen shows `http://127.0.0.1:8090/player/placeholder.html?reason=no-cache`.
   - `mode=gallery` → navigate to `http://127.0.0.1:8090/player/index.html?screen=<s>`, once per mode change.
5. **Status:** write the playlists and `status.json` atomically (temp file, then rename).

### Gallery player and HTTP server

- `signage-http.service` runs a short Python script, `/opt/signage/bin/signage-http.py` (about 60 lines, standard library only), bound to `127.0.0.1:8090`. It serves a fixed map, read-only, with no directory listings:

  | URL prefix | Disk |
  |---|---|
  | `/player/` | `/opt/signage/player/` (`index.html`, `player.js`, `placeholder.html`, `logo.png`) |
  | `/images/` | `/var/lib/signage/gallery/images/` |
  | `/playlist/<s>.json` | `/run/signage/playlist-<s>.json` |
  | `/cache/` | `/var/lib/signage/cache/current/` |

- **The player** uses absolute paths (`/playlist/left.json`, `/images/…`), loads no external resources, and re-reads the playlist every 15 s. It crossfades with `object-fit: contain` on black, and preloads the next image before showing it. An image that fails to load is skipped. If the playlist is empty, it shows "No images selected" with the logo.
- Gallery mode works fully offline.

### Audit log

`admin/audit.log` holds one JSON line per event: time, source IP, action, and a before/after summary. Login failures are included. The admin rotates it itself at 1 MB and keeps 5 files. The UI shows the last 200 lines.

### UI pages

| Page | Contents |
|---|---|
| `/login` | Login form |
| `/` | Dashboard |
| `/screens` | Per screen: mode, URL with "Rebuild offline copy now", gallery selection with order and duration |
| `/gallery` | Upload, thumbnails, delete |
| `/schedule` | Weekly table, exceptions, override |
| `/cache` | Rebuild button, status, log tail |
| `/history` | Last 20 configs, with restore (CUJ 9) |
| `/audit` | Audit log |
| `/password` | Change password |

The layout is responsive to phone width. Labels are in plain language, for example "Turn the screens on at", not `ON_TIME`.

## Alternatives Considered

### Alternative A: Run the web app as `bueteee123` and call `cec-ctl`/`systemctl` directly
- **Pros:** simplest; changes take effect instantly.
- **Cons:** a web vulnerability would give root through the account's sudo. Two processes would compete for CEC and Chromium.
- **Reason for rejection:** violates G5. The launcher must stay the only process that controls the display.

### Alternative B: A local certificate authority, or a reverse proxy (Caddy/nginx)
- **Pros:**
  - A local CA certificate installed on operator devices removes the warning entirely.
  - Caddy handles TLS well.
- **Cons:**
  - Installing a CA on every operator device, phones included, is beyond the staff's skills.
  - A reverse proxy adds another service to maintain, for a single user.
- **Reason for rejection:** a stable mDNS name with a long-lived self-signed certificate gives one warning per device. The local CA could be revisited if the warnings cause trouble.

### Alternative C: Node.js or Go
- **Pros:** Go produces a single binary.
- **Cons:** adds a second programming language. The roadmap's helpers (`lib/cdp.py`) are Python.
- **Reason for rejection:** keep to shell and Python.

### Alternative D: An existing signage CMS, Webmin or Cockpit
- **Pros:** no development needed.
- **Cons:** a signage CMS would replace the launcher and lose its dual-screen and CEC handling. Webmin and Cockpit expose full system administration, the opposite of G5.
- **Reason for rejection:** they don't fit the scope or the privilege model. Specific products were not evaluated.

### Alternative E: Keep the settings in a sourced shell file (`signage.conf`)
- **Pros:** the roadmap planned it.
- **Cons:** a file written by the web app and then `source`d by a shell is a code-injection path. Nested data doesn't fit the format.
- **Reason for rejection:** settings go in JSON, validated by `configcheck.py`. `signage.conf` keeps only static settings owned by the installer (ports, paths).

### Alternative F: The launcher runs the cache build as a child process
- **Cons:** a launcher restart or the daily reboot kills the build, leaving a stale "running" state. One-build-at-a-time would need custom locking.
- **Reason for rejection:** a systemd path unit with a oneshot service gives single-instance builds and survives a launcher restart.

## Non-Functional Requirements

- **Security:** see Threat Model, Authentication and Process model. Only `/login` and the static CSS/JS are reachable without a login.
- **Resources:** images are processed one at a time; Pillow `MAX_IMAGE_PIXELS` is 24 M; JPEGs are decoded with `Image.draft()`, and other formats are shrunk in place before rotation and flattening. Measured peak (Pillow 9.0, WSL, 2026-12-11): 146 MB for a 24 MP RGB PNG and 237 MB for a 24 MP RGBA PNG, in a bare process. Hence `MemoryMax=384M`. This is only enforced if the kernel memory cgroup controller is enabled; check `/sys/fs/cgroup/cgroup.controllers` on the Pi.
  - Processing time for a 20 MB upload: target under 15 s. Not yet measured; to be measured in P7.
  - Chromium playback must not visibly stutter during an upload. The admin runs at `Nice=10` and `CPUWeight=20`.
- **Reliability:**
  - If the admin service is down, the signage keeps running on the last good config.
  - If the config is invalid, the launcher keeps the last good copy (see Launcher changes 1).
  - If the disk is full, uploads and builds are refused, and the dashboard shows free space.
- **Time:** the launcher handles an unsynced clock as described in Launcher changes 2. The admin shows `clock_synced` from `status.json` and runs nothing itself.
- **Timing figures and their basis:**
  - **60 s to apply:** 5 s config poll + 30 s tick + navigation time.
  - **15 s playlist poll:** keeps gallery changes quick at negligible load.
  - **3 min heartbeat threshold:** three missed heartbeats.
  - **Login limits (5 per 15 min):** slows guessing without hindering staff.
  - **Library limits (500 images, 2 GB):** well beyond typical poster counts. The real limit is free disk space, checked when each upload is made.

### Additional Resources

- `roadmap-v5.md`, the v5 roadmap (see Prerequisites).
- `hotfix-2026-11-18-cec/signage-launcher.sh`, the current launcher.
- `pi-snapshot-2026-11-18/`, the Pi configuration as of 2026-11-18.

### Future Improvements

- Per-image duration and date ranges ("show this poster until 20 Dec").
- Named accounts.
- Screen preview thumbnails through DevTools `Page.captureScreenshot`.
- A local-CA option (Alternative B).

## Implementation (as built, 2026-12-11)

Repo paths are under `signage-v5/`. `install/install.sh` copies `src/` to `/opt/signage/` (root-owned).

| Repo path | On the Pi | What |
|---|---|---|
| `src/lib/signage/` | `/opt/signage/lib/signage/` | Shared: `paths`, `jsonio` (atomic write, `flock`), `configcheck` (schema + URL policy), `schedule`, `cdp` (standard-library DevTools client), `cec`, `display`, `launcher`, `cachebuild`, `httpd` |
| `src/lib/signage_admin/` | `/opt/signage/lib/signage_admin/` | Web admin: `app.py` (routes, sessions, CSRF), `auth.py`, `storage.py`, `images.py`, `templates/`, `static/` |
| `src/player/` | `/opt/signage/player/` | Gallery player, placeholder/start-up splash, logo |
| `src/bin/` | `/opt/signage/bin/` | `signage-launcher`, `signage-cache-builder`, `signage-http`, `signage-firewall`; `signage-admin-passwd` also goes to `/usr/local/sbin/` |
| `install/systemd/` | `/etc/systemd/system/` | `signage.service` (replaces the old unit; backup kept), `signage-http`, `signage-admin`, `signage-cache-build.{path,service}`, `signage-reboot.{timer,service}`, `signage-firewall` |
| `install/tmpfiles/signage.conf` | `/etc/tmpfiles.d/` | Creates `/run/signage` |
| `install/etc/admin-allow.conf` | `/etc/signage/` | Admin firewall allow-list (not overwritten on upgrade) |
| `install/install.sh` | run once per release | Users/groups, directories and modes, packages, TLS certificate, units, first cache build |
| `deploy.sh` | run on the dev PC | Copies the release to the Pi over SSH and runs the installer |
| `tests/` | dev PC / Pi | 49 pytest tests |

**Changes from revision 2:**
- The launcher is a Python rewrite (replaces `signage-launcher.sh`); the old files in `~/signage-system` are left in place but no longer started.
- The cache builder is Python. Any wget exit code is accepted if the entry page exists; the static verification decides pass or fail. Images that fail to download are warnings, not failures.
- The admin creates the first `signage.json` itself (today's URLs, Sat–Wed 08:00–19:00) when none exists, so the installer needs no migration step.
- The installer does not set the admin password (it cannot prompt over a non-interactive deploy); it prints the `sudo signage-admin-passwd` command, and the login page shows "password not set" until then.
- P6 (removing `NOPASSWD`, retiring the `/boot/firmware` copies) is documented but not automated.

**Tested so far:**
- 49 unit and integration tests pass under Ubuntu 22.04 (Python 3.10, Flask 2.0.1, Pillow 9.0.1).
- A real cache build against `eee.buet.ac.bd` from the dev PC passed: 5.7 MB, both pages, 462 s on a slow connection. Four faculty photos timed out and were logged as warnings; `rawgit.com` and `weatherwidget.org` are known-unavailable, as expected.
- **Not yet tested on the Pi:** Chromium flags (`--class`, `--remote-debugging-address`), CDP navigation, window placement, CEC, the systemd units, the firewall, and avahi.

### Verification Plan

Run the unit tests on the Pi itself with `python3 -m pytest` (`python3-pytest`), so they use the same Debian packages as production. Each step lists what must already be done.

1. **Unit tests (needs nothing):**
   - schedule precedence: weekly, `on` exception with and without hours, `off` exception, override expiry, 24:00 end, 07:30 warning;
   - configcheck rejects bad enums, times and URLs;
   - URL policy rejects `http://127.0.0.1:9222`, `http://[::1]`, `http://169.254.1.1`, `file:///`;
   - the image pipeline rejects a `.exe` renamed `.png`, a 30 000×30 000 PNG bomb and an SVG; it rotates an EXIF-rotated JPEG; it flattens a transparent PNG;
   - storage: two threads saving at the same revision → one succeeds and one gets a conflict; a crash between delete steps is fixed by reconcile;
   - app: CSRF missing → 403; 6th bad login → "Too many wrong passwords"; `--unlock` (restarts the admin) clears the lockout.
2. **Permissions (needs the installer):**
   - `sudo -u signage-admin touch /var/lib/signage/state/x /opt/signage/x /home/bueteee123/x` → all fail;
   - `sudo -l -U signage-admin` lists nothing;
   - `ss -ltnp` → 8443 on all addresses; 8090, 9222 and 9223 on 127.0.0.1 only.
3. **Fake time (needs P1 and P4):** with `SIGNAGE_FAKE_NOW` set:
   - Thursday 10:00 → off;
   - Thursday 10:00 with an `on` exception → on;
   - Monday 10:00 with an `off` exception → off;
   - an override until 11:00 → on until 11:00, then the schedule resumes;
   - exactly one CEC transition at each change.
4. **End-to-end (needs P1–P3):**
   - change the left URL → it shows within 60 s;
   - change it to an unreachable URL with no cache → placeholder, and the dashboard flags it;
   - right screen to gallery with 3 images → slideshow; untick one → gone within 60 s + one slide; delete a ticked image → confirmation, then gone;
   - rebuild → passed and swapped; a forced failure → old cache kept; a second click → "already in progress";
   - write invalid JSON to `signage.json` by hand → screens unchanged, dashboard shows `config_error`;
   - `systemctl stop signage-admin` → screens unaffected;
   - reboot with an active override → the override is still in effect.
5. **Load (needs P7):** upload a 20 MB JPEG while both screens play: record the processing time and watch for visible stutter; `systemctl status signage-admin` shows peak memory under 384 MB; also upload a 24 MP RGBA PNG.
6. **Migration:** after install, `signage.json` matches the deployed URLs and the Sat–Wed 08:00–19:00 schedule.

*Drafted with EGM*


## Addendum (2026-12-12): emergency access and brute-force protection

Requested by the operator: "turn on SSH and VNC for emergency use, with a separate elevated permission" and "security measures to prevent brute-force login attacks".

- **Privilege boundary unchanged (G5).** The web admin still has no privileges. It writes `requests/remote-access.json` (0600, holds the maintenance password for about a second). A root oneshot service (`signage-remote-access`, started by a path unit and by a 1-minute timer) reads the request, deletes it, and verifies the password against a root-only scrypt hash (`/etc/signage/maintenance-password`, set with `sudo signage-admin-passwd --maintenance`; it must differ from the admin password). It then starts the first installed unit of the service (`ssh.service`/`ssh.socket`, `vncserver-x11-serviced.service`/`wayvnc.service`, configurable in `/etc/signage/remote-access.json`), for 30 min to 8 h.
- **Windows always end.** State lives in root-only `/var/lib/signage/remote-access-state.json`. The timer ends expired windows (also after a reboot), returning the service to its previous state, or to the configured baseline (`unchanged` by default; `off` makes the service emergency-only). Status for the UI is in `/run/signage/remote-access.json`.
- **Elevated-password lockout lives in root state.** 3 failures in 1 h lock the feature for 1 h, doubling per repeat within 24 h (max 24 h). Restarting the admin doesn't reset it. Turning access off needs no password and works while locked.
- **Brute force:**
  - web lockout per IP doubles on repeats (15 min → 24 h);
  - failures go to the journal as `signage-admin: login failed from <ip>`, and fail2ban (`install/fail2ban/`) bans at the firewall;
  - an sshd jail;
  - nftables limits 22/5900/8443 to the allow-list and rate-limits new SSH connections (6/min/IP);
  - the sshd drop-in sets `MaxAuthTries 3`, `PermitRootLogin no`, `LoginGraceTime 30`.
- **Verified:**
  - 13 new tests (helper with a fake systemd; the admin forwards the request with mode 0600; progressive lockout);
  - `nft -c` accepts the ruleset (nftables 1.0.2);
  - `fail2ban-regex` matches the filter lines.
- **Unverified on the Pi:**
  - the fail2ban version, and whether `banaction = nftables-multiport` works with the systemd backend there;
  - which VNC server (if any) is installed;
  - whether the Pi uses `ssh.service` or `ssh.socket`.

### GUI refresh (2026-12-12)
- **Self-contained:** the font (Atkinson Hyperlegible, SIL OFL 1.1) is bundled in `static/fonts/`, with no CDN. Inline styles are avoided because of the CSP; the timeline bar positions are set from `app.js`.
- **Dashboard:** draws the two TVs, with what's on each and a power LED for the CEC state, and shows a 7-day on/off timeline.
- **Other pages:** a segmented website/slideshow switch; numbered slideshow order; switches for weekly days; drag-and-drop upload; a styled confirm dialog with a `window.confirm` fallback. Every form still works without JavaScript.

### Automatic offline copy (2026-12-12)

Optional config key `cache` = `{auto: manual|daily|weekly|monthly, time: HH:MM (15-min steps),
weekday: sat..fri, monthday: 1-28, set_at}`; missing means manual, so older configs and history
copies stay valid. `signage-cache-auto.timer` (every 15 min, as the launch user) runs
`signage-cache-builder --if-due` (`signage/cacheauto.py`): if the latest scheduled time has passed,
no build has started since, it was not already requested for that slot (`cache/auto.json`), and the
schedule was saved before that slot, it drops the normal rebuild request file. A slot missed while
the Pi was off is caught up once. The admin page warns that every automatic save rewrites the copy
on the SD card and recommends weekly or monthly at a time the screens are off. The panel title is
now "Pi Web Kiosk" (published as github.com/sajidbuet/signavela; the repository was first named pi-web-kiosk); unit and path names are
unchanged.

### System tab, screen previews, public holidays (2026-12-12)

- **System tab** (`/system`, `signage_admin/sysinfo.py`): Pi model, OS, kernel, RAM/swap, CPU
  temperature, firmware throttling flags, root-disk usage and device, uptime, load, Chromium
  version (from the launcher via CDP `/json/version`), clock sync. Read from /proc, /sys and
  /etc/os-release only. The throttling sysfs path is not yet confirmed on the deployed Pi model.
- **Screen previews**: launcher `capture_screens()` calls CDP `Page.captureScreenshot` (JPEG, scale
  0.25) every `screenshot_seconds` (60) while on, in the worker pool, into `/run/signage/screenshot-<s>.jpg`;
  the admin serves them at `/screenshot/<s>.jpg` (login required) and shows them only while the
  schedule is on and the picture is under 5 minutes old. Verified against headless Edge 158
  (Chromium) on Windows; not yet on the Pi's Chromium.
- **Public holidays** (`signage/holidays.py`): optional config key `holidays = {enabled, url,
  observances}`. Precedence: override > exception > holiday (off) > weekly. No official
  machine-readable Bangladesh holiday feed was found; the default is Google's public calendar
  (iCalendar), which labels events "Public holiday" or "Observance" and marks future lunar dates
  tentative. Nager.Date's JSON API was checked and lists only 7 fixed 2026 holidays (no Eid), so it
  is supported as a format but not the default. The launcher downloads daily (hourly retry; at once
  on address change or admin request via `requests/refresh-holidays`) with the screens' URL policy,
  max 2 MB, keeps -30..+400 days, and rewrites the stored file only when it changes.

**Addendum 2026-12-12 (name):** the product is now called **Signavela** (formerly Pi Web Kiosk).
The web admin shows the Signavela logo (`assets/brand/`, generated by `make_logo.py`) and uses its
navy/teal palette. Unit, user and path names (`signage-*`, `/opt/signage`, `/var/lib/signage`) are unchanged.
