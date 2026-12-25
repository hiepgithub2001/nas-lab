#!/bin/bash
# Test 45-dub-remux-from-start.sh (the ffmpeg wrapper) in this Jellyfin image.
# Runs inside the image as root: docker run --entrypoint bash ...   $1 = the script
#
# Builds a short film with keyframes at uneven times (like a real BluRay) and a
# dub file, then runs Jellyfin's exact HLS command for a dub seek. The pieces
# must start where pieces from a run at 0:00 start (that is Jellyfin's
# playlist). Also checks that the real ffmpeg, unwrapped, shows the drift, so a
# pass means the wrapper fixed it, not that the film was too easy.
set -u
INIT=$1
FF=/usr/lib/jellyfin-ffmpeg/ffmpeg
PROBE=/usr/lib/jellyfin-ffmpeg/ffprobe
W=$(mktemp -d)
fail=0
ok()  { echo "  OK    $1"; }
bad() { echo "  FAIL  $1"; fail=1; }

echo "== install the wrapper (twice: the second run must do nothing)"
bash "$INIT" | sed 's/^/    /'
bash "$INIT" | grep -q 'already in place' && ok "second run left it alone" || bad "second run did not say 'already in place'"
grep -q dub-remux-from-start $FF && [ -x $FF.real ] && ok "wrapper in place, real ffmpeg kept" || bad "wrapper not installed"

echo "== test film: 12 min, keyframes 0.4-9 s apart, plus a dub file"
kf=$(awk 'BEGIN{srand(7);t=0;s="0";while(t<715){t+=0.4+rand()*8.6;s=s","sprintf("%.2f",t)};print s}')
$FF.real -v error -f lavfi -i testsrc2=s=320x180:r=24 -f lavfi -i sine=f=300:r=48000 -t 720 \
  -c:v libx264 -preset ultrafast -force_key_frames "$kf" -x264-params scenecut=0:keyint=999 \
  -c:a aac -ac 2 -shortest "$W/film.mp4" || { bad "could not make the test film"; exit 1; }
$FF.real -v error -f lavfi -i sine=f=600:r=48000 -t 720 -c:a aac -ac 2 \
  -cluster_time_limit 100 "$W/film.vie.mka" || { bad "could not make the dub"; exit 1; }

# Jellyfin's command for a dub stream (copied from its log, Jellyfin 12.0).
# $1 ffmpeg  $2 out dir  $3 start number  $4.. extra args before each input (-ss X)
jf() { local bin=$1 d=$2 n=$3; shift 3; mkdir -p "$d"
  "$bin" -v error -analyzeduration 200M -probesize 1G "$@" -fflags +genpts -f mov,mp4,m4a,3gp,3g2,mj2 \
    -i "file:$W/film.mp4" "$@" -i "$W/film.vie.mka" -map_metadata -1 -map_chapters -1 -threads 0 \
    -map 0:0 -map 1:0 -map -0:s -codec:v:0 copy -bsf:v h264_mp4toannexb -start_at_zero -codec:a:0 copy \
    -copyts -avoid_negative_ts disabled -max_muxing_queue_size 2048 -f hls -max_delay 5000000 \
    -hls_time 6 -hls_segment_type fmp4 -hls_fmp4_init_filename "s-1.mp4" -start_number "$n" \
    -hls_segment_filename "$d/s%d.mp4" -hls_playlist_type vod -hls_list_size 0 \
    -hls_segment_options movflags=+frag_discont+skip_sidx -y "$d/s.m3u8"; }
# start time of piece $2 in folder $1 (init + piece, read the video's start)
start() { cat "$1/s-1.mp4" "$1/s$2.mp4" > "$1/c.mp4"
  $PROBE -v error -select_streams v -show_entries stream=start_time -of csv=p=0 "$1/c.mp4"; }

echo "== reference: a run from 0:00 (matches Jellyfin's playlist)"
jf $FF.real "$W/ref" 0
n=$(ls "$W"/ref/s[0-9]*.mp4 | wc -l); echo "    $n pieces"
declare -A REF; for ((i=0;i<n;i++)); do REF[$i]=$(start "$W/ref" $i); done

drift_seen=0
for at in 150 400 640; do
  N=0; for ((i=0;i<n;i++)); do awk -v a="${REF[$i]}" -v t=$at 'BEGIN{exit !(a<=t)}' && N=$i; done
  ss=$(awk -v a="${REF[$N]}" 'BEGIN{t=a+0.5; printf "%02d:%02d:%06.3f", t/3600, (t%3600)/60, t-int(t/60)*60}')
  echo "== seek to ${at}s: Jellyfin asks for piece $N with -ss $ss"
  for who in wrapper real; do
    bin=$FF; [ $who = real ] && bin=$FF.real
    d="$W/$who-$at"; jf $bin "$d" $N -ss "$ss"
    worst=0; checked=0
    for ((i=N;i<n;i++)); do
      [ -f "$d/s$i.mp4" ] || continue
      off=$(awk -v a="$(start "$d" $i)" -v b="${REF[$i]}" 'BEGIN{d=a-b; if(d<0)d=-d; printf "%.3f", d}')
      awk -v o=$off -v w=$worst 'BEGIN{exit !(o>w)}' && worst=$off; checked=$((checked+1))
    done
    if [ $who = wrapper ]; then
      [ $checked -gt 0 ] && awk -v w=$worst 'BEGIN{exit !(w<0.001)}' \
        && ok "wrapper: $checked pieces, all where the playlist says" \
        || bad "wrapper: pieces off by up to ${worst}s ($checked checked)"
    else
      echo "    real ffmpeg without the wrapper: off by up to ${worst}s"
      awk -v w=$worst 'BEGIN{exit !(w>=1)}' && drift_seen=1
    fi
  done
done
[ $drift_seen = 1 ] && ok "the test film shows the drift without the wrapper" \
  || bad "the test film shows no drift without the wrapper: the test proves nothing"

echo "== other streams pass through unchanged (no dub file: -ss and -start_number kept)"
d="$W/nodub"; mkdir -p "$d"
$FF -v error -ss 00:05:00 -i "$W/film.mp4" -map 0:0 -codec:v:0 copy -f hls -hls_time 6 \
  -hls_segment_type fmp4 -hls_fmp4_init_filename "s-1.mp4" -start_number 50 \
  -hls_segment_filename "$d/s%d.mp4" -hls_playlist_type vod -y "$d/s.m3u8"
[ -f "$d/s50.mp4" ] && [ ! -f "$d/s0.mp4" ] && ok "non-dub stream untouched" || bad "wrapper changed a non-dub stream"

echo "== a re-encoded dub stream keeps its seek (no encode from 0:00)"
d="$W/reenc"; mkdir -p "$d"
$FF -v error -ss 00:05:00 -i "file:$W/film.mp4" -ss 00:05:00 -i "$W/film.vie.mka" \
  -map 0:0 -map 1:0 -codec:v:0 libx264 -preset ultrafast -t 12 -codec:a:0 aac \
  -force_key_frames:0 "expr:gte(t,n_forced*6)" -f hls -hls_time 6 \
  -hls_segment_type fmp4 -hls_fmp4_init_filename "s-1.mp4" -start_number 50 \
  -hls_segment_filename "$d/s%d.mp4" -hls_playlist_type vod -y "$d/s.m3u8"
[ -f "$d/s50.mp4" ] && [ ! -f "$d/s0.mp4" ] && ok "re-encoded dub stream keeps -ss and -start_number" \
  || bad "wrapper dropped the seek on a re-encoded dub stream"

rm -r "$W"
exit $fail
