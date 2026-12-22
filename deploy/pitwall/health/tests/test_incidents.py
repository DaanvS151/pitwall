"""Every rule in incidents.py, on a made-up clock. Run: python3 tests/test_incidents.py [random runs, default 24]"""
import concurrent.futures
import json
import os
import pathlib
import random
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import incidents as inc  # noqa: E402

T0 = datetime(2026, 12, 20, 6, 0, tzinfo=inc.SAST).timestamp()     # a Sunday, 06:00
M = 60
PITWALL = ["tailscale", "service:docker", "container:open-webui", "open-webui-http", "container:open-terminal",
           "container:search-router", "disk", "openrouter-budget"]


def sim(minutes, down=None, events=(), do=(), names=("mediaserver", "shakedown", *PITWALL), st=None, sending=lambda m: True,
        off=lambda m: False, start=T0):
    """Run minute by minute. down: {check: [(from, to), ...]} in minutes. events: [(minute, title, text)].
    do: [(minute, function(state, now))]. off(m): this script isn't running. Returns (messages, state)."""
    st = st or {**inc.new_state(), "summary_day": "2026-12-20"}
    out = []
    for m in range(minutes):
        if off(m):
            continue
        now = start + m * M
        for t, f in do:
            if t == m:
                f(st, now)
        seen = {n: (not any(a <= m < b for a, b in (down or {}).get(n, [])), "x") for n in names}
        if not seen.get("tailscale", (True,))[0]:
            seen.pop("mediaserver", None), seen.pop("shakedown", None)
        inc.step(st, now, seen, [{"title": t, "message": x, "time": now} for at, t, x in events if at == m])
        st = json.loads(json.dumps(st))                 # what the real script does between two runs
        if sending(m):
            out += [{**x, "m": m} for x in st["outbox"]]
            st["outbox"] = []
    return out, st


def titles(out):
    return [x["title"] for x in out]


def host(a, b):
    """MEDIASERVER off from a to b, with everything on it."""
    return {"mediaserver": [(a, b)], "shakedown": [(a, b + 2)]}


def test_short_outages_stay_silent():
    out, st = sim(200, host(58, 67))                                          # 9 minutes
    assert out == [] and "06:58 (9 min)" in inc.summary_lines(st, T0 + 200 * M)[0], out
    assert sim(200, host(20, 24))[0] == []


def test_unplanned_outage_one_down_one_up():
    ev = [(41, "Oracle relay DOWN", "Since 06:37"), (50, "Mediaserver is DOWN", ""), (62, "Media server problem", "Failing: Plex, container seerr"),
          (64, "Mediaserver is UP", ""), (66, "Oracle relay back", ""), (90, "Media server OK again", "Recovered: Plex, container seerr")]
    out, st = sim(300, host(30, 61), ev)
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"], titles(out)
    assert out[0]["m"] == 42 and out[0]["priority"] == inc.URGENT and "since 06:30" in out[0]["message"]
    assert "06:30 to 07:01 (31 min)" in out[1]["message"] and "Plex" in out[1]["message"] and out[1]["m"] >= 90
    assert st["incidents"] == [] and st["short"] == [], st["short"]


def test_two_outages_ten_minutes_apart_are_one_incident():
    out, _ = sim(300, {"mediaserver": [(30, 60), (70, 100)], "shakedown": [(30, 60), (70, 100)]})
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"] and "to 07:40" in out[1]["message"], out


def test_quiet_time_means_silence_and_ends_by_itself():
    tap = [(25, lambda st, now: inc.quiet(st, now, "mediaserver"))]
    out, st = sim(400, {"mediaserver": [(30, 60), (75, 120)], "shakedown": [(30, 60), (75, 120)]}, do=tap)
    assert out == [] and st["quiet"] == {} and any("ended at 09:00" in s["text"] for s in st["summary"]), (titles(out), st["summary"])
    out, _ = sim(400, host(300, 330), st=st, start=T0 + 400 * M)
    assert titles(out)[-2:] == ["MEDIASERVER is down", "MEDIASERVER is back"]  # it is watching again


def test_quiet_time_that_runs_out():
    out, _ = sim(300, host(30, 200), do=[(25, lambda st, now: inc.quiet(st, now, "mediaserver", 60))])
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"] and out[0]["m"] == 85
    assert out[0]["message"].startswith("Quiet time is over"), out[0]["message"]


def test_watching_again_by_hand():
    out, _ = sim(300, host(30, 200), do=[(25, lambda st, now: inc.quiet(st, now, "mediaserver")),
                                         (100, lambda st, now: inc.resume(st, now, "mediaserver"))])
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"] and out[0]["m"] == 100, titles(out)
    out, _ = sim(300, host(30, 200), do=[(50, lambda st, now: inc.quiet(st, now, "mediaserver")),      # told at 42
                                         (100, lambda st, now: inc.resume(st, now, "mediaserver"))])
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"] and out[0]["m"] == 42, titles(out)


