"""Subtitle reports: receives "this subtitle is wrong" from the Jellyfin player.

Standard library only, so it runs in a stock python image with no build step.
It holds no Jellyfin credentials: every call carries the viewer's own token,
which is checked against Jellyfin, and Jellyfin decides what they may see.
"""
import hashlib
import json
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

JELLYFIN = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096").rstrip("/")
DB = os.environ.get("DB_PATH", "/data/reports.db")
MEDIA = Path(os.environ.get("MEDIA_ROOT", "/data/media"))
STATIC = Path(__file__).parent / "static"
PAGES = {
    "/": ("admin.html", "text/html; charset=utf-8"),
    "/report.js": ("report.js", "text/javascript; charset=utf-8"),
}
CLIENT = 'MediaBrowser Client="Subtitle reports", Device="sub-report", DeviceId="sub-report", Version="1.0"'
ID = re.compile(r"[0-9a-fA-F-]{32,36}")
MAX_BODY = 32 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY,
  item_id TEXT NOT NULL, source_id TEXT NOT NULL,
  title TEXT NOT NULL, video_path TEXT,
  sub_key TEXT NOT NULL, sub_label TEXT NOT NULL, sub_lang TEXT, sub_path TEXT,
  sub_hash TEXT,
  user_id TEXT NOT NULL, user_name TEXT NOT NULL,
  position_s INTEGER,
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','fixed','rejected')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  resolved_at TEXT, resolved_by TEXT
);
-- One open report per person per subtitle; a new one is allowed once resolved.
CREATE UNIQUE INDEX IF NOT EXISTS one_open ON reports (item_id, sub_key, user_id)
  WHERE status = 'new';
