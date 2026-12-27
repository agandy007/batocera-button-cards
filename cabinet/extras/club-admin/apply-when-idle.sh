#!/bin/sh
# Wait (up to 24 h) until no scrape has written media for $QUIET minutes (default 15) and nobody is playing, then apply club settings.
HERE=$(dirname "$(readlink -f "$0")")
QUIET=${QUIET:-15}
# Never earlier than QUIET minutes after this starts: a new scrape can begin with games that have nothing to download.
for i in $(seq 1 1440); do
  if [ "$i" -gt "$QUIET" ] && [ -z "$(find /userdata/roms -newermt "-$QUIET minutes" -type f \( -name '*.png' -o -name '*.jpg' -o -name '*.mp4' \) -print -quit)" ] \
     && ! pgrep -f "emulatorlauncher -" >/dev/null; then
    exec /bin/sh "$HERE/apply-settings.sh"
  fi
  sleep 60
done
