"""The real pitwall-health.py, started the way systemd starts it, in a throwaway root, with stand-ins for docker, systemctl,
iptables, ping, tailscale and journalctl, and an ntfy server. Nothing outside the temporary folder is touched.

    python3 tests/test_end_to_end.py                        with a small stand-in for ntfy
    NTFY_BIN=/path/to/ntfy python3 tests/test_end_to_end.py    with the real server (2.38.4 on 2026-12-22)

Add test names to run only those. Each test runs in a process of its own, four at a time, on its own 127.x address.
Time passes by moving every time in the state file back (later()), so the script itself runs on the real clock.
"""
import concurrent.futures
import contextlib
import http.server
import json
import os
import pathlib
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import incidents as inc  # noqa: E402

TMP = tempfile.TemporaryDirectory(prefix="pitwall-health-test.")
ROOT = pathlib.Path(TMP.name)
WORLD = ROOT / "world.json"
STATE = ROOT / "var/lib/pitwall-health/alerts.json"
VIEW = ROOT / "run/pitwall-health/view.json"
REQUEST = ROOT / "var/lib/private/pitwall-dash/alerts-request.json"
IP = os.environ.get("TEST_IP", "127.0.0.1")
NTFY_PORT, WEB_PORT = 2598, 2597
hits = []                                               # what the stand-in web servers were asked for

STAND_IN = '''#!%s -I
import json, sys
w = json.load(open(%r)); me = sys.argv[0].rsplit("/", 1)[1]; a = sys.argv[1:]
if me == "docker":
    for c in a[3:]:
        if c not in w["stopped"]: print(f"/{c} running")
        elif w["stopped"][c]: print(f"/{c} {w['stopped'][c]}")
elif me == "systemctl":
    print("active" if a[1] not in w["dead"] else "failed")
elif me == "iptables":
    sys.exit(0 if w["firewall"] else 1)
elif me == "ping":
    sys.exit(0 if w["ping"] else 1)
elif me == "tailscale" and a[0] == "status":
    print(json.dumps({"BackendState": w["tailscale"]}))
elif me == "tailscale":
    print("pong from mediaserver" if w["pong"] else "no reply"); sys.exit(0 if w["pong"] else 1)
elif me == "journalctl":
    if w["pulled"]: print(f"{w['pulled']}.123456 pitwall sshd[1]: Accepted publickey for pitbackup from 100.0.0.1")
    else: sys.exit(1)
'''


class Ntfy(http.server.BaseHTTPRequestHandler):
    """As much of ntfy as this needs: publish as JSON, poll with an inclusive "since"."""
    log, slow = [], 0

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        m = {"id": f"id{len(self.log)}", "time": int(time.time()), "event": "message", **d}
        self.log.append(m)
        time.sleep(self.slow)
        with contextlib.suppress(OSError):              # nobody is waiting for it any more
            self.reply(json.dumps(m))

    def do_GET(self):
        topic, since = self.path.split("/")[1], self.path.split("since=")[1]
        since = 0 if since == "all" else int(since)
        self.reply("".join(json.dumps(m) + "\n" for m in self.log if m["topic"] == topic and m["time"] >= since))

    def reply(self, text):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *a):
        pass


class Web(http.server.BaseHTTPRequestHandler):
    """Open WebUI's /health, OpenRouter's key page, healthchecks.io and Plex through the relay."""
    def do_GET(self):
        w = json.loads(WORLD.read_text())
        hits.append(self.path)
        code, body = 200, "{}"
        if self.path == "/health":
            code = 200 if w["chat"] else 503
        elif self.path == "/api/v1/key":
            body = json.dumps({"data": {"effective_budget": {"limit_usd": 2.5, "spend_usd": w["spent"], "reset_interval": "weekly",
                                                             "resets_at": "2026-12-28T00:00:00Z"}}})
        elif self.path == "/identity":
            code = 200 if w["relay"] else 502
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def world(**kw):
    w = json.loads(WORLD.read_text()) if WORLD.exists() else {
        "stopped": {}, "dead": [], "firewall": True, "ping": True, "pong": True, "tailscale": "Running", "chat": True,
        "spent": 0.4, "relay": True, "pulled": int(time.time()) - 7200}
    WORLD.write_text(json.dumps({**w, **kw}))