def test_quiet_time_nobody_used():
    _, st = sim(13 * 60, {}, do=[(5, lambda st, now: inc.quiet(st, now, "mediaserver"))])
    assert st["quiet"] == {}


def test_quiet_time_is_for_one_machine():
    out, _ = sim(200, {**host(30, 90), "container:open-webui": [(40, 80)], "open-webui-http": [(40, 80)]},
                 do=[(25, lambda st, now: inc.quiet(st, now, "mediaserver"))])
    assert titles(out) == ["Pitwall chat is down", "Pitwall chat is back"], titles(out)


def test_i_know_about_it():
    out, st = sim(8 * 24 * 60, host(30, 6 * 24 * 60), do=[(60, lambda st, now: inc.quiet(st, now, "mediaserver"))])
    assert titles(out) == ["MEDIASERVER is down", "Still open", "MEDIASERVER is back"], titles(out)   # one line on Monday
    assert out[1]["priority"] == inc.SUMMARY and "(5 days 23 h)" in out[2]["message"], out[2]
    assert out[2]["m"] == 6 * 24 * 60 + 2 + 60 or out[2]["m"] == 6 * 24 * 60 + 60, out[2]["m"]


def test_switched_off_on_purpose():
    out, st = sim(400, host(30, 300), [(29, "MEDIASERVER is shutting down", "off: by the owner")])
    assert out == [] and any("was switched off at 06:29" in s["text"] for s in st["summary"]), st["summary"]


def test_restart_that_comes_back_and_one_that_does_not():
    note = [(29, "MEDIASERVER is shutting down", "restart: Windows Update")]
    assert sim(200, host(30, 55), note)[0] == []
    out, _ = sim(300, host(30, 100), note)
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"] and out[0]["m"] == 60
    assert "It restarted at 06:29 and hasn't come back." in out[0]["message"]


def test_an_old_note_excuses_nothing():
    out, _ = sim(300, host(60, 120), [(29, "MEDIASERVER is shutting down", "off")])      # the shutdown was cancelled
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"]


def test_the_machine_is_back_but_plex_is_not():
    ev = [(65, "Media server problem", "Failing: Plex"), (200, "Media server OK again", "Recovered: Plex")]
    out, _ = sim(400, host(30, 61), ev)
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back, but Plex isn't", "MEDIASERVER is back"], titles(out)
    assert out[2]["m"] >= 200


def test_plex_alone():
    ev = [(30, "Media server problem", "Failing: Plex"), (90, "Media server OK again", "Recovered: Plex")]
    assert sim(300, {}, ev)[0] == []
    ev[1] = (150, *ev[1][1:])
    out, _ = sim(300, {}, ev)
    assert titles(out) == ["Plex is down on MEDIASERVER", "Plex is back"] and out[0]["priority"] == inc.NORMAL
    assert out[1]["priority"] == inc.SUMMARY


def test_relay_alone():
    assert sim(200, {}, [(30, "Oracle relay DOWN", ""), (45, "Oracle relay back", "")])[0] == []
    out, _ = sim(200, {}, [(30, "Oracle relay DOWN", ""), (80, "Oracle relay back", "")])
    assert titles(out) == ["Streaming away from home is down", "Streaming away from home works again"]
    assert out[0]["priority"] == inc.NORMAL and out[0]["m"] == 50


def test_relay_then_the_whole_machine():
    out, _ = sim(300, host(60, 120), [(30, "Oracle relay DOWN", ""), (125, "Oracle relay back", "")])
    assert titles(out) == ["Streaming away from home is down", "MEDIASERVER is down", "MEDIASERVER is back"], titles(out)


def test_the_hourly_check_says_nothing_about_the_relay():
    st = sim(60, {}, [(30, "Oracle relay DOWN", ""), (40, "Media server problem", "Failing: Plex")])[1]
    assert inc.bad(st, "remote") and inc.bad(st, "stack:Plex")
    st = sim(20, {}, [(5, "Media server OK again", "Recovered: Plex, Plex public (Oracle relay) (still failing: 1337x via trawl)")], st=st,
             start=T0 + 60 * M)[1]
    assert not inc.bad(st, "remote") and not inc.bad(st, "stack:Plex") and inc.bad(st, "stack:1337x via trawl")


def test_feeds_and_day_counts_only_in_the_summary():
    ev = [(30, "Media server problem", "Failing: 1337x via trawl feed, Unexpected restarts (24 h), GPU driver errors (24 h)")]
    out, _ = sim(26 * 60 + 210, {}, ev)
    assert titles(out) == ["Small things since yesterday"] and out[0]["priority"] == inc.SUMMARY, titles(out)
    assert "1337x via trawl feed: failing since" in out[0]["message"] and out[0]["m"] == 24 * 60 + 200


