#!/usr/bin/env python3
"""
Work through the subtitle reports viewers send from the Jellyfin player.

Reads the sub-report service's database directly, so no Jellyfin login is
needed. Measuring and retiming are done by subtitle-drift.py and retime-sub.py;
this adds the report queue, a verdict per reported subtitle, and an install step
that refuses anything it cannot prove.

  list    [--status new|fixed|rejected]
  check   [ID ...]          measure reported subtitles (default: every new one)
  fix     ID                retime, prove, back up, install, mark fixed
  resolve ID fixed|rejected close by hand, for anything fix did not handle

Verdicts from check:
  in-sync      matches the video's own track; timing is not the problem
  fixable      wrong now, and a retimed copy was proven in sync
  uncertain    partly aligned, and retiming did not settle it; look at samples
  mismatch     no alignment explains it: wrong film/episode, or another cut
  no-reference no text track in the video to measure against
  embedded     the report is about a track inside the video file
  ai, dual     generated files: fix or rebuild their source instead
  missing      the file is gone
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DB = Path(os.environ.get("SUB_REPORT_DB", REPO / "appdata/sub-report/reports.db"))
BACKUPS = Path(os.environ.get("SUB_REPORT_BACKUPS", "/mnt/hdd/manual-backups"))
TEXT_CODECS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
# In sync means cues start when the video's own cues do. A translation splits
# lines differently, so never all of them: a good Vietnamese file measured 68%
# against English. Chance alone gives 10-15%. Every section has to pass, not
# just the total, or a file that jumps halfway would hide behind its good half.
MIN_TOTAL = 0.5
MIN_SECTION = 0.3
SECTION_CUES = 10  # fewer than this in five minutes says nothing
MISMATCH_BELOW = 0.2

spec = importlib.util.spec_from_file_location("drift", REPO / "scripts/subtitle-drift.py")
drift = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(drift)


def host(path):
    """The service stores Jellyfin's container paths; work on the host's."""
    if path and path.startswith(drift.CONTAINER_MEDIA + "/"):
        return drift.HOST_MEDIA + path[len(drift.CONTAINER_MEDIA):]
    return path


def connect():
    if not DB.exists():
        sys.exit(f"no report database at {DB}")
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def groups(status="new"):
    con = connect()
    out = {}
    for r in con.execute("SELECT * FROM reports WHERE status = ? ORDER BY created_at", (status,)):
        g = out.setdefault((r["item_id"], r["sub_key"]), {
            "id": r["sub_key"][:8], "item_id": r["item_id"], "sub_key": r["sub_key"],
            "title": r["title"], "subtitle": r["sub_label"], "lang": r["sub_lang"],
            "file": host(r["sub_path"]), "video": host(r["video_path"]),
            "people": [], "reported_at": [], "positions": []})
        g["people"].append(r["user_name"])
        g["reported_at"].append(r["created_at"])
        if r["position_s"] is not None:
            g["positions"].append(r["position_s"])
    con.close()
    return list(out.values())


def find(short):
    hits = [g for g in groups() if g["sub_key"].startswith(short)]
    if len(hits) != 1:
        sys.exit(f"{len(hits)} open reports match {short!r}")
    return hits[0]


def reference(video, work):
    """Extract the video's fullest text track, English first. (path, label)."""
    pre, path, tool = drift._runner(video)
    r = subprocess.run(pre + [tool + "ffprobe", "-v", "error", "-select_streams", "s", "-show_entries",
                              "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced",
                              "-of", "json", path], capture_output=True, text=True)
    streams = json.loads(r.stdout or "{}").get("streams", []) if r.returncode == 0 else []
    texts = [s for s in streams if s.get("codec_name") in TEXT_CODECS
             and not s.get("disposition", {}).get("forced")]
    english = [s for s in texts if s.get("tags", {}).get("language", "").startswith("en")]
    best = (0, None, None)
    # Several English tracks are common (signs only, commentary): most cues wins.
    for s in english or texts[:1]:
        r = subprocess.run(pre + [tool + "ffmpeg", "-v", "error", "-i", path, "-map", f"0:{s['index']}",
                                  "-c:s", "srt", "-f", "srt", "-"], capture_output=True)
        out = Path(work) / f"ref-{s['index']}.srt"
        out.write_bytes(r.stdout)
        n = len(drift.starts(out)) if r.returncode == 0 else 0
        if n > best[0]:
            tags = s.get("tags", {})
            best = (n, out, f"stream {s['index']} {tags.get('language', '?')} {tags.get('title', '')}".strip())
    return best[1:] if best[0] >= 50 else (None, None)


