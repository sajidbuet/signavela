# Goldfish Review — EEE Signage Web Admin (round 1)

- **Spec under review:** `web-admin.md`, revision 1 (2026-12-11)
- **Method:** a light version of the Elephant-Goldfish Model.
  - **Reviewers:** three reviewers, each in a fresh context with no conversation history:
    1. **Design critic:** given the spec, the current launcher and the Pi snapshot.
    2. **Comprehension test:** given the spec only.
    3. **Implementation readiness:** given the spec, the launcher, the Pi snapshot and the roadmap.
  - **Scope:** a single round. The full EGM plugin runs about 10 reviewers over five stages; it was not installed or run.
- **Outcome:** every Blocker was fixed in revision 2. Decisions are listed below. **The round is not clean** until a second round confirms there are no open Blockers or Majors.

## Blockers

| # | Finding (reviewer) | Resolution in rev 2 |
|---|---|---|
| B1 | Depends on roadmap phases that are not implemented: the 8090 server, the cache builder rewrite, the 30 s loop, CEC transitions, the reboot timer. No prerequisites or order were stated. (all 3) | Fixed: new **Prerequisites** section (P1–P7) with done-checks. The roadmap is now in the repo as `roadmap-v5.md`. |
| B2 | A web compromise could reach root. The launcher has sudo and would execute admin-influenced code and data; the location of the code was unspecified. (critic) | Fixed: code installed root-owned in `/opt/signage`. The launcher re-validates the config with `configcheck.py` and never puts URLs on a shell command line. P5 removes the launcher's sudo; P6 removes `NOPASSWD`. |
| B3 | Contradiction: a corrupt config falls back to "built-in defaults" in one place and "last good copy" in another. (all 3) | Fixed: one order everywhere — `state/config-good.json`, then `signage.json` if valid, then built-in defaults, with `config_error` reported. |
| B4 | The formats of `override`, exception `hours` and requests were undefined. (comprehension) | Fixed: full JSON example and rules. |
| B5 | The cache-build status, log location and single-build guarantee had no owner. (comprehension, critic, readiness) | Fixed: a systemd path unit starts a oneshot service (systemd allows one instance at a time). `/run/signage/cache-build.{json,log}` hold the status and log; stale runs are marked "interrupted". |
| B6 | The install location clashed with `ProtectHome=yes`. (readiness) | Fixed: install to `/opt/signage`, with a directory table. |

## Majors (all addressed)

- **URL change vs. cache:** a changed URL had no cache to fall back to. **Fixed:** a "Rebuild offline copy now" checkbox, a cache manifest, a `cache_matches_url` flag and a placeholder slide.
- **60 s target vs. a real loop of 70–140 s.** **Fixed:** the P1 loop is a prerequisite, with a 5 s config poll; the timing basis is documented.
- **"Existing live/cache logic" doesn't exist.** **Fixed:** the spec now uses the P1 state machine; navigation is only on change.
- **G2 atomicity across several files, and thread races.** **Fixed:** `signage.json` is the single commit point, held under an `fcntl` lock. Playlists are derived by the launcher. Deletion is lazy, and a reconcile step fixes partial writes.
- **Permissions and ownership.** **Fixed:**
  - a full directory table;
  - narrowed `ReadWritePaths`;
  - `InaccessiblePaths` for the launcher's state and the cache;
  - `UMask`;
  - `status.json` moved to `/run`, which the admin can only read.
- **Campus-wide exposure and TLS warning fatigue.** **Fixed:**
  - a threat model;
  - an nftables allow-list (open decision);
  - a stable mDNS name, so the certificate warning appears once per device;
  - Gunicorn timeouts.
- **A global lockout lets anyone lock out the operator.** **Fixed:** the global limit is now a growing delay, and `--unlock` clears lockouts.
- **Wrong clock and timezone mismatch.** **Fixed:** the system timezone is used; until the clock syncs, the launcher keeps its last state; one `schedule.py` is shared by both sides.
- **Image memory and quality.** **Fixed:** 24 MP cap, one image processed at a time, `MAX_IMAGE_PIXELS` set, EXIF rotation applied, transparency flattened, first frame only, duplicate detection.
- **Request-file races.** **Fixed:** files written as temp-then-rename; only one request type remains.
- **Image order, history rollback, initial password, password-change sessions, 90-day pruning owner, reachability rule (2xx in both places), SSRF and loopback URLs, encoding the URL in `nav_to_url`, enumerated status values with UI text.** **All fixed in the text.**
- **Incomplete file list:** `signage.service`, the http service, the splash, the logo, retirement of `reinstall-launcher-from-boot`, tests. **Fixed.**

## Contested

- **`bueteee123` exposed as a credential (comprehension).** It is the account name, not the password; the text now says "the Pi login account (`bueteee123`)". The password itself was handled outside the spec. Roadmap Phase 7.1 covers rotating it.

## Nits

- **Fixed:** glossary, CSP reasoning, `Nice`/`CPUWeight` in the unit, explanation of EGM, 24:00 upper bound, 07:30 reboot warning.
- **Deferred to the operator guide, written alongside implementation:** a step-by-step for accepting the certificate warning in each browser.