def test_many_short_outages_are_worth_one_message():
    runs = [(30, 35), (60, 65), (90, 94), (120, 128), (150, 155), (170, 174)]
    out, _ = sim(300, {"mediaserver": runs, "shakedown": runs})
    assert titles(out) == ["MEDIASERVER keeps dropping out"] and "4 short outages since 06:30, the longest 8 min" in out[0]["message"]


def test_why_it_went_down():
    out, _ = sim(300, host(30, 60), [(29, "MEDIASERVER: graphics card error", "The NVIDIA driver logged an error"),
                                     (63, "MEDIASERVER crashed and restarted", "It started again at 07:00 after a crash (0x133).")])
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"]
    assert "graphics driver logged an error at 06:29" in out[0]["message"] and "after a crash (0x133)" in out[1]["message"]


def test_a_failure_on_pitwall_is_one_alert():
    gone = [(30, 90)]
    out, _ = sim(300, {n: gone for n in ("service:docker", "container:open-webui", "open-webui-http", "container:open-terminal",
                                         "container:search-router")})
    assert titles(out) == ["Everything on Pitwall has stopped", "Pitwall is running again"], titles(out)


def test_unrelated_problems_are_separate():
    out, _ = sim(900, {"container:search-router": [(30, 400)], "container:open-terminal": [(200, 300)]})
    assert titles(out) == ["Web search is down", "The Workspace is down", "The Workspace is back", "Web search is back"], titles(out)


def test_what_fails_together_is_told_together():
    out, _ = sim(300, {"container:search-router": [(30, 100)], "container:open-terminal": [(33, 102)]})
    assert titles(out) == ["Web search is down", "Web search is back"], titles(out)
    assert "Also failing: the Workspace." in out[0]["message"] and "The Workspace works again." in out[1]["message"], out


def test_the_budget_alerts_at_once():
    out, _ = sim(200, {"openrouter-budget": [(30, 100)]})
    assert titles(out) == ["The OpenRouter budget is nearly used up", "The OpenRouter budget has reset"] and out[0]["m"] == 30


def test_ntfy_unreachable():
    out, st = sim(300, host(30, 60), sending=lambda m: m > 200)
    assert out == [] and "06:30 (30 min)" in inc.summary_lines(st, T0)[0]           # over before it could be told: summary
    out, _ = sim(300, host(30, 250), sending=lambda m: m > 200)
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back"]


def test_pitwall_itself_was_off():
    out, _ = sim(300, {"mediaserver": [(59, 60), (240, 245)]}, off=lambda m: 60 <= m < 240)
    assert out == []


def test_tailscale_down_blames_nobody_else():
    out, _ = sim(200, {"tailscale": [(30, 90)], "mediaserver": [(30, 90)]})
    assert titles(out) == ["Pitwall is off your private network", "Pitwall is reachable again"], titles(out)


def test_mediaserver_is_never_part_of_a_pitwall_incident():
    out, _ = sim(400, {"tailscale": [(30, 60)], "mediaserver": [(20, 200)], "shakedown": [(20, 200)]})
    assert titles(out) == ["Pitwall is off your private network", "Pitwall is reachable again", "MEDIASERVER is down",
                           "MEDIASERVER is back"], titles(out)
    out, _ = sim(400, {"tailscale": [(100, 130)], "mediaserver": [(20, 200)], "shakedown": [(20, 200)]})
    assert titles(out) == ["MEDIASERVER is down", "Pitwall is off your private network", "Pitwall is reachable again",
                           "MEDIASERVER is back"], titles(out)


def test_other_messages_are_passed_on():
    ev = [(30, "Download needs you", "Sonarr can't import it by itself")]
    out, _ = sim(100, {}, ev)
    assert titles(out) == ["Download needs you"] and out[0]["message"] == ev[0][2]
    out, st = sim(100, {}, ev, do=[(5, lambda st, now: inc.quiet(st, now, "mediaserver"))])
    assert out == [] and "Download needs you" in st["summary"][0]["text"]