def measure(ref, target):
    r, t = drift.starts(ref), drift.starts(target)
    rows = drift.profile(r, t, 300)
    known = [(m, o) for m, o, _ in rows if o is not None]
    sections = {}
    for x in t:
        sections.setdefault(int(x // 300), []).append(drift.near(r, x))
    shares = [[b * 5, round(sum(v) / len(v), 2)] for b, v in sorted(sections.items()) if len(v) >= SECTION_CUES]
    return {
        "cues": len(t),
        "sections": len(shares),
        "bad_sections": [x for x in shares if x[1] < MIN_SECTION],
        "worst_offset_s": max((abs(o) for _, o in known), default=None),
        "cues_on_reference": round(sum(drift.near(r, x) for x in t) / len(t), 2) if t else 0,
        "offsets": [[round(m), o] for m, o in known],
    }


def brief(m):
    """Collapse per-section offsets into runs: "0-155m +0.0s"."""
    if not m:
        return m
    runs = []
    for minute, off in m["offsets"]:
        if runs and abs(runs[-1][2] - off) <= 0.2:
            runs[-1][1] = minute
        else:
            runs.append([minute, minute, off])
    return {**m, "bad_sections": len(m["bad_sections"]), "offsets": [f"{a}-{b}m {o:+.1f}s" for a, b, o in runs]}


def proven(m):
    return m["sections"] >= 3 and m["cues_on_reference"] >= MIN_TOTAL and not m["bad_sections"]


def lines_at(path, second, span=12):
    """Dialogue near one moment, to compare by meaning and not only by number."""
    out = []
    for block in re.split(r"\n\s*\n", Path(path).read_text("utf-8-sig", "replace").replace("\r", "")):
        m = drift.TS.search(block)
        if not m:
            continue
        h, mi, s, _ = map(int, m.groups())
        if abs(h * 3600 + mi * 60 + s - second) <= span:
            out.append(f"{h:02}:{mi:02}:{s:02} " + " / ".join(block[m.end():].split("\n")[1:]))
    return out


def examine(g, work):
    """Returns (result for display, path of a proven retimed copy or None)."""
    name = os.path.basename(g["file"] or "")
    res = {k: g[k] for k in ("id", "title", "subtitle", "file", "people", "positions")}
    early = ("embedded" if not g["file"] else "missing" if not os.path.exists(g["file"])
             else "ai" if ".AI." in name else "dual" if ".Dual " in name else None)
    if early:
        return {**res, "verdict": early}, None
    if not name.lower().endswith(".srt"):
        return {**res, "verdict": "uncertain", "why": "only .srt files can be measured"}, None
    ref, label = reference(g["video"], work)
    if not ref:
        return {**res, "verdict": "no-reference"}, None
    res["reference"] = label
    res["now"] = now = measure(ref, g["file"])
    fixed = None
    if proven(now):
        res["verdict"] = "in-sync"
    else:
        out = Path(work) / "fixed.srt"
        r = subprocess.run([sys.executable, str(REPO / "scripts/retime-sub.py"), str(ref), g["file"],
                            "-o", str(out), "--report"], capture_output=True, text=True)
        after = measure(ref, out) if r.returncode == 0 and out.exists() else None
        res["after_retime"], res["retimer"] = after, (r.stdout + r.stderr).strip()[-1500:]
        # Also refuse a retime that "wins" by throwing dialogue away.
        if after and proven(after) and after["cues"] >= 0.9 * now["cues"]:
            res["verdict"], fixed = "fixable", out
        elif max(now["cues_on_reference"], (after or now)["cues_on_reference"]) < MISMATCH_BELOW:
            res["verdict"] = "mismatch"
        else:
            res["verdict"] = "uncertain"
    last = drift.starts(ref)[-1]
    res["samples"] = [{
        "at_s": round(t), "video_track": lines_at(ref, t), "subtitle_now": lines_at(g["file"], t),
        **({"subtitle_retimed": lines_at(fixed, t)} if fixed else {}),
    } for t in sorted({*g["positions"][:3], last * 0.25, last * 0.75})]
    return res, fixed


def cmd_check(a):
    todo = [find(i) for i in a.ids] if a.ids else groups()
    out = []
    for g in todo:
        print(f"measuring {g['title']} / {g['subtitle']}", file=sys.stderr)
        with tempfile.TemporaryDirectory() as work:
            res = examine(g, work)[0]
        out.append({k: brief(v) if k in ("now", "after_retime") else v for k, v in res.items()})
    print(json.dumps(out, ensure_ascii=False, indent=1))


def close(g, status):
    con = connect()
    with con:
        n = con.execute(
            """UPDATE reports SET status = ?, resolved_by = 'claude',
                 resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')
               WHERE item_id = ? AND sub_key = ? AND status = 'new'""",
            (status, g["item_id"], g["sub_key"])).rowcount
    con.close()
    return n


def cmd_fix(a):
    g = find(a.id)
    with tempfile.TemporaryDirectory() as work:
        res, fixed = examine(g, work)
        if not fixed:
            sys.exit(f"not fixing: verdict is {res['verdict']}")
        target = Path(g["file"])
        if target.is_symlink() or target.stat().st_nlink != 1:
            sys.exit("not fixing: the file is linked elsewhere, possibly to an active torrent")
        slug = re.sub(r"[^a-z0-9]+", "-", g["title"].lower()).strip("-")
        backup = BACKUPS / f"{slug}-{g['id']}-pre-retime-{datetime.now():%Y%m%d-%H%M%S}"
        backup.mkdir(parents=True)
        shutil.copy2(target, backup / target.name)
        # Written in place: Jellyfin reads sidecars at playback, no rescan needed.
        shutil.copyfile(fixed, target)
        ref = next(Path(work).glob("ref-*.srt")) if len(list(Path(work).glob("ref-*.srt"))) == 1 \
            else reference(g["video"], work)[0]
        after = measure(ref, target)
        if not proven(after):
            shutil.copyfile(backup / target.name, target)
            sys.exit("installed file did not measure in sync; original restored")
    # Only reached once the installed file itself measured in sync.
    closed = close(g, "fixed")
    duals = [str(p) for p in target.parent.iterdir()
             if ".Dual " in p.name and g["video"] and p.name.startswith(Path(g["video"]).stem)]
    print(json.dumps({"fixed": str(target), "reports_marked_fixed": closed, "backup": str(backup), "before": brief(res["now"]), "after": brief(after),
                      "rebuild_dual": duals}, ensure_ascii=False, indent=1))


def cmd_resolve(a):
    g = find(a.id)
    print(f"{close(g, a.status)} report(s) on {g['title']} / {g['subtitle']} marked {a.status}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--status", default="new", choices=["new", "fixed", "rejected"])
    p.set_defaults(run=lambda a: print(json.dumps(groups(a.status), ensure_ascii=False, indent=1)))
    p = sub.add_parser("check")
    p.add_argument("ids", nargs="*", metavar="ID")
    p.set_defaults(run=cmd_check)
    p = sub.add_parser("fix")
    p.add_argument("id", metavar="ID")
    p.set_defaults(run=cmd_fix)
    p = sub.add_parser("resolve")
    p.add_argument("id", metavar="ID")
    p.add_argument("status", choices=["fixed", "rejected"])
    p.set_defaults(run=cmd_resolve)
    a = ap.parse_args()
    a.run(a)


if __name__ == "__main__":
    main()
