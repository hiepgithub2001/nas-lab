---
name: search-film
description: Search Radarr for a film's downloadable releases filtered to 1080p or better and 6 GB or smaller, show the best candidates in chat, and grab the one the user picks. Use when the user asks to find / search / look for / get / download a film or movie, asks what releases exist for a title, or names a film with a size or quality limit.
---

# Search a film on Radarr (>=1080p, <=6 GB)

Default conditions, unless the user states others for this request:
1. **Quality >= 1080p** (resolution 1080 or 2160)
2. **Size <= 6 GB** (GiB, the unit Radarr's UI labels "GB")

All Radarr calls go through `scripts/radarr-search.py` (run from the repo root,
`/mnt/ssd/nas-lab`). It reads the API key from `appdata/radarr/config.xml` itself:
never print the key or put it in a command line.

## Step 1: search

```bash
python3 scripts/radarr-search.py search "<title>" [--year YYYY]
```

- Pass `--year` when the user gave one, or when the title is ambiguous (remakes,
  same-named films). If `otherMatches` in the output suggests the wrong film was
  picked, say so and rerun with `--year`.
- If the user gives different limits, pass `--max-gb N` / `--min-res 720|2160`.
- The search queries every indexer through Prowlarr and takes **30-90 s**. Give the
  Bash call a timeout of at least 320000 ms.
- **Side effect:** Radarr can only search films it has in its library. If the film
  is missing, the script adds it **unmonitored, with no automatic search** (profile
  `HD Bluray + WEB`, root `/data/media/movies`), and the output shows
  `addedForSearch: true`. Tell the user this happened.

## Step 2: present the results here

The output is JSON: `movie`, `counts`, and `releases`, already sorted by **quality,
highest first**: Radarr's own quality weights, so 2160p comes before 1080p, and
within a resolution Remux > Bluray > WEB-DL > WEBRip > HDTV. Ties are broken by most
seeders, then custom-format score, and releases with hard issues go last. BR-DISK
and Raw-HD disc dumps sort to the bottom because they can't be imported. Keep that
order in the table, and show the **top ~10** as:

| # | Release | Quality | Size | Seeds | Indexer | Notes |

- The same release often appears on several indexers. Show it once (the copy with the
  most seeders) so the 10 rows are 10 different releases.

- Lead with the counts in one line, e.g. "533 releases, 113 within >=1080p / <=6 GB".
- **Notes column:** put the `hardIssues` first (these are real problems: LQ group,
  x265/AV1 at 1080p scored -10000, too few seeders), then any `softNotes` worth
  mentioning. Shorten them to a few words.
- **About Radarr's rejections:** under a 6 GB cap Radarr approves almost nothing,
  because the TRaSH quality sizes set a *minimum* (around 4.7 GB for a 1080p Bluray
  film). "N GB is smaller than minimum allowed" only conflicts with Radarr's size
  preference, not with the user's limit, so it is not a reason to avoid a release.
  The same goes for "release in queue / existing file is of equal or higher
  preference", which only means something already exists.
- Mention `movie.hasFile` if the film is already in the library, and any active
  queue entry visible from the soft notes.
- Recommend one release. The table is in quality order, but the top row isn't
  automatically the best pick: a 2160p release squeezed into under 6 GB (typically
  YTS x265) is heavily compressed, and a 1080p WEB-DL or a good Bluray encode at
  3-6 GB often looks better. Weigh the label against size and seeders: 40 seeds
  beats 2 seeds every time.
- If nothing passes the filters, say so and give the counts (how many were cut by
  resolution vs size). Offer to loosen one limit; don't loosen it yourself.

Keep `guid` and `indexerId` for each row you showed, but don't display them.

## Step 3: grab, only when the user picks one

Grabbing starts a real download, so do it only after the user picks a row
(or explicitly says "grab the best one").

```bash
python3 scripts/radarr-search.py grab '<guid>' <indexerId>
```

- Single-quote the guid; magnet links contain `&`.
- Radarr caches search results for about 30 minutes. If the grab fails as "not
  found in cache", rerun step 1 and grab again.
- A grab force-sends the release even if Radarr rejected it (the same as the
  download icon in Interactive Search). That is intended here.
- The film stays **unmonitored**, deliberately: if it were monitored, Radarr's
  profile would keep "upgrading" it to releases larger than 6 GB. Say this in one
  line; if the user wants upgrades, they can toggle Monitored on in Radarr.
- After grabbing, confirm that qBittorrent picked it up: the film appears in
  `GET /api/v3/queue` within a minute (or ask the user to check
  http://localhost:8080). Import into `/data/media/movies` happens automatically
  when the download completes.

## Step 4: clean up when nothing is grabbed

If the script added the film (`addedForSearch: true`) and the user decides not to
download anything, offer to remove it:

```bash
python3 scripts/radarr-search.py forget <movieId>
```

It refuses if the film has a file on disk or a download in the queue, and never
deletes files.

## Several films at once

Run one search per film, one after another rather than in parallel (each search
hits every indexer), and present one table per film.
