"""Tests for season_pack_limit.py, with a stand-in for Sonarr's API on 127.0.0.1. No network; a few seconds.

    python3 deploy/mediaserver/tests/test_season_pack_limit.py

The stand-in follows Sonarr 4.0.20.3014: its source, and the real one asked the same things side by side (2026-12-22).
"""
import copy
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "season_pack_limit.py"
KEY = "0123456789abcdef0123456789abcdef"
SINGLE, BATCH, PACK = 1, 2, 3     # Sonarr's release types
GB = 1024 ** 3


def field(name, **more):
    return {"order": 0, "name": name, "label": name.title(), "type": "number", "privacy": "normal", **more}


def condition(kind, called, *fields):
    return {"implementation": kind, "implementationName": called, "infoLink": "https://wiki.servarr.com/sonarr",
            "negate": False, "required": False, "fields": list(fields)}


SCHEMA = [
    condition("ReleaseTitleSpecification", "Release Title", field("value")),
    condition("ReleaseTypeSpecification", "Release Type", field("value", selectOptions=[
        {"value": i, "name": n} for i, n in enumerate(("Unknown", "Single Episode", "Multi-Episode", "Season Pack"))])),
    condition("SizeSpecification", "Size", field("min", unit="GB"), field("max", unit="GB")),
]


def title_format(number, name):
    return {"id": number, "name": name, "includeCustomFormatWhenRenaming": False, "specifications": [
        {"name": "words", **condition("ReleaseTitleSpecification", "Release Title", field("value", value="x"))}]}


def profile(number, name, minimum, english):
    return {"name": name, "upgradeAllowed": False, "cutoff": 1001, "items": [
        {"quality": {"id": 1, "name": "SDTV"}, "items": [], "allowed": False},
        {"name": "720p", "items": [{"quality": {"id": 5, "name": "WEBDL-720p"}, "items": [], "allowed": True}],
         "allowed": True, "id": 1000},
        {"name": "1080p", "items": [{"quality": {"id": i, "name": f"{n}-1080p"}, "items": [], "allowed": True}
                                    for i, n in ((9, "HDTV"), (3, "WEBDL"), (15, "WEBRip"), (7, "Bluray"))],
         "allowed": True, "id": 1001}],
        "minFormatScore": minimum, "cutoffFormatScore": 0, "minUpgradeFormatScore": 1, "formatItems": [
            {"format": 2, "name": "Prefer English", "score": english},
            {"format": 1, "name": "Reject cam", "score": -10000}], "id": number}


def limits(number, name, low, preferred, most):
    most = {"maxSize": most} if most else {}   # Sonarr leaves out what isn't limited
    return {"quality": {"id": 100 + number, "name": name}, "title": name, "weight": number, "minSize": low, **most,
            "preferredSize": preferred, "id": number}


def series(number, title, profile_id, seasons):
    return {"id": number, "title": title, "qualityProfileId": profile_id, "seasons": [
        {"seasonNumber": n, "statistics": {"episodeFileCount": files, "sizeOnDisk": int(gb * GB)}}
        for n, files, gb in seasons]}


def sonarr():
    """What the stand-in starts with. Profile 8 is what the series use, 9 only an import list, 4 nobody."""
    return {"customformat": [title_format(1, "Reject cam"), title_format(2, "Prefer English")],
            "qualityprofile": [profile(4, "HD-1080p", 0, 0), profile(8, "HD 1080p", -1000, 10),
                               profile(9, "Anime", -20000, 500)],
            "qualitydefinition": [limits(1, "WEBDL-720p", 1, 50, 80), limits(2, "HDTV-1080p", 2, 95, 90),
                                  limits(3, "WEBDL-1080p", 2, 400, None), limits(4, "WEBRip-1080p", 2, 95, 150),
                                  limits(5, "Bluray-1080p", 2, 95, 150), limits(6, "Raw-HD", 4, 95, None)],
            "series": [series(1, "Café Ωmega", 8, [(0, 2, 45), (1, 22, 63.8)]), series(2, "Small", 8, [(1, 25, 19)])],
            "importlist": [{"id": 1, "name": "a list", "qualityProfileId": 9}],
            "customformat/schema": SCHEMA, "system/status": {"version": "4.0.20.3014"}}


