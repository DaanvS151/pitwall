"""The Alerts part of the dashboard server: what it accepts, what it refuses, what it writes. Run: python3 tests/test_alerts.py"""
import http.client
import json
import os
import pathlib
import sys
import tempfile
import threading
import time

TMP = tempfile.TemporaryDirectory(prefix="pitwall-dash-test.")
os.environ.update(DASH_STATE=f"{TMP.name}/state", DASH_ALERTS_VIEW=f"{TMP.name}/view.json", DASH_ORIGINS="https://dash.test:8443")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import alerts  # noqa: E402
import server  # noqa: E402
import sources  # noqa: E402

sources.summary = lambda *a: {"gates": []}              # no other source is asked for anything here
server.log = lambda *a: None
srv = server.Server(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
GOOD = {"action": "quiet", "area": "mediaserver", "minutes": 180}
HEAD = {"X-Pitwall-Wake": "1", "Origin": "https://dash.test:8443", "Sec-Fetch-Site": "same-origin"}


def call(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
    c.request(method, path, body if isinstance(body, (bytes, str, type(None))) else json.dumps(body), headers or {})
    r = c.getresponse()
    return r.status, json.loads(r.read())


def saved():
    return json.loads(alerts.REQUEST.read_text()) if alerts.REQUEST.exists() else None


def test_reading():
    assert call("GET", "/api/alerts") == (200, {"alerts": None}) and call("GET", "/api/summary")[1]["alerts"] is None
    alerts.VIEW.write_text("{ half")
    assert call("GET", "/api/alerts")[1] == {"alerts": None}
    alerts.VIEW.write_text(json.dumps({"at": time.time(), "areas": {}}))
    assert call("GET", "/api/alerts")[1]["alerts"]["stale"] is False
    alerts.VIEW.write_text(json.dumps({"at": time.time() - 900, "areas": {}}))
    assert call("GET", "/api/summary")[1]["alerts"]["stale"] is True


def test_asking():
    code, res = call("POST", "/api/alerts", GOOD, HEAD)
    q = saved()
    assert code == 200 and res["id"] == q["id"] and {k: q[k] for k in GOOD} == GOOD and abs(q["at"] - time.time()) < 5
    for body in ({**GOOD, "minutes": None}, {"action": "resume", "area": "pitwall"}):
        assert call("POST", "/api/alerts", body, HEAD)[0] == 200


def test_refusing():
    alerts.REQUEST.unlink(missing_ok=True)
    for headers in ({}, {**HEAD, "Origin": "https://evil.test"}, {**HEAD, "Sec-Fetch-Site": "cross-site"}, {"Origin": HEAD["Origin"]}):
        assert call("POST", "/api/alerts", GOOD, headers)[0] == 403, headers
    for body in ("", "[]", "{", '"x"', {}, {**GOOD, "area": "../x"}, {**GOOD, "area": ["mediaserver"]}, {**GOOD, "minutes": True}, {**GOOD, "minutes": "5"},
                 {**GOOD, "minutes": 2}, {**GOOD, "minutes": 10**9}, {**GOOD, "action": "delete"}, b"\xff\xfe", "x" * 5000):
        assert call("POST", "/api/alerts", body, HEAD)[0] == 400, body
    assert saved() is None and call("POST", "/api/other", GOOD, HEAD)[0] == 404


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, f in tests:
        try:
            f()
        except AssertionError as e:
            failed += 1
            print("FAIL", name, str(e)[:500])
    print(f"{len(tests) - failed} of {len(tests)} hold")
    sys.exit(bool(failed))
