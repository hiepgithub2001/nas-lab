# nas-lab

Self-hosted media automation stack on bare metal + Docker (WSL2), based on
[TRaSH Guides](https://trash-guides.info/).

## → Start here: [QUICKSTART.md](docs/arr-servers/QUICKSTART.md)

**Running it day to day: [OPS.md](OPS.md).** Everything that runs on its own
(containers, timers, Jellyfin tasks, Radarr/Sonarr/Bazarr hooks, Jellyfin
start-up patches), and each routine job: what to run, where it lives, how to
check it worked.

Bringing it back after a **reboot**, or setting up from a **fresh clone** — both are
there. The rest of this README is the detailed reference behind those steps.

| Doc | For |
|---|---|
| [OPS](OPS.md) | **Operations runbook**: what runs automatically, and every routine job |
| [Quickstart](docs/arr-servers/QUICKSTART.md) | Get it running: after a reboot, or from scratch |
| [User Guide](docs/user-guide/) | Daily use — one page per service (Radarr, Sonarr, qBittorrent, Prowlarr, Bazarr, Jellyfin) |
| [Remote Access](docs/arr-servers/REMOTE-ACCESS.md) | Watching away from home via Tailscale |
| [Storage standard](docs/STORAGE.md) | **What may live on the small system disk** and where everything else goes on `/mnt/ssd` |
| [Personal cloud](docs/cloud-services/README.md) | Immich (photos) and Nextcloud (files) — storage layout, Postgres backups, Tailscale HTTPS |
| [Transcoding](docs/arr-servers/technical/TRANSCODING.md) | GPU transcode/encode/decode, Direct Play vs transcode |
| [FFmpeg](docs/arr-servers/technical/FFMPEG.md) | The engine underneath: reading its commands, logs, exit codes, and testing it directly |
| [GPU passthrough](docs/arr-servers/technical/GPU-WSL-PASSTHROUGH.md) | How the GPU reaches Jellyfin across Windows → WSL → container, and the two ways it breaks |
| [Architecture](docs/arr-servers/technical/ARCHITECTURE.md) | How the parts fit together internally |
| [Monitoring](docs/arr-servers/technical/MONITORING.md) | Health and alerting — Beszel, log rotation |
| [LLM subtitles](docs/arr-servers/LLM-SUBTITLES.md) | Ollama + Qwen for English → Vietnamese subtitle translation |
| [Incidents](docs/arr-servers/incidents/) | Postmortems and known issues — what broke, why, and what prevents it recurring |
| `docs/CREDENTIALS.md` | Logins and API keys |

### Immich admin

| Email | Password |
|---|---|
| `admin@immich.local` | `admin123` |

Forgotten or changed? Reset it on the NAS with
`docker exec -it immich-server immich-admin reset-admin-password`.

## How it fits together

1. **Prowlarr** searches indexers/trackers for releases and knows where to find them.
2. **Radarr** (movies) / **Sonarr** (TV) decide what to grab — track your wishlist,
   pick the best release per your quality profile, and send it to the download client.
3. **qBittorrent** downloads the actual files via BitTorrent into `/data/torrents`.
4. Radarr/Sonarr detect the finished download and **hardlink** it into
   `/data/media/movies` or `/data/media/tv` (renamed) — no duplicate disk usage,
   qBittorrent keeps seeding the original file.
5. **Bazarr** notices the new file, fetches matching subtitles, and writes `.srt`
   files alongside it.
6. **Jellyfin** serves the organized `/data/media` library for playback.
7. On every import, Radarr/Sonarr also start a job that builds the film's
   **keyframe list** in Jellyfin as soon as Jellyfin lists it, so seeking keeps
   subtitles in sync ([OPS §1](OPS.md#1-keyframe-lists-for-mp4-films)).
8. Optionally, **Tellio** adds a Vietnamese AI voice-over as a separate
   `.vie.mka` file next to the film; Jellyfin's web player is patched at start
   to switch between it and the original correctly
   ([OPS §2, §6](OPS.md#6-vietnamese-voice-over-tellio)).

## Three stacks, two machines

Since 2026-08-10 this repo drives two hosts from one checkout, which lives on the
NAS at `/mnt/ssd/nas-lab` (reachable from the PC at `/mnt/nas-ssd/nas-lab` over
NFS). Edit it in one place; all stacks read the same files.

| | `docker-compose.yml` | `docker-compose.cloud.yml` | `docker-compose.gpu.yml` |
|---|---|---|---|
| Project name | `nas-lab` | `nas-cloud` | `nas-lab` |
| Runs on | **NAS** (`ubuntu-2404`) | **NAS** (`ubuntu-2404`) | **PC** (WSL, RTX 4080 Super) |
| Services | jellyfin, radarr, sonarr, prowlarr, bazarr, qbittorrent, recyclarr, beszel | immich, nextcloud | ollama, open-webui, vn-dub-\* |
| Power state | always on | always on | on only when needed |
| Restart policy | `unless-stopped` | `unless-stopped` | **`"no"` — manual** |

The two NAS stacks share a host but not a project, so restarting the media stack
never touches the photo library. That separation depends on the explicit `name:`
in each file — Compose otherwise names the project after the directory, both
would answer to `nas-lab`, and either stack's `--remove-orphans` would delete the
other's containers. See [Personal cloud](docs/cloud-services/README.md).

The GPU services are the only ones that need CUDA: `qwen3:8b` runs at 101 tok/s on
the 4080 versus roughly 5-10 tok/s on CPU, and VoxCPM2 will not start without it.
They are set `restart: "no"` deliberately, so a Docker or WSL restart does **not**
bring them back — the GPU is a shared, contended resource and they should only be
holding VRAM when you are actually using them.

### Starting the GPU services

Always run these from the shared checkout, never from a local copy:

```bash
cd /mnt/nas-ssd/nas-lab            # on the PC; the NFS-mounted repo
```

**Everything — ollama + vn-dub together.** This is the one you usually want:

```bash
docker compose -f docker-compose.gpu.yml --profile vn-dubbing up -d
```

Starts all five: `ollama`, `open-webui`, `vn-dub-scheduler`, `vn-dub-worker`,
`beszel-agent`. The `--profile` flag *adds* the dubbing services to the default set
rather than selecting only them — so this is the whole GPU stack, not just dubbing.

**LLM only** — subtitle translation and the chat UI, no dubbing:

```bash
docker compose -f docker-compose.gpu.yml up -d ollama open-webui
```

**Dubbing only**, when Ollama is already running:

```bash
docker compose -f docker-compose.gpu.yml --profile vn-dubbing up -d vn-dub-scheduler vn-dub-worker
```

Confirm what came up, and that the GPU is being shared sensibly:

```bash
docker ps --format '{{.Names}}\t{{.Status}}'
nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader
```

### Stopping them

```bash
docker stop ollama open-webui vn-dub-scheduler vn-dub-worker
```

`stop` rather than `down`: `down` also removes the compose network, and the
containers carry no state outside their `appdata` volumes, so stopping is enough.
Check the GPU actually came back with `nvidia-smi` — idle should be ~2.7 GB, all of
it Windows.

### Checking what is running

```bash
docker ps --format '{{.Names}}\t{{.Status}}'
nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader
```

> **The vn-dub services are not wired for cross-host operation yet.** They mount a
> media root and call Radarr/Jellyfin by compose service name, both of which assumed
> everything ran on one box. See the header of `docker-compose.gpu.yml` for what
> still needs pointing at the NAS.

## Folder structure

Everything lives under one root so hardlinks work across containers. That single
root is the whole point: hardlinks cannot cross a filesystem boundary, so mounting
`media/` and `torrents/` separately would silently turn every import into a full
copy and double the disk used. The *arr apps and qBittorrent therefore get all of
`/data`; Jellyfin only needs `media/`.

```
/mnt/hdd/film-data        → mounted as /data in each container (NAS)
├── media/                → the organized library (Jellyfin reads this)
│   ├── movies/           → Radarr root folder
│   └── tv/               → Sonarr root folder
└── torrents/             → qBittorrent's completed save path
    ├── incomplete/       → in-progress downloads (temp path)
    ├── movies/           → intended save path for Radarr's category
    └── tv/               → intended save path for Sonarr's category
```

> **Current deviation:** qBittorrent's `radarr` and `tv-sonarr` categories have no
> per-category save path set, so completed downloads land directly in
> `/data/torrents/` rather than the `movies/`/`tv/` subfolders. Hardlinking and
> importing still work (same filesystem either way), but the split TRaSH recommends
> isn't in effect. To align: in qBittorrent **Options → Downloads → Categories**,
> set the `radarr` category's save path to `/data/torrents/movies` and `tv-sonarr`
> to `/data/torrents/tv`.

## Setup

Prerequisites, `.env`, folder creation and `docker compose up -d` are in the
[Quickstart](docs/arr-servers/QUICKSTART.md#b-from-a-fresh-clone). What follows is the per-app
configuration in detail — do it in this order, since each step depends on the last.

### Where each service runs, and how to reach it

`localhost` is no longer the answer for most of these. Since 2026-08-10 the *arr
apps live on the **NAS**, so `localhost` on the PC reaches nothing — substitute the
NAS address. The ports are unchanged, so it is purely a hostname swap.

**On the NAS** (`ubuntu-2404`, always on) — LAN `192.168.31.7`, tailnet `ubuntu-2404`:

| Service | LAN | Purpose |
|---|---|---|
| Prowlarr | http://192.168.31.7:9696 | Indexer manager |
| Radarr | http://192.168.31.7:7878 | Movie automation |
| Sonarr | http://192.168.31.7:8989 | TV automation |
| Bazarr | http://192.168.31.7:6767 | Subtitle automation |
| qBittorrent | http://192.168.31.7:8080 | Download client |
| FlareSolverr | http://192.168.31.7:8191 | Cloudflare-challenge solver for indexers |
| Jellyfin | http://192.168.31.7:8096 | Media playback |
| Beszel | http://192.168.31.7:8091 | Host + container health ([Monitoring](docs/arr-servers/technical/MONITORING.md)) |
| Recyclarr | CLI only | Syncs TRaSH quality profiles / custom formats |

**On the PC** (WSL + RTX 4080 Super, started by hand) — `localhost` still works here:

| Service | Local | Purpose |
|---|---|---|
| Ollama | http://localhost:11434 | Local LLM for subtitle translation ([LLM subtitles](docs/arr-servers/LLM-SUBTITLES.md)) |
| Open WebUI | http://localhost:3000 | Chat UI for the Ollama server |

> **Prefer the tailnet name over the IP.** `http://ubuntu-2404:8096` resolves via
> Tailscale MagicDNS and works both at home and away, where `192.168.31.7` only
> works on the LAN and can change if the DHCP lease does. Same for the PC:
> `100.69.57.57` reaches Ollama from any tailnet device, which matters because WSL
> runs `networkingMode=NAT` and no longer has a LAN address of its own.

Everything below says `localhost:<port>` for brevity. On the NAS services, read that
as `192.168.31.7:<port>` or `ubuntu-2404:<port>`.

### 1. Configure qBittorrent

1. Open http://localhost:8080.
2. Get the temporary admin password from the logs:
   ```
   docker logs qbittorrent | grep -A2 "temporary password"
   ```
3. Log in with username `admin` and the temporary password.
4. Go to the gear/wrench icon → **Options → WebUI**, set a permanent username/password
   under **Authentication**, then **Save**. (The temp password resets on every
   container restart until you do this.)
5. Go to **Options → Downloads**:
   - **Default Save Path:** `/data/torrents`
   - Enable **"Keep incomplete torrents in"** → `/data/torrents/incomplete`
6. **Save**.
7. Recommended — improve peer discovery on weakly-seeded public releases. Under
   **Options → BitTorrent**, enable **"Automatically add these trackers to new
   downloads"** and paste a curated public-tracker list:
   ```
   curl -s https://raw.githubusercontent.com/ngosang/trackerslist/master/trackers_best.txt
   ```
   This only affects torrents added *after* the change, and does nothing for
   private trackers (which reject foreign announce URLs).

### 2. Configure Prowlarr (indexers)

1. Open http://localhost:9696.
2. (Optional) **Settings → General** → set up authentication.
3. **Indexers → Add Indexer** → add your trackers (public, e.g. 1337x/YTS, or private
   tracker accounts). Test + Save each one.
4. Some indexers (e.g. 1337x) sit behind Cloudflare's bot protection and reset the
   connection for non-browser clients. This stack already runs **FlareSolverr**
   (a headless-browser proxy) to solve that — see Troubleshooting below for how to
   wire it up per-indexer.

### 3. Connect Prowlarr → Radarr/Sonarr

Prowlarr needs to push its indexers into Radarr/Sonarr. This is app-to-app
communication over the Docker network, not through your browser — so it uses
container names (`radarr`, `sonarr`, `prowlarr`), not `localhost`.

Get each app's API key (find it in the container's `config.xml`, or in its
web UI under **Settings → General → Security**):

```
grep -o '<ApiKey>[^<]*</ApiKey>' appdata/radarr/config.xml
grep -o '<ApiKey>[^<]*</ApiKey>' appdata/sonarr/config.xml
```

In Prowlarr:

1. **Settings → Apps → + Add Application → Radarr**
   - **Prowlarr Server:** `http://prowlarr:9696`
   - **Radarr Server:** `http://radarr:7878`
   - **API Key:** (from Radarr's config.xml)
   - **Test**, then **Save**.
2. **+ Add Application → Sonarr**
   - **Prowlarr Server:** `http://prowlarr:9696`
   - **Sonarr Server:** `http://sonarr:8989`
   - **API Key:** (from Sonarr's config.xml)
   - **Test**, then **Save**.

Once saved, Prowlarr automatically syncs its indexers into both apps — no need to
add indexers separately in Radarr/Sonarr.

### 4. Configure Radarr/Sonarr

**Radarr** (http://localhost:7878):

1. **Settings → Media Management → Root Folders** → **Add Root Folder** →
   `/data/media/movies` → Save.
2. **Settings → Download Clients** → **+** → **qBittorrent**:
   - **Host:** `qbittorrent` (container name, not localhost)
   - **Port:** `8080`
   - **Username:** `admin`
   - **Password:** (see local `CREDENTIALS.md`, not committed to git)
   - **Test**, then **Save**.

**Sonarr** (http://localhost:8989): same two steps, but:
- Root folder: `/data/media/tv`
- Download client: same qBittorrent host/port/credentials as above

**Quality profiles / custom formats** are synced from TRaSH Guides via
**Recyclarr** rather than configured by hand:

1. Generate configs from the official templates (already done for this repo):
   ```
   docker compose run --rm recyclarr config create --template hd-bluray-web --template web-1080p
   ```
   This writes `appdata/recyclarr/configs/hd-bluray-web.yml` (Radarr) and
   `appdata/recyclarr/configs/web-1080p.yml` (Sonarr) — real trash_ids pulled
   live from TRaSH's repo, not hand-typed.
2. Edit each generated file's `base_url`/`api_key` to point at the container
   (e.g. `http://radarr:7878`) and the app's API key (from its `config.xml`).
3. Run the sync:
   ```
   docker compose run --rm recyclarr sync
   ```
   This creates the custom formats and a quality profile
   (**"HD Bluray + WEB"** for Radarr, **"WEB-1080p"** for Sonarr) in each app.
4. In each app's UI, confirm the new profile exists under **Settings → Profiles**,
   and select it as the default (**Settings → Media Management**) or per-item
   when adding a movie/show.

Re-run `docker compose run --rm recyclarr sync` any time to pick up upstream
TRaSH Guide changes.

### 5. Configure Bazarr (subtitles)

Bazarr watches the Radarr/Sonarr libraries and writes `.srt` files next to each video,
which Jellyfin then picks up on its own. Do this after step 4 — it reads its library
list from Radarr/Sonarr, so those must be working first.

Open http://localhost:6767.

1. **Settings → Languages**
   - Add the languages you want (e.g. Vietnamese, English).
   - Create a **Language Profile** containing them in priority order.
   - **Enable "Default Language Profile" for both Movies and Series** and select that
     profile.

   > Do not skip that last part. Without it, newly added films arrive with **no**
   > language profile, and Bazarr silently ignores anything that has none — no search,
   > no error, nothing in the log. It is the single most common reason Bazarr "does
   > nothing".

2. **Settings → Providers** — add at least two; each has its own coverage and daily
   limits, so a single provider will leave gaps.
   - **OpenSubtitles.com** — broadest catalogue. Needs a free account, and you must
     log in on their website once before the API will work.
   - **Podnapisi** / **BSplayer** — no account, useful as fallbacks.
3. **Settings → Radarr** and **Settings → Sonarr** — connect them:

   | Field | Radarr | Sonarr |
   |---|---|---|
   | Address | `radarr` | `sonarr` |
   | Port | `7878` | `8989` |
   | API key | see `docs/CREDENTIALS.md` | see `docs/CREDENTIALS.md` |

   Use the container names, not `localhost` (same reason as step 3). Leave **path
   mappings empty** — Bazarr mounts the same `${DATA_ROOT}:/data` as Radarr/Sonarr,
   so the paths they report already resolve correctly inside Bazarr.

   The **API key is mandatory**. Radarr/Sonarr run with Forms authentication, so a
   blank key gets an HTTP 401 with an empty body, which surfaces only as an obscure
   log error during the next sync:

   ```
   ERROR (jobs_queue) - Exception raised while running function:
   Expecting value: line 1 column 1 (char 0)
   ```

4. **Test** each connection, **Save**, then **restart Bazarr**:

   ```
   docker compose restart bazarr
   ```

   Connection settings are only read at startup — saving alone leaves the old values
   live in memory. Confirm it worked by looking for both SignalR clients in the log:

   ```
   docker compose logs bazarr | grep SignalR
   # BAZARR SignalR client for Radarr is connected and waiting for events.
   # BAZARR SignalR client for Sonarr is connected and waiting for events.
   ```

   That message is the real proof the connection is good — the **Test** button
   reports success even when the API key is wrong.

### How to tell it is working

Bazarr's movie and series lists stay **empty until something is actually imported**.
It tracks media that exists on disk, not everything on your wishlist, so films still
downloading will not appear. That is expected, not a fault.

Once a download imports, Radarr notifies Bazarr over SignalR immediately, Bazarr
searches your providers, and writes the `.srt` beside the video. It retries on a
schedule for anything not yet available — subtitles are often uploaded days after a
release, and Vietnamese coverage is thinner than English, so obscure titles may need
a manual **Search** in Bazarr or your own `.srt`.

Nothing needs to be connected to Jellyfin: Bazarr writes subtitle files into
`/data/media`, and Jellyfin discovers them from disk during its normal scan. The
shared mount *is* the integration.

> Bazarr has **no authentication configured by default** (`auth.type = None`) — its
> web UI is open to anyone who can reach port 6767, though its API stays key-protected.
> Acceptable while bound to `localhost`; set a username/password under
> **Settings → General → Security** before enabling
> [remote access](docs/arr-servers/REMOTE-ACCESS.md).

### 6. Configure Jellyfin

1. Open http://localhost:8096 → first-run wizard: pick a language, create your
   admin account.
2. **Add Media Library**:
   - **Content type:** Movies → folder `/data/media/movies`
   - **Content type:** TV Shows → folder `/data/media/tv`
3. Finish the wizard (remote access can stay off — only used via `localhost` here).
4. New media appears automatically as Radarr/Sonarr import it, or trigger
   **Dashboard → Libraries → Scan All Libraries** manually.
5. Turn subtitles on by default — **profile icon → Settings → Playback**
   (or **Subtitles**):
   - **Subtitle language preference:** `English`, or `Vietnamese` once Bazarr is
     fetching those
   - **Subtitle mode:** change `Default` → **`Always Play`**

   Worth doing immediately. Jellyfin's stock `Default` mode only auto-enables a track
   that the file flags as default, and many releases flag none — so films play with no
   subtitles even when several tracks exist. See
   [watching with subtitles](docs/user-guide/jellyfin.md#subtitles).

### 7. Tell Radarr/Sonarr to notify Jellyfin

Without this, an imported film can sit invisible in Jellyfin for hours: Jellyfin's
scheduled scan runs only **every 12 hours**, and its real-time file watcher does not
reliably catch imports on this filesystem. Wiring the notification makes new media
appear immediately.

1. In **Jellyfin → Dashboard → API Keys → +**, create a key (name it `Radarr`).
2. In **Radarr → Settings → Connect → + → Emby / Jellyfin**:

   | Field | Value |
   |---|---|
   | Host | `jellyfin` (container name) |
   | Port | `8096` |
   | API Key | the key from step 1 |
   | Update Library | **on** |
   | On Import / On Upgrade | **on** |

   **Test**, then **Save**.
3. Repeat in **Sonarr → Settings → Connect**. The same Jellyfin key works for both.

A successful test means Jellyfin is reachable and the key was accepted. If you ever
find yourself scanning the library by hand again, check this connection first.

4. Add the second connection, **Keyframes on import** (Custom Script, On Import and
   On Upgrade, path `/config/scripts/keyframes-on-import.sh`), in both apps. It
   needs the script and a Jellyfin API key in `appdata/{radarr,sonarr}/scripts/`;
   see [OPS §1](OPS.md#1-keyframe-lists-for-mp4-films).

## How it works (technical)

Four things explain most of the setup decisions above. Each is covered in depth in
**[docs/technical/ARCHITECTURE.md](docs/arr-servers/technical/ARCHITECTURE.md)**, which also has component and
request-lifecycle diagrams.

- **`localhost` vs container names** — containers on the same host reach each other by
  service name (`http://radarr:7878`); inside a container `localhost` means only
  itself. Your browser, being outside Docker, uses the host's address —
  `http://192.168.31.7:7878` for anything on the NAS. This is the #1 source of
  "can't connect" mistakes when wiring the apps together.
  Since the 2026-08-10 split there is a second version of the same trap: service
  names only resolve *within one compose project on one host*. The dubbing worker on
  the PC cannot reach `http://radarr:7878` at all — it needs the NAS's real address.
  → [Networking model](docs/arr-servers/technical/ARCHITECTURE.md#networking-model)
- **One shared `/data` root** — lets Radarr/Sonarr *hardlink* finished downloads into
  the library instead of copying: instant, zero extra disk space, and qBittorrent
  keeps seeding the same bytes. Requires one filesystem, hence one root.
  → [Storage model](docs/arr-servers/technical/ARCHITECTURE.md#storage-model-why-hardlinks-instead-of-copies)
- **`PUID`/`PGID`/`TZ`** — make container-written files owned by your host user rather
  than root, and keep logs/scheduling on local time.
  → [Identity and permissions](docs/arr-servers/technical/ARCHITECTURE.md#identity-and-permissions-puid--pgid--tz)
- **FlareSolverr** — a real headless browser that clears Cloudflare bot-checks for
  indexers whose TLS fingerprinting rejects plain HTTP clients. Register once under
  **Settings → Indexer Proxies** (`http://flaresolverr:8191`), then attach it to any
  indexer failing with a Cloudflare-shaped error.
  → [Why FlareSolverr exists](docs/arr-servers/technical/ARCHITECTURE.md#why-flaresolverr-exists)

## Troubleshooting

- **"Unable to connect to indexer... DNS/SSL issues... IPv6"** — the container tried
  the indexer's IPv6 address, which has no real route in this environment (WSL2
  bridge network), and gave up before falling back to IPv4. Fixed by disabling IPv6
  at the container level (`sysctls: net.ipv6.conf.all.disable_ipv6=1` in
  `docker-compose.yml` for prowlarr/radarr/sonarr/flaresolverr) so the app only ever
  attempts IPv4.
- **"blocked by CloudFlare Protection"** or a TLS **"Connection reset by peer"** on a
  specific indexer (e.g. 1337x, EZTV) — that site's Cloudflare bot-detection is
  rejecting the plain HTTP client. Fix: add the indexer as a proxy target for
  **FlareSolverr** (see above), not an IPv6/DNS issue even though the two can look
  similar in the error text.
- **API key was not accepted** (private trackers) — the tracker's own account API
  key/passkey, not anything in this stack. Log into the tracker site directly, find
  your API key under your profile/security settings, and re-paste it into Prowlarr's
  indexer config.
- **`Could not find a part of the path '/data/media/movies/<Title> (Year)'`** on
  import — the "release" was actually a raw Blu-ray disc dump (a `BDMV/STREAM/*.m2ts`
  tree), not a single video file, so Radarr had nothing importable to rename. TRaSH's
  **BR-DISK** custom format is scored `-10000` to reject these, but custom formats
  match on the *release title text* — a disc dump whose title looks like a normal
  encode slips through and is only detectable after downloading. Fix: remove the queue
  item with **Blocklist and Search** so Radarr won't re-grab it and searches for a
  replacement.
- **Torrent stuck at 0% in `metaDL` state forever** — the magnet link has no reachable
  peers, so qBittorrent can't even fetch metadata. Note that Radarr's
  `autoRedownloadFailed` only fires on downloads the client reports as *failed*; a
  perpetually-stalled torrent is never "failed", so it sits there indefinitely and
  needs manual removal (**Blocklist and Search**). Check real seed counts with:
  ```
  docker exec qbittorrent curl -s -b /tmp/qb.cookie \
    http://localhost:8080/api/v2/torrents/info
  ```
- **Downloads are slow rather than stuck** — this is release availability, not client
  config. Speed is capped by how many seeders the chosen release has. Add more
  indexers so Radarr/Sonarr have a deeper pool to pick from; private trackers help
  most, since enforced seeding ratios keep releases alive for years where public
  torrents die off.

## Notes

- If `docker` commands need `sudo` (user not yet in the `docker` group for this
  session), use `sg docker -c "docker compose ..."` as a workaround until re-login.
