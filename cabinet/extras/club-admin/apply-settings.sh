#!/bin/sh
# Apply the club's desired settings (state.json) to EmulationStation: kiosk mode, Club Picks, theme, idle slideshow, music.
# ES rewrites es_settings.cfg while it runs, so: stop ES, edit, start ES. Never while a game is being played.
DATA=/userdata/system/club
HERE=$(dirname "$(readlink -f "$0")")
if pgrep -f "emulatorlauncher -" >/dev/null; then echo "game running - not applying"; exit 1; fi
touch "$DATA/applying"
trap 'rm -f "$DATA/applying"' EXIT
F=/userdata/system/configs/emulationstation/es_settings.cfg
[ -f "$F.bak-club" ] || cp "$F" "$F.bak-club"
# Quit ES cleanly first so it saves gamelists (scrape results, play counts); Batocera's stop closes X under it.
emulationstation-standalone --stop-rebooting 2>/dev/null
curl -s -m 5 http://127.0.0.1:1234/quit >/dev/null 2>&1
for i in $(seq 1 60); do pidof emulationstation >/dev/null || break; sleep 1; done
/etc/init.d/S31emulationstation stop
sleep 2
python3 "$HERE/rebuild_gamelists.py" || echo "gamelist rebuild failed"
python3 "$HERE/es_settings_apply.py" "$F" "$DATA/state.json" "$DATA/applied.json" || echo "settings edit failed"
/etc/init.d/S31emulationstation start
# the button-card viewer loses its X session when ES/X restarts
sleep 15
pgrep -f "mpv.*cardview" >/dev/null || /userdata/system/services/cardview start >/dev/null 2>&1 &
echo "applied"
