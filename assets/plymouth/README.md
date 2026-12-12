# BUET boot splash (Plymouth theme `buet`)

- Source logo: https://en.wikipedia.org/wiki/File:BUET_LOGO.svg (960px PNG render). Wikipedia lists it as
  non-free / fair use; credited there to www.buet.ac.bd.
- `splash.png` = logo (460 px) on a white disc, centred on a transparent 1024x768 canvas (same format as the
  stock `pix` theme, whose script scales/centres it).
- Theme is a copy of Raspberry Pi's `pix` theme, so OS updates to `pix` don't overwrite it.

Install:   sudo cp -r buet /usr/share/plymouth/themes/ && sudo plymouth-set-default-theme -R buet
Revert:    sudo plymouth-set-default-theme -R pix