class Stand(http.server.BaseHTTPRequestHandler):
    """The calls the script makes, with what Sonarr checks and what it changes by itself."""

    def answer(self, code, body=None):
        raw = b"" if body is None else json.dumps(body, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def no(self, words):
        self.answer(400, [{"propertyName": "x", "errorMessage": words, "severity": "error"}])

    def do(self):
        now, method = self.server.now, self.command
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "null")
        path = self.path.removeprefix("/sonarr/api/v3/")
        if self.headers.get("X-Api-Key") != KEY or path == self.path:
            return self.answer(401)
        if method == "GET" and path in now:
            return self.answer(200, now[path])
        kind, _, number = path.partition("/")
        here = next((i for i, x in enumerate(now[kind]) if str(x["id"]) == number), None)
        if method == "GET":
            return self.answer(200, now[kind][here])
        self.server.writes.append(f"{method} {path}")
        if self.server.broken and self.server.broken[0] == self.server.writes[-1]:
            return self.answer(self.server.broken[1], {"message": "database is locked"})

        if kind == "customformat" and method in ("POST", "PUT"):
            if any(f["name"] == body["name"] and str(f["id"]) != number for f in now[kind]):
                return self.no("Must be unique.")
            for s in body["specifications"]:   # from here on they have every field spelled out, and 40.0 is 40
                like = next(x for x in SCHEMA if x["implementation"] == s["implementation"])
                sent = {f["name"]: int(f["value"]) if f["value"] % 1 == 0 else f["value"] for f in s["fields"]}
                s.update({k: like[k] for k in ("implementationName", "infoLink")},
                         fields=[{**f, "value": sent[f["name"]]} for f in like["fields"]])
        if method == "POST":
            self.server.last += 1
            now[kind].append({"id": self.server.last, **body})
            for p in now["qualityprofile"]:
                p["formatItems"].insert(0, {"format": self.server.last, "name": body["name"], "score": 0})
            return self.answer(201, now[kind][-1])
        if method == "DELETE":
            del now[kind][here]
            for p in now["qualityprofile"]:
                p["formatItems"] = [i for i in p["formatItems"] if str(i["format"]) != number]
                if not p["formatItems"]:
                    p.update(minFormatScore=0, cutoffFormatScore=0, minUpgradeFormatScore=1)
            return self.answer(200, {})
        if kind == "qualityprofile" and sorted(i["format"] for i in body["formatItems"]) != sorted(
                f["id"] for f in now["customformat"]):
            return self.no("All Custom Formats and no extra ones need to be present inside your Profile!")
        now[kind][here] = body
        self.answer(202, body)

    do_GET = do_POST = do_PUT = do_DELETE = do

    def log_message(self, *args):
        pass


def refused(now, profile_id, release_type, gb):
    """What Sonarr does with a release. A format matches when, in each kind of condition, no required one fails and at
    least one holds; the scores of all that match are added up, and must not be below the profile's minimum."""
    quality = next(p for p in now["qualityprofile"] if p["id"] == profile_id)
    scores = {i["format"]: i["score"] for i in quality["formatItems"]}
    total = scores[2]   # say it is in English, which counts in its favour
    for f in now["customformat"]:
        kinds = {}
        for s in f["specifications"]:
            v = {x["name"]: x["value"] for x in s["fields"]}
            holds = {"SizeSpecification": lambda: v["min"] < gb <= v["max"],
                     "ReleaseTypeSpecification": lambda: v["value"] == release_type}.get(s["implementation"], bool)()
            kinds.setdefault(s["implementation"], []).append((s["required"], holds != s["negate"]))
        if all(any(h for _, h in k) and all(h for required, h in k if required) for k in kinds.values()):
            total += scores[f["id"]]
    return total < quality["minFormatScore"]


