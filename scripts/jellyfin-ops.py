#!/usr/bin/env python3
"""Check every Jellyfin-related job on the NAS, read-only. Added 2026-12-16.

Run from anywhere:  python3 /mnt/ssd/nas-lab/scripts/jellyfin-ops.py [section ...]
Sections: container disk tasks keyframes onimport startup dubs library sessions errors
(default: all). Each line starts with OK, WARN or FAIL; INFO lines are facts.
The exit code is 1 when any FAIL was printed.

Jobs:  jellyfin-ops.py do <job> [args]
  find "<title>"          films matching a title: folder, subtitles, dub
  person "<name>"         films with an actor/director: Vietnamese subtitle? dub?
  refresh "<title>"       refresh one film in Jellyfin (after adding a subtitle or dub)
  keyframes               run the Keyframe Extractor now and wait until it ends
  speechsync "<title>" [srt]   does the subtitle start when people speak? (3 spots)
Only `refresh` and `keyframes` change anything (Jellyfin's own data, no files).

What it covers is listed in OPS.md section 0. It changes nothing: it reads the
Jellyfin, Radarr and Sonarr APIs, `docker`, a copy of jellyfin.db and the logs.
The Jellyfin API key is the "keyframes-on-import" one, read from
appdata/radarr/scripts/jellyfin.key (OPS.md section 1).
"""
import glob
import json
import os
import re
import shutil
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(REPO, "appdata")
JF = "http://localhost:8096"
ARR = {"radarr": 7878, "sonarr": 8989}
fails = 0


def out(level, msg):
    global fails
    fails += level == "FAIL"
    print(f"  {level:<4} {msg}")


def head(title):
    print(f"\n== {title}")


