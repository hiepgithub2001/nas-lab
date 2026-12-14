"""Runs the real service against a stand-in Jellyfin. python3 -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
MEDIA = TMP / "media"
MEDIA.mkdir()
SUB = MEDIA / "Film.vi.srt"
ITEM = "a" * 32
USERS = {"v" * 32: ("viewer", False), "w" * 32: ("second", False), "d" * 32: ("boss", True)}


class FakeJellyfin(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        token = self.headers["Authorization"].split('"')[1]
        if token not in USERS:
            return self.send(401, {})
        name, admin = USERS[token]
        if self.path == "/Users/Me":
            return self.send(200, {"Id": name, "Name": name, "Policy": {"IsAdministrator": admin}})
        if self.path.startswith("/Sessions"):
            return self.send(200, [{"DeviceId": "dev 1", "UserId": name, "NowPlayingItem": {"Id": ITEM},
                                    "PlayState": {"MediaSourceId": ITEM, "SubtitleStreamIndex": 3}}])
        if self.path.startswith(f"/Items/{ITEM}"):
            return self.send(200, {"Name": "Film", "ProductionYear": 2023, "Type": "Movie", "MediaSources": [{
                "Id": ITEM, "Path": str(MEDIA / "Film.mkv"), "MediaStreams": [
                    {"Type": "Video", "Index": 0},
                    {"Type": "Subtitle", "Index": 2, "DisplayTitle": "English", "Language": "eng"},
                    {"Type": "Subtitle", "Index": 3, "DisplayTitle": "Vietnamese", "Language": "vie",
                     "IsExternal": True, "Path": str(SUB)}]}]})
        self.send(404, {})


fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeJellyfin)
os.environ.update(JELLYFIN_URL=f"http://127.0.0.1:{fake.server_port}", DB_PATH=str(TMP / "r.db"), MEDIA_ROOT=str(MEDIA))
sys.path.insert(0, str(Path(__file__).parents[1]))
import server  # noqa: E402

server.Handler.log_message = lambda *a: None
app = server.make_server(0)
for s in (fake, app):
    threading.Thread(target=s.serve_forever, daemon=True).start()
V, W, D = USERS


def call(path, token=None, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{app.server_port}{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


class Reports(unittest.TestCase):
    def setUp(self):
        SUB.write_text("one")
        with server.db() as con:
            con.execute("DELETE FROM reports")
        self.now = call("/api/now", V, {"device": "dev 1"})[1]
        self.keys = [t["key"] for t in self.now["tracks"]]

    def report(self, token=V, keys=None, **extra):
        return call("/api/reports", token, {"item_id": ITEM, "source_id": ITEM, "position_s": 2530.7,
                                            "tracks": self.keys if keys is None else keys, **extra})

    def test_now_marks_the_playing_track(self):
        self.assertEqual(self.now["title"], "Film (2023)")
        self.assertEqual([(t["label"], t["playing"]) for t in self.now["tracks"]],
                         [("English", False), ("Vietnamese", True)])

    def test_now_hides_paths_and_needs_this_device(self):
        self.assertNotIn(str(MEDIA), json.dumps(self.now))
        self.assertEqual(call("/api/now", V, {"device": "other"})[0], 409)

    def test_multi_select_is_grouped_and_repeat_counts_once(self):
        self.assertEqual(self.report(), (200, {"saved": 2}))
        self.report()
        self.report(W, self.keys[1:])
        films = call("/api/reports", D)[1]["films"]
        self.assertEqual(len(films), 1)
        people = {s["label"]: sorted(s["people"]) for s in films[0]["subs"]}
        self.assertEqual(people, {"English": ["viewer"], "Vietnamese": ["second", "viewer"]})

    def test_resolving_one_subtitle_leaves_the_other_and_allows_a_new_report(self):
        self.report()
        self.assertEqual(call("/api/resolve", D, {"item_id": ITEM, "key": self.keys[1], "status": "fixed"}),
                         (200, {"updated": 1}))
        self.assertEqual(call("/api/reports", D)[1]["counts"], {"new": 1, "fixed": 1, "rejected": 0})
        self.report(keys=self.keys[1:])
        self.assertEqual(call("/api/reports", D)[1]["counts"], {"new": 2, "fixed": 1, "rejected": 0})

    def test_replaced_file_is_flagged(self):
        self.report(keys=self.keys[1:])
        self.assertFalse(call("/api/reports", D)[1]["films"][0]["subs"][0]["replaced"])
        SUB.write_text("two")
        self.assertTrue(call("/api/reports", D)[1]["films"][0]["subs"][0]["replaced"])

    def test_access(self):
        self.assertEqual(self.report(token=None)[0], 401)
        self.assertEqual(self.report(token="x" * 32)[0], 401)
        self.assertEqual(call("/api/reports", V)[0], 403)
        self.assertEqual(call("/api/resolve", V, {"item_id": ITEM, "key": "k", "status": "fixed"})[0], 403)

    def test_bad_input(self):
        self.assertEqual(self.report(keys=[])[0], 400)
        self.assertEqual(self.report(keys=["nope"])[0], 409)
        self.assertEqual(self.report(item_id="../Users")[0], 400)
        self.assertEqual(call("/api/reports", V, [1])[0], 400)

    def test_never_reads_outside_media(self):
        self.assertIsNone(server.fingerprint("/etc/hostname"))
        self.assertIsNone(server.fingerprint(str(MEDIA / "../r.db")))


if __name__ == "__main__":
    unittest.main()