ENV = {**os.environ, "PATH": f"{ROOT}/bin:{os.environ['PATH']}", "PITWALL_ROOT": str(ROOT), "PITWALL_NTFY": f"http://{IP}:{NTFY_PORT}/",
       "PITWALL_OWUI": f"http://{IP}:{WEB_PORT}", "PITWALL_OPENROUTER": f"http://{IP}:{WEB_PORT}",
       "PITWALL_SHAKEDOWN": IP, "PITWALL_DISK_PCT": "101", "no_proxy": "*", "PYTHONDONTWRITEBYTECODE": "1"}


def health(*args, code=0, **env):
    p = subprocess.run([sys.executable, str(HERE / "pitwall-health.py"), *args], capture_output=True, text=True, timeout=50,
                       env={**ENV, **env})
    assert p.returncode == code and "Traceback" not in p.stderr, (args, p.returncode, p.stdout, p.stderr)
    for secret in ("phone-topic-secret", "events-topic-secret", "deadman-secret", "or-key-secret", "relay-secret"):
        assert secret not in p.stdout + p.stderr, "a secret was printed"
    return p.stdout + p.stderr


def later(minutes):
    """Let time pass: every time in the state file moves back."""
    def move(x):
        if isinstance(x, dict):
            return {k: move(v) for k, v in x.items()}
        if isinstance(x, list):
            return [move(v) for v in x]
        return x - minutes * 60 if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 1e9 else x
    st = json.loads(STATE.read_text())
    since = st.get("events_since")
    st = move(st)
    st["events_since"], st["last"] = since, st["last"] + minutes * 60 - 60      # it ran every minute in between
    st["summary_day"] = f"{inc.datetime.fromtimestamp(time.time(), inc.SAST):%F}"
    STATE.write_text(json.dumps(st))


def publish(title, message="", topic="events-topic-secret", **kw):
    req = urllib.request.Request(ENV["PITWALL_NTFY"], data=json.dumps({"topic": topic, "title": title, "message": message, **kw}).encode())
    OPEN.open(req, timeout=5).read()


def phone():
    """New messages on the phone since the last call."""
    raw = OPEN.open(f"{ENV['PITWALL_NTFY']}phone-topic-secret/json?poll=1&since=all", timeout=5).read().decode()
    rows = [json.loads(x) for x in raw.splitlines()]
    new, phone.seen = rows[phone.seen:], len(rows)
    return new


phone.seen = 0
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def titles():
    return [m["title"] for m in phone()]


def fresh():
    for f in (STATE, VIEW, REQUEST):
        f.unlink(missing_ok=True)
    WORLD.unlink(missing_ok=True)
    world()