## Decisions for the human approver

Answered by the operator on 2026-12-11; recorded as Decisions 1–8 in the spec. Still open: BUET's public address ranges for the admin allow-list (Decision 5).

## Unverified (needs P7 on the Pi)

- Pi model, RAM and storage size; OS release and Python version; whether `avahi-daemon` is present.
- Image processing time.
- Chromium's default DevTools bind address. Rev 2 sets `127.0.0.1` explicitly, as P1 requires.

---

# Round 2 (2026-12-11): code and deployment, after implementation

Two fresh-context reviewers: (a) Python code correctness and security, with WSL reproduction scripts; (b) installer, systemd units and deployment. **Result: 0 Blocker, 11 Major, 21 Nit.** All Majors are fixed or mitigated below; the test suite grew from 49 to 66 tests, all passing.

| # | Finding (severity) | Resolution |
|---|---|---|
| C1 | Malformed `signage.json` (unhashable values) raises `TypeError` in `validate()` and crash-loops the launcher (Major, reproduced) | `validate()` can no longer raise (type checks + catch-all); launcher catches all exceptions around config, last-good copy and playlists |
| C2 | Corrupt JSON breaks every admin page; Restore cannot repair it (Major, reproduced) | `storage.load_config()` falls back to the newest valid history copy, then defaults; dashboard banner; next save or restore overwrites the file |
| C3 | "Rebuild" queued with a URL change caches the old URL (Major) | Builder reads and re-validates `config/signage.json` first, then `config-good.json` |
| C4 | Failed navigation leaves an error page while the state says "cache" (Major) | Any navigate failure sets state `error` so the next tick re-decides; `chrome-error://` is checked for every page kind |
| C5 | 24 MP PNG upload peaks above `MemoryMax=256M` (Major, measured) | Shrink in place before rotation/flatten; re-measured 146 MB (RGB) / 237 MB (RGBA); `MemoryMax=384M` |
| C6 | URL policy bypasses (`127.1`, decimal/hex hosts, IPv4-mapped IPv6, DNS to loopback) and unchecked redirects in the reachability probe (Major, reproduced) | Numeric/hex hosts rejected, mapped addresses unwrapped; probes resolve DNS and re-check every redirect hop, max 5 |
| C7 | `cec+blank` turns HDMI-2 off before its standby is sent (Major, unverified) | Default `off_method` is `cec`; with `cec+blank`, outputs go off only after the CEC worker finishes all standbys |
| C8 | Dashboard shows the admin's own schedule calculation, not the launcher's (Nit/Major) | Dashboard shows the launcher's applied state, and notes a difference from the saved settings |
| C9 | Enforcement never wakes a TV that answers `no-reply` (Nit) | One wake attempt per enforcement interval for `no-reply` too |
| C10 | Corrupt `config-good.json` crashes start-up (Nit) | Caught. (Order kept: newest valid `signage.json` first, which is safe now that it is validated) |
| C11 | 30 s auto-refresh defeats the idle timeout (Nit) | Auto-refresh and `/api/status` don't count as activity |
| C12 | Probes on page load can tie up threads (Nit) | Probe timeout 8 s; **deferred:** check only on change |
| C13 | Regexes accept a trailing newline (Nit) | `fullmatch` |
| C14 | CSRF `!=`; `/password` not rate-limited (Nit) | `hmac.compare_digest`; shares the login limiter |
| C15 | Interrupted build stays "running"; no 90-day prune at start; no 07:30 warning; no Cancel on dashboard (Nit) | Builds "running" for over 45 min are shown as failed; Cancel override on the dashboard. **Deferred:** prune at start (happens on next save), the 07:30 warning |
| D1 | Old openbox autostart may start the old launcher next to v5 (Major, unverified) | Installer comments out the line (backup in `/var/backups/signage/pre-v5/`) |
| D2 | Admin starts without a firewall if the firewall unit fails; non-atomic table swap (Major) | `Requires=signage-firewall.service`; one atomic `nft -f` transaction; overlapping networks collapsed |
| D3 | README rollback can restore a v5 unit (Major) | Pre-v5 unit saved once to `/var/backups/signage/pre-v5/`; README fixed |
| D4 | Blanking not re-disabled if the session resets it (Major, unverified) | `xset` no-blanking applied every tick |
| D5–D14 | Partial-run `useradd`; package names; firewall unit ordering vs `nftables.service`; memory cgroup may be off; `ReadOnlyPaths` without `-`; cert/key idempotency; `--no-restart` note; TLS dir mode in spec; README schedule command permissions; `/boot/firmware` copies (Nits) | Fixed, except: memory cgroup and `/boot/firmware` retirement are checked or done on the Pi (README "Recommended hardening") |

**EGM status:** round 2 found no Blockers. Its Majors are fixed without design changes, so one more clean round is needed for the 2-round exit criterion; that round should run on the Pi, after deployment.

**Still unverified (on the Pi):** OS release and package names; Chromium `--class` / DevTools behaviour; CEC behaviour with `cec` vs `cec+blank`; whether an X11 session (`rpd-x`) is in use; memory cgroup; avahi.
