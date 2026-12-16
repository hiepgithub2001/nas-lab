# Film servers — operations

The jobs that come back: what to run, where it lives, how to check it worked.
Jellyfin is at http://localhost:8096, the library at `/mnt/hdd/film-data/media`
(`/data/media` inside the containers). Logins: [CREDENTIALS](docs/CREDENTIALS.md).

| Job | When | Section |
|---|---|---|
| Keyframe lists | subtitles slip after a seek in an .mp4 film | [1](#1-keyframe-lists-for-mp4-films) |
| Vocabox in the player | button gone after a Jellyfin update; new Vocabox version | [2](#2-player-add-ons-vocabox-and-the-report-button) |
| Dual EN-VI subtitles | a film has no "Dual EN-VI" track | [3](#3-dual-en-vi-subtitles) |
| Subtitle reports | viewers flagged a wrong subtitle | [4](#4-subtitle-reports) |
| Out-of-sync subtitle | a subtitle is late, early or drifts | [5](#5-out-of-sync-subtitle-no-report) |
| Vietnamese voice-over | dub a film | [6](#6-vietnamese-voice-over-tellio) |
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

---

## 1. Keyframe lists for .mp4 films

**Symptom:** with the Vietnamese voice-over on (an external audio file, so
Jellyfin remuxes), subtitles slip 0–10 s after a seek, resume or track switch.
Only .mp4 films; .mkv films carry their own keyframe index. Why:
[SEEKING.md → Subtitles slip](docs/arr-servers/technical/SEEKING.md#subtitles-slip-010-s-after-a-seek-in-mp4-films-remux).

**Automatic:** Jellyfin's **Keyframe Extractor** task runs every day at 04:00
(max 3 h). It only reads the videos and writes the list to `jellyfin.db`
(table `KeyframeData`); no media file changes, seeding is unaffected.

**By hand** (after adding many films, or right after dubbing a new .mp4):
Dashboard → Scheduled Tasks → Library → **Keyframe Extractor** → ▶.
The first full run took over an hour.

**Check one film:** start the film's stream and look at its `main.m3u8`:
pieces of exactly `6.000000` s mean no list; uneven lengths mean the list is used.

## 2. Player add-ons: Vocabox and the report button

Two scripts add buttons to Jellyfin's web player (and so to the phone apps,
whose player is that page). The linuxserver image runs
`appdata/jellyfin/custom-cont-init.d/*` as root on **every container start**,
because each Jellyfin update brings a fresh `index.html` without them.

| Script | Adds | Source in the repo |
|---|---|---|
| `50-vocabox.sh` | Vocabox button next to CC (tap words in subtitles) | lives only in `appdata/` |
| `60-sub-report.sh` | "Báo phụ đề sai" flag button | `services/sub-report/jellyfin-init.sh` |

**Button missing after an update:** restart Jellyfin, which re-runs both.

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

Repo: `/mnt/ssd/tellio` (voicing runs on the GPU PC over ssh; see its README,
"Film voice-over"). Voice `basic`, timing from the film's Vietnamese `.srt`.

```bash
cd /mnt/ssd/tellio
.venv/bin/python src/dub.py "Architecture 101" --scene 5:00-8:00   # test clip: films/<film>/out/scene.mp4
.venv/bin/python src/dub.py "Architecture 101"                     # whole film, ~5 min
.venv/bin/python src/dub.py "Avengers - Infinity War" --audio 1    # mix under another sound track
```

- **Output:** `<video name>.vie.mka` next to the video, shown in Jellyfin as
  "Vietnamese AI Voice-over - External". The film file is never changed, so
  seeding films are safe. Work files and `report.json` (lines per speed) go to
  `/mnt/ssd/tellio/films/<film>/`.
- **Settings:** `config/dub.json` (film turned down 12 dB under the voice,
  speed cap 1.5×, one retake).
- **Afterwards:** refresh the film in Jellyfin (⋯ → Refresh metadata) to see the
  track. For an .mp4 film, run the keyframe task (section 1) or wait for 04:00.
- **Remove a dub:** delete the `.vie.mka`, refresh the film.
- Check the subtitle first (section 5): the dub is timed from it.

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
one failure stops both. It also **skips itself when its Drive folder passes
3.5 TiB** (the rest of the 5 TiB is kept for the other legs): it has skipped
since 2026-09-01 (last film snapshot 2026-08-31), because the library (films
2.2 TB + TV 2.6 TB) no longer fits. Open decision: back up only subtitles, dubs
and metadata (~1.4 GB, videos can be downloaded again) or buy more space.
The skip shows in the leg's state file: `cat .backup-state/offsite-film.state`. When Google Drive is full or the plan lapses, uploads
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
| Keyframe list (.mp4) | Needed for the new file | The 04:00 run, or run the task by hand (section 1) |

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