def setup():
    for d in ("bin", "etc/pitwall", "srv/pitwall/data/open-terminal", "srv/pitwall/secrets", "srv/pitwall-backups",
              "var/lib/pitwall-health/inbox", "var/lib/private/pitwall-dash", "run"):
        (ROOT / d).mkdir(parents=True)
    for name in ("docker", "systemctl", "iptables", "ping", "tailscale", "journalctl"):
        f = ROOT / "bin" / name
        f.write_text(STAND_IN % (sys.executable, str(WORLD)))
        f.chmod(0o755)
    (ROOT / "srv/pitwall/data/open-terminal/.mounted").touch()
    (ROOT / "srv/pitwall-backups/pitwall-20261221T2230Z.tar.gz.age").write_text("x")
    (ROOT / "srv/pitwall/secrets/openrouter-api-key").write_text("or-key-secret")
    (ROOT / "etc/pitwall/alerts-topic").write_text("phone-topic-secret\n")
    (ROOT / "etc/pitwall/events-topic").write_text("events-topic-secret\n")
    (ROOT / "etc/pitwall/deadman-url").write_text(f"http://{IP}:{WEB_PORT}/deadman-secret\n")
    threading.Thread(target=Server((IP, WEB_PORT), Web).serve_forever, daemon=True).start()
    if os.environ.get("NTFY_BIN"):
        p = subprocess.Popen([os.environ["NTFY_BIN"], "serve", "--listen-http", f"{IP}:{NTFY_PORT}", "--base-url",
                              f"http://{IP}:{NTFY_PORT}", "--cache-file", f"{ROOT}/ntfy.db", "--visitor-request-limit-burst", "1000"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                OPEN.open(f"http://{IP}:{NTFY_PORT}/v1/health", timeout=2)
                break
            except OSError:
                time.sleep(0.1)
        return p.kill
    threading.Thread(target=Server((IP, NTFY_PORT), Ntfy).serve_forever, daemon=True).start()
    return lambda: None


class Shakedown:
    """Something that answers on :8765."""
    def __enter__(self):
        self.s = socket.create_server((IP, 8765))
        return self

    def __exit__(self, *a):
        self.s.close()


# --- tests ------------------------------------------------------------------------------------------------------------

def test_all_well():
    out = health()
    assert "all ok" in out and phone() == [], out
    v = json.loads(VIEW.read_text())
    assert v["areas"]["mediaserver"]["incidents"] == [] and oct(VIEW.stat().st_mode)[-3:] == "644" and v["deadman"]
    out = health("--status")
    assert "BAD" not in out and "last copied off the server 2 h ago" in out and out.count("\n") >= 18, out


def test_an_outage_from_start_to_end():
    health()
    world(ping=False, pong=False)
    health()
    later(11)
    health()
    assert phone() == [], "11 minutes is still silent"
    later(1)
    publish("Oracle relay DOWN", "Since 07:10: the VM is up")
    publish("Mediaserver is DOWN", "DOWN")
    health()
    got = phone()
    assert [m["title"] for m in got] == ["MEDIASERVER is down"] and got[0]["priority"] == 5, got
    assert got[0]["click"].endswith(":8443/#alerts") and got[0]["tags"] == ["warning"], got
    assert "[the owner has known since" in health("--status")
    later(30)
    health()
    health()
    assert phone() == [], "one incident, one alert"
    world(ping=True, pong=True)
    publish("Oracle relay back")
    publish("Mediaserver is UP", "UP")
    health()
    later(14)
    health()
    assert phone() == []
    later(2)
    health()
    got = phone()
    assert [m["title"] for m in got] == ["MEDIASERVER is back"] and "Down from" in got[0]["message"], got


def test_ping_fails_but_tailscale_ping_works():
    world(ping=False)
    health()
    assert "mediaserver" not in json.loads(VIEW.read_text())["areas"]["mediaserver"]["failing"]


def test_messages_from_mediaserver_are_read_once():
    health()
    publish("Download needs you", "Sonarr can't import it by itself.", priority=3)
    for _ in range(3):
        health()
    got = phone()
    assert [m["title"] for m in got] == ["Download needs you"] and got[0]["priority"] == 3, got


def test_ntfy_unreachable_then_back():
    health()
    world(stopped={"search-router": "exited"})
    health()
    later(7)
    out = health(code=1, PITWALL_NTFY="http://127.0.0.1:9/")
    assert "notify failed" in out and phone() == []
    health()
    assert titles() == ["Web search is down"]


def test_ntfy_answers_too_late():
    """It has the message, only its answer is late. Sending it again every minute would be the old flood (2026-12-22)."""
    if os.environ.get("NTFY_BIN"):
        return
    health()
    world(stopped={"search-router": "exited"})
    health()
    later(7)
    Ntfy.slow = 1
    assert "notify failed: TimeoutError" in health(code=1, PITWALL_NTFY_WAIT="0.2")
    health()
    health()
    assert titles() == ["Web search is down"]
    Ntfy.slow = 0
    world(stopped={})
    health()
    later(8)
    health()
    assert titles() == ["Web search is back"] and json.loads(STATE.read_text())["outbox"] == []


def test_a_state_file_that_is_no_state():
    for damage in (b"[1, 2]", b"null", b"\xff\xfe\x00", b"7"):
        STATE.write_bytes(damage)
        out = health()
        assert "starting again" in out and json.loads(STATE.read_text())["checks"], (damage, out)


def test_old_state_is_taken_over_once():
    old = ROOT / "var/lib/pitwall-health"
    t = int(time.time())
    (old / "state.json").write_text(json.dumps({"openrouter-budget": {"ok": False, "since": t - 9000, "alerted": t - 100}, "disk": {"ok": True}}))
    (old / "mediaserver.json").write_text(json.dumps({"fails": 2000, "down_since": t - 2 * 86400, "alerted": t - 600}))
    world(ping=False, pong=False, spent=2.45)
    health()
    health()
    assert phone() == [], "the owner knew both already"
    v = json.loads(VIEW.read_text())["areas"]
    assert v["mediaserver"]["quiet_now"] and v["mediaserver"]["incidents"][0]["title"] == "MEDIASERVER is down"
    assert v["pitwall"]["incidents"][0]["title"].startswith("The OpenRouter budget") and not (old / "state.json").exists()
    world(spent=0.1)
    later(10)
    health()
    assert titles() == ["The OpenRouter budget has reset"]
    STATE.write_text("{ half a file")                       # damaged: start again without reviving the old files
    out = health()
    assert "alerts.json.broken" in out and json.loads(VIEW.read_text())["areas"]["mediaserver"]["incidents"] == []


def test_quiet_from_the_command_line():
    health()
    assert health("quiet", "mediaserver", "3h", "BIOS", "work").startswith("Quiet about MEDIASERVER until ")
    world(ping=False, pong=False)
    health()
    later(60)
    health()
    out = health("--status")
    assert phone() == [] and "quiet: MEDIASERVER" in out and "(BIOS work)" in out, out
    assert "Watching MEDIASERVER again" in health("resume", "MEDIASERVER")
    health()
    assert titles() == ["MEDIASERVER is down"], "still down, and now it may be said"
    assert "until it has been back for an hour" in health("quiet", "mediaserver")
    health("quiet", "toaster", code=2)
    health("nonsense", code=2)


def ask(**kw):
    REQUEST.write_text(json.dumps({"id": f"r{time.time()}", "action": "quiet", "area": "mediaserver", "minutes": 60, "at": time.time(), **kw}))
    health()
    q = json.loads(VIEW.read_text())["areas"]["mediaserver"]["quiet"]
    return q and round((q["until"] - q["from"]) / 60) if q and q["until"] else q


def test_the_dashboard_may_only_ask():
    assert ask() == 60 and ask(minutes=180) == 180 and ask(minutes=None)["until"] is None
    assert ask(action="resume") is None
    for bad in ({"area": "../etc"}, {"minutes": 1}, {"minutes": 99999999}, {"minutes": "60"}, {"minutes": True}, {"action": "rm"},
                {"at": time.time() - 900}, {"at": time.time() + 900}, {"at": "x"}, {"area": ["mediaserver"]}, {"id": None, "area": None}):
        assert ask(**bad) is None, bad
    for text in ("", "[]", "null", "3", "{" * 5000, "\x00\xff", '{"id":1}'):
        REQUEST.write_text(text)
        health()
        assert json.loads(VIEW.read_text())["areas"]["mediaserver"]["quiet"] is None, text[:20]
    REQUEST.unlink()
    target = ROOT / "etc/pitwall/planted"
    target.write_text(json.dumps({"id": "link", "action": "quiet", "area": "mediaserver", "minutes": 60, "at": time.time()}))
    REQUEST.symlink_to(target)
    health()
    assert json.loads(VIEW.read_text())["areas"]["mediaserver"]["quiet"] is None, "followed a link"
    REQUEST.unlink()
    os.mkfifo(REQUEST)
    t = time.time()
    health()
    assert time.time() - t < 20
    REQUEST.unlink()
    ask(id="same")
    health("resume", "mediaserver")
    health()                                                # the same file is still there: not obeyed twice
    assert json.loads(VIEW.read_text())["areas"]["mediaserver"]["quiet"] is None


def test_the_health_agents_message():
    health()
    (ROOT / "var/lib/pitwall-health/inbox/1.json").write_text(json.dumps(
        {"from": "health check", "title": "Pitwall: needs your attention", "message": "One download is stuck.", "priority": 3,
         "click": "https://example.invalid/c/1"}))
    (ROOT / "var/lib/pitwall-health/inbox/2.json").write_text("{ broken")
    health()
    health()
    got = phone()
    assert len(got) == 1 and got[0]["click"] == "https://example.invalid/c/1" and "stuck" in got[0]["message"], got
    assert list((ROOT / "var/lib/pitwall-health/inbox").iterdir()) == []


def test_a_broken_check_stops_nothing():
    link = ROOT / "srv/pitwall-backups/pitwall-broken.tar.gz.age"
    link.symlink_to("/nowhere/at/all")
    try:
        out = health()
        assert "self:the backups: it stopped with FileNotFoundError" in out, out
        later(31)
        health()
        assert titles() == ["Pitwall can't check the backups"]
        world(stopped={"open-webui": None}, chat=False)
        health()
        later(7)
        health()
        got = phone()
        assert [m["title"] for m in got] == ["Pitwall chat is down"] and "Also failing: the check of the backups" in got[0]["message"], got
    finally:
        link.unlink()
    world(stopped={}, chat=True)
    health()
    later(8)
    health()
    assert sorted(titles()) == ["Pitwall can check the backups again", "Pitwall chat is back"]


def test_no_backup_has_left_the_server():
    world(pulled=int(time.time()) - 5 * 86400)
    health()
    got = phone()
    assert [m["title"] for m in got] == ["Pitwall's backups aren't leaving the server"] and "5 days ago" in got[0]["message"], got
    (ROOT / "var/lib/pitwall-health/backup-copied.json").write_text(json.dumps({"at": time.time() - 60, "file": "x", "sha256": "x", "by": "laptop"}))
    try:
        later(61)
        health()
        assert titles() == ["Pitwall's backups are being copied again"]
    finally:
        (ROOT / "var/lib/pitwall-health/backup-copied.json").unlink()


def test_an_empty_backup_is_no_backup():
    good, empty = (ROOT / f"srv/pitwall-backups/pitwall-202612{d}T2230Z.tar.gz.age" for d in (21, 22))
    was = good.stat().st_mtime
    os.utime(good, (time.time() - 40 * 3600,) * 2)
    empty.touch()
    try:
        health()
        got = phone()
        assert len(got) == 1 and "newest backup 40 h old" in got[0]["message"], got
    finally:
        empty.unlink()
        os.utime(good, (was, was))


def test_dead_mans_switch():
    hits.clear()
    health()
    health()
    assert hits.count("/deadman-secret") == 1, "every 5 minutes is enough"
    later(5)
    health()
    assert hits.count("/deadman-secret") == 2
    world(stopped={"search-router": "exited"})
    health()
    later(7)
    health(code=1, PITWALL_NTFY="http://127.0.0.1:9/")
    n = hits.count("/deadman-secret")
    later(40)
    health(code=1, PITWALL_NTFY="http://127.0.0.1:9/")
    assert hits.count("/deadman-secret") == n, "the phone can't be reached: stay silent, so healthchecks.io speaks up"
    health()
    phone()


def test_streaming_away_is_checked_when_the_address_is_known():
    f = ROOT / "etc/pitwall/remote-url"
    f.write_text(f"http://{IP}:{WEB_PORT}/identity?relay-secret")
    try:
        health()
        assert "ok   remote" in health("--status")
        f.write_text(f"http://{IP}:{WEB_PORT}/identity")
        world(relay=False)
        health()
        later(21)
        health()
        assert titles() == ["Streaming away from home is down"]
    finally:
        f.unlink()


def test_two_at_once():
    health()
    world(stopped={"search-router": "exited"})
    health()
    later(7)
    ps = [subprocess.Popen([sys.executable, str(HERE / "pitwall-health.py")], env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(4)]
    assert all(p.wait(60) == 0 for p in ps) and titles() == ["Web search is down"]


def test_a_full_disk():
    health(PITWALL_DISK_PCT="0")
    later(7)
    health(PITWALL_DISK_PCT="0")
    got = phone()
    assert [m["title"] for m in got] == ["Pitwall's disk is filling up"] and "Also failing: the Workspace's free space" in got[0]["message"], got


def one(name):
    """Run one test here. Returns what to print, or nothing."""
    stop = setup()
    try:
        with Shakedown():
            fresh()
            globals()[name]()
    except AssertionError as e:
        where = traceback.extract_tb(e.__traceback__)[-1]
        return f"FAIL {name} (line {where.lineno}: {where.line}) {str(e)[:900]}"
    finally:
        stop()


if __name__ == "__main__":
    if os.environ.get("TEST_IP"):
        problem = one(sys.argv[1])
        print(problem or "", end="")
        sys.exit(bool(problem))
    names = sys.argv[1:] or [n for n in list(globals()) if n.startswith("test_")]

    def start(i):
        p = subprocess.run([sys.executable, __file__, names[i]], capture_output=True, text=True, timeout=100,
                           env={**os.environ, "TEST_IP": f"127.0.1.{i + 1}"})
        return p.stdout or (f"FAIL {names[i]} {p.stderr[-900:]}" if p.returncode else "")
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        problems = [x for x in pool.map(start, range(len(names))) if x]
    print("\n".join(problems + [f"{len(names) - len(problems)} of {len(names)} hold, with "
                                + ("the real ntfy" if os.environ.get("NTFY_BIN") else "a stand-in for ntfy")]))
    sys.exit(bool(problems))
