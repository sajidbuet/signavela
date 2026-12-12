SIGNAVELA - INSTALLING ON A NEW SD CARD
=======================================

Signavela (Sign: Automated Visual Exhibit for Live Announcements) turns a
Raspberry Pi 4 and two HDMI screens into a digital signage kiosk.
This file is the short version. The full guide, with troubleshooting, is ONBOARDING.md.

You need: a Raspberry Pi 4, a microSD card (16 GB or more), two TVs on HDMI-1 (left) and
HDMI-2 (right), a network with internet access, and Raspberry Pi Imager on a PC
(https://www.raspberrypi.com/software/).


1. WRITE THE CARD
   In Raspberry Pi Imager choose "Raspberry Pi OS (64-bit)" WITH DESKTOP (not Lite).
   In the customisation settings, set: hostname (e.g. lobby-signage), username and password,
   Wi-Fi (or use a cable), time zone (e.g. Asia/Dhaka), and optionally SSH.
   Write the card, then put it back in the PC. It appears as a drive called "bootfs".

2. COPY THIS FOLDER TO THE CARD
   Copy this whole folder to the top of the bootfs drive and name it  signavela
   Only kiosk.txt, onboard, install and src are needed. The rest can be left out.

       bootfs\signavela\kiosk.txt
       bootfs\signavela\onboard\
       bootfs\signavela\install\
       bootfs\signavela\src\

3. EDIT  bootfs\signavela\kiosk.txt  (Notepad is fine)
   At minimum set:
       ADMIN_PASSWORD = a password of 10 or more characters, for the web admin
       LEFT_URL       = the page for the left screen
       RIGHT_URL      = the page for the right screen
       ON_DAYS, ON_FROM, ON_TO = when the screens are on
   The passwords are erased from the file once they have been set.
   If your PCs are not on a private network (10.x, 172.16-31.x, 192.168.x), list their
   network in ALLOW_NETWORKS, or you will not be able to reach the web admin.

4. TELL THE PI TO RUN THE SETUP
   Open  bootfs\user-data  in Notepad and add these two lines at the end
   (spaces, not tabs):

       runcmd:
         - [ bash, /boot/firmware/signavela/onboard/firstboot.sh ]

   If the file already has a "runcmd:" line, add only the second line under it.
   (Alternative: skip this step, and after the Pi's first start run
    sudo bash /boot/firmware/signavela/onboard/onboard.sh   in a terminal on the Pi.)

5. START THE PI
   Eject the card, put it in the Pi, connect both screens and the network, power on.
   The Pi sets up Raspberry Pi OS, installs Signavela in the background (this can take
   a while), and restarts by itself. After that the screens show the Signavela start-up
   splash with the Pi's IP address for a minute, then your pages. The desktop gets the
   Signavela wallpaper.

6. OPEN THE WEB ADMIN
   From a PC on an allowed network open
       https://<hostname>.local:8443/    or    https://<ip-address>:8443/
   Accept the certificate warning once (the Pi makes its own certificate) and log in
   with ADMIN_PASSWORD. Change pages, slideshows and the schedule there from now on.


IF SOMETHING GOES WRONG
   The setup writes  signavela\onboard-log.txt  on the card (readable on a PC), and
   /var/log/signavela-onboard.log  on the Pi. The last lines say what to fix.
   No log file at all means step 4 did not run: check the spelling and spaces.
   The setup retries at every start until it succeeds.

Source code and the full guide: https://github.com/sajidbuet/signavela
