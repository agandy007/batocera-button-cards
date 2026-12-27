# Club admin (kiosk cabinet for a student club)

A small web page on the cabinet so club members can run it without a keyboard:

- **Announcements** – meetings, events, news (title, when, where, details, picture, show-from / show-until).
  They become the idle slideshow on the main screen and loop on the button-card screen while idle.
- **Club Picks** – the games shown in kiosk mode (an EmulationStation custom collection).
- **Club logo** – upload on the Media tab; it appears in the corner of every idle slide, the page header and the
  sign-in page (`/userdata/system/club/logo.png`). Until then a dashed "CLUB LOGO" placeholder is shown.
- **Media & theme** – upload background music, boot videos, idle videos and theme `.zip`s; pick the theme.
- **Kiosk & status** – kiosk on/off, unlock code, idle time, what's playing, exit a stuck game.

Settings that EmulationStation only reads at start (kiosk, theme, idle slideshow, music) are applied with
**Apply & restart menu**, which refuses while a game is being played.

## Attract mode

When nobody plays for the idle time, the main screen plays random clips from `/userdata/system/club/attract`
(EmulationStation "random video" screensaver with a custom folder), and the 5" screen loops the announcement slides.
`clubadmin.py` fills that folder with **hard links** (ES skips symlinks there) to:
- club videos uploaded on the Media tab ("Idle videos"),
- announcement slides rendered to 10-second clips (cached in `slide-clips/`),
- the scraped videos (`roms/<system>/videos/<rom>-video.mp4`) of the Club Picks.

Club videos and announcements are repeated so they make up at least a third of the mix. If nothing else is
available, the announcements are always included, because an empty folder shows a black screen. Switches on the
Media tab choose what goes in; game clips need a scrape with videos turned on.

To get game clips: set `"kiosk": false, "scrape_videos": true` in `state.json`, run `apply-settings.sh`, start
Main menu > Scraper with "Games missing any media", then put `"kiosk": true` back and run
`QUIET=30 nohup sh apply-when-idle.sh &`. It turns kiosk back on once no media has arrived for 30 minutes. The scraper
manages 2-8 games a minute (MAME is fastest), so all ~2,600 games take most of a day. The attract folder is rebuilt
every 10 minutes, so new Club Picks clips join while the scrape runs.

`apply-settings.sh` quits EmulationStation through its API first, so ES saves its game lists (scrape results,
play counts). Batocera's stop routine closes the display underneath ES, which loses anything ES hasn't saved yet.
`rebuild_gamelists.py` links any scraped media already on disk into the game lists. It only adds media tags that
are missing.

## Install (on the cabinet)

```sh
mkdir -p /userdata/system/club/app
cp clubadmin.py clubadmin.html apply-settings.sh apply-when-idle.sh es_settings_apply.py rebuild_gamelists.py clubslides.py set-password.sh /userdata/system/club/app/
cp clubadmin.service /userdata/system/services/clubadmin
chmod +x /userdata/system/club/app/* /userdata/system/services/clubadmin
for ev in start stop; do mkdir -p /userdata/system/configs/emulationstation/scripts/screensaver-$ev
  printf '#!/bin/sh\npython3 /userdata/system/club/app/clubslides.py %s >/dev/null 2>&1 &\n' $ev \
    > /userdata/system/configs/emulationstation/scripts/screensaver-$ev/clubslides.sh
  chmod +x /userdata/system/configs/emulationstation/scripts/screensaver-$ev/clubslides.sh; done
batocera-services enable clubadmin && batocera-services start clubadmin
/userdata/system/club/app/set-password.sh        # club admin password, typed hidden, stored as a salted hash
```

Then open `http://<cabinet-ip>:8080`.

## Kiosk mode

Kiosk hides every system except **Club Picks**, hides settings/quit, and starts on Club Picks.
Players exit a game with hotkey + Start (side coin + Player 1 on BATVIBECLUB).
To unlock the full menu, enter the unlock code on the stick/buttons in the menu (Batocera's default is the
Konami code `uuddlrlrba` – **change it** on the Kiosk page). To turn kiosk off for good, untick it and Apply.
`es_settings.cfg.bak-club` holds the settings from before the first apply.

## Security notes for a public space

- The page needs the club password; sessions last 12 h; 8 wrong tries lock an address out for 10 minutes.
- It is plain HTTP on the local network: use it on a trusted campus network.
- `wifi-tune.service` (install as `/userdata/system/services/wifi_tune`, then `batocera-services enable wifi_tune`):
  for Intel Wi-Fi cards whose firmware keeps crashing ("iwlwifi: Device error - SW reset" in `dmesg`). At every boot
  it reloads the driver with `bt_coex_active=0 disable_11ac=1 swcrypto=1` (no Bluetooth radio sharing, 802.11n,
  software encryption). On BATVIBECLUB's Intel 9260 this stopped crashes that had been happening every ~30 s.
  `status` shows the settings and how many firmware resets there have been since boot.
- `wifi-watchdog.service` (install as `/userdata/system/services/wifi_watchdog`, then `batocera-services enable wifi_watchdog`):
  pings the router every 30 s. After 2 minutes offline it reconnects to the saved network, after 4 it restarts the
  network manager, and after 20 it quits EmulationStation cleanly and reboots (never during a game). It stays idle
  on a wired connection. Log: `/userdata/system/logs/wifi-watchdog.log`.
- `lockdown.service` (install as `/userdata/system/services/lockdown`, then `batocera-services enable lockdown`)
  makes SSH accept keys only. It refuses to do this until a key is in `/userdata/system/.ssh/authorized_keys`
  (`ssh-copy-id root@<cabinet>` from your computer). Undo: `batocera-services disable lockdown` and reboot.
- Turn off Batocera's password-less Windows share: `batocera-settings-set system.samba.enabled 0`.
- The root password (`linux` by default) then only matters at a local console; change it with `passwd` if you like.
