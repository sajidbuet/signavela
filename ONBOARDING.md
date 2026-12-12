# Setting up Signavela on a new SD card

This guide turns a freshly written Raspberry Pi OS card into a working two-screen kiosk. You copy
one folder to the card, edit one text file, and add one line to another. The Pi then sets itself
up the first time it starts. You don't need a keyboard, a mouse or SSH.

## What you need

- A Raspberry Pi 4 (developed and tested on a Pi 4 Model B; a Pi 5 is untested) and a microSD card.
  Use 16 GB or more; the offline copy and images need room.
- Two TVs or monitors on HDMI-1 (left) and HDMI-2 (right).
- A wired or Wi-Fi network with internet access. The first setup downloads packages.
- [Raspberry Pi Imager](https://www.raspberrypi.com/software/) on a PC.
- This repository on the PC. Use `git clone`, or **Code → Download ZIP** on GitHub and unzip it.

## 1. Write Raspberry Pi OS to the card

In Raspberry Pi Imager, choose **Raspberry Pi OS (64-bit)**, the version **with desktop**. Lite
won't work, because the screens need the desktop.

When Imager offers to customise the OS, set:

| Setting | Why |
|---|---|
| Hostname, e.g. `lobby-signage` | The web admin will be at `https://<hostname>.local:8443/` |
| Username and password | This user's desktop shows the screens. Keep the password; it's for SSH and the Pi's own login. |
| Wi-Fi (or leave it out and use a cable) | The Pi needs internet access for the first setup |
| Time zone, e.g. `Asia/Dhaka` | The on/off schedule follows the Pi's clock |
| SSH (optional) | Lets you log in later to troubleshoot |

Write the card. Leave the card in the PC, or put it back in after Imager ejects it.

## 2. Copy the folder to the card

The card shows up on the PC as a small drive called **bootfs**. On the Pi this is
`/boot/firmware`.

Copy this repository's folder to the top of that drive and name it **`signavela`**. You should
end up with:

```
bootfs/
├─ signavela/
│  ├─ kiosk.txt          ← the settings you edit (step 3)
│  ├─ onboard/           ← the set-up scripts
│  ├─ install/
│  └─ src/
├─ user-data             ← written by Imager; you add one line (step 4)
├─ meta-data
├─ network-config
└─ ... (the Pi's boot files; leave them alone)
```

Only `kiosk.txt`, `onboard/`, `install/` and `src/` are needed, and together they take a few MB.
The other folders (`docs`, `tests`, `legacy`, `assets`) can be left out.

## 3. Edit `signavela/kiosk.txt`

Open it in any text editor, such as Notepad on Windows or TextEdit on a Mac (in plain-text
mode). Each setting is `NAME = value`:

```ini
ADMIN_PASSWORD = choose-a-long-password      # for the web admin, at least 10 characters
MAINTENANCE_PASSWORD =                       # optional, for Emergency access (SSH/VNC)

LEFT_URL  = https://example.org/slideshow    # what the left screen shows
RIGHT_URL = https://example.org/events       # what the right screen shows

ON_DAYS = sat sun mon tue wed                # days the screens are on
ON_FROM = 08:00
ON_TO   = 19:00

HOLIDAYS = no                                # yes = screens off on public holidays
HOLIDAY_URL =                                # .ics or JSON calendar link; blank = Bangladesh

KIOSK_USER =                                 # blank = the user you made in Imager
ALLOW_NETWORKS =                             # blank = private networks only (see below)
REBOOT_WHEN_DONE = yes
```

- **The passwords are erased from `kiosk.txt`** as soon as they are set. If you leave
  `ADMIN_PASSWORD` blank, set one later over SSH with `sudo signage-admin-passwd`.
- **`ALLOW_NETWORKS`**: the web admin, SSH and VNC accept connections only from these networks.
  The default covers private addresses: 10.x.x.x, 172.16–31.x.x and 192.168.x.x. If your PCs
  reach the Pi from other addresses, list them (for example `ALLOW_NETWORKS = 203.0.113.0/24`).
  Otherwise you won't be able to open the web admin or SSH.
- Everything except `KIOSK_USER` and `ALLOW_NETWORKS` can be changed later in the web admin.

## 4. Tell the Pi to run the setup on first start

Open **`user-data`** (on bootfs, next to the `signavela` folder) in the same text editor and
add these two lines at the end:

```yaml
runcmd:
  - [ bash, /boot/firmware/signavela/onboard/firstboot.sh ]
```

If the file already has a line starting with `runcmd:`, don't add a second one. Add only the
`  - [ bash, ... ]` line under the existing `runcmd:`, indented the same as the lines already
there. Use spaces, not tabs. Don't change `meta-data` or `network-config`.

> **Prefer not to edit `user-data`?** Skip this step. After the Pi has started for the first
> time, open a terminal on it (or SSH in) and run
> `sudo bash /boot/firmware/signavela/onboard/onboard.sh`. It does the same thing.

## 5. Start the Pi

Eject the card, put it in the Pi, connect both screens and the network, and power it on.

1. The first start sets up Raspberry Pi OS: user, hostname, Wi-Fi. You'll see the normal desktop.
2. The kiosk setup then runs in the background. It installs packages, which takes a while
   depending on the internet speed.
3. The Pi restarts by itself. After that, both screens show the Pi's IP address for a minute,
   then the pages from `kiosk.txt`.

Open `https://<hostname>.local:8443/` or `https://<ip-address>:8443/` from a PC on an allowed
network and log in with `ADMIN_PASSWORD`. The browser will warn about the certificate, because
the Pi makes its own; accept it once.

## Checking progress or problems

The setup writes a log to **`signavela/onboard-log.txt`** on the card, so you can read it on a
PC. On the Pi itself, the same log is in `/var/log/signavela-onboard.log`, and you can also
run `journalctl -u signavela-onboard`.

| The log says | What to do |
|---|---|
| `please fix kiosk.txt: ...` | Correct the listed settings (put the card in a PC, or edit `/boot/firmware/signavela/kiosk.txt` on the Pi), then restart the Pi |
| `no internet connection after 15 minutes` | Check the cable or Wi-Fi details, then restart the Pi |
| `no desktop (LightDM) found` | The card has Raspberry Pi OS Lite. Write the desktop version |
| `... failed (exit N)` | The lines above it show the error. Fix it and restart the Pi, or run `onboard.sh` by hand |
| `DONE. Web admin: ...` | Setup finished |
| No log file at all | The `runcmd` line didn't run. Check step 4 (spelling and spaces), or run `onboard.sh` by hand |

Until setup succeeds, it tries again every time the Pi starts. After it succeeds, it doesn't
run again on its own.

## What the setup changes on the Pi

1. Switches the desktop to **X11 (Openbox) with automatic login** as the kiosk user, using
   `raspi-config`. The screen layout and window placement need X11; the Trixie default is Wayland.
2. Runs `install/install.sh`, which:
   - installs the packages;
   - copies the program to `/opt/signage`;
   - creates the `signage-admin` and `signage-http` service users;
   - sets up the systemd services and a daily restart at 07:30;
   - turns on the firewall allow-list, fail2ban and an SSH hardening file;
   - makes a self-signed HTTPS certificate.
3. Writes the screens, schedule and holiday settings as version 1 of the web admin's settings.
4. Sets the admin and maintenance passwords, and erases them from `kiosk.txt`.
5. Queues the first offline copy of the two pages, then restarts.

## Later

- **Change pages, slideshows or the schedule** in the web admin. `kiosk.txt` is only read during setup.
- **Run the setup again** (for example, to set a forgotten admin password from `kiosk.txt`): edit
  `kiosk.txt`, then on the Pi run `sudo bash /boot/firmware/signavela/onboard/onboard.sh`.
  It's safe to repeat. Each run saves the settings from `kiosk.txt` as a new version, which you can
  undo in the web admin's History.
- **Update to a newer release**: replace `install/` and `src/` in the folder with the new ones and
  run `sudo bash /boot/firmware/signavela/install/install.sh`, or use `deploy.sh` from a PC
  (see [README](README.md)).

## Security notes

- Anyone with the SD card, or with a login on the Pi, can read the boot partition. That's why the
  passwords are erased from `kiosk.txt` after use. Imager's own `user-data` file, which holds the
  Pi user's account settings, stays on the card.
- The setup doesn't change the kiosk user's sudo rights. If that user has passwordless sudo
  (see `/etc/sudoers.d/`), consider removing it after setup; the kiosk doesn't need it. Use SSH
  keys rather than passwords where you can.
