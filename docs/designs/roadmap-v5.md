# EEE Signage (Raspberry Pi) — Roadmap to Update, Correct and Improve

## Context

The Pi (`eee-signage`, DHCP) should boot unattended, show two Chromium kiosk screens (HDMI-1: faculty slideshow, HDMI-2: event showcase), use the live site when reachable and fall back to a local cache otherwise, and switch both TVs on/off via HDMI-CEC on a schedule. **The Pi's current files are the source of truth.** The local `Version 4` folder and the copies in `/boot/firmware` are older.

What I verified on the Pi on 2026-11-18:

| # | Problem | Evidence |
|---|---|---|
| A | **The screens never switch to live.** `nav_to_url` POSTs to `/json/send/<id>`, which isn't a DevTools endpoint. | The log says "Navigating port 9222 → https://…", but `/json/list` still shows `file://…/offline/…` on both windows. |
| B | **The cache is broken, even online.** The cached HTML (2026-08-30) points to old theme files (`mytheme/…css`, `quark-open-publishing/…js`). | Both URLs return **404** today. The live site now uses `/user/themes/bueteee2/…`. The event page cache has HTML only; its images, Swiper and moment come from the web. |
| C | **The HDMI-1 TV never gets CEC commands.** `/dev/cec0` has **no logical address** (mask `0x0000`), so `cec-ctl -d /dev/cec0 …` silently sends nothing and still exits 0. | `/dev/cec1` holds LA 4 (Playback) and its TV answers power-status queries (`pwr-state: on`). `cec-client -d 1` means *log level 1*, not "device 1". It always opens `/dev/cec0` and, likely, releases its address when it exits (hypothesis to confirm in Phase 0). |
| D | **Nothing restarts Chromium**, and both browsers share one disk-cache dir. | `launch_chromium_if_needed` is called once (L409). Both browsers use `--disk-cache-dir=/tmp/chromium-cache`. |
| E | **The timing is unreliable.** The loop takes about 80 s, not 60 s, so minute-exact jobs (reboot 08:15, refresh :40, status :00) get skipped. Boot to picture takes about 5 min. | `cec-client` takes 7.3 s per call, plus sleeps of 1+2+2+2+5 s. Chromium launched at 09:16:48 after X was ready at 09:12:21. |
| F | **Logs vanish on reboot.** They go to `/tmp` (tmpfs); `/var/log/signage-service.log` is 0 bytes. | — |
| G | **Copies drift apart.** The Pi, `/boot/firmware` and `Version 4` all differ, and `reinstall-launcher-from-boot.sh` would roll the Pi back. | The diffs reviewed earlier. |
| H | **Smaller problems:** the schedule's end hour is off by one, state markers only work in debug mode, F11 toggles kiosk full screen, windows are placed by xdotool order (screens can swap), the live check has no timeout and is fragile under HTTP/2, the cache builder references undefined variables, the cursor is visible (no unclutter), and lightdm `openbox` is overridden by `rpd-x`. | — |

**Your decisions:**
- **Cache:** refresh by **manual command only**, made safe.
- **Daily reboot:** **07:30**.
- **Schedule:** **Sat–Wed 08:00–19:00**; **Thu and Fri off**.
- **Session:** keep the rpd-x desktop, and show an **IP splash for about 60 s on every boot**.
- **CEC:** **both TVs must turn on automatically**. HDMI-1 (left) currently fails.

---

## Target layout on the Pi (`/home/bueteee123/signage-system/`)

```
signage.conf                 # ALL settings (URLs, schedule, ports, reboot time, debug) – sourced by scripts
signage-launcher.sh          # supervisor: splash → content, live/cache switching, watchdog, schedule, CEC
signage-cache-builder.sh     # manual: build → verify → atomic swap; exit code ≠ 0 on failure
signage-ctl                  # operator CLI: status | splash | reload | live | cache | tv-on | tv-off | build-cache
lib/common.sh                # logging, config loading, epoch-based "due" helpers
lib/cec.sh                   # per-adapter configure / wake / standby / verify (cec-ctl only)
lib/display.sh               # xrandr layout, window placement by WM_CLASS
lib/cdp.py                   # tiny DevTools client (navigate, reload, current URL, failed-requests probe)
www/splash.html              # IP/hostname/MAC/mode/cache-date splash (filled by launcher)
cache/builds/<timestamp>/    # each build; cache/current -> builds/<latest good>
state/                       # last refresh, last mode per screen, last CEC result (survives restarts)
logs/cache-build.log
```
systemd units: `signage.service` (launcher), `signage-cache-http.service` (serves `cache/current` on `127.0.0.1:8090`), `signage-reboot.timer` + `.service` (07:30 daily).

---

## Phase 0 — Baseline, safety net, and checking the hypotheses (no behaviour change)

