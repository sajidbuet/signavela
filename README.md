<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/signavela-logo-dark.svg">
    <img src="assets/brand/signavela-logo.svg" alt="Signavela" width="420">
  </picture>
</h1>

<p align="center"><b>Open-source digital signage for the Raspberry Pi</b></p>

**Signavela** (*Sign: Automated Visual Exhibit for Live Announcements*; formerly *Pi Web Kiosk*) is two-screen digital signage for a Raspberry Pi, run from a browser. Each TV shows a live web page
or an image slideshow. A built-in **web admin** handles screens, images, the on/off schedule,
public holidays, the offline copy and TV power, so day-to-day changes don't need SSH.

![Raspberry Pi](https://img.shields.io/badge/Platform-Raspberry%20Pi-informational) ![License](https://img.shields.io/badge/License-MIT-green) ![Python](https://img.shields.io/badge/Python-3-blue) ![Systemd](https://img.shields.io/badge/Init-systemd-blue) ![Offline First](https://img.shields.io/badge/Pattern-offline--first-lightgrey)

The kiosk runs in the main lobby of the [Department of Electrical and Electronic Engineering, BUET](https://eee.buet.ac.bd).

[![Signavela in the EEE BUET lobby](assets/demo.jpg)](assets/demo.jpg)

## The web admin

Open `https://<pi-address>:8443/` from a computer or phone on an allowed network. It works
without internet access (no CDN), has light and dark themes, and fits a phone screen.

[![Dashboard: live previews of both screens, TV power and reload buttons, the next 7 days](assets/screenshots/dashboard.png)](assets/screenshots/dashboard.png)

| Page | What you can do |
|---|---|
| **Dashboard** | See a live preview of each screen, whether each TV is on, and the next 7 days. Turn a TV on or off, reload the page on a screen, refresh its preview, or keep the screens on until a set time. |
| **Screens** | Choose a web page or an image slideshow for each screen. Schedule a slideshow to start and stop at set dates and times; afterwards the screen returns to its usual content. |
| **Images** | Upload and delete slideshow images (JPEG, PNG, WebP). Uploads are resized to fit 1920×1080. |
| **Schedule** | Weekly on/off hours, exception dates, a temporary override (up to 7 days), and public holidays from any iCalendar (.ics) or JSON link. |
| **Offline copy** | Save a copy of the web pages for when the network is down, by hand or automatically (daily, weekly or monthly). |
| **History** | Every saved version of the settings, with one-click restore. |
| **Activity** | Who changed what, and when. |
| **System** | Pi model, OS, memory, CPU temperature, power warnings, storage and uptime. |
| **Emergency access** | Open SSH or VNC for a limited time, protected by a separate maintenance password. |

<p>
<a href="assets/screenshots/schedule.png"><img src="assets/screenshots/schedule.png" width="49%" alt="Schedule page: temporary override, weekly hours, exception dates"></a>
<a href="assets/screenshots/gallery.png"><img src="assets/screenshots/gallery.png" width="49%" alt="Images page: slideshow image library"></a>
</p>

## Features

- **Two screens**: one Chromium kiosk window per HDMI output (HDMI-1 left, HDMI-2 right).
- **Live page with offline fallback**: shows the live site when it is reachable, and a saved
  offline copy when it isn't. Pages are reloaded every 3 hours.
- **Image slideshows** served from the Pi, with a per-screen image list and display time.
- **TV power over HDMI-CEC**: the TVs switch on and off with the schedule, and from the dashboard.
- **Schedule**: weekly hours, exceptions, overrides and public holidays. The order of precedence
  is override, then exception, then holiday, then the weekly hours.
- **Public holidays**: screens stay off on holidays from a calendar link you can change. The
  default is Google's public "Holidays in Bangladesh" calendar. It is not an official source, and
  Eid and Puja dates in it are tentative.
- **Screen previews**: a small screenshot of each browser page every minute, kept in RAM.
- **Built to run unattended**: a daily restart, systemd services, an animated start-up splash that
  shows the Pi's IP address and admin link, and no SD-card writes for routine status.
- **Branded desktop**: the installer sets a Signavela wallpaper behind the kiosk windows
  (`SET_WALLPAPER=0` keeps your own).
- **Secure by default**: HTTPS, a password with lockout after wrong attempts, CSRF protection, a
  strict Content Security Policy, a firewall allow-list, fail2ban for the admin and SSH, and a web
  app that runs as its own unprivileged, sandboxed user.

## Requirements

- Tested on a Raspberry Pi 4 Model B running Raspberry Pi OS based on Debian 13 (trixie), with an
  X11 desktop session that logs in automatically as the kiosk user.
- Two TVs or monitors on HDMI. HDMI-CEC is needed only for TV power control.
- Chromium (comes with Raspberry Pi OS Desktop). The installer adds the other packages: Python 3,
  Flask, Pillow, gunicorn, nftables, fail2ban, avahi, wget, xdotool, wmctrl, v4l-utils (`cec-ctl`)
  and openssl.

## Install

**New Pi, fresh SD card:** copy this folder to the card, fill in `kiosk.txt`, and the Pi sets
itself up on first start. The short plain-text steps are in **[README.txt](README.txt)** (it goes
onto the card with the folder); the full guide with troubleshooting is
**[ONBOARDING.md](ONBOARDING.md)**.

**Existing Raspberry Pi OS install:** from any machine with SSH access to the Pi (Linux, macOS, or Git Bash on Windows):

```bash
git clone https://github.com/sajidbuet/signavela.git
cd signavela
./deploy.sh pi-user@pi-address     # copies src/ and install/ to the Pi and runs install/install.sh
```

Or run the installer on the Pi itself:

```bash
sudo LAUNCH_USER=<desktop-user> bash install/install.sh   # options: --no-apt, --no-restart
```

`LAUNCH_USER` is the desktop user whose session shows the screens. The installer is idempotent.
Before replacing system files, it backs them up to `/var/backups/signage/<timestamp>/`.

Then set the passwords on the Pi:

```bash
sudo signage-admin-passwd                  # web admin password (at least 10 characters)
sudo signage-admin-passwd --maintenance    # separate password for emergency SSH/VNC (optional)
```

Check the services:

```bash
systemctl status signage signage-admin signage-http signage-cache-build.path signage-cache-auto.timer signage-reboot.timer
journalctl -u signage -f                   # launcher log: schedule, screens, CEC, window placement
```

The default screen URLs and calendar are EEE BUET's. Change them in the web admin after the first
login.

## Day-to-day operation

| Task | How |
|---|---|
| Change pages, slideshows, schedule or holidays; save an offline copy | Web admin |
| Find the Pi's address | Shown on both screens for 60 s after every start, or run `hostname -I` |
| Forgot the admin password | `sudo signage-admin-passwd` |
| Locked out after wrong passwords | `sudo signage-admin-passwd --unlock` clears web lockouts, the emergency-access lockout and fail2ban bans |
| Allow more networks to reach the admin | Edit `/etc/signage/admin-allow.conf`, then `sudo systemctl restart signage-firewall` (default: private ranges only) |
| Tune the launcher (outputs, CEC devices, `off_method`, splash time, preview interval) | `/etc/signage/launcher.json` with keys from `DEFAULTS` in `src/lib/signage/launcher.py`, then `sudo systemctl restart signage` |
| Test the schedule at a given time | `cd /opt/signage/lib && sudo -u signage-admin env SIGNAGE_FAKE_NOW=2026-12-17T10:00:00+06:00 python3 -m signage.schedule --now --config /var/lib/signage/config/signage.json` |

Restarting the `signage` service blanks both screens for about a minute. Restarting
`signage-admin` only logs web users out.

### TV power over HDMI-CEC

TVs differ in how they handle CEC. Some wake up but ignore standby; others don't answer CEC while
in standby. The dashboard shows "TV: no answer" when a TV doesn't reply. In that case, check the
TV's CEC setting (Anynet+, Bravia Sync, SimpLink and so on) and any eco-standby option, or use the
TV's own on/off timer. Setting `"off_method": "cec+blank"` in `/etc/signage/launcher.json` also
switches the HDMI outputs off after standby, so TVs that power down on "no signal" will do so.

## Security

| Layer | What it does |
|---|---|
| Firewall (`signage-firewall`) | The admin (8443), SSH (22) and VNC (5900) are reachable only from networks in `/etc/signage/admin-allow.conf`. SSH is limited to 6 new connections per minute per address. |
| Web admin login | 5 wrong passwords from one address in 15 min lock that address out for 15 min. Each repeat within 24 h doubles the lockout, up to 24 h. |
| fail2ban | Bans an address at the firewall: SSH after 5 failures in 10 min, the admin after 10 failures in 1 h. Repeat offenders get longer bans. |
| SSH hardening | No root login, 3 tries per connection, 30 s to log in. |
| Emergency access | Opens SSH or VNC for 30 min to 8 h. Needs a separate maintenance password, checked by a root helper rather than the web app. Every window closes on time, including across reboots. |

## Repository layout

```
src/bin/                 command-line entry points (launcher, cache builder, admin password, ...)
src/lib/signage/         launcher, schedule, holidays, HDMI-CEC, Chromium DevTools, offline copy
src/lib/signage_admin/   Flask web admin: app, templates, static CSS/JS and fonts
src/player/              the slideshow player page shown on the TVs
install/                 install.sh, systemd units, firewall, fail2ban and SSH config
onboard/                 first-start setup from kiosk.txt (see ONBOARDING.md)
kiosk.txt                settings for onboarding a new SD card
assets/plymouth/         optional boot splash theme
tests/                   pytest suite
docs/designs/            design notes and review record for the web admin
legacy/v4/               the earlier single-script (bash) version, kept for reference
assets/brand/            logo, splash and wallpaper, and the scripts that draw them
deploy.sh                copy a release to the Pi and run the installer
```

## Development

```bash
python3 -m pytest tests     # needs python3-flask, python3-pil and python3-pytest (Linux, or WSL on Windows)
```

The tests do not need a Pi; paths are redirected with `SIGNAGE_*_DIR` environment variables.

## Earlier version

Up to v4, the project was called Pi Web Kiosk and was a single bash script configured with a JSON file. It is kept in
[`legacy/v4/`](legacy/v4/) for existing installations. Version 5 replaces it with the Python
launcher and web admin described above. On the first install, the installer saves the old
`signage.service` to `/var/backups/signage/pre-v5/`, so you can roll back if you need to.

## Logo

The logo files are in [`assets/brand/`](assets/brand/): the mark, the wordmark, and a horizontal
lockup, each for light and dark backgrounds. They are drawn from plain geometry by
`make_logo.py`. Brand colours: navy `#0E2240`, teal `#14A3A0`, magenta `#D6266F`.

`make_splash.py` draws the animated start-up splash
([`signavela-splash.svg`](assets/brand/signavela-splash.svg)), which the TVs show while the
kiosk starts, and the desktop wallpaper
([`signavela-wallpaper.png`](assets/brand/signavela-wallpaper.png), 1920 x 1080). The installer
sets the wallpaper for the kiosk user and backs up the old desktop settings; run it with
`SET_WALLPAPER=0` to keep your own.

<p align="center"><img src="assets/brand/signavela-splash.svg" alt="Signavela start-up splash" width="600"></p>

## Credits

Developed by [Dr. Sajid Muhaimin Choudhury](https://www.sajid.bd/).
The web admin uses the Atkinson Hyperlegible font
(SIL Open Font License, see `src/lib/signage_admin/static/fonts/OFL.txt`).

## License

MIT (see [LICENSE](LICENSE)).
