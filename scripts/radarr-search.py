#!/usr/bin/env python3
"""Search Radarr for a film's releases, filtered to >=1080p and <=6 GB.

Subcommands:
  search "<title>" [--year YYYY] [--max-gb 6] [--min-res 1080] [--all]
      Looks the film up, adds it to Radarr if missing (unmonitored, no
      automatic search), runs Radarr's interactive release search and prints
      the releases that pass the filters as JSON, sorted by quality (highest
      first), then seeders. Releases with hard issues go last.
  grab <guid> <indexerId>
      Sends one release from the last search to qBittorrent.
  forget <movieId>
      Removes a film that was added only to be searched (refuses if it has a
      file on disk). Never deletes files.

Sizes are GiB (1024^3), the unit Radarr's UI labels "GB".
API key is read from appdata/radarr/config.xml; override with RADARR_URL /
RADARR_API_KEY.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
URL = os.environ.get("RADARR_URL", "http://localhost:7878").rstrip("/")
ROOT_FOLDER = "/data/media/movies"
PROFILE_NAME = "HD Bluray + WEB"  # TRaSH-synced; see docs/user-guide/radarr.md


def api_key():
    key = os.environ.get("RADARR_API_KEY")
    if key:
        return key
    xml = (REPO / "appdata/radarr/config.xml").read_text()
    m = re.search(r"<ApiKey>([^<]+)</ApiKey>", xml)
    if not m:
        sys.exit("no ApiKey in appdata/radarr/config.xml")
    return m.group(1)


KEY = api_key()


def call(method, path, body=None, timeout=60, **params):
    url = f"{URL}/api/v3/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "X-Api-Key": KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        sys.exit(f"Radarr {method} {path} -> HTTP {e.code}: {e.read().decode()[:500]}")


def pick_movie(term, year):
    hits = call("GET", "movie/lookup", term=term)
    if not hits:
        sys.exit(f"no TMDB match for {term!r}")
    if year:
        exact = [h for h in hits if h.get("year") == year]
        if not exact:
            sys.exit(f"no match for {term!r} in {year}; candidates: "
                     + ", ".join(f"{h['title']} ({h.get('year')})" for h in hits[:8]))
        hits = exact
    return hits[0], hits[1:6]


def ensure_in_library(movie):
    if movie.get("id"):
        # lookup results omit file status; the library record has it
        return call("GET", f"movie/{movie['id']}"), False
    profiles = call("GET", "qualityprofile")
    prof = next((p for p in profiles if p["name"] == PROFILE_NAME), None)
    if not prof:
        sys.exit(f"quality profile {PROFILE_NAME!r} not found")
    movie.update({
        "qualityProfileId": prof["id"],
        "rootFolderPath": ROOT_FOLDER,
        "monitored": False,
        "minimumAvailability": "released",
        "addOptions": {"searchForMovie": False, "monitor": "none"},
    })
    return call("POST", "movie", movie), True


# Rejections that mean the release itself is bad, as opposed to ones that only
# disagree with the <=6 GB goal ("smaller than minimum allowed") or with what is
# already queued/on disk. Under a 6 GB cap Radarr approves almost nothing, so
# its approved flag cannot be the ranking; this split is.
HARD = ("Unknown Movie", "Sample", "blocklisted", "Not enough seeders",
        "is not wanted in profile",
        "is wanted, but found")  # wrong audio language, e.g. a Czech-only dub
HARD_RE = re.compile(r"have score -\d{5,}")  # -10000 per bad CF; two bad CFs = -20000


def is_hard(reason):
    return any(h in reason for h in HARD) or bool(HARD_RE.search(reason))


def quality_rank():
    """Quality name -> sort weight, highest first, from Radarr's own definitions.

    Radarr weights BR-DISK and Raw-HD above everything, but they are raw disc
    dumps that cannot be imported (docs/user-guide/radarr.md), so they sink to
    the bottom. WEBDL and WEBRip tie in Radarr; an untouched WEB-DL beats a
    re-encoded WEBRip, so WEBDL is nudged up by half a step.
    """
    rank = {}
    for d in call("GET", "qualitydefinition"):
        name = d["quality"]["name"]
        w = float(d.get("weight", 0))
        if name in ("BR-DISK", "Raw-HD"):
            w = -1
        elif name.startswith("WEBDL"):
            w += 0.5
        rank[name] = w
    return rank


def cmd_search(a):
    movie, others = pick_movie(a.title, a.year)
    movie, added = ensure_in_library(movie)
    # Interactive search queries every indexer through Prowlarr; slow ones take a while.
    releases = call("GET", "release", timeout=300, movieId=movie["id"])

    max_bytes = a.max_gb * 1024 ** 3
    kept, too_big, too_low = [], 0, 0
    for r in releases:
        res = (r.get("quality") or {}).get("quality", {}).get("resolution", 0) or 0
        if res < a.min_res:
            too_low += 1
            continue
        if r.get("size", 0) > max_bytes:
            too_big += 1
            continue
        kept.append({
            "title": r["title"],
            "quality": r["quality"]["quality"]["name"],
            "resolution": res,
            "sizeGB": round(r["size"] / 1024 ** 3, 2),
            "seeders": r.get("seeders"),
            "leechers": r.get("leechers"),
            "indexer": r.get("indexer"),
            "cfScore": r.get("customFormatScore"),
            "languages": [l["name"] for l in r.get("languages", [])],
            "ageDays": r.get("age"),
            "approved": not r.get("rejected"),
            "rejections": r.get("rejections", []),
            "guid": r["guid"],
            "indexerId": r["indexerId"],
        })
    for k in kept:
        k["hardIssues"] = [x for x in k["rejections"] if is_hard(x)]
        if not k["seeders"]:
            k["hardIssues"].append("0 seeders")
        if k["sizeGB"] < 0.5:
            # e.g. an 8 MB "2160p" listing: a fake or a sample, never a film
            k["hardIssues"].append(f"implausibly small ({k['sizeGB']} GB): fake or sample")
        k["softNotes"] = [x for x in k["rejections"] if not is_hard(x)]
        del k["rejections"]
    rank = quality_rank()
    kept.sort(key=lambda x: (bool(x["hardIssues"]), -rank.get(x["quality"], 0),
                             -(x["seeders"] or 0), -(x["cfScore"] or 0)))
    if not a.all:
        # A title Radarr can't match to this film may be a different film entirely.
        kept = [k for k in kept if not any("Unknown Movie" in x for x in k["hardIssues"])
                and k["seeders"]]

    print(json.dumps({
        "movie": {"id": movie["id"], "title": movie["title"], "year": movie.get("year"),
                  "hasFile": movie.get("hasFile", False), "monitored": movie.get("monitored"),
                  "addedForSearch": added},
        "otherMatches": [f"{h['title']} ({h.get('year')})" for h in others],
        "filters": {"minResolution": a.min_res, "maxSizeGB": a.max_gb},
        "counts": {"total": len(releases), "belowResolution": too_low,
                   "overSize": too_big, "shown": len(kept)},
        "releases": kept,
    }, ensure_ascii=False, indent=1))


def cmd_grab(a):
    # Radarr answers with a near-empty release object, so the title is not
    # reported here; confirm the grab via the queue instead (see SKILL.md).
    call("POST", "release", {"guid": a.guid, "indexerId": a.indexer_id}, timeout=120)
    print(json.dumps({"sent": True}))


def cmd_forget(a):
    m = call("GET", f"movie/{a.movie_id}")
    if m.get("hasFile"):
        sys.exit(f"{m['title']} has a file on disk; refusing to remove it")
    queue = call("GET", "queue", pageSize=200, movieIds=a.movie_id)
    if queue.get("totalCount"):
        sys.exit(f"{m['title']} has a download in the queue; refusing to remove it")
    call("DELETE", f"movie/{a.movie_id}", deleteFiles="false", addImportExclusion="false")
    print(json.dumps({"removed": m["title"]}, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("title")
    s.add_argument("--year", type=int)
    s.add_argument("--max-gb", type=float, default=6.0)
    s.add_argument("--min-res", type=int, default=1080)
    s.add_argument("--all", action="store_true", help="include rejected releases with 0 seeders")
    s.set_defaults(fn=cmd_search)
    g = sub.add_parser("grab")
    g.add_argument("guid")
    g.add_argument("indexer_id", type=int)
    g.set_defaults(fn=cmd_grab)
    f = sub.add_parser("forget")
    f.add_argument("movie_id", type=int)
    f.set_defaults(fn=cmd_forget)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