1. **Back up the Pi's current state.** Pull it (home `signage-system`, `/etc/systemd/system/signage.service`, lightdm conf, autostart, `install-signage.sh`, `/boot/firmware/signage-*`, `config.txt`) into a new local folder `Digital-Signage/signage-v5/` and `git init` there. Commit 1 = "Pi state 2026-11-18" (no secrets).
2. **Stop the rollback trap.** Make `bin/reinstall-launcher-from-boot.sh` refuse to run unless `--force` is given, and refresh the `/boot/firmware` copies from the Pi.
3. **Check the CEC hypothesis.** Run `cec-ctl -d /dev/cec0 --playback`, then confirm the mask is `0x0010`. Run `cec-client -s -d 1 <<< "pow 0"`, then check whether the mask is back to `0x0000`. Then run `cec-ctl -d /dev/cec0 --to 0 --give-device-power-status`:
   - **The left TV replies:** the fault is the script, and Phase 3 fixes it.
   - **No reply / NACK:** CEC is also disabled in that TV's menu (Anynet+/Bravia Sync/SimpLink/etc.). That needs a TV-side setting change; I'll tell you the exact symptom.
4. **Spike: Chromium WM_CLASS.** Confirm `--class=signage-left` / `--class=signage-right` sets WM_CLASS, so each window can be targeted reliably.
5. **Spike: DevTools navigation.** Confirm navigation and reload over WebSocket using `python3-websocket` (Debian package, via apt) from `lib/cdp.py`.
6. **Check packages.** Confirm `unclutter` (or `unclutter-xfixes`) is installed and `python3-websocket` is available.

**Acceptance:** the baseline is committed, the hypotheses are confirmed or refuted, and the display is unchanged.

## Phase 1 — Correctness of display and fallback (critical)

