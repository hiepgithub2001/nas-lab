#!/bin/bash
# Dub streams always copy the film from its start (added 2026-12-16).
#
# A film with a Tellio voice-over (<video>.vie.mka) always plays the dub as an
# HLS remux: ffmpeg copies the video, adds the dub, and cuts 6-second segments.
# Jellyfin's playlist numbers those segments from the film's keyframes, counted
# from 0:00. When playback starts or seeks mid-film, Jellyfin starts ffmpeg with
# -ss there and -start_number N, but ffmpeg counts its cuts from where it began,
# so its segment numbers drift away from the playlist (God of Gamblers II after
# a seek to 82:34: segment 830 was 13 s late, segment 1000 54 s late). Players
# that place segments by their number (the iPhone app) then show the subtitles
# against the wrong part of the film; Chrome shifted picture and voice up to 11 s.
#
# A copy from 0:00 cuts exactly where the playlist says (measured: identical).
# A copy is fast (the whole film in a few seconds), so this wrapper drops -ss and
# sets -start_number 0 for those jobs only: HLS output with a .vie.mka input.
# Every other ffmpeg call passes through unchanged.
#
# Runs on every container start (linuxserver custom-cont-init.d): an image update
# brings a fresh ffmpeg, and the wrapper is put back. Safe to re-run.
# Undo: delete this file and recreate the container (or move ffmpeg.real back).

BIN=/usr/lib/jellyfin-ffmpeg/ffmpeg
REAL=/usr/lib/jellyfin-ffmpeg/ffmpeg.real
MARK='dub-remux-from-start'

if grep -q "$MARK" "$BIN" 2>/dev/null; then
  echo "[dub-remux] wrapper already in place"
  exit 0
fi
if [ ! -x "$BIN" ]; then
  echo "[dub-remux] $BIN not found, nothing changed"
  exit 0
fi
mv "$BIN" "$REAL"
cat > "$BIN" <<'EOF'
#!/bin/bash
# dub-remux-from-start: see /custom-cont-init.d/45-dub-remux-from-start.sh
REAL=/usr/lib/jellyfin-ffmpeg/ffmpeg.real
dub=0; hls=0
for a in "$@"; do
  case "$a" in
    *.vie.mka) dub=1 ;;
    hls) hls=1 ;;
  esac
done
if [ "$dub" = 1 ] && [ "$hls" = 1 ]; then
  args=(); skip=0; prev=
  for a in "$@"; do
    if [ "$skip" = 1 ]; then skip=0; continue; fi
    if [ "$a" = "-ss" ]; then skip=1; continue; fi
    [ "$prev" = "-start_number" ] && a=0
    args+=("$a"); prev=$a
  done
  exec "$REAL" "${args[@]}"
fi
exec "$REAL" "$@"
EOF
chmod 755 "$BIN"
echo "[dub-remux] wrapper installed: dub streams copy from the film's start"