def sh(*cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:  # docker missing, timeout
        return f"<{e}>"


def get(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return json.loads(data) if data else None


def jf(path):
    key = open(os.path.join(APP, "radarr/scripts/jellyfin.key")).read().strip()
    return get(JF + path, {"Authorization": f'MediaBrowser Token="{key}"'})


def arr(app, path):
    xml = open(os.path.join(APP, app, "config.xml")).read()
    key = re.search(r"<ApiKey>([^<]+)", xml).group(1)
    return get(f"http://localhost:{ARR[app]}/api/v3{path}", {"X-Api-Key": key})


def age(iso):
    """Hours since a Jellyfin UTC time string."""
    iso = re.sub(r"(\.\d{6})\d*", r"\1", iso.replace("Z", ""))[:26]
    t = datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


def bkk(iso):
    """A UTC time string shown in Bangkok time, like Jellyfin's own schedule."""
    return datetime.fromtimestamp(time.time() - age(iso) * 3600 + 7 * 3600, timezone.utc).strftime("%m-%d %H:%M")


# --------------------------------------------------------------------------
def container():
    head("Container")
    state = sh("docker", "inspect", "jellyfin", "--format", "{{.State.Status}} {{.State.StartedAt}} {{.RestartCount}}").split()
    if not state or state[0] != "running":
        out("FAIL", f"jellyfin not running: {state}")
        return
    out("OK", f"running since {state[1][:16]}Z, restarts {state[2]}")
    size = sh("docker", "ps", "--size", "--filter", "name=^jellyfin$", "--format", "{{.Size}}").strip()
    m = re.match(r"([\d.]+)([kMG]?B)", size)
    gb = float(m.group(1)) * {"kB": 1e-6, "MB": 1e-3, "GB": 1, "B": 1e-9}[m.group(2)] if m else 0
    out("WARN" if gb > 2 else "OK", f"written inside the container: {size} (files outside mounted folders; > 2 GB means leftovers, see OPS §10)")
    mounts = sh("docker", "inspect", "jellyfin", "--format", "{{range .Mounts}}{{.Destination}} {{end}}")
    out("OK" if "/custom-cont-init.d" in mounts else "FAIL", "start-up script folder mounted (/custom-cont-init.d)")


def disk():
    head("Disks")
    for mnt, what in [("/", "system disk: Docker"), ("/mnt/ssd", "SSD: Jellyfin config, metadata"), ("/mnt/hdd", "HDD: films")]:
        u = shutil.disk_usage(mnt)
        pct = u.used / u.total * 100
        out("FAIL" if pct > 95 else "WARN" if pct > 90 else "OK", f"{mnt:<9} {pct:4.0f}% used, {u.free / 1e9:6.0f} GB free  ({what})")


def tasks():
    head("Jellyfin scheduled tasks (times in Bangkok)")
    for t in sorted(jf("/ScheduledTasks?isHidden=false"), key=lambda x: (x["Category"], x["Name"])):
        trig = []
        for g in t.get("Triggers", []):
            if g["Type"] == "DailyTrigger":
                trig.append("daily %02d:%02d" % divmod(g["TimeOfDayTicks"] // 600_000_000, 60))
            elif g["Type"] == "IntervalTrigger":
                trig.append("every %dh" % (g["IntervalTicks"] // 36_000_000_000))
            elif g["Type"] == "StartupTrigger":
                trig.append("at start")
            else:
                trig.append(g["Type"])
        last = t.get("LastExecutionResult") or {}
        status = last.get("Status", "never run")
        when = bkk(last["EndTimeUtc"]) if last.get("EndTimeUtc") else "-"
        level = "FAIL" if status in ("Failed", "Aborted") else "INFO" if not trig else "OK"
        if t["Key"] == "KeyframeExtraction" and last.get("EndTimeUtc") and age(last["EndTimeUtc"]) > 26:
            level = "WARN"
        running = f"  RUNNING {t.get('CurrentProgressPercentage') or 0:.0f}%" if t["State"] == "Running" else ""
        out(level, f"{t['Name'][:42]:<42} {', '.join(trig) or 'no trigger':<20} last: {status} {when}{running}")
        if status in ("Failed", "Aborted") and last.get("ErrorMessage"):
            out("INFO", f"    error: {last['ErrorMessage'][:150]}")


def keyframes():
    head("Keyframe lists")
    enc = open(os.path.join(APP, "jellyfin/encoding.xml")).read()
    m = re.search(r"<AllowOnDemandMetadataBasedKeyframeExtractionForExtensions>(.*?)</AllowOnDemandMetadataBasedKeyframeExtractionForExtensions>", enc, re.S)
    exts = re.findall(r"<string>([^<]+)</string>", m.group(1)) if m else []
    out("OK" if "mp4" in exts and "mkv" in exts else "FAIL", f"lists used for extensions: {','.join(exts) or 'none'} (must include mkv,mp4; OPS §1)")
    tmp = tempfile.mkdtemp()
    try:
        for f in glob.glob(os.path.join(APP, "jellyfin/data/data/jellyfin.db*")):
            shutil.copy(f, tmp)
        c = sqlite3.connect(os.path.join(tmp, "jellyfin.db"))
        base = ("from BaseItems b where (b.Type like '%.Movie' or b.Type like '%.Episode') "
                "and b.IsVirtualItem=0 and b.Path is not null")
        total = c.execute("select count(*) " + base).fetchone()[0]
        missing = c.execute("select Path, DateCreated " + base + " and not exists (select 1 from KeyframeData k where k.ItemId=b.Id) order by DateCreated desc").fetchall()
        c.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out("OK" if not missing else "WARN", f"{total - len(missing)} of {total} videos have a list")
    for path, created in missing[:8]:
        h = age(created) if created else 99
        out("INFO" if h < 1.5 else "WARN", f"    no list: {path.split('/')[-1][:80]} (added {h:.0f} h ago)")


def onimport():
    head("Keyframes on import (Radarr / Sonarr)")
    repo_script = open(os.path.join(REPO, "scripts/keyframes-on-import.sh"), "rb").read()
    for app in ARR:
        try:
            conns = {n["name"]: n for n in arr(app, "/notification")}
        except Exception as e:
            out("FAIL", f"{app}: API not reachable ({e})")
            continue
        for name in ("Jellyfin", "Keyframes on import"):
            n = conns.get(name)
            ok = n and n.get("onDownload") and n.get("onUpgrade")
            out("OK" if ok else "FAIL", f"{app}: connection '{name}' on import + upgrade")
        d = os.path.join(APP, app, "scripts")
        inst = os.path.join(d, "keyframes-on-import.sh")
        same = os.path.exists(inst) and open(inst, "rb").read() == repo_script
        out("OK" if same else "WARN", f"{app}: installed script matches the repo" + ("" if same else " (copy scripts/keyframes-on-import.sh there)"))
        key = os.path.join(d, "jellyfin.key")
        out("OK" if os.path.exists(key) and os.path.getsize(key) else "FAIL", f"{app}: jellyfin.key present")
        log = os.path.join(d, "keyframes-on-import.log")
        lines = open(log).read().splitlines() if os.path.exists(log) else []
        week = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
        recent = [l for l in lines if l[:10] >= week]
        done = sum(" done (" in l for l in recent)
        gave = [l for l in recent if "GAVE UP" in l]
        warn = [l for l in recent if "WARN" in l]
        out("WARN" if gave or warn else "OK", f"{app}: last 7 days: {done} done, {len(gave)} gave up, {len(warn)} warnings")
        for l in (gave + warn)[-3:]:
            out("INFO", "    " + l[:150])
        if lines:
            out("INFO", f"{app}: last log line: {lines[-1][:140]}")
        jobs = sh("docker", "exec", app, "pgrep", "-f", "keyframes-on-import.sh --wait").split()
        if jobs:
            out("INFO", f"{app}: {len(jobs)} job(s) waiting now")


def startup():
    head("Start-up scripts (player patches, buttons)")
    web = "/usr/share/jellyfin/web"
    checks = [
        ("dub fix 3: tracks counted inside the file", f"grep -l 'Audio\"===e.Type&&!e.IsExternal' {web}/htmlVideoPlayer-plugin.*.chunk.js | wc -l", lambda v: int(v or 0) >= 1),
        ("dub fix 4: outside voice file asks for a new stream", f"grep -c 'if(!r||r.IsExternal)return!1' {web}/main.jellyfin.bundle.js", lambda v: int(v or 0) == 1),
        ("dub fix 5: patched files renamed (xa3)", f"grep -c 'bundle.js?[0-9a-f]*-xa3' {web}/index.html", lambda v: int(v or 0) >= 1),
        ("dub fix 6: dub streams copy from the film's start (ffmpeg wrapper)", "grep -c dub-remux-from-start /usr/lib/jellyfin-ffmpeg/ffmpeg", lambda v: int(v or 0) >= 1),
        ("Vocabox button", f"grep -c data-vocabox {web}/index.html", lambda v: int(v or 0) == 1),
        ("subtitle report button", f"grep -c data-sub-report {web}/index.html", lambda v: int(v or 0) == 1),
    ]
    for label, cmd, good in checks:
        v = sh("docker", "exec", "jellyfin", "sh", "-c", cmd).strip()
        try:
            ok = good(v.splitlines()[-1] if v else "0")
        except ValueError:
            ok = False
        out("OK" if ok else "FAIL", label)
    logs = subprocess.run(["docker", "logs", "jellyfin"], capture_output=True, text=True).stdout.splitlines()
    logs += subprocess.run(["docker", "logs", "jellyfin"], capture_output=True, text=True).stderr.splitlines()
    bad = {l for l in logs if re.match(r"^\[(external-audio-fix|vocabox|sub-report)\].*(not found|could not|not renamed|not tagged)", l)}
    for l in sorted(bad)[:5]:
        out("FAIL", "start-up log: " + l)
    # The live scripts run from appdata/ (not in git); the repo copies are what CI tests.
    repo = Path(__file__).resolve().parent.parent
    for name in ("40-external-audio-fix.sh", "45-dub-remux-from-start.sh"):
        live = repo / "appdata/jellyfin/custom-cont-init.d" / name
        copy = repo / "services/jellyfin/custom-cont-init.d" / name
        same = live.is_file() and copy.is_file() and live.read_bytes() == copy.read_bytes()
        out("OK" if same else "FAIL", f"{name}: live copy matches the repo (tested by CI)" if same
            else f"{name}: live copy differs from services/jellyfin/custom-cont-init.d/ (copy it over, then push so CI tests it)")


def dubs():
    head("Tellio voice-over files (.vie.mka)")
    media = "/mnt/hdd/film-data/media"
    found = sorted(glob.glob(os.path.join(media, "**", "*.vie.mka"), recursive=True))
    if not found:
        out("INFO", "no dubs")
    vids = (".mp4", ".mkv", ".m4v", ".avi")
    for f in found:
        stem = f[: -len(".vie.mka")]
        video = next((stem + e for e in vids if os.path.exists(stem + e)), None)
        name = os.path.basename(stem)[:70]
        if not video:
            out("WARN", f"{name}: no video with this name (Radarr upgrade left it behind? OPS §6, §15)")
            continue
        newer = os.path.getmtime(video) > os.path.getmtime(f)
        old = os.path.getmtime(f) < datetime(2026, 12, 16, 5, 0, tzinfo=timezone.utc).timestamp()
        msg = f"{name}: {os.path.getsize(f) / 1e6:.0f} MB"
        if newer:
            out("WARN", msg + ", video is newer than the dub: was it replaced? check timing")
        elif old:
            out("WARN", msg + ", made before the 0.1 s seek points: run dub.py again (OPS §6)")
        else:
            out("OK", msg)
    tellio = "/mnt/ssd/tellio/films"
    if os.path.isdir(tellio):
        work = sorted(os.listdir(tellio))
        out("INFO", f"Tellio work folders: {', '.join(work) or 'none'}")


def library():
    head("Library options (images)")
    for f in sorted(glob.glob(os.path.join(APP, "jellyfin/data/root/default/*/options.xml"))):
        x = open(f).read()
        flag = lambda k: (re.search(f"<{k}>([^<]*)", x) or [None, "?"])[1]
        out("INFO", f"{f.split('/')[-2]:<10} seek previews (trickplay): {flag('EnableTrickplayImageExtraction')}, chapter images: {flag('EnableChapterImageExtraction')}")


def sessions():
    head("Playing now")
    now = [s for s in jf("/Sessions?activeWithinSeconds=600") if s.get("NowPlayingItem")]
    if not now:
        out("INFO", "nobody is playing")
    for s in now:
        ps, ti = s.get("PlayState", {}), s.get("TranscodingInfo") or {}
        reasons = ",".join(ti.get("TranscodeReasons", [])) or "-"
        out("INFO", f"{s.get('UserName')} on {s.get('Client')} {s.get('ApplicationVersion')}: {s['NowPlayingItem'].get('Name')}, "
                    f"{ps.get('PlayMethod')}, audio #{ps.get('AudioStreamIndex')}, subs #{ps.get('SubtitleStreamIndex')}, why: {reasons}")


def errors():
    head("Jellyfin log errors today")
    logs = sorted(glob.glob(os.path.join(APP, "jellyfin/log/log_*.log")))
    if not logs:
        out("WARN", "no log file")
        return
    errs = [l for l in open(logs[-1], errors="replace") if "] [ERR] " in l]
    counts = {}
    for l in errs:
        msg = re.sub(r"^\[[^]]*\] \[ERR\] \[\d+\] ", "", l.strip())
        msg = re.sub(r"[0-9a-f]{32}|\d+(\.\d+)?", "#", msg)[:140]
        counts[msg] = counts.get(msg, 0) + 1
    out("OK" if len(errs) < 50 else "WARN", f"{len(errs)} error lines in {os.path.basename(logs[-1])}")
    for msg, n in sorted(counts.items(), key=lambda x: -x[1])[:5]:
        out("INFO", f"    {n:>4} x {msg}")


# --------------------------------------------------------------------------
# Jobs
MEDIA = "/mnt/hdd/film-data/media"
VIDEO_EXT = (".mp4", ".mkv", ".m4v", ".avi")


def jf_post(path):
    key = open(os.path.join(APP, "radarr/scripts/jellyfin.key")).read().strip()
    req = urllib.request.Request(JF + path, data=b"", method="POST", headers={"Authorization": f'MediaBrowser Token="{key}"'})
    urllib.request.urlopen(req, timeout=30).read()


def films(title):
    q = urllib.parse.quote(title)
    items = jf(f"/Items?Recursive=true&IncludeItemTypes=Movie&SearchTerm={q}&Fields=Path,MediaStreams")["Items"]
    exact = [i for i in items if i["Name"].lower() == title.lower()]
    return exact or items


def describe(i):
    st = i.get("MediaStreams", [])
    subs = sorted({(s.get("Language") or "?") + ("" if s.get("IsExternal") else "(inside)") for s in st if s["Type"] == "Subtitle"})
    vi = any((s.get("Language") or "").startswith("vi") for s in st if s["Type"] == "Subtitle")
    dub = any(s.get("IsExternal") and s["Type"] == "Audio" for s in st)
    return vi, dub, f"{i.get('ProductionYear', '????')}  {i['Name']:<45} vi-sub: {'yes' if vi else 'NO ':<3}  dub: {'yes' if dub else 'no '}  subs: {','.join(subs) or '-'}"


def do_find(title):
    for i in films(title):
        print(describe(i)[2])
        print(f"      {i['Path']}")


def do_person(name):
    q = urllib.parse.quote(name)
    people = jf(f"/Persons?searchTerm={q}")["Items"]
    if not people:
        sys.exit(f"no person matching {name!r} (try the English name, e.g. Stephen Chow)")
    p = people[0]
    print(f"{p['Name']} ({len(people)} match(es), using the first)")
    items = jf(f"/Items?Recursive=true&PersonIds={p['Id']}&IncludeItemTypes=Movie,Series&Fields=MediaStreams,People&SortBy=ProductionYear")["Items"]
    vi_n = 0
    for i in items:
        vi, dub, line = describe(i)
        roles = "+".join(sorted({x["Type"] for x in i.get("People", []) if x["Id"] == p["Id"]}))
        vi_n += vi
        print(f"{line}  ({roles})")
    print(f"{len(items)} titles, {vi_n} with a Vietnamese subtitle")


def do_refresh(title):
    found = films(title)
    if len(found) != 1:
        sys.exit(f"{len(found)} films match {title!r}: " + "; ".join(i["Name"] for i in found[:6]))
    i = found[0]
    before = len(i.get("MediaStreams", []))
    jf_post(f"/Items/{i['Id']}/Refresh?metadataRefreshMode=Default&imageRefreshMode=None")
    for _ in range(20):
        time.sleep(3)
        now = jf(f"/Items?Ids={i['Id']}&Fields=MediaStreams")["Items"][0]
        if len(now.get("MediaStreams", [])) != before:
            break
    for s in now.get("MediaStreams", []):
        if s["Type"] in ("Audio", "Subtitle"):
            print(f"  {s['Type'].lower():<8} {s['Index']}: {s.get('DisplayTitle')}{'  (file)' if s.get('IsExternal') else ''}")


def do_keyframes():
    t = next(x for x in jf("/ScheduledTasks") if x["Key"] == "KeyframeExtraction")
    if t["State"] != "Running":
        jf_post(f"/ScheduledTasks/Running/{t['Id']}")
        print("started Keyframe Extractor")
    start = time.time()
    while True:
        time.sleep(10)
        t = next(x for x in jf("/ScheduledTasks") if x["Key"] == "KeyframeExtraction")
        if t["State"] != "Running":
            break
        print(f"  {t.get('CurrentProgressPercentage') or 0:.0f}% after {time.time() - start:.0f} s", flush=True)
    print(f"done: {t['LastExecutionResult']['Status']} in {time.time() - start:.0f} s")
    keyframes()


def do_speechsync(title, srt=None):
    found = films(title)
    if len(found) != 1:
        sys.exit(f"{len(found)} films match {title!r}: " + "; ".join(i["Name"] for i in found[:6]))
    video = found[0]["Path"]
    host_dir = os.path.dirname(video).replace("/data/media", MEDIA, 1)
    if not srt:
        subs = sorted(f for f in os.listdir(host_dir) if re.search(r"\.(vi|vie)(\.hi)?\.srt$", f) and ".AI." not in f)
        if not subs:
            sys.exit("no Vietnamese .srt beside the video")
        srt = os.path.join(host_dir, subs[0])
    text = open(srt, encoding="utf-8-sig", errors="replace").read()
    cues = [int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / 1000
            for m in re.finditer(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->", text)]
    dur = float(sh("docker", "exec", "jellyfin", "/usr/lib/jellyfin-ffmpeg/ffprobe", "-v", "error",
                   "-show_entries", "format=duration", "-of", "csv=p=0", video).strip() or 0)
    print(f"{os.path.basename(srt)}: {len(cues)} lines, last at {cues[-1] / 60:.1f} min; film {dur / 60:.1f} min")
    for frac in (0.25, 0.5, 0.75):
        st = int(dur * frac)
        log = subprocess.run(["docker", "exec", "jellyfin", "/usr/lib/jellyfin-ffmpeg/ffmpeg", "-nostats", "-v", "info",
                              "-ss", str(st), "-t", "120", "-i", video, "-vn", "-af",
                              "highpass=f=200,lowpass=f=3500,silencedetect=n=-32dB:d=0.25", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=300).stderr
        on = [st + float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
        cs = [c for c in cues if st + 2 < c < st + 118]
        best = max(((k / 100, sum(any(abs(c + k / 100 - o) < 0.3 for o in on) for c in cs)) for k in range(-1000, 1001, 2)), key=lambda x: x[1])
        zero = sum(any(abs(c - o) < 0.3 for o in on) for c in cs)
        level = "OK" if abs(best[0]) <= 0.3 or best[1] <= zero else "WARN"
        out(level, f"{st // 60:4d} min: {len(cs)} lines; {zero} start with speech as they are; best shift {best[0]:+.2f} s ({best[1]} lines)")
    print("A best shift near 0 at all three spots means in sync. A steady shift means a constant offset;\n"
          "different shifts mean a different cut: use /retime-subtitles. Few lines matching anywhere: music or noise, read the lines.")


JOBS = {"find": do_find, "person": do_person, "refresh": do_refresh, "keyframes": do_keyframes, "speechsync": do_speechsync}

SECTIONS = {f.__name__: f for f in (container, disk, tasks, keyframes, onimport, startup, dubs, library, sessions, errors)}

if __name__ == "__main__":
    os.chdir(REPO)
    if sys.argv[1:2] == ["do"]:
        if len(sys.argv) < 3 or sys.argv[2] not in JOBS:
            sys.exit(f"jobs: {' '.join(JOBS)}")
        JOBS[sys.argv[2]](*sys.argv[3:])
        sys.exit(1 if fails else 0)
    for name in sys.argv[1:] or SECTIONS:
        try:
            SECTIONS[name]()
        except KeyError:
            sys.exit(f"unknown section {name}; choose from: {' '.join(SECTIONS)}")
        except Exception as e:
            out("FAIL", f"{name}: check itself failed: {e}")
    print(f"\n{'FAIL: ' + str(fails) + ' problem(s)' if fails else 'No failures.'}")
    sys.exit(1 if fails else 0)
