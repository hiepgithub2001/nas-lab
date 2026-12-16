#!/bin/bash
# Test 40-external-audio-fix.sh against the Jellyfin web player in this image.
# Runs inside the Jellyfin image as root: docker run --entrypoint bash ...
#   $1  the patch script   $2  a folder to copy the patched files to (for node)
# Fails when the patch no longer finds Jellyfin's code (an update changed it),
# when a second run changes anything, or when a patched file is missing a fix.
set -u
PATCH=$1 OUT=$2
WEB=/usr/share/jellyfin/web
fail=0
ok()  { echo "  OK    $1"; }
bad() { echo "  FAIL  $1"; fail=1; }

echo "== first run"
first=$(bash "$PATCH"); echo "$first" | sed 's/^/    /'
echo "$first" | grep -qE 'not found|nothing changed|not renamed|not tagged' \
  && bad "first run: the patch did not find Jellyfin's code" || ok "first run found all code"

echo "== second run (must change nothing)"
sum1=$(cat $WEB/*.js $WEB/index.html | md5sum)
second=$(bash "$PATCH"); echo "$second" | sed 's/^/    /'
sum2=$(cat $WEB/*.js $WEB/index.html | md5sum)
[ "$sum1" = "$sum2" ] && ok "second run left the files unchanged" || bad "second run changed files"
echo "$second" | grep -qE '\] (patched|index.html script links tagged|player chunk now loads)' && bad "second run patched again" || ok "second run only reports 'already'"

echo "== fixes in place"
MAIN=$WEB/main.jellyfin.bundle.js
chunk=$(ls $WEB/htmlVideoPlayer-plugin.*-xa1.chunk.js 2>/dev/null | head -1)
[ -n "$chunk" ] && grep -qF 'return"Audio"===e.Type&&!e.IsExternal}))}(n).filter' "$chunk" \
  && ok "fix 3: player counts only tracks inside the file" || bad "fix 3 missing"
[ "$(grep -oF 'if(!r||r.IsExternal)return!1;var s=e.Container.toLowerCase()' $MAIN | wc -l)" = 1 ] \
  && ok "fix 4: dub file asks for a new stream" || bad "fix 4 missing"
grep -qE ':"[0-9a-f]+-xa1"' $WEB/runtime.bundle.js \
  && ok "fix 5: runtime loads the renamed player chunk" || bad "fix 5: chunk not renamed"
grep -qE 'bundle.js\?[0-9a-f]+-xa3"' $WEB/index.html \
  && ok "fix 5: index.html links tagged xa3" || bad "fix 5: index.html not tagged"
grep -qF 'x.IsExternal&&x.Index===xa' $MAIN \
  && bad "old seek patch (removed 2026-12-16) is present" || ok "old seek patch absent"

mkdir -p "$OUT" && cp $MAIN $WEB/runtime.bundle.js ${chunk:-/dev/null} "$OUT"/ 2>/dev/null
exit $fail
