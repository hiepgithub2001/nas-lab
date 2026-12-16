#!/bin/bash
# Fix: the original audio is silent when a film also has an external audio
# file (the Tellio voice-over, <video>.vie.mka). Added 2026-12-16.
#
# Jellyfin's web player (also the player inside the phone apps) direct-plays
# the film when the original track is chosen, and then enables that track in
# the browser's audioTracks list. It finds the position by counting ALL audio
# streams of the item, external ones included: with the dub as stream 3 and the
# original as stream 5, it enables audioTracks[1]. The file has only
# audioTracks[0], so it disables that one and enables nothing: silence.
# Before the dub existed the film had one audio stream and the step was skipped.
#
# The patch makes getSupportedAudioStreams() (used only for that mapping) count
# only streams inside the file. External audio always plays through the server
# (remux), never through audioTracks, so nothing else changes.
#
# Runs on every container start (linuxserver custom-cont-init.d), because an
# image update brings a fresh, unpatched player. Checks first; safe to re-run.
# Second fix, same cause (added 2026-12-16): switching TO the external dub
# while the film plays directly. playbackManager.setAudioStreamIndex() asks
# "can this track play in the current file?" by codec only (AAC in .mp4: yes)
# and then switches inside the file instead of asking the server for a new
# stream. The dub is not in the file, so the Korean track kept playing. The
# patch treats an external track as never playable in place:
#   if(!r)return!1;  ->  if(!r||r.IsExternal)return!1;
# so the player asks Jellyfin for a new stream, which joins the dub.
#
# New names, so phones load the patched files (added 2026-12-16): the iPhone
# app kept using its stored copies of the player files and never asked the
# server for them (seen in the request log), so it still ran the old code.
# The page itself (index.html) is always loaded fresh, so this step adds a
# fix tag (FIX) to the version in its script links, and renames the patched
# player chunk, with the runtime's name list pointing at the new name. A name
# the phone has never seen cannot come from its stored copy. Bump FIX when the
# patch changes, so phones fetch it again.
#
# Seeks on the dub: see 45-dub-remux-from-start.sh (a server-side fix). A
# player patch that made each seek start a fresh stream (2026-12-16, "fix 6")
# was removed the same day: on the iPhone it made the drift worse. This script
# undoes it if an older run left it in the bundle.
#
# Undo: delete this file and restart jellyfin (or update the image).

WEB=/usr/share/jellyfin/web
OLD='return"Audio"===e.Type}))}(n).filter'
NEW='return"Audio"===e.Type\&\&!e.IsExternal}))}(n).filter'

shopt -s nullglob
files=("$WEB"/htmlVideoPlayer-plugin.*.chunk.js)
if [ ${#files[@]} -eq 0 ]; then
  echo "[external-audio-fix] player file not found, nothing changed"
  exit 0
fi
for f in "${files[@]}"; do
  if grep -q 'return"Audio"===e.Type&&!e.IsExternal}))}(n).filter' "$f"; then
    echo "[external-audio-fix] already patched: ${f##*/}"
  elif grep -qF "$OLD" "$f"; then
    sed -i "s/return\"Audio\"===e.Type}))}(n).filter/$NEW/" "$f"
    echo "[external-audio-fix] patched: ${f##*/}"
  else
    echo "[external-audio-fix] code not found in ${f##*/} (Jellyfin changed it?), nothing changed"
  fi
done

MAIN="$WEB/main.jellyfin.bundle.js"
OLD2='if(!r)return!1;var s=e.Container.toLowerCase()'
NEW2='if(!r||r.IsExternal)return!1;var s=e.Container.toLowerCase()'
if [ ! -f "$MAIN" ]; then
  echo "[external-audio-fix] main bundle not found, nothing changed"
elif grep -qF "$NEW2" "$MAIN"; then
  echo "[external-audio-fix] already patched: main.jellyfin.bundle.js"
elif [ "$(grep -oF "$OLD2" "$MAIN" | wc -l)" = 1 ]; then
  sed -i 's/if(!r)return!1;var s=e.Container.toLowerCase()/if(!r||r.IsExternal)return!1;var s=e.Container.toLowerCase()/' "$MAIN"
  echo "[external-audio-fix] patched: main.jellyfin.bundle.js"
else
  echo "[external-audio-fix] code not found once in main.jellyfin.bundle.js (Jellyfin changed it?), nothing changed"
fi

SEEKPATCH='var xa=o.getAudioStreamIndex(e);if(((U(e).streamInfo.mediaSource||{}).MediaStreams||[]).some(function(x){return"Audio"===x.Type&&x.IsExternal&&x.Index===xa}))return!1;'
if [ -f "$MAIN" ] && grep -qF "$SEEKPATCH" "$MAIN"; then
  SEEKPATCH="$SEEKPATCH" perl -pi -e 's/\Q$ENV{SEEKPATCH}\E//' "$MAIN"
  echo "[external-audio-fix] removed the old seek patch from main.jellyfin.bundle.js"
fi

# --- new names for the patched files ------------------------------------------
FIX=xa1        # the player chunk's new name (its patch is unchanged)
TAG=xa3        # index.html script links: bump when any patch changes
INDEX="$WEB/index.html"
RUNTIME="$WEB/runtime.bundle.js"
for f in "$WEB"/htmlVideoPlayer-plugin.*.chunk.js; do
  name=${f##*/}; hash=${name#htmlVideoPlayer-plugin.}; hash=${hash%.chunk.js}
  case "$hash" in *-"$FIX") continue ;; esac          # the renamed copy itself
  grep -q 'IsExternal' "$f" || continue               # only ship a patched file
  cp "$f" "$WEB/htmlVideoPlayer-plugin.$hash-$FIX.chunk.js"
  if grep -qF ":\"$hash\"" "$RUNTIME"; then
    sed -i "s/:\"$hash\"/:\"$hash-$FIX\"/" "$RUNTIME"
    echo "[external-audio-fix] player chunk now loads as $hash-$FIX"
  elif grep -qF ":\"$hash-$FIX\"" "$RUNTIME"; then
    echo "[external-audio-fix] player chunk already renamed"
  else
    echo "[external-audio-fix] chunk name not in runtime.bundle.js, not renamed"
  fi
done
if grep -q "bundle.js?[0-9a-f]*-$TAG\"" "$INDEX"; then
  echo "[external-audio-fix] index.html already tagged $TAG"
elif grep -qE 'bundle.js\?[0-9a-f]+(-xa[0-9]+)?"' "$INDEX"; then
  sed -i -E "s/(\.js\?[0-9a-f]+)(-xa[0-9]+)?\"/\1-$TAG\"/g" "$INDEX"
  echo "[external-audio-fix] index.html script links tagged $TAG"
else
  echo "[external-audio-fix] script links not found in index.html, not tagged"
fi