def test_never_a_flood():
    out, st = sim(100, {}, [(30 + i // 5, f"Something new {i}", "x") for i in range(40)])
    assert len(out) == inc.MAX_AN_HOUR and "rest waits" in out[-1]["message"] and len(st["summary"]) == 32


def test_a_check_that_goes_silent_gets_no_all_clear():
    out, st = sim(4 * 24 * 60, {}, [(30, "Oracle relay DOWN", "")])
    assert titles(out)[0] == "Streaming away from home is down" and not any("works again" in t for t in titles(out)), titles(out)
    assert st["incidents"] == []


def test_the_health_check_carries_the_summary():
    st = sim(200, host(30, 38))[1]
    ev = {"from": "health check", "title": "Pitwall: needs your attention", "message": "One download is stuck.", "priority": 3}
    now = T0 + 27 * 60 * M + 5 * M                          # Monday 09:05
    inc.step(st, now, {"mediaserver": (True, "x")}, [ev])
    assert len(st["outbox"]) == 1 and "MEDIASERVER had trouble once" in st["outbox"][0]["message"], st["outbox"]
    st["outbox"] = []
    inc.step(st, now + 20 * M, {"mediaserver": (True, "x")})
    assert st["outbox"] == []


def test_wording():
    assert [inc.span(x * M) for x in (0.2, 9, 60, 130, 1440, 8700)] == ["1 min", "9 min", "1 h", "2 h 10 min", "1 day", "6 days 1 h"]
    assert inc.clock(T0, T0 + 5 * M) == "06:00" and inc.clock(T0, T0 + 86400) == "Sun 06:00"
    assert inc.clock(T0, T0 + 9 * 86400) == "Sun 20 Dec 06:00"
    for name, s in inc.CHECKS.items():
        assert s.title and s.over and s.label and all(n in inc.CHECKS or n == "stack:Plex" for n in s.needs), name


def random_run(seed):
    """Whatever happens: no alert without cause, no all-clear without an alert, no silence about a long outage."""
    r = random.Random(seed)
    span = 3 * 24 * 60
    names = ["mediaserver", "shakedown", *PITWALL]
    down = {}
    for n in names:
        t = 0
        while r.random() < 0.8 and t < span:
            t += r.randint(5, 900)
            length = r.choice([1, 3, 8, 11, 13, 20, 45, 200, 900])
            down.setdefault(n, []).append((t, t + length))
            t += length
    for a, b in down.get("mediaserver", []):
        down.setdefault("shakedown", []).append((a, b + r.randint(0, 5)))
    kinds = [("Media server problem", "Failing: Plex"), ("Media server OK again", "Recovered: Plex"), ("Oracle relay DOWN", ""),
             ("Oracle relay back", ""), ("Mediaserver is DOWN", ""), ("MEDIASERVER is shutting down", "off"),
             ("MEDIASERVER is shutting down", "restart"), ("MEDIASERVER crashed and restarted", "It crashed."), ("Hello", "x"), ("", "")]
    events = [(r.randint(0, span), *r.choice(kinds)) for _ in range(r.randint(0, 40))]
    quiets, do = [], []
    for _ in range(r.randint(0, 3)):
        t, mins = r.randint(0, span), r.choice([None, 30, 240])
        do.append((t, lambda st, now, mins=mins: inc.quiet(st, now, "mediaserver", mins)))
        quiets.append((t, t + (mins or span)))
    out, st = sim(span + 2 * 24 * 60, down, events + [(span + 60, "Media server OK again", "Recovered: Plex"), (span + 60, "Oracle relay back", "")], do, names)
    told, cleared = set(), set()
    for x in out:
        if x["kind"] == "alert" and x["inc"]:
            told.add(x["inc"])
        if x["kind"] == "all clear":
            assert x["inc"] in told and x["inc"] not in cleared, (seed, x)
            cleared.add(x["inc"])
        assert x["message"] is not None and x["title"], (seed, x)
        assert len(x["title"]) < 70 and "None" not in x["title"] + x["message"], (seed, x)
        if x["kind"] == "alert" and "MEDIASERVER is down" == x["title"]:
            assert any(a <= x["m"] < b and x["m"] - a >= 12 for a, b in down["mediaserver"]), (seed, x)
    for i in range(0, len(out)):
        assert sum(1 for x in out if 0 <= x["m"] - out[i]["m"] < 60) <= inc.MAX_AN_HOUR, seed
    for a, b in down.get("mediaserver", []):
        excused = any(q0 - 1 <= b and q1 >= a for q0, q1 in quiets) or any(abs(e[0] - a) <= 16 and "shutting" in e[1] for e in events) \
            or any(x < b + 20 and y > a - 20 for x, y in down.get("tailscale", []))
        if b - a >= 13 and not excused:
            said = [x["m"] for x in out if "MEDIASERVER is down" in x["title"]]
            still = [i for i in said if i < a]                      # part of an incident that was already open
            assert any(a <= m <= a + 13 for m in said) or still, (seed, a, b, titles(out))
    assert st["incidents"] == [], (seed, st["incidents"])
    return len(out)


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, f in tests:
        try:
            f()
        except AssertionError as e:
            failed += 1
            print("FAIL", name, str(e)[:600])
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    total = 0
    if not failed:
        with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) - 1)) as pool:
            total = sum(pool.map(random_run, range(runs), chunksize=4))
    print(f"{len(tests) - failed} of {len(tests)} rules hold" + (f"; {runs} random runs of 5 days, {total} messages, nothing wrong" if not failed else ""))
    sys.exit(bool(failed))