class SeasonPackLimit(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.script = pathlib.Path(shutil.copy(SCRIPT, self.tmp))   # a copy: it saves next to itself
        self.saved = self.tmp / "season_pack_limit.saved.json"
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stand)
        self.server.now, self.server.writes, self.server.last, self.server.broken = sonarr(), [], 6, None
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.config(KEY)

    def config(self, key):
        (self.tmp / "config.xml").write_text(
            f"<Config><Port>{self.server.server_port}</Port><UrlBase>/sonarr</UrlBase><ApiKey>{key}</ApiKey></Config>")

    def run_it(self, *args, ends=0):
        """Its output (as a Windows console takes it) and the changes it asked for. The key may never show up."""
        del self.server.writes[:]
        env = {**os.environ, "SONARR_CONFIG": str(self.tmp / "config.xml"), "PYTHONIOENCODING": "cp1252"}
        r = subprocess.run([sys.executable, str(self.script), *args], capture_output=True, encoding="cp1252", env=env)
        self.assertEqual(r.returncode, ends, r.stdout + r.stderr)
        files = "".join(f.read_text(encoding="utf-8") for f in self.tmp.glob("*.json"))
        self.assertNotIn(KEY, r.stdout + r.stderr + files)
        return r.stdout + r.stderr, list(self.server.writes)

    def test_looking(self):
        out, writes = self.run_it()
        self.assertEqual((writes, self.server.now, self.saved.exists()), ([], sonarr(), False))
        for line in ("Sonarr 4.0.20.3014", "HD 1080p (id 8): 2 series", "Anime (id 9): 0 series, an import list",
                     "not in use, left alone: HD-1080p", "1 / 50 / 80: WEBDL-720p", "2 / 400 / none: WEBDL-1080p",
                     "Seasons on disk over 40 GB: 2. They stay.",
                     "63.8 GB  Café ?mega, season 1 (22 files, 2.9 GB each)", "25 x 24 min: 1.6 GB (9.5 Mbit/s)",
                     "--apply would change this, and nothing else:",
                     "release type Season Pack or Multi-Episode, and size over 40 GB",
                     'profile "HD 1080p": score -10000 for it, below the minimum there (-1000)',
                     'profile "Anime": score -20501 for it, below the minimum there (-20000)'):
            self.assertIn(line, out)
        self.assertNotIn("MB per minute\n", out.split("--apply would")[1])

    def test_apply_refuses_big_packs_and_nothing_else(self):
        self.assertFalse(refused(self.server.now, 8, PACK, 81.2))
        out, writes = self.run_it("--apply")
        self.assertIn("Checked: Sonarr has it all.", out)
        self.assertEqual(writes, ["POST customformat", "PUT qualityprofile/8", "PUT qualityprofile/9"])
        for used in (8, 9):
            for kind in (PACK, BATCH):
                for gb in (19, 25, 40, 40.01, 81.2, 200):
                    self.assertEqual(refused(self.server.now, used, kind, gb), gb > 40, (used, kind, gb))
            self.assertFalse(refused(self.server.now, used, SINGLE, 45))
        self.assertFalse(refused(self.server.now, 4, PACK, 81.2))

        saved = self.saved.read_bytes()
        out, writes = self.run_it("--apply")
        self.assertIn("Nothing to change: the rule is on, at 40 GB.", out)
        self.assertEqual((writes, self.saved.read_bytes()), ([], saved))

    def test_undo(self):
        self.run_it("--apply", "--caps")
        self.assertNotEqual(self.server.now, sonarr())
        for more in (["--caps"], ["--ceiling", "60"]):   # it would look as if only that is undone
            out, writes = self.run_it("--undo", *more, ends=2)
            self.assertEqual(writes, [])
            self.assertIn("--undo puts everything back", out)
        out, _ = self.run_it("--undo")
        self.assertIn("are exactly as they were on", out)
        self.assertEqual((self.server.now, self.saved.exists()), (sonarr(), False))
        out, writes = self.run_it("--undo", ends=1)
        self.assertEqual(writes, [])
        self.assertIn("nothing to put back", out)

    def test_undo_when_it_was_the_only_custom_format(self):
        self.server.now["customformat"] = []
        for p in self.server.now["qualityprofile"]:
            p["formatItems"] = []
        was = copy.deepcopy(self.server.now)
        self.run_it("--apply")
        self.run_it("--undo")
        self.assertEqual(self.server.now, was)
        self.run_it("--apply")
        self.server.broken = "PUT qualityprofile/8", 500   # the format is gone, the minimum score not back yet
        self.run_it("--undo", ends=1)
        self.server.broken = None
        out, _ = self.run_it("--undo")
        self.assertIn("are exactly as they were on", out)
        self.assertEqual(self.server.now, was)

    def test_another_ceiling(self):
        self.run_it("--apply", "--ceiling", "60", "--caps")
        self.assertEqual([refused(self.server.now, 8, PACK, gb) for gb in (55, 61)], [False, True])
        out, writes = self.run_it("--apply")
        self.assertEqual(writes, [])
        self.assertIn("the rule is on, at 60 GB", out)
        out, writes = self.run_it("--apply", "--ceiling", "50")
        self.assertEqual(writes, ["PUT customformat/7"])
        self.assertIn("size over 50 GB (now 60)", out)
        self.assertTrue(refused(self.server.now, 8, PACK, 55))
        out, _ = self.run_it("--undo")   # to what was there before the first --apply, caps and all
        self.assertIn("are exactly as they were on", out)
        self.assertEqual(self.server.now, sonarr())
        for bad in ("0", "-1", "nan", "5000", "forty"):
            self.run_it("--apply", "--ceiling=" + bad, ends=2)
            self.assertEqual(self.server.writes, [])

    def test_caps_only_ever_lower(self):
        self.run_it("--apply")
        out, writes = self.run_it("--apply", "--caps")
        self.assertEqual(writes, [f"PUT qualitydefinition/{i}" for i in (3, 4, 5)])
        self.assertIn("WEBDL-1080p: largest unlimited becomes 110 MB per minute, preferred 400 becomes 110 MB", out)
        self.assertEqual({d["title"]: (d["minSize"], d["preferredSize"], d.get("maxSize"))
                          for d in self.server.now["qualitydefinition"]},
                         {"WEBDL-720p": (1, 50, 80), "HDTV-1080p": (2, 95, 90), "WEBDL-1080p": (2, 110, 110),
                          "WEBRip-1080p": (2, 95, 110), "Bluray-1080p": (2, 80, 80), "Raw-HD": (4, 95, None)})

    def test_undo_leaves_what_others_changed_since(self):
        self.run_it("--apply", "--caps")
        self.server.now["qualitydefinition"][4]["maxSize"] = 120
        self.server.now["qualityprofile"][0]["name"] = "Renamed"
        out, _ = self.run_it("--undo")
        self.assertIn("left as they are now: Renamed, Bluray-1080p.", out)
        want = sonarr()
        want["qualitydefinition"][4].update(maxSize=120, preferredSize=80)
        want["qualityprofile"][0]["name"] = "Renamed"
        self.assertEqual(self.server.now, want)

    def test_other_versions_are_refused(self):
        too_old = [s for s in SCHEMA if s["implementation"] != "ReleaseTypeSpecification"]
        for version, schema in (("5.0.0.1", SCHEMA), ("4.1.0.1", SCHEMA), ("3.0.10.1567", SCHEMA),
                                ("4.0.1.929", too_old)):
            self.server.now.update({"system/status": {"version": version}, "customformat/schema": schema})
            for how in ([], ["--apply"], ["--undo"]):
                out, writes = self.run_it(*how, ends=1)
                self.assertIn(f"Stopped: this is Sonarr {version}, and the script was written for Sonarr 4.0", out)
                self.assertEqual((writes, self.saved.exists()), ([], False))

    def test_stopped_halfway(self):
        for then in ("--undo", "--apply"):
            self.server.broken = "PUT qualityprofile/9", 500
            out, writes = self.run_it("--apply", ends=1)
            self.assertIn("HTTP 500", out)
            self.assertIn("--apply again finishes it, --undo takes it out", out)
            self.assertEqual(writes[-2:], ["PUT qualityprofile/8", "PUT qualityprofile/9"])
            self.server.broken = None
            self.run_it(then)
            self.assertEqual(self.server.now == sonarr(), then == "--undo")
        self.assertTrue(refused(self.server.now, 9, PACK, 81.2))
        self.run_it("--undo")
        self.assertEqual(self.server.now, sonarr())

    def test_sonarr_says_yes_but_keeps_nothing(self):
        self.server.broken = "PUT qualityprofile/9", 202
        out, _ = self.run_it("--apply", ends=1)
        self.assertIn('Sonarr didn\'t keep this: profile "Anime"', out)
        self.assertNotIn("Checked", out)

    def test_a_rule_it_has_no_record_of(self):
        self.run_it("--apply")
        for left in (None, "", "\0\0\0"):   # the file is gone, empty, or what a power cut can leave of it
            self.saved.unlink() if left is None else self.saved.write_text(left)
            for how in (["--ceiling", "50"], ["--apply", "--ceiling", "50"], ["--undo"]):
                out, writes = self.run_it(*how, ends=1)
                self.assertEqual(writes, [])
                self.assertIn("Settings > Custom Formats", out)
                self.assertNotIn("Traceback", out)

    def test_nothing_changes_when_it_cannot_save(self):
        self.saved.with_suffix(".tmp").mkdir()   # in the way of the file
        out, writes = self.run_it("--apply", ends=1)
        self.assertEqual((writes, self.server.now), ([], sonarr()))
        self.assertIn("\nStopped: ", out)
        self.assertNotIn("Traceback", out)

    def test_no_answer_and_wrong_key(self):
        for key, words in (("f" * 32, "HTTP 401"), ("", "no API key"), ("not\na key", "no API key")):
            self.config(key)
            self.assertIn(words, self.run_it(ends=1)[0])
        self.config(KEY)
        self.server.shutdown()
        self.server.server_close()
        self.assertIn("Is Sonarr running?\n", self.run_it(ends=1)[0])
        (self.tmp / "config.xml").unlink()
        self.assertIn("can't read Sonarr's settings file", self.run_it(ends=1)[0])


if __name__ == "__main__":
    unittest.main()