"""


class Refused(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def db():
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def jellyfin(path, token=None, body=None):
    auth = f'MediaBrowser Token="{token}"' if token else CLIENT
    req = urllib.request.Request(
        JELLYFIN + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": auth, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise Refused(401, "Jellyfin did not accept this login")
        if e.code in (400, 404):
            raise Refused(404, "Jellyfin does not have this item")
        raise Refused(502, f"Jellyfin answered {e.code}")
    except OSError:
        raise Refused(502, "Jellyfin is not reachable")


def title_of(item):
    if item.get("Type") == "Episode":
        s, e = item.get("ParentIndexNumber"), item.get("IndexNumber")
        number = f"S{s:02}E{e:02}" if s is not None and e is not None else ""
        return " · ".join(x for x in (item.get("SeriesName"), number, item.get("Name")) if x)
    year = item.get("ProductionYear")
    return item.get("Name", "?") + (f" ({year})" if year else "")


def tracks_of(item_id, source_id, token, user_id):
    """The item, the chosen media source, and its subtitles.

    Jellyfin's stream indexes shift when a sidecar is added or removed, so a
    subtitle is keyed by its file path where it has one.
    """
    item = jellyfin(f"/Items/{item_id}?userId={user_id}", token)
    sources = item.get("MediaSources") or []
    source = next((s for s in sources if s.get("Id") == source_id), sources[0] if sources else {})
    tracks = []
    for s in source.get("MediaStreams") or []:
        if s.get("Type") != "Subtitle":
            continue
        path = s.get("Path") if s.get("IsExternal") else None
        identity = path or f"{source.get('Id')}:{s.get('Index')}:{s.get('Language')}:{s.get('Title')}"
        tracks.append({
            "key": hashlib.sha256(identity.encode()).hexdigest()[:20],
            "index": s.get("Index"),
            "label": s.get("DisplayTitle") or s.get("Title") or s.get("Language") or "?",
            "lang": s.get("Language"),
            "path": path,
        })
    return item, source, tracks


def fingerprint(path):
    if not path:
        return None
    try:
        real = Path(path).resolve()
        if not real.is_relative_to(MEDIA.resolve()):
            return None
        return hashlib.sha256(real.read_bytes()).hexdigest()
    except OSError:
        return None


def now_playing(token, user, body):
    device = str(body.get("device") or "")
    sessions = jellyfin("/Sessions?deviceId=" + urllib.parse.quote(device, safe=""), token)
    mine = next((s for s in sessions if s.get("DeviceId") == device
                 and s.get("UserId") == user["Id"] and s.get("NowPlayingItem")), None)
    if not mine:
        raise Refused(409, "Nothing is playing on this device")
    play = mine.get("PlayState") or {}
    item_id = mine["NowPlayingItem"]["Id"]
    item, source, tracks = tracks_of(item_id, play.get("MediaSourceId"), token, user["Id"])
    return {
        "item_id": item_id,
        "source_id": source.get("Id") or item_id,
        "title": title_of(item),
        "tracks": [{"key": t["key"], "label": t["label"],
                    "playing": t["index"] == play.get("SubtitleStreamIndex")} for t in tracks],
    }


def save_report(token, user, body):
    item_id, source_id = str(body.get("item_id") or ""), str(body.get("source_id") or "")
    keys = body.get("tracks")
    if not ID.fullmatch(item_id) or not isinstance(keys, list) or not keys:
        raise Refused(400, "Choose at least one subtitle")
    position = body.get("position_s")
    position = int(position) if type(position) in (int, float) and 0 <= position < 1e6 else None
    # Everything stored comes from Jellyfin, not from the browser.
    item, source, tracks = tracks_of(item_id, source_id, token, user["Id"])
    chosen = [t for t in tracks if t["key"] in keys]
    if not chosen:
        raise Refused(409, "Those subtitles have changed, open the panel again")
    with closing(db()) as con, con:
        for t in chosen:
            con.execute(
                """INSERT INTO reports (item_id, source_id, title, video_path, sub_key, sub_label,
                     sub_lang, sub_path, sub_hash, user_id, user_name, position_s)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT (item_id, sub_key, user_id) WHERE status = 'new'
                   DO UPDATE SET position_s = excluded.position_s, sub_hash = excluded.sub_hash""",
                (item_id, source.get("Id") or item_id, title_of(item), source.get("Path"), t["key"],
                 t["label"], t["lang"], t["path"], fingerprint(t["path"]), user["Id"], user["Name"],
                 position))
    return {"saved": len(chosen)}


def list_reports(status):
    with closing(db()) as con:
        rows = con.execute("SELECT * FROM reports WHERE status = ? ORDER BY created_at DESC, id DESC",
                           (status,)).fetchall()
        counts = dict(con.execute("SELECT status, COUNT(DISTINCT item_id || sub_key) FROM reports GROUP BY status"))
    films = {}
    for r in rows:
        film = films.setdefault(r["item_id"], {
            "item_id": r["item_id"], "title": r["title"], "last": r["created_at"], "subs": {}})
        sub = film["subs"].setdefault(r["sub_key"], {
            "key": r["sub_key"], "label": r["sub_label"], "path": r["sub_path"],
            "people": [], "at": [], "replaced": False})
        if r["user_name"] not in sub["people"]:
            sub["people"].append(r["user_name"])
        if r["position_s"] is not None:
            sub["at"].append(r["position_s"])
        # The file on disk is no longer the one this person complained about.
        if status == "new" and r["sub_hash"] and fingerprint(r["sub_path"]) != r["sub_hash"]:
            sub["replaced"] = True
    for f in films.values():
        f["subs"] = list(f["subs"].values())
    return {"films": list(films.values()), "counts": {s: counts.get(s, 0) for s in ("new", "fixed", "rejected")}}


def resolve(user, body):
    if body.get("status") not in ("fixed", "rejected"):
        raise Refused(400, "Unknown status")
    with closing(db()) as con, con:
        n = con.execute(
            """UPDATE reports SET status = ?, resolved_by = ?,
                 resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')
               WHERE item_id = ? AND sub_key = ? AND status = 'new'""",
            (body["status"], user["Name"], str(body.get("item_id")), str(body.get("key")))).rowcount
    return {"updated": n}


def login(body):
    r = jellyfin("/Users/AuthenticateByName", body={
        "Username": str(body.get("username") or ""), "Pw": str(body.get("password") or "")})
    if not r["User"].get("Policy", {}).get("IsAdministrator"):
        raise Refused(403, "Only Jellyfin admins can open this list")
    return {"token": r["AccessToken"], "name": r["User"]["Name"]}


class Handler(BaseHTTPRequestHandler):
    timeout = 20
    server_version = "sub-report"

    def reply(self, code, data, kind="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        # The player page is on Jellyfin's port, hence another origin. Safe to
        # open: access rests on the token in the header, never on cookies.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.end_headers()
        self.wfile.write(raw)

    def user(self, admin=False):
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if not re.fullmatch(r"[A-Za-z0-9]{16,128}", token):
            raise Refused(401, "Sign in first")
        me = jellyfin("/Users/Me", token)
        if admin and not me.get("Policy", {}).get("IsAdministrator"):
            raise Refused(403, "Only Jellyfin admins can open this list")
        return token, me

    def body(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 <= size <= MAX_BODY:
                raise Refused(413, "Too large")
            data = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            raise Refused(400, "Not valid JSON")
        if not isinstance(data, dict):
            raise Refused(400, "Not valid JSON")
        return data

    def handle_api(self, work):
        try:
            self.reply(200, work())
        except Refused as e:
            self.reply(e.code, {"error": str(e)})
        except Exception as e:
            self.log_error("failed: %r", e)
            self.reply(500, {"error": "Something went wrong"})

    def do_OPTIONS(self):
        self.reply(200, b"", "text/plain")

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path in PAGES:
            name, kind = PAGES[url.path]
            return self.reply(200, (STATIC / name).read_bytes(), kind)
        if url.path == "/health":
            return self.reply(200, {"ok": True})
        if url.path == "/api/reports":
            def work():
                self.user(admin=True)
                status = urllib.parse.parse_qs(url.query).get("status", ["new"])[0]
                return list_reports(status)
            return self.handle_api(work)
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        def work():
            body = self.body()
            if self.path == "/api/login":
                return login(body)
            if self.path == "/api/now":
                return now_playing(*self.user(), body)
            if self.path == "/api/reports":
                return save_report(*self.user(), body)
            if self.path == "/api/resolve":
                return resolve(self.user(admin=True)[1], body)
            raise Refused(404, "Not found")
        self.handle_api(work)


def make_server(port):
    with closing(db()) as con, con:
        con.executescript(SCHEMA)
    return ThreadingHTTPServer(("", port), Handler)


if __name__ == "__main__":
    print("sub-report listening on 8098", flush=True)
    make_server(8098).serve_forever()
