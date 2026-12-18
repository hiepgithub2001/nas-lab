# Storage standard: keep the system disk small

The NAS has one 928 GB NVMe drive split into two parts, plus the HDD:

| Disk | Mount | Size | For |
|---|---|---|---|
| System disk | `/` | 98 GB | The OS and installed programs only |
| Data SSD | `/mnt/ssd` | 815 GB | Everything that grows with use |
| HDD | `/mnt/hdd` | 9.1 TB | Films, photos, files, bulk data |

The system disk cannot grow: the drive is fully assigned. When it fills,
services fail in odd ways (databases stop, logins hang), so it is kept small
on purpose.

## The rule

**If it grows with use, it goes on `/mnt/ssd`** (or `/mnt/hdd` if it is bulk
media). The system disk holds only what the OS and installers put there,
settings in `/etc`, service units, and program installs such as virtualenvs.

Rough test: anything that can pass **1 GB**, or grows every day, does not
belong on `/`.

## Where things go

| What | Where |
|---|---|
| Container settings and data | `/mnt/ssd/nas-lab/appdata/<app>/`, as a bind mount. No named Docker volumes for data that matters. |
| Docker images, layers, volumes | `/mnt/ssd/docker`, `/mnt/ssd/containerd` (move planned) |
| Databases | `/mnt/ssd/<project>-db/` or the app's `appdata/` folder |
| Project code and its outputs | `/mnt/ssd/<project>/` |
| Models, datasets, large downloads | `/mnt/ssd/<project>/` or `/mnt/hdd/` |
| Service runtime data (state, sqlite files) | `/mnt/ssd/<project>/…`, not under `/opt` or `/var/lib` |
| Tool caches (pip, npm, Playwright, Hugging Face, Kopia) | `/mnt/ssd/cache/<user>/` (move planned) |
| Large temporary work | `/mnt/ssd/tmp/` or a project folder; `/tmp` only for small, short-lived files |
| Service settings and secrets | `/etc/<service>/`: small, and meant to stay on `/` |
| System logs | journald, capped (cap planned); apps log into their own `appdata/` |

## When adding something new

1. Put its data folder under `/mnt/ssd` from the start.
2. In compose files, use bind mounts under `appdata/`, not named volumes.
3. If it creates a cache or anything regenerable on `/mnt/ssd`, add it to
   `scripts/backup/excludes.txt`. The nightly offsite backup copies all of
   `/mnt/ssd`, and root-owned files it cannot read make it fail.
4. Check `df -h /` afterwards.

## Watching it

Beszel's **Disk** bar is the system disk. Set a Beszel alert at 80%.

## Exceptions today (16 December 2026)

System disk: 80 of 98 GB used.

| What | Size | Status |
|---|---|---|
| Docker and containerd | ~45 GB | Move to `/mnt/ssd` planned |
| A user's `~/.cache` (Kopia, Playwright, Hugging Face, pip) | 7.6 GB | Move planned |
| `/opt/robusta/app` (virtualenv with torch) | 5.9 GB | Allowed: program install |
| `/opt/robusta/execution/var` (paper trading history) | 2.9 GB | Runtime data; move later |
| `~/.codex`, `~/.local/share`, `~/.npm` | ~5 GB | Tool data; review |
