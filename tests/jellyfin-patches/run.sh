#!/bin/bash
# Run the Jellyfin patch tests in a throwaway container of the given image.
#   tests/jellyfin-patches/run.sh [image]     default: the image the NAS runs
# Used by .github/workflows/jellyfin-patches.yml and by hand. Never touches the
# running jellyfin container: each test gets a fresh one, removed afterwards.
set -u
IMAGE=${1:-lscr.io/linuxserver/jellyfin:latest}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
INIT=$ROOT/services/jellyfin/custom-cont-init.d
T=$ROOT/tests/jellyfin-patches
OUT=$(mktemp -d)
fail=0

echo "### image: $IMAGE ($(docker image inspect "$IMAGE" --format '{{index .Config.Labels "build_version"}}' 2>/dev/null))"
run() { docker run --rm --entrypoint bash -v "$INIT:/patches:ro" -v "$T:/t:ro" -v "$OUT:/out" "$IMAGE" "$@"; }

echo; echo "### player patch (40-external-audio-fix.sh)"
run /t/test-player-patch.sh /patches/40-external-audio-fix.sh /out || fail=1
ls "$OUT"/*.js >/dev/null 2>&1 || { echo "  FAIL  no patched files to parse"; fail=1; }
for f in "$OUT"/*.js; do [ -f "$f" ] || continue
  node --check "$f" 2>/dev/null && echo "  OK    ${f##*/} still parses" || { echo "  FAIL  ${f##*/} no longer parses"; fail=1; }
done

echo; echo "### dub seek wrapper (45-dub-remux-from-start.sh)"
run /t/test-dub-remux.sh /patches/45-dub-remux-from-start.sh || fail=1

docker run --rm -v "$OUT:/out" --entrypoint sh "$IMAGE" -c 'rm -rf /out/*' >/dev/null 2>&1; rmdir "$OUT" 2>/dev/null
echo; [ $fail = 0 ] && echo "### ALL PASSED" || echo "### FAILED"
exit $fail
