"""The daily check's decisions, with a made-up engine, Shakedown and status. Run: python3 tests/test_health_agent.py"""
import datetime as dt
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import urllib.error
from contextlib import redirect_stderr, redirect_stdout

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import incidents as inc  # noqa: E402

spec = importlib.util.spec_from_file_location("agent", HERE / "health-agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

GOOD = [("server_overview", "Plex OK, 12 sessions this week"), ("download_queue", "Heavenly Delusion S01E03 stuck for 26 h: no seeds")]
STUCK = {"status": "attention", "summary": "One download is stuck.", "findings": [
    {"severity": "attention", "title": "A download is stuck", "evidence": "Heavenly Delusion S01E03 stuck for 26 h: no seeds",
     "detail": "It has no seeds.", "owner_action": "Pick another release."}], "fixes": []}
OK = {"status": "ok", "summary": "Nothing needs you.", "findings": [], "fixes": []}


class Day:
    """One morning. view: what pitwall-health knows; answers: what the engine says, in order; shakedown: its evidence."""
    def __init__(self, tmp, when=dt.datetime(2026, 12, 22, 9, 0), failing=(), told=(), answers=(OK,), shakedown=GOOD, status="", stale=False):
        self.seen, self.asked_shakedown, self.sent_straight = [], 0, []
        answers = [a if isinstance(a, (str, Exception)) else json.dumps(a) for a in answers]
        for name in ("inbox", "agent/runs"):
            os.makedirs(f"{tmp}/{name}", exist_ok=True)
        with open(f"{tmp}/view.json", "w", encoding="utf-8") as f:
            json.dump({"at": time.time() - (3600 if stale else 20), "recent": [{"at": time.time() - 5000, "title": t} for t in told],
                       "areas": {"mediaserver": {"failing": list(failing), "incidents": [{"title": t, "told": 1} for t in told]}}}, f)
        for name, text in (("rules.md", "rules"), ("topic", "phone-topic-secret")):
            pathlib.Path(tmp, name).write_text(text)

        async def evidence(token):
            self.asked_shakedown += 1
            return list(shakedown)

        def complete(engine, messages, effort="medium"):
            self.seen.append(messages[1]["content"])
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a, {"model": engine.model}

        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(*when.timetuple()[:5])

        class Straight:
            def __init__(s, req, timeout=0):
                self.sent_straight.append(json.loads(req.data))

            def read(s):
                return b""
        agent.INBOX, agent.STATE_DIR, agent.VIEW_FILE = f"{tmp}/inbox", f"{tmp}/agent", f"{tmp}/view.json"
        agent.RULES_FILE, agent.TOPIC_FILE = f"{tmp}/rules.md", f"{tmp}/topic"
        agent.shakedown_evidence, agent.complete, agent.redline = evidence, complete, lambda: "WORKSTATION is asleep"
        agent.secret = lambda name: "x"
        agent.report_chat = lambda title, md, model: self.__dict__.update(report=md) or "https://example.invalid/c/1"
        agent.urllib.request.urlopen = Straight
        agent.run = lambda cmd, timeout=60: (0, status or "ok   disk   pitwall disk 41% full") if "--status" in cmd else (0, "")
        agent.dt.datetime, real = Clock, dt.datetime
        sys.argv = ["pitwall-health-agent"]
        self.out = io.StringIO()
        try:
            with redirect_stdout(self.out), redirect_stderr(self.out):
                self.code = agent.main()
        finally:
            agent.dt.datetime = real
        self.sent = []
        for f in sorted(pathlib.Path(tmp, "inbox").iterdir()):
            self.sent.append(json.loads(f.read_text()))
            f.unlink()
        rec = pathlib.Path(tmp, f"agent/runs/{when:%Y-%m-%d}.json")
        self.record = json.loads(rec.read_text()) if rec.exists() else None


def test_nothing_to_say(tmp):
    d = Day(tmp)
    assert d.code == 0 and d.sent == [] and d.record["level"] == "ok" and d.asked_shakedown == 1


def test_mediaserver_is_dead(tmp):
    d = Day(tmp, failing=["mediaserver"], told=["MEDIASERVER is down"], shakedown=[("server_overview", "[tool error] x")])
    assert d.code == 0 and d.sent == [] and d.asked_shakedown == 0 and d.record["level"] == "ok", d.out.getvalue()
    assert "only pitwall was checked, because MEDIASERVER isn't answering" in d.record["engine_note"]
    assert "already told to the owner" in d.seen[0] and "MEDIASERVER is down" in d.seen[0]


def test_shakedown_is_down_and_known(tmp):
    d = Day(tmp, failing=["shakedown"], shakedown=[("server_overview", "[tool error] x")])
    assert d.sent == [] and d.asked_shakedown == 0 and "Shakedown isn't answering" in d.record["engine_note"]


def test_shakedown_answers_with_errors_only(tmp):
    d = Day(tmp, shakedown=[("server_overview", "[tool error] server_overview: 401"), ("download_queue", "[tool error] 401")])
    assert len(d.sent) == 1 and "Shakedown's tools give an error" in d.sent[0]["message"] and d.sent[0]["priority"] == 3, d.sent
    assert "401" in d.report


def test_failing_checks_are_left_to_their_own_alert(tmp):
    d = Day(tmp, status="ok   disk   pitwall disk 41% full\nBAD  container:search-router   container search-router: exited\n     quiet: MEDIASERVER until 14:00")
    assert "search-router" not in d.seen[0] and "(1 failing check left out" in d.seen[0] and "quiet: MEDIASERVER" in d.seen[0]


def test_one_message_with_a_link(tmp):
    d = Day(tmp, answers=[STUCK])
    m = d.sent[0]
    assert len(d.sent) == 1 and m["title"] == "Pitwall: needs your attention" and m["click"].endswith("/c/1") and m["from"] == "health check"
    assert m["message"] == "One download is stuck.\n- A download is stuck" and d.record["alerted"]
    st = {**inc.new_state(), "summary_day": "2026-12-21"}           # and pitwall-health passes it on, with its summary
    now = dt.datetime(2026, 12, 22, 9, 2, tzinfo=inc.SAST).timestamp()
    st["short"] = [["mediaserver", now - 9000, now - 8600, True]]
    inc.step(st, now, {}, [m])
    assert len(st["outbox"]) == 1 and "MEDIASERVER had trouble once" in st["outbox"][0]["message"] and st["outbox"][0]["click"] == m["click"]


def test_made_up_findings_are_dropped(tmp):
    lie = {**STUCK, "findings": [{**STUCK["findings"][0], "evidence": "the disk is on fire and must be replaced"}]}
    assert Day(tmp, answers=[lie]).sent == []


def test_monday_is_one_message(tmp):
    monday = dt.datetime(2026, 12, 21, 9, 0)
    Day(tmp, when=monday - dt.timedelta(days=1))
    d = Day(tmp, when=monday, answers=[STUCK])
    assert len(d.sent) == 1 and "This week: 1 daily check, nothing that needed you" in d.sent[0]["message"], d.sent
    d = Day(tmp, when=monday)
    assert len(d.sent) == 1 and d.sent[0]["priority"] == 2 and d.sent[0]["title"] == "Pitwall this week", d.sent


def test_no_engine_is_said_once(tmp):
    err = urllib.error.HTTPError("https://openrouter.ai", 402, "no budget", None, None)
    day = dt.datetime(2026, 12, 22, 9, 0)
    d = Day(tmp, when=day, answers=[err, err])
    assert d.code == 1 and len(d.sent) == 1 and d.sent[0]["priority"] == 2 and "couldn't finish" in d.sent[0]["title"], d.out.getvalue()
    assert d.record["level"] == "unknown"
    assert Day(tmp, when=day + dt.timedelta(days=1), answers=["no json here", "still none"]).sent == []
    assert Day(tmp, when=day + dt.timedelta(days=2)).code == 0
    assert len(Day(tmp, when=day + dt.timedelta(days=3), answers=[err, err]).sent) == 1


def test_the_alert_job_is_not_running(tmp):
    d = Day(tmp, answers=[STUCK], stale=True)
    assert d.sent == [] and len(d.sent_straight) == 1 and d.sent_straight[0]["topic"] == "phone-topic-secret"
    assert "alert job isn't running" in d.sent_straight[0]["message"] and "phone-topic-secret" not in d.out.getvalue()


def test_strata_half_up(tmp):
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    real.strata_key = lambda: "k"

    def web(url, *a, **k):
        if url.endswith("/health"):
            return {"status": "ok"}
        raise urllib.error.HTTPError(url, 503, "starting", None, None)
    real.http_json = web
    assert real.redline() == "Strata answers, but not properly (HTTPError)"


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, f in tests:
        with tempfile.TemporaryDirectory(prefix="pitwall-agent-test.") as tmp:
            try:
                f(tmp)
            except (AssertionError, LookupError, TypeError) as e:
                failed += 1
                print("FAIL", name, type(e).__name__, str(e)[:900])
    print(f"{len(tests) - failed} of {len(tests)} hold")
    sys.exit(bool(failed))