1. **Config file.** `signage.conf` holds `URL_LEFT/RIGHT`, `CACHE_PAGE_LEFT/RIGHT`, `ACTIVE_DAYS="6 7 1 2 3"` (date +%u: Sat=6 … Wed=3), `ON_TIME=08:00`, `OFF_TIME=19:00` (on while `08:00 ≤ now < 19:00`), `REFRESH_INTERVAL=3h`, `CHECK_INTERVAL=30s`, the ports, and `DEBUG`.
2. **Local cache server.** `signage-cache-http.service` runs `python3 -m http.server --bind 127.0.0.1 8090 --directory cache/current`. The cache loads over `http://127.0.0.1:8090/...` instead of `file://`, so root-relative and JS-built URLs behave like they do on the live site. The symlink is resolved per request, so swapping builds needs no restart.
3. **Chromium per screen.** Each screen gets its own `--user-data-dir`, its own `--disk-cache-dir` (or none), `--class=signage-left|right`, a remote-debugging port (localhost), and `--kiosk`. Drop the no-op flags.
4. **Live/cache switching per screen** (a small state machine, run every `CHECK_INTERVAL`):
   - **Live check:** `curl -fsSL -m 10 -o /dev/null -w '%{http_code}'`; 2xx after redirects counts as up.
   - **Switch to LIVE** after 2 consecutive "up" results.
   - **Switch to CACHE** after 2 consecutive failures, *or* immediately if the page shows `chrome-error://` (load failure).
   - **No flapping:** if a live page is already loaded and the site goes down, keep showing it (it's in memory). Only re-decide on an error page or at the next scheduled refresh.
   - **Navigation** goes through `lib/cdp.py navigate`. The mode and its reason are logged and saved in `state/`.
5. **Watchdog.** Track each browser's PID. If one dies, or `/json/version` doesn't answer within 5 s twice, kill and relaunch *only that screen*, in its current mode.
6. **Refresh every 3 h** (epoch-based, never minute-matching): re-check reachability, then `Page.reload` (live) or navigate to the cache. Remove F5/F11.
7. **Window placement** uses `xdotool search --class signage-left|right` → `windowmove` to that output's X offset from xrandr. It runs only after layout changes or when a position drifts, not every loop.

**Acceptance:** with the site up, both screens show live within 60 s of the splash ending. Unplugging Ethernet → the cache appears (styled, sliding) within ~1–2 min of any error page. Plugging it back → live again. `kill -9` on one browser → only that screen relaunches.

## Phase 2 — An offline cache that really works offline (manual builds)

`signage-cache-builder.sh`:
1. **Build** into `cache/builds/<ts>/`:
   - `wget --page-requisites --convert-links --adjust-extension --span-hosts --domains=eee.buet.ac.bd,cdn.jsdelivr.net --timeout=20 --tries=3 -e robots=off`, run per page URL from `signage.conf`.
   - wget output goes to `logs/cache-build.log`, and its exit codes are checked.
2. **Verify.** Serve the build on a temporary localhost port. Load each page in headless Chromium with all outside hosts blocked (`--host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"`). `cdp.py` records `Network.loadingFailed`.
   - **Pass:** the main HTML is present and above a size threshold, and there are **zero failed requests** except a known-unavailable allow-list (`weatherwidget.org`, `rawgit.com`).
   - **Output:** a screenshot of each page goes to `logs/` for a visual check.
3. **Swap.** Only if verification passes, swap atomically: `ln -sfn builds/<ts> cache/.current.new && mv -T cache/.current.new cache/current`. Keep the last 3 good builds. A failed build never touches `current`.
4. **Options:** `--verify-only` and `--rollback`. After a successful swap, any screen in CACHE mode reloads.
5. **Clean-up:** remove the undefined `BROWSER_*` variables and the stale `update_cache()` copy in the launcher. On first run, migrate the existing `offline/` tree to `cache/builds/legacy`.

**Acceptance:** with Ethernet unplugged, both cached pages render styled, with images and slideshow motion. The verifier reports 0 unexpected failed requests.

## Phase 3 — HDMI-CEC: both TVs on at 08:00, off at 19:00 (fixes the left TV)

`lib/cec.sh`, using **cec-ctl only (kernel CEC)**. `cec-client`/libcec is removed from the launcher, because it hijacks `/dev/cec0`.
1. **`cec_configure N`:** if `/dev/cecN`'s logical-address mask is `0x0000`, run `cec-ctl -d /dev/cecN --playback --osd-name "EEE-Signage"`. This runs at start and before every command, and is idempotent.
2. **`cec_wake N`:** configure → `--to 0 --image-view-on` → `--active-source phys-addr=<adapter PA>` → wait 5 s → `--give-device-power-status`. Retry up to 6× over ~3 min, until the reply is `on` / `in transition standby→on`. The log records the result for each TV (`left TV: on after 2 tries` / `left TV: no CEC reply (check TV CEC setting)`).
3. **`cec_standby N`:** `--to 0 --standby` → verify the power status → retry.
4. **Schedule transitions are state-based:**
   - Wake both TVs once when entering ON (including boot inside hours); send standby once when entering OFF.
   - During ON hours, re-check power status every 15 min (`CEC_ENFORCE_INTERVAL`, set 0 to disable) and re-wake a TV that reports standby. This replaces the old every-80-s forcing.
   - X outputs stay enabled at night (no `xrandr --off`), so the window layout is never broken. A per-output `--off` fallback in config covers a TV that ignores CEC standby.
5. **Boot behaviour:** no CEC wake outside hours. If a TV still wakes on boot (from firmware or from the HDMI signal), I'll test `hdmi_ignore_cec_init=1` in `config.txt` and record the outcome.

**Acceptance:** `signage-ctl tv-off` then `tv-on` turns **both** TVs off and on, with a per-TV confirmation in the journal. The 08:00/19:00 transitions work, tested with a time-override env var (`SIGNAGE_FAKE_NOW`).

## Phase 4 — Boot experience, IP splash, session

1. **Fast path:**
   - Remove `ExecStartPre=sleep 15`, the 120-s blocking DNS wait, and the fixed `sleep 10`.
   - Order: wait for X (poll) → launch both Chromiums on the **splash** → start the CEC wake in the background → after 60 s, navigate each screen to LIVE or CACHE.
   - **Target:** picture within ~45 s of the desktop appearing.
2. **IP splash** (`www/splash.html`, generated at boot): large text with hostname, every IPv4 address (`ip -4 -o addr`), MAC, the date and time, the cache build date, and the live/cache status. It shows on both screens for 60 s. `signage-ctl splash` shows it again on demand. The IP is also written to the journal on every boot.
3. **Session (rpd-x stays):**
   - Make `12-signage-autologin.conf` consistent (drop `user-session=openbox`), and remove the dead openbox autostart.
   - The launcher handles cursor hiding (`unclutter`) and `xset s off -dpms s noblank`.
   - Disable desktop screen blanking via `raspi-config nonint do_blanking 1` (checked first).

## Phase 5 — Scheduling, logging, service hygiene

1. **Daily reboot:** `signage-reboot.timer` (`OnCalendar=*-*-* 07:30:00`, `Persistent=false`) → `systemctl reboot`. Remove the in-script reboot and the launcher's need for `sudo`.
2. **Epoch-based jobs:** all periodic jobs (status every hour, refresh every 3 h, CEC enforce every 15 min) use "due-at" timestamps in `state/`, independent of `DEBUG`.
3. **Logging:**
   - The launcher logs to stdout → journald (already persistent at `/var/log/journal`, capped at 64 MB). Drop the `/tmp` log and the file redirect from the unit.
   - Lines carry tags (`[mode] [cec] [watchdog] [display]`). Read with `journalctl -u signage -f`.
   - An hourly status line covers each screen's mode, URL, browser PID, TV power state and the outputs.
4. **Units:**
   - `signage.service`: `After=graphical.target`, `Restart=always`, `Environment=DISPLAY/XAUTHORITY`.
   - `signage-cache-http.service`: `Restart=always`, user `bueteee123`.
   - Lock-file: replaced by systemd being the only starter (`start-signage.sh` kept as a thin wrapper).

## Phase 6 — Installer and reproducibility

1. **Installer:** update `install-signage.sh` (and the `COPY_FILES_TO_SDCARD` set in `signage-v5/`) to install the new layout, units, timer, packages (`python3-websocket`, `unclutter`) and the lightdm fix, so a fresh SD card reproduces the Pi exactly.
2. **Deploy script:** `signage-v5/deploy.sh` (Git Bash on Windows; tar over ssh) backs up the Pi's current tree to `~/signage-backups/<ts>.tgz`, pushes the files, runs `systemctl daemon-reload`, restarts the services, and prints the status. `--rollback <ts>` restores a backup.
3. **README:** operations (build cache, check status, find the IP, roll back), the TV CEC troubleshooting table, and the config reference.

## Phase 7 — Security hardening (your approval needed at each step)

1. **SSH:** switch to key-based login. **Change the password**, since it was shared in plain text in this chat.
2. **sudo:** once the reboot runs through the systemd timer, the signage code needs no sudo. Optionally narrow `NOPASSWD: ALL`.
3. **Open ports:** confirm the DevTools ports (9222/9223) and port 8090 listen on localhost only (`ss -ltnp`). Review whether the VNC server is needed.
4. **Clean-up:** remove the stray `~/udo raspi-config` file.

## Website-side items (outside the Pi; only if you can edit eee.buet.ac.bd)

- The event-showcase page loads `rawgit.com/…/hijri-date-latest.js`, which returns **404** today. Replace it with a pinned jsdelivr or self-hosted copy.
- Pin versions for `moment`, `qrcodejs` and `moment/locale/bn` (currently unversioned "latest" on jsdelivr).
- The weather widget can't work offline. The cache verifier allow-lists it.

---

## Files to change or create (on the Pi, mirrored in `signage-v5/`)

- **Rewrite:**
  - `~/signage-system/signage-launcher.sh`
  - `~/signage-system/signage-cache-builder.sh`
  - `/etc/systemd/system/signage.service`
- **New:**
  - `signage.conf`, `signage-ctl`
  - `lib/{common.sh,cec.sh,display.sh,cdp.py}`
  - `www/splash.html`
  - `signage-cache-http.service`, `signage-reboot.{timer,service}`
- **Update:**
  - `/etc/lightdm/lightdm.conf.d/12-signage-autologin.conf`
  - `/usr/local/sbin/install-signage.sh`
  - `bin/reinstall-launcher-from-boot.sh`
  - the `/boot/firmware/signage-*` copies
- **Keep from current code:**
  - `wait_for_x`
  - the `check_status` xrandr parsing (moved into `lib/display.sh`)
  - the DNS/route debug dump (only at boot, into the journal)
- **Remove:**
  - the openbox autostart
  - `update_cache()` in the launcher
  - `set_safe_resolution` mode creation (outputs already report 1920x1080; I'll keep it as a fallback only if an output lacks the mode)

## Verification (end-to-end on the Pi)

1. **Boot test:** reboot → the splash shows the IP on both screens → live content appears within ~1 min → `journalctl -u signage -b` shows the mode decisions and `left TV: on`, `right TV: on`.
2. **Offline test:** unplug Ethernet → both screens show the styled cache within ~2 min. Replug → live returns. Repeat with a cold boot while offline.
3. **Cache build:** `signage-cache-builder.sh` passes verification. A forced failure (bad URL) leaves `cache/current` unchanged. `--rollback` works.
4. **Watchdog:** `pkill -f profile-left` relaunches only the left screen.
5. **CEC:** `signage-ctl tv-off` / `tv-on` gives a per-TV power-status confirmation for **both** TVs. Fake-time runs check the 07:59→08:00 and 18:59→19:00 transitions, and that Thursday/Friday stay off.
6. **Timer:** `systemctl list-timers signage-reboot.timer` shows the next 07:30.
7. **Persistence:** after a reboot, the previous boot's logs are in `journalctl -b -1 -u signage`.

## Rollout

Work goes phase by phase, each deployed with `deploy.sh` (automatic backup) and verified before the next. I'll deploy disruptive changes (Phases 1, 3, 4) on **Thursday or Friday**, when the screens are scheduled off anyway. The left-TV CEC fix (Phase 3, step 1–2) can ship first as a small, isolated patch to the current launcher if you want it working sooner.
