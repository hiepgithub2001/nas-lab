# Film servers — operations

The jobs that come back: what to run, where it lives, how to check it worked.
Jellyfin is at http://localhost:8096, the library at `/mnt/hdd/film-data/media`
(`/data/media` inside the containers). Logins: [CREDENTIALS](docs/CREDENTIALS.md).

| Job | When | Section |
|---|---|---|
| What runs on its own | before changing anything; after a reboot or update | [0](#0-what-runs-on-its-own) |
| Keyframe lists | subtitles slip after a seek in an .mp4 film | [1](#1-keyframe-lists-for-mp4-films) |
| Vocabox in the player | button gone after a Jellyfin update; new Vocabox version | [2](#2-player-add-ons-vocabox-and-the-report-button) |
| Dual EN-VI subtitles | a film has no "Dual EN-VI" track | [3](#3-dual-en-vi-subtitles) |
| Subtitle reports | viewers flagged a wrong subtitle | [4](#4-subtitle-reports) |
| Out-of-sync subtitle | a subtitle is late, early or drifts | [5](#5-out-of-sync-subtitle-no-report) |
| Vietnamese voice-over (Tellio) | dub a film; a dub misbehaves | [6](#6-vietnamese-voice-over-tellio) |
| Find or download a film; after a reboot | | [7](#7-other-routine-jobs) |
| Update the containers | new image versions | [8](#8-updating-the-stack) |
| AI Vietnamese subtitle | a film has no human Vietnamese subtitle | [9](#9-ai-vietnamese-subtitles) |
| Disk space, seeding, hardlinks | disk filling; before deleting or rewriting a film | [10](#10-disk-space-seeding-and-hardlinks) |
| Indexers and quality profiles | searches find nothing; bad picks | [11](#11-indexers-and-quality-profiles) |
| Health, GPU, transcoding | playback stutters; a container is down | [12](#12-health-gpu-and-transcoding) |
| Backups | daily check; after a failure alert | [13](#13-backups) |
| Jellyfin accounts | a new viewer; a forgotten password | [14](#14-jellyfin-accounts) |
| Radarr upgraded a film | subtitles or the dub vanished from a film | [15](#15-when-radarr-upgrades-a-film) |

Several jobs have a Claude Code skill (`.claude/skills/`): ask in plain words
("fix the subtitle reports") or type `/<skill>`.

**Check all Jellyfin jobs at once:** `/jellyfin-ops-tools` (a user-level skill in
`~/.claude/skills/`, so it works from any folder), or
`python3 /mnt/ssd/nas-lab/scripts/jellyfin-ops.py` (read-only; sections
`container disk tasks keyframes onimport startup dubs library sessions errors`).
The same script runs the routine jobs: `do find "<title>"`, `do person "<name>"`
(films with vietsub/dub), `do speechsync "<title>"` (subtitle vs speech),
`do keyframes`, `do refresh "<title>"`. The skill also walks through making a
dub (section 6).

---

## 0. What runs on its own

Checked 2026-12-16 (`docker ps`, `systemctl list-timers`, Jellyfin Scheduled
Tasks, Radarr/Sonarr Connect). Times: systemd timers are UTC (the NAS clock);
Jellyfin tasks are Bangkok time (UTC+7, the container's `TZ`).

**Containers on the NAS**

| Project (compose file) | Containers |
|---|---|
| `nas-lab` (`docker-compose.yml`) | jellyfin, radarr, sonarr, prowlarr, bazarr, qbittorrent, flaresolverr, beszel, beszel-agent, sub-report, vocabox-relay |
| `nas-cloud` (`docker-compose.cloud.yml`) | immich-server, immich-machine-learning, immich-postgres, immich-redis, nextcloud, nextcloud-postgres, nextcloud-redis |
| Not this repo | robusta_db (`/opt/robusta`), vb-live (Vocabox), elohell-pg-test |

The GPU PC's stack (`docker-compose.gpu.yml`: Ollama, dubbing) is started by
hand; see the README.

**On a schedule**

| What | When | Where |
|---|---|---|
| SQLite dumps of the app databases | hourly at :50 UTC | `nas-dump-sqlite.timer` → `scripts/backup/dump-sqlite.sh` |
| Postgres dumps (Immich, Nextcloud) | hourly at :45 UTC | `nas-dump-postgres.timer` → `scripts/backup/dump-postgres.sh` |
| Offsite backup: SSD | daily 03:30–04:00 UTC | `nas-offsite.timer` (section 13) |
| Offsite backup: photos and files | daily 04:30 UTC | `nas-offsite-cloud.timer` |
| Offsite backup: film extras | daily 05:30 UTC, only after the photos leg succeeds | `nas-offsite-film.timer` |
| Jellyfin: chapter images | daily 02:00 | Jellyfin task |
| Jellyfin: trickplay (seek preview) images | daily 03:00 | Jellyfin task |
| Jellyfin: **Keyframe Extractor** | daily 04:00, at most 3 h | Jellyfin task (section 1) |
| Jellyfin: library scan, media segment scan | every 12 h | Jellyfin task |
| Jellyfin: database optimise | every 6 h | Jellyfin task |
| Jellyfin: plugin updates, cache/log/transcode cleanup, missing subtitles, audio normalisation | every 24 h | Jellyfin tasks |

**On an event**

| Event | What runs | Where |
|---|---|---|
| Radarr/Sonarr import or upgrade | Jellyfin rescans the library | Connect → "Jellyfin" |
| Radarr/Sonarr import or upgrade | Keyframe list built as soon as Jellyfin lists the file | Connect → "Keyframes on import" → `scripts/keyframes-on-import.sh` (section 1) |
| Bazarr downloads a subtitle | AI Vietnamese subtitle, then the Dual EN-VI track | `scripts/bazarr-postprocess.sh` (sections 3, 9) |
| Jellyfin container starts | Player patches for dubbed films, Vocabox button, report button | `appdata/jellyfin/custom-cont-init.d/` (section 2) |
| A viewer taps "Báo phụ đề sai" | Report stored for `/fix-subtitle-reports` | `sub-report` container (section 4) |
| Download reaches ratio 2 or 14 days | qBittorrent stops it; Radarr removes the torrent and its files | section 10 |

**Only by hand:** Tellio dubs (section 6), `recyclarr sync` (section 11),
subtitle retiming (section 5), the GPU PC stack.

**Settings that are easy to lose** (a Jellyfin settings restore or a fresh
install resets them): the keyframe extension list `mkv,mp4` (section 1); the two
Radarr/Sonarr connections above; Bazarr's post-processing command; the three
Jellyfin start-up scripts and the `custom-cont-init.d` mount in
`docker-compose.yml`.

## 1. Keyframe lists for .mp4 films

**Symptom:** with the Vietnamese voice-over on (an external audio file, so
Jellyfin remuxes), subtitles slip 0–10 s after a seek, resume or track switch.
Only .mp4 films; .mkv films carry their own keyframe index. Why:
[SEEKING.md → Subtitles slip](docs/arr-servers/technical/SEEKING.md#subtitles-slip-010-s-after-a-seek-in-mp4-films-remux).

**Automatic:** Jellyfin's **Keyframe Extractor** task runs every day at 04:00
(max 3 h). It only reads the videos and writes the list to `jellyfin.db`
(table `KeyframeData`); no media file changes, seeding is unaffected.

**Required setting:** Dashboard → Playback → Transcoding → "Allow on-demand
keyframe extraction for extensions" must list **`mkv,mp4`**
(`encoding.xml` → `AllowOnDemandMetadataBasedKeyframeExtractionForExtensions`).
With only `mkv`, Jellyfin ignores the stored lists for .mp4 films. Set
2026-12-16; check it after a Jellyfin update or a settings restore.

**On import:** Radarr and Sonarr run
[`scripts/keyframes-on-import.sh`](scripts/keyframes-on-import.sh) on every
import and upgrade (Settings → Connect → "Keyframes on import"). It asks
Jellyfin once a minute until it lists the new file's exact path, then starts
the task, so a new film has its list a few minutes after it lands. Installed
copies and the Jellyfin key (`jellyfin.key`, Jellyfin API key
"keyframes-on-import") are in `appdata/{radarr,sonarr}/scripts/`; after
changing the repo script, copy it there again. Log:
`appdata/{radarr,sonarr}/scripts/keyframes-on-import.log` ("done" per file;
"GAVE UP" means the 04:00 run will do it).

**By hand** (after adding many films, or right after dubbing a new .mp4):
Dashboard → Scheduled Tasks → Library → **Keyframe Extractor** → ▶.
The first full run took about 50 minutes.

**Check one film:** start the film's stream and look at its `main.m3u8`:
pieces of exactly `6.000000` s mean no list; uneven lengths mean the list is used.

## 2. Player add-ons: Vocabox and the report button

Two scripts add buttons to Jellyfin's web player (and so to the phone apps,
whose player is that page). The linuxserver image runs
`appdata/jellyfin/custom-cont-init.d/*` as root on **every container start**,
because each Jellyfin update brings a fresh `index.html` without them.

| Script | Adds | Source in the repo |
|---|---|---|
| `40-external-audio-fix.sh` | fixes for films with a `.vie.mka` dub: original audio silent, switch back to the dub kept Korean, renames the patched files (chunk `xa1`, page links `xa3`) so phones stop using stored copies | `services/jellyfin/custom-cont-init.d/` |
| `45-dub-remux-from-start.sh` | wraps ffmpeg: a dub stream (HLS with a `.vie.mka`) always copies the film from 0:00, dropping `-ss`. Started mid-film, ffmpeg's segment numbers drift from Jellyfin's keyframe playlist (54 s by the end), so after a seek the iPhone showed subtitles against the wrong scene and Chrome shifted the voice up to 11 s. A copy of the whole film takes ~3 s | `services/jellyfin/custom-cont-init.d/`; `ffmpeg.real` is the real binary |
| `50-vocabox.sh` | Vocabox button next to CC (tap words in subtitles) | lives only in `appdata/` |
| `60-sub-report.sh` | "Báo phụ đề sai" flag button | `services/sub-report/jellyfin-init.sh` |

`40-` and `45-` run from `appdata/jellyfin/custom-cont-init.d/`; the repo copies in `services/jellyfin/custom-cont-init.d/` must match them (`jellyfin-ops.py startup` checks it). CI (`.github/workflows/jellyfin-patches.yml`) tests the repo copies in the image the NAS runs and in `:latest`, on every change and weekly: the player patch finds Jellyfin's code, a second run changes nothing, the bundles still parse, and on a test film with uneven keyframes the pieces after a dub seek start where Jellyfin's playlist says (unwrapped ffmpeg is off by 13-16 s). Run it by hand before pulling a new image: `tests/jellyfin-patches/run.sh <image>` (about 30 s, throwaway containers).

**Button missing after an update:** restart Jellyfin, which re-runs them.

The bugs were in the web player only. The Android app's Integrated player
plays dubbed films correctly without any patch (tested 2026-12-16).

A phone that still behaves oddly after a fix runs its stored copy of the
player: swipe the app away and reopen it. To see what a phone loads, add
`appdata/jellyfin/logging.json` with the override
`"Microsoft.AspNetCore.Hosting.Diagnostics": "Information"`, restart Jellyfin,
read `log/log_*.log`, then delete the file again.

Check after a start: `docker logs jellyfin 2>&1 | grep -E '^\[(external-audio-fix|vocabox|sub-report)\]'`.
The log also shows a warning that the scripts are not owned by root; it is only
a warning, they still run.

```bash
docker restart jellyfin
docker logs jellyfin 2>&1 | grep -E '\[vocabox\]|sub-report'      # "added to index.html"
docker exec jellyfin grep -c -e data-vocabox /usr/share/jellyfin/web/index.html   # 1
```

**New Vocabox version:** nothing to do in Jellyfin; the page loads
`https://vocabox-web.onrender.com/jellyfin.js` fresh every hour. The YouTube
relay (for the Vocabox Watch page) runs from the vocabox repo:

```bash
git -C /mnt/ssd/vocabox pull && docker restart vocabox-relay
```

It is reached from the internet only through Tailscale Funnel on port 8443
(`tailscale funnel --bg --https=8443 http://127.0.0.1:8765`).

**Changed the report button:** copy `services/sub-report/jellyfin-init.sh` over
`appdata/jellyfin/custom-cont-init.d/60-sub-report.sh`, then
`docker compose up -d --force-recreate jellyfin` (the script only adds the tag
when it is absent, so a plain restart keeps the old one).

**Undo either:** delete the script, then recreate the jellyfin container.

## 3. Dual EN-VI subtitles

**Automatic:** after each subtitle download Bazarr runs
`/config/scripts/bazarr-postprocess.sh` (AI-translates if needed, then
`merge-subs.py`). When both English and Vietnamese exist, it writes a third
file `<video>.Dual EN-VI.eng.ass` (top/bottom) or `.srt` (stacked). Originals are
never changed. Setup: [Bazarr guide](docs/user-guide/bazarr.md#dual-language-subtitles-post-processing).

**By hand** for one film, e.g. after replacing or retiming its Vietnamese file:

```bash
python3 scripts/merge-subs.py "<video folder>/<video>.en.srt" en \
  --primary en --secondary vi --layout topbottom
```

Check the reported `top=` cue count matches the `.vi.srt`, not an `.AI.vi.srt`.

**Deploying a script change:** Bazarr runs its own copies in
`appdata/bazarr/scripts/`, not the repo's. After editing `scripts/merge-subs.py`,
`ai-translate-sub.py` or `bazarr-postprocess.sh`, copy them there. Compare:
`diff -q scripts/merge-subs.py appdata/bazarr/scripts/merge-subs.py`.
(On 2026-12-16 Bazarr's `merge-subs.py` was the 2026-08-12 copy, without the
2026-09-27 fix that prefers a human `.vi.srt` over `.AI.vi.srt`.)

## 4. Subtitle reports

Viewers flag wrong subtitles with the button from section 2; reports go to the
`sub-report` service (list: http://localhost:8098/). Skill:
**`/fix-subtitle-reports`**. By hand:

```bash
python3 scripts/subtitle-reports.py list                 # new reports
python3 scripts/subtitle-reports.py check                # measure each against its video
python3 scripts/subtitle-reports.py fix <ID>             # retime, prove, back up, install, close
python3 scripts/subtitle-reports.py resolve <ID> fixed|rejected
```

Verdicts: `in-sync` (timing is fine: look at the translation, or section 1),
`fixable`, `uncertain`, `mismatch` (wrong film or cut), `no-reference`.

## 5. Out-of-sync subtitle, no report

Skill: **`/retime-subtitles`**. It measures against the video's own English track
(`scripts/subtitle-drift.py`), retimes stepped files (`scripts/retime-sub.py`),
backs up to `/mnt/hdd/manual-backups/` and regenerates the Dual track.

Before retiming: if the subtitle is right when the film plays from the start
but wrong after a seek, the file is fine; see section 1.

When the video has no text track to compare against, compare the subtitle's
times with speech in the film's centre channel (done for Architecture 101 on
2026-12-16: within 0.1–0.3 s in every 10-minute block).

## 6. Vietnamese voice-over (Tellio)

A Vietnamese AI voice track (thuyết minh) read from the film's Vietnamese
subtitle in Tellio's `basic` voice. It is a separate `<video name>.vie.mka`
next to the video; Jellyfin shows it as an extra audio track, "Vietnamese AI
Voice-over - External". The film file is never changed, so seeding is safe and
no disk space is doubled. Repo: `/mnt/ssd/tellio` (its README, "Film
voice-over").

**Before you start**

| Need | Check |
|---|---|
| A correct Vietnamese subtitle: the voice is timed from it | section 5 (`/retime-subtitles`); a late subtitle makes a late voice |
| The GPU PC on and reachable: voicing runs there over ssh | `ssh -o BatchMode=yes <ssh in tellio/config/gpu.json> true` (Tailscale address; the PC must be awake) |
| The film in Jellyfin with its keyframe list | `/jellyfin-ops-tools` → keyframes (automatic since 2026-12-16, section 1) |

**Steps**

```bash
cd /mnt/ssd/tellio
.venv/bin/python src/dub.py "Architecture 101" --no-gpu               # 1. check: video, subtitle, sound track it picked
.venv/bin/python src/dub.py "Architecture 101" --scene 5:00-8:00      # 2. test clip: films/<film>/out/scene.mp4
.venv/bin/python src/dub.py "Architecture 101"                        # 3. whole film, ~5 min after voicing
.venv/bin/python src/dub.py "Avengers - Infinity War" --audio 1       #    mix under another sound track
.venv/bin/python src/dub.py "<film>" --srt /path/to/other.vi.srt      #    use another subtitle
```

4. In Jellyfin: the film's ⋯ → **Refresh metadata** (or wait for the library
   scan) to see the track.
5. Play it on a phone: AI voice, switch to the original and back, seek once.
   The subtitles should stay in sync and both tracks should have sound.
6. Optional: **unmonitor the film in Radarr**, so an upgrade does not leave the
   dub behind (section 15).

**What `dub.py` does** (steps already done are skipped, so a re-run after a
failure continues where it stopped):

| Step | Output in `films/<film>/` | Runs on |
|---|---|---|
| 1. pick the video, subtitle and sound track | `film.json` | NAS |
| 2. one line per subtitle with its time slot | `script.json` | NAS |
| 3. voice each line in `basic` | `segments/` | GPU PC (ssh) |
| 4. place each line at its subtitle's time, sped up when it does not fit (over 1.5×: voiced once more) | `out/voice.wav`, `report.json` | NAS |
| 5. mix: the original dialogue (5.1 centre channel) turned down 12 dB under the voice, music and effects kept; write the track with a seek point every 0.1 s | `<video>.vie.mka` next to the video | NAS |

**Settings** (`tellio/config/dub.json`): `voice` `basic`; `speed_cap` 1.5 (fastest a
line may play); `retakes` 1; `duck_db` 12 (how far the original dialogue goes down under the
voice; higher = clearer voice); `duck_mode` `centre` (a 5.1 film: only the centre
channel, where the actors' voices are, goes down, music and effects stay at full
volume; a stereo film, or `all`: the whole film goes down); `voice_gain_db` 0; `track_title`,
`track_language` `vie`; `bitrate` 160k. `config/gpu.json`: the GPU PC's ssh
address, folder and python.

**Players** (tested 2026-12-16): the web player (iPhone app, browsers, Android
"Web player") needs the patches in section 2; the Android Integrated player
works as is. After a Jellyfin patch changes, an iPhone keeps the old player
until the app is swiped away and reopened.

**Problems**

| Symptom | Cause | Fix |
|---|---|---|
| `ssh` error at step 3 | GPU PC off, asleep or not on Tailscale | wake it, check `tailscale status`, run again (it continues) |
| Voice runs late in fast dialogue | lines needed more than 1.5× | `report.json` counts lines per speed; raise `speed_cap` a little, or accept |
| Original voices too loud under the AI voice | `duck_db` too low | raise it (e.g. 14) and run again: only the mix is redone |
| Subtitles late after a seek, AI voice on | a dub made before 2026-12-16 has seek points every ~5 s | run `dub.py` again: voicing is skipped, the mix is rebuilt with 0.1 s seek points |
| Original audio silent, or switching back gives the original | player patch missing (after a Jellyfin update) | `/jellyfin-ops-tools` → startup; section 2 |
| Track not in Jellyfin | no rescan yet, or the dub's name does not match the video's | Refresh metadata; the name must be `<video name>.vie.mka` |
| Dub gone after an upgrade | Radarr replaced the video; the old dub kept the old name | dub again (never rename the old dub: the new release may be cut differently); section 15 |
| Silent stretch in the AI voice | no Vietnamese lines there (e.g. Architecture 101, 80:24–82:00) | expected |

**Remove a dub:** delete the `.vie.mka`, then refresh the film. Work files in
`films/<film>/` can be deleted too; they are only needed to re-mix without
voicing again.

**Dubbed so far:** Architecture 101 (2012), God of Gamblers II (1990, 2026-12-16:
1,508 lines, 1 capped, about 8 min in all), Thunderbolts* (2025, 2026-12-17: 1,706 lines,
1 capped, about 10 min). Infernal Affairs (2002) has work
files only (test). List them: `find /mnt/hdd/film-data/media -name '*.vie.mka'`.
The film backup leg keeps the `.vie.mka` files (section 13).

## 7. Other routine jobs

| Job | Skill | Notes |
|---|---|---|
| Find / download a film ≤ 6 GB, ≥ 1080p | `/search-film` | `scripts/radarr-search.py` |
| Start and health-check the stack after a reboot | `/start-media-stack` | Tailscale, GPU transcoding |
| A film downloaded but is not in Jellyfin | | [Jellyfin guide](docs/user-guide/jellyfin.md#a-film-downloaded-but-isnt-here) |
| Slow seeking on 4K, transcoding | | [SEEKING.md](docs/arr-servers/technical/SEEKING.md), [TRANSCODING.md](docs/arr-servers/technical/TRANSCODING.md) |
| Something broke | | write it up in [incidents/](docs/arr-servers/incidents/README.md) |

## 8. Updating the stack

```bash
docker compose pull && docker compose up -d
docker compose run --rm recyclarr sync          # re-apply quality profiles (section 11)
```

After a **Jellyfin** update, check the player add-ons came back (section 2):
the init scripts re-add them on start. Scheduled-task triggers (the 04:00
keyframe run) and `encoding.xml` live in `appdata/` and survive updates.

Recreating a container also clears any `docker update` change made to it by
hand (for example the memory settings tried and reverted on 2026-12-15; the
running containers still carry a harmless "unlimited" 1 TB value until then).

## 9. AI Vietnamese subtitles

For a title with no human Vietnamese subtitle, add the tag **`ai-subtitle`** to
it in Radarr or Sonarr. When Bazarr next downloads its English subtitle, the
post-processing hook translates it with the local Ollama model to
`<video>.AI.vi.srt` and builds the Dual track (section 3). Details and VRAM
limits: [LLM-SUBTITLES.md](docs/arr-servers/LLM-SUBTITLES.md).

- Do not retime or rewrap `*.AI.vi.srt` by hand: they feed text-to-speech for
  vn-dubbing and are already timed from the English track.
- The Tellio voice-over (section 6) reads a **human** `.vi.srt` by default; pass
  `--srt <file>.AI.vi.srt` to dub from the AI one.

## 10. Disk space, seeding and hardlinks

- Radarr imports with **hardlinks**: a film still seeding is one file with two
  names (`/data/torrents/…` and `/data/media/…`). Check: `stat -c %h <file>`
  (2 = still shared).
- qBittorrent stops at **ratio 2 or 14 days**; Radarr then removes the torrent
  **and its files**, leaving only the library copy. Removing a torrent by hand
  *without* its files leaves a second copy on disk.
- **Never edit a shared file in place** (it changes the seed too). Write a new
  file and rename it over the library name, which leaves the seed untouched but
  doubles the space until seeding ends. Adding files next to the film (subtitles,
  `.vie.mka`) is always safe.
- Free space: `df -h /mnt/hdd`. Beszel (section 12) alerts on the HDD.
- **System disk** (`/`, 98 GB, shown as "Disk" in Beszel): holds Docker's
  images, containers and volumes, not films. Find the user with
  `docker system df` and `docker ps -a --size`. A container's own size should
  stay small: files written inside a container (not in a mounted folder) stay
  until it is recreated; 2026-12-16 test files inside jellyfin's `/tmp` took
  11 GB. Unused images and build cache: `docker image prune -a` and
  `docker builder prune`; list unattached volumes (`docker volume ls -f
  dangling=true`) and check them before removing: they may hold app data.

## 11. Indexers and quality profiles

| Problem | Fix |
|---|---|
| Indexer behind Cloudflare | route it through FlareSolverr: [Prowlarr guide](docs/user-guide/prowlarr.md#flaresolverr-cloudflare-protected-indexers) |
| Indexer results tagged "Other", never reach Radarr/Sonarr | `scripts/remap-indexer-multicat.sh <definition> …` ([why](docs/arr-servers/technical/indexer-category-remap.md)) |
| Quality profiles drifted or new release groups | `docker compose run --rm recyclarr sync` |
| Automatic pick is bad | [Radarr: Interactive Search, reject a release](docs/user-guide/radarr.md#when-automatic-picks-are-bad--interactive-search) |

## 12. Health, GPU and transcoding

- **Dashboard:** Beszel at http://localhost:8091 (host, containers, disks; alerts).
  [MONITORING.md](docs/arr-servers/technical/MONITORING.md) has a by-hand health check.
- **Live transcode view:** `scripts/gpu-watch.sh`: which GPU engines work, each
  session's play method and why it transcodes.
- **GPU transcoding stopped** (stutters, high CPU): Jellyfin must use Intel QSV,
  not NVENC: `scripts/switch-jellyfin-qsv.py appdata/jellyfin/encoding.xml --dry-run`.
  Past outages: [incidents](docs/arr-servers/incidents/README.md).
- **The Windows PC's network at 10 Mbps:** `scripts/net/Fix-Ethernet.ps1`, run on
  Windows ([README](scripts/net/README.md)).
- **Remote viewers:** Tailscale; after a reboot see
  [REMOTE-ACCESS.md](docs/arr-servers/REMOTE-ACCESS.md#after-a-reboot).

## 13. Backups

```bash
scripts/backup/backup-status.sh      # every leg: last run, freshness, snapshots
```

Legs (systemd timers, UTC): SSD offsite ~03:38, photos (cloud) offsite 04:30,
film offsite 05:30. The **film leg runs only after the photos leg succeeds**, so
one failure stops both.

**The film leg backs up only what cannot be downloaded again** (since
2026-12-16): subtitles, `.vie.mka` dubs, `.nfo` and artwork, about 1.4 GB.
Videos and `torrents/` are excluded (`scripts/backup/excludes-film.txt`):
the library (films 2.2 TB + TV 2.6 TB) does not fit, and the leg had skipped
every run from 2026-09-01 at its Drive cap. Radarr and Sonarr can fetch any
video again; their lists are in the SSD leg. The cap is 3.6 TiB while the old
video snapshots (3.52 TiB, last 2026-08-31) are still on Drive. A skip shows in
`cat .backup-state/offsite-film.state`.

The SSD legs exclude live SQLite side files (`*.db-wal`, `*.db-shm`): they vanish
mid-snapshot and made a good run report "fail". The hourly dumps in
`appdata-dumps/current/` are the restore source for those apps. When Google Drive is full or the plan lapses, uploads
fail with 405 errors: check with `rclone about <remote>:` (December 2026: the
plan lapsed and all offsite legs failed for 12 days). Details:
[backup docs](docs/back-up-services/README.md).

## 14. Jellyfin accounts

The server has one admin account and one account per viewer (no shared logins,
so each viewer keeps their own progress and subtitle settings).

- **Add a viewer:** Dashboard → Users → **+**, set a password, choose the
  libraries. For viewing from outside the home they also need Tailscale access
  ([REMOTE-ACCESS.md](docs/arr-servers/REMOTE-ACCESS.md)).
- **Viewer forgot the password:** Dashboard → Users → the user → **Password** →
  set a new one.
- **Admin password forgotten:** on the login page, **Forgot password** from a
  device on the home network. Jellyfin writes a PIN file into its config folder
  (`appdata/jellyfin/`); read the PIN there and enter it.
- **Disable rather than delete** someone who leaves (the user's **Profile** →
  "Disable this user"): their watch history stays.
- Subtitle defaults are per user: profile → Settings → Subtitles → **Always Play**,
  Vietnamese ([Jellyfin guide](docs/user-guide/jellyfin.md#turn-them-on-by-default)).

## 15. When Radarr upgrades a film

391 of 448 films use the **HD Bluray + WEB** profile, which allows upgrades (a
release with a higher custom-format score replaces the file). What happens then,
with the current Radarr settings (checked 2026-12-16):

| Thing | What happens | What to do |
|---|---|---|
| Old video | **Deleted for good** (no recycle bin set) | nothing |
| New video | Keeps the release's own name (`renameMovies` is off), so its name differs from the old one | nothing |
| `.vi.srt`, `.en.srt`, Dual track | Left on disk with the **old** name: Jellyfin no longer shows them (names must match the video) | Bazarr downloads new ones for the new file; delete the old ones |
| `.vie.mka` dub | Same: left behind with the old name, no longer shown | Dub again (section 6): the new release may be cut or timed differently, so never rename the old dub onto it. Then delete the old `.vie.mka` |
| Keyframe list | Needed for the new file | Automatic: "Keyframes on import" runs on upgrades too (section 1). Not if the new file has exactly the old name: the task skips a video that already has a list, so the old list may stay. Check with "Check one film" in section 1 (rare: release names include the quality) |

Find files left behind by an upgrade (a subtitle or dub whose video is gone):

```bash
python3 - /mnt/hdd/film-data/media/movies <<'EOF'
import os, sys
root = sys.argv[1]
for d in sorted(os.listdir(root)):
    p = os.path.join(root, d)
    if not os.path.isdir(p):
        continue
    files = os.listdir(p)
    stems = [f.rsplit(".", 1)[0] for f in files if f.lower().endswith((".mkv", ".mp4", ".avi", ".m4v"))]
    for f in files:   # a subtitle or dub belongs to a video when its name starts with the video's name
        if f.lower().endswith((".srt", ".ass", ".mka")) and not any(f.startswith(s + ".") for s in stems):
            print("orphan:", d + "/" + f)
EOF
```

(2026-12-16: 7 orphans, e.g. in The Equalizer 3 and Captain America: Civil War.)

To stop upgrades for a dubbed film, unmonitor it in Radarr (the film stays;
Radarr just stops looking for better releases).
