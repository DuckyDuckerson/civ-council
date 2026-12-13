#!/bin/sh
# Civ Council with no Terminal window: Steam starts Civ 6 through this script.
#
# In Steam: Sid Meier's Civilization VI -> Properties -> General -> Launch Options:
#   "/path/to/civ-council/autostart.sh" %command%
#
# It starts the helper in the background (civ_council/autostart.py: Civ Council starts once a game
# is loaded, again after you load another save, and stops with the leaders' memories saved when you
# quit), then the game itself. What happened: logs/autostart.log (helper), logs/civ-council.log.
# CIV_COUNCIL_AUTOSTART=0 starts only the game.
DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$DIR/logs"
LOG="$DIR/logs/autostart.log"
echo "$(date '+%Y-%m-%d %H:%M:%S') autostart.sh: $*" >> "$LOG"

if [ "${CIV_COUNCIL_AUTOSTART:-1}" != "0" ]; then
  # The same Python play.command would pick (3.9+)
  PY=""
  for p in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3.13 python3.12 python3.11 python3.10 \
           python3.9 /usr/bin/python3; do
    if command -v "$p" >/dev/null 2>&1 && \
       "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
      PY="$p"; break
    fi
  done
  if [ -n "$PY" ]; then
    (cd "$DIR" && nohup "$PY" -m civ_council.autostart >> "$LOG" 2>&1 < /dev/null &)
  else
    echo "$(date '+%Y-%m-%d %H:%M:%S') no Python 3.9 or newer: Civ Council not started" >> "$LOG"
  fi
fi

# macOS drops DYLD_* variables on the way into /bin/sh. Steam keeps a copy of its overlay's libraries
# (STEAM_DYLD_INSERT_LIBRARIES) so a script like this can put them back for the game.
if [ -n "$STEAM_DYLD_INSERT_LIBRARIES" ]; then
  export DYLD_INSERT_LIBRARIES="$STEAM_DYLD_INSERT_LIBRARIES"
  STEAM_BIN="$(dirname "${STEAM_DYLD_INSERT_LIBRARIES%%:*}")"
  GAME_DIR="${1%%/Civ6.app*}"
  export DYLD_FALLBACK_LIBRARY_PATH="$GAME_DIR:$GAME_DIR/bin:$STEAM_BIN:/usr/local/lib:/lib:/usr/lib"
fi

# %command% may be the app bundle rather than the program inside it
if [ -d "$1" ] && [ "${1%.app}" != "$1" ]; then
  APP="$1"; shift
  EXE="$(/usr/bin/defaults read "$APP/Contents/Info" CFBundleExecutable 2>/dev/null)"
  exec "$APP/Contents/MacOS/${EXE:-Civ6_Exe}" "$@"
fi
exec "$@"
