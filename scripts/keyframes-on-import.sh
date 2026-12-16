#!/bin/bash
# Build the keyframe list for a film or episode as soon as Jellyfin has it,
# instead of waiting for the 04:00 Keyframe Extractor run. Added 2026-12-16.
#
# Why: without a keyframe list, Jellyfin cuts streamed pieces at fixed 3 s
# steps, so after a seek the picture (and with it the subtitles) lands up to
# a few seconds off. See OPS.md section 1.
#
# Radarr and Sonarr call this on import and upgrade (Settings > Connect >
# "Keyframes on import", a Custom Script). It returns at once and leaves a
# background job that:
#   1. asks Jellyfin once a minute until it lists an item with exactly the new
#      file's path: that is when the film is in Jellyfin, however long the
#      scan takes (no fixed wait); gives up after 60 minutes;
#   2. starts the Keyframe Extractor task. The task skips every video that
#      already has a list, so it reads only new files (about 10 s for an .mp4,
#      under 1 s for an .mkv);
#   3. waits until a run that started after the item appeared has finished:
#      a run already going when the item appeared may have missed it, and when
#      several files land together, one run covers them all.
#
# Installed copies: appdata/{radarr,sonarr}/scripts/ (containers: /config/scripts/).
# The Jellyfin API key ("keyframes-on-import" in Jellyfin's API keys) is in
# /config/scripts/jellyfin.key there, not in git. Log: /config/scripts/keyframes-on-import.log.
#
# Not covered: an upgrade that keeps exactly the same file name. Jellyfin may
# keep the old file's list; check with the playlist test in SEEKING.md.

set -u
HERE=$(dirname "$(readlink -f "$0")")
LOG="$HERE/keyframes-on-import.log"
JF=${JELLYFIN_URL:-http://jellyfin:8096}
FIND_MINUTES=60
RUN_HOURS=4

log() { echo "$(date -u +%FT%TZ) $*" >>"$LOG"; }

if [ "${1:-}" != --wait ]; then
  event=${radarr_eventtype:-${sonarr_eventtype:-}}
  file=${radarr_moviefile_path:-${sonarr_episodefile_path:-}}
  deleted=${radarr_deletedpaths:-${sonarr_deletedpaths:-}}
  case "$event" in
    Test) [ -s "$HERE/jellyfin.key" ] || { echo "no $HERE/jellyfin.key" >&2; exit 1; }
          log "test from ${radarr_eventtype:+Radarr}${sonarr_eventtype:+Sonarr}: ok"; exit 0 ;;
    Download) ;;
    *) exit 0 ;;
  esac
  [ -n "$file" ] || exit 0
  case "|$deleted|" in *"|$file|"*)
    log "WARN same file name as the replaced file, Jellyfin may keep the old list: $file" ;;
  esac
  setsid nohup "$0" --wait "$file" >>"$LOG" 2>&1 </dev/null &
  exit 0
fi

file=$2
KEY=$(cat "$HERE/jellyfin.key")
api() { curl -fsS -m 30 -H "Authorization: MediaBrowser Token=\"$KEY\"" "$@"; }
task() { api "$JF/ScheduledTasks" | jq -c '.[] | select(.Key=="KeyframeExtraction")'; }
listed() {
  api "$JF/Items?Recursive=true&IncludeItemTypes=Movie,Episode&Fields=Path&EnableImages=false&EnableUserData=false" |
    jq -e --arg p "$file" 'any(.Items[]; .Path == $p)' >/dev/null
}

log "waiting for Jellyfin to list: $file"
found=""
for _ in $(seq "$FIND_MINUTES"); do
  if listed; then found=$(date -u +%FT%T); break; fi
  sleep 60
done
if [ -z "$found" ]; then
  log "GAVE UP after $FIND_MINUTES min, not in Jellyfin; the 04:00 run will do it: $file"
  exit 0
fi
log "in Jellyfin: $file"

end=$(( $(date +%s) + RUN_HOURS * 3600 ))
while [ "$(date +%s)" -lt "$end" ]; do
  t=$(task) || { sleep 30; continue; }
  state=$(jq -r .State <<<"$t")
  last=$(jq -r '.LastExecutionResult.StartTimeUtc // ""' <<<"$t")
  if [ "$state" = Idle ] && [[ "$last" > "$found" ]]; then
    log "done ($(jq -r '.LastExecutionResult.Status' <<<"$t"), run started ${last%%.*}Z): $file"
    exit 0
  fi
  if [ "$state" = Idle ]; then
    api -X POST "$JF/ScheduledTasks/Running/$(jq -r .Id <<<"$t")" && log "started Keyframe Extractor"
    sleep 15
  else
    sleep 30
  fi
done
log "GAVE UP waiting for the task after $RUN_HOURS h: $file"
