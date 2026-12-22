"""Every rule in incidents.py, on a made-up clock. Run: python3 tests/test_incidents.py [random runs, default 24]"""
import concurrent.futures
import json
import os
import pathlib
import random
import re
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import incidents as inc  # noqa: E402

T0 = datetime(2026, 12, 20, 6, 0, tzinfo=inc.SAST).timestamp()     # a Sunday, 06:00
M = 60
PITWALL = ["tailscale", "service:docker", "container:open-webui", "open-webui-http", "container:open-terminal",
           "container:search-router", "disk", "openrouter-budget"]


def sim(minutes, down=None, events=(), do=(), names=("mediaserver", "shakedown", *PITWALL), st=None, sending=lambda m: True,
        off=lambda m: False, start=T0, watch=None):
    """Run minute by minute. down: {check: [(from, to), ...]} in minutes. events: [(minute, title, text)].
    do: [(minute, function(state, now))]. off(m): this script isn't running. watch(state, now, minute, messages) looks on.
    Returns (messages, state)."""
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
        if watch:
            watch(st, now, m, out)
    return out, st


def titles(out, summary=True):
    return [x["title"] for x in out if summary or x["kind"] != "summary"]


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
    assert titles(out) == ["MEDIASERVER is down", "MEDIASERVER is back, but Plex isn't", "Plex is back"], titles(out)
    assert "06:30 to 07:01 (31 min)" in out[1]["message"] and out[1]["priority"] == inc.NORMAL and out[2]["m"] >= 200, out[1:]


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
    assert "Also failing: the Workspace." in out[0]["message"] and "Also fine again: the Workspace." in out[1]["message"], out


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
    many = [(30 + i // 5, f"Something new {i}", "x") for i in range(40)]
    out, st = sim(89, {}, many)
    assert len(out) == inc.MAX_AN_HOUR and "The rest waits" in out[-1]["message"] and len(st["summary"]) == 32
    out, _ = sim(300, {**host(40, 100), "container:search-router": [(40, 200)]}, many)      # an outage is never held back
    assert titles(out)[8:] == ["MEDIASERVER is down", "Web search is down", "MEDIASERVER is back", "Web search is back"], titles(out)
    assert [x["m"] for x in out[8:10]] == [52, 90], out[8:10]                               # a normal alert waits for room


def test_a_check_that_goes_silent_gets_no_all_clear():
    out, st = sim(16 * 24 * 60, {}, [(30, "Oracle relay DOWN", "")])
    assert titles(out)[0] == "Streaming away from home is down" and not any("works again" in t for t in titles(out)), titles(out)
    assert st["incidents"] == []


def test_the_scripts_only_report_changes():
    """Four days without a word about Plex means it is still down (2026-12-22: it was forgotten after two)."""
    ev = [(30, "Media server problem", "Failing: Plex"), (4 * 24 * 60, "Media server OK again", "Recovered: Plex")]
    out, _ = sim(4 * 24 * 60 + 60, {}, ev)
    assert titles(out)[0] == "Plex is down on MEDIASERVER" and titles(out)[-1] == "Plex is back" and len(out) == 3, titles(out)


# Found by reading the rules critically on 2026-12-22, before they went live: cases in which an outage would have been silent.

def test_a_second_outage_while_something_is_still_broken():
    twice = [(130, 190), (490, 1090)]
    out, st = sim(1500, {"mediaserver": twice, "shakedown": twice}, [(131, "Oracle relay DOWN", ""), (1300, "Oracle relay back", "")])
    but = "MEDIASERVER is back, but streaming away from home isn't"
    assert titles(out) == ["MEDIASERVER is down", but, "MEDIASERVER is down", but, "Streaming away from home works again"], titles(out)
    assert [x["m"] for x in out[1:4]] == [210, 502, 1110] and st["incidents"] == [], [x["m"] for x in out]
    out, _ = sim(3000, {"container:search-router": [(30, 100), (1500, 1600)], "container:open-terminal": [(31, 2900)]})
    assert titles(out, False) == ["Web search is down", "Web search is back, but the Workspace isn't", "Web search is down",
                                  "Web search is back", "The Workspace is back"], titles(out)


def test_what_starts_after_the_alert_gets_its_own():
    chat = {"container:open-webui": [(30, 500)], "open-webui-http": [(30, 500)]}
    out, _ = sim(300, {**chat, "service:pitwall-workspace-firewall": [(40, 400)]}, names=[*PITWALL, "service:pitwall-workspace-firewall"])
    assert titles(out) == ["Pitwall chat is down", "The Workspace firewall is off"] and out[1]["m"] == 46, titles(out)
    out, _ = sim(300, {"service:pitwall-dash": [(30, 60)], "backup-age": [(40, 250)]}, names=["service:pitwall-dash", "backup-age"])
    assert titles(out) == ["The dashboard is down", "Pitwall hasn't been backed up", "The dashboard is back", "Pitwall is backed up again"]


def test_a_small_fault_does_not_keep_it_quiet():
    """Installed while MEDIASERVER was already down: that outage counts as known, and the machine is quiet."""
    st = {**inc.new_state(), "summary_day": "2026-12-20"}
    st["checks"]["mediaserver"] = {"bad": T0 - 86400, "good": None, "back": 0, "detail": "x", "read": T0}
    st["incidents"] = [{"id": 1, "area": "mediaserver", "checks": ["mediaserver"], "from": T0 - 86400, "told": T0 - 86400, "priority": 5}]
    inc.quiet(st, T0, "mediaserver", None, "already known")
    out, st = sim(1300, {"mediaserver": [(0, 300), (900, 1100)], "shakedown": [(0, 5000)]}, st=st)
    assert titles(out) == ["MEDIASERVER is back, but Shakedown isn't", "MEDIASERVER is down", "MEDIASERVER is back, but Shakedown isn't"], titles(out)
    assert out[0]["m"] == 360 and "Quiet time is over" in out[0]["message"] and st["quiet"] == {}, out[0]
    # Pitwall: the backups haven't left the server for days, and somebody taps "I'm working on it"
    out, _ = sim(3000, {"backup-copy": [(10, 5000)], "container:open-webui": [(2000, 2100)]}, names=[*PITWALL, "backup-copy"],
                 do=[(60, lambda st, now: inc.quiet(st, now, "pitwall"))])
    assert titles(out, False) == ["Pitwall's backups aren't leaving the server", "Pitwall chat is down", "Pitwall chat is back"], titles(out)


def test_what_is_said_when_quiet_time_runs_out():
    tap = [(5, lambda st, now: inc.quiet(st, now, "mediaserver", 180))]
    out, _ = sim(400, {"mediaserver": [(10, 60)], "shakedown": [(10, 350)]}, do=tap)
    assert titles(out) == ["Shakedown isn't answering", "Shakedown answers again"] and out[0]["m"] == 185, titles(out)
    assert out[0]["message"].startswith("Quiet time is over") and "Since 07:00" in out[0]["message"], out[0]["message"]
    three = {n: [(20, 900)] for n in ("container:open-webui", "service:pitwall-workspace-firewall", "disk")}
    out, _ = sim(400, three, names=[*PITWALL, *three], do=[(5, lambda st, now: inc.quiet(st, now, "pitwall", 180))])
    assert len(out) == 1 and all(x in out[0]["title"] + out[0]["message"] for x in ("chat", "the Workspace firewall", "Pitwall's disk")), out
    # told, then quiet; it came back in between and is down again when quiet time ends
    out, _ = sim(300, {"mediaserver": [(10, 60), (100, 290)], "shakedown": [(10, 60), (100, 290)]},
                 do=[(30, lambda st, now: inc.quiet(st, now, "mediaserver", 180))])
    assert titles(out)[:2] == ["MEDIASERVER is down"] * 2 and out[1]["m"] == 210 and "since 07:40" in out[1]["message"], out


def test_a_shutdown_note_is_for_one_outage():
    off = [(5, 9), (17, 400)]                                       # switched off, back, and frozen eight minutes later
    out, _ = sim(300, {"mediaserver": off, "shakedown": off}, [(4, "MEDIASERVER is shutting down", "off")])
    assert titles(out) == ["MEDIASERVER is down"] and out[0]["m"] == 29, (titles(out), out and out[0]["m"])


def test_a_crash_loop_rings_three_times():
    """Ten hours of 13 minutes off and 16 on would be 40 messages, half of them loud, in the middle of the night."""
    loop = [(30 + 29 * i, 43 + 29 * i) for i in range(20)]
    out, st = sim(900, {"mediaserver": loop, "shakedown": loop})
    assert titles(out, False) == ["MEDIASERVER is down", "MEDIASERVER is back"] * 3, titles(out)
    assert "this is alert 3 since 06:42" in out[4]["message"] and not any("keeps happening" in x["message"] for x in out[:4]), out[4]
    last = [x for x in out if x["kind"] != "summary"][-1]
    assert last["m"] == loop[-1][1] + 60 and last["message"].startswith("On and off until 15:54. It has been fine for an hour now."), last
    st = sim(200, {"mediaserver": loop, "shakedown": loop})[1]
    assert "Still open: MEDIASERVER is down (on and off) since 07:28." in inc.summary_lines(st, T0 + 200 * M), inc.summary_lines(st, T0 + 200 * M)
    apart = [(30, 60), (330, 360), (630, 660), (930, 960)]              # every five hours: each of them is news
    out, _ = sim(1500, {"mediaserver": apart, "shakedown": apart})
    assert titles(out, False) == ["MEDIASERVER is down", "MEDIASERVER is back"] * 4, titles(out)


def test_an_alert_only_counts_for_what_it_names():
    """Chat had trouble in quiet time and fails again just as that ends. The first alert is about web search, so chat needs its own."""
    out, _ = sim(130, {"container:search-router": [(20, 200)], "container:open-webui": [(30, 40), (63, 200)]},
                 do=[(5, lambda st, now: inc.quiet(st, now, "pitwall", 60))])
    assert titles(out) == ["Web search is down", "Pitwall chat is down"] and out[0]["m"] == 65, titles(out)
    assert "chat" not in out[0]["message"], out[0]


def test_one_incident_does_not_close_another():
    """The disk's alert named web search too. That then keeps failing by itself, so only its own all-clear counts."""
    out, _ = sim(400, {"disk": [(5, 130)], "container:search-router": [(9, 20), (60, 75), (100, 115), (140, 155), (200, 260)]})
    assert titles(out, False) == ["Pitwall's disk is filling up", *["Web search is down", "Web search is back"] * 2, "Web search is down",
                                  "Pitwall's disk has room again", "Web search is back"], titles(out)
    assert "Also failing: web search." in out[0]["message"] and "web search" not in out[6]["message"], (out[0], out[6])
    assert "keeps happening" in out[5]["message"] and out[7]["m"] == 260 + 60, (out[5], out[7])


def test_chat_has_two_checks_and_comes_back_once():
    """Each got an alert, because the first one also named the dashboard. The last one says that chat is back."""
    out, _ = sim(300, {"open-webui-http": [(30, 100)], "service:pitwall-dash": [(33, 130)], "container:open-webui": [(60, 110)]},
                 names=("mediaserver", "shakedown", *PITWALL, "service:pitwall-dash"))
    assert [x["title"] for x in out].count("Pitwall chat is back") == 1 and out[-1]["m"] >= 130, titles(out)


def test_chat_is_not_back_while_its_other_alert_is_open():
    """Chat's first alert also named the dashboard, which stays down. The container's own alert is still open then."""
    st = inc.new_state()
    st.update(last=T0 - M, summary_day="2026-12-20", next=3)
    fine = {"bad": None, "good": T0 - 600, "back": T0 - 600, "detail": "x", "read": T0}
    down = {"bad": T0 - 1800, "good": None, "back": 0, "detail": "x", "read": T0}
    st["checks"] = {"open-webui-http": dict(fine), "service:pitwall-dash": dict(down), "container:open-webui": dict(fine)}
    st["incidents"] = [{"id": 1, "area": "pitwall", "checks": ["open-webui-http", "service:pitwall-dash"], "from": T0 - 3600, "told": T0 - 3000, "priority": 4},
                       {"id": 2, "area": "pitwall", "checks": ["container:open-webui"], "from": T0 - 3600, "told": T0 - 3000, "priority": 4, "often": True}]
    inc.step(st, T0, {"open-webui-http": (True, ""), "service:pitwall-dash": (False, "x"), "container:open-webui": (True, "")})
    assert not any("chat is back" in x["title"] for x in st["outbox"]) and len(st["incidents"]) == 2, st["outbox"]


def test_a_busy_hour_only_delays_the_morning_summary():
    busy = [(195, lambda st, now: st["sent"].extend([now] * inc.MAX_AN_HOUR))]                  # 09:15
    out, st = sim(300, host(60, 66), do=busy, st=inc.new_state())
    assert [(x["m"], x["title"]) for x in out] == [(255, "Small things since yesterday")] and "07:00 (6 min)" in out[0]["message"], out
    # the daily health check carries the summary; when it can't go out, the summary isn't lost with it
    st = inc.new_state()
    st["sent"], st["short"] = [T0] * inc.MAX_AN_HOUR, [["shakedown", T0, T0 + 60, True]]
    inc.take(st, T0, {"title": "Pitwall is fine", "message": "x", "from": "health check", "time": T0})
    assert st["short"] and st["summary_day"] == "", st


def test_an_alert_speaks_for_one_that_was_still_waiting():
    """A busy hour: web search has to wait for its alert. Chat's alert names it, so its recovery has to be told as well."""
    out, st = sim(200, {"container:search-router": [(20, 60)], "container:open-webui": [(30, 60)]},
                  do=[(15, lambda st, now: st["sent"].extend([now] * inc.MAX_AN_HOUR))])
    assert titles(out) == ["Pitwall chat is down"] and "web search" in out[0]["message"], titles(out)
    assert any("Pitwall chat is back. Also fine again: web search." in x for x in inc.small_things(st, T0 + 200 * M)), st["summary"]


def test_the_summary_does_not_replace_an_alert():
    """Quiet time ends while Tailscale is off, so MEDIASERVER can't be checked. Its alert follows when Tailscale is back."""
    out, _ = sim(330, {**host(30, 400), "tailscale": [(80, 260)], "shakedown": []}, do=[(20, lambda st, now: inc.quiet(st, now, "mediaserver", 90))],
                 st=inc.new_state())
    assert not any("MEDIASERVER is down" in x["message"] for x in out if x["kind"] == "summary"), out
    assert titles(out, False) == ["Pitwall is off your private network", "Pitwall is reachable again", "MEDIASERVER is down"] \
        or titles(out, False) == ["Pitwall is off your private network", "MEDIASERVER is down", "Pitwall is reachable again"], titles(out)


def test_a_late_all_clear_is_left_out_when_there_is_a_new_alert():
    st, now = inc.new_state(), T0
    st["sent"] = [now] * inc.MAX_AN_HOUR                                      # too many messages, so this one waits for the summary
    assert not inc.push(st, now, "all clear", "Pitwall chat is back", [], 2, 1, back=["chat", "web search"])
    assert inc.small_things(st, now) == ["06:00 Pitwall chat is back. Also fine again: web search."], inc.small_things(st, now)
    st["incidents"] = [{"told": now, "checks": ["container:search-router"]}]
    assert inc.small_things(st, now) == ["06:00 Pitwall chat is back"], inc.small_things(st, now)
    st["incidents"] = [{"told": now, "checks": ["open-webui-http"]}]
    assert inc.small_things(st, now) == ["06:00 Fine again: web search."], inc.small_things(st, now)
    st["incidents"] += [{"told": now, "checks": ["container:search-router"]}]
    assert inc.small_things(st, now) == [], inc.small_things(st, now)


def test_two_faults_at_once_do_not_hide_a_third():
    names, search = [*PITWALL, "workspace-mount"], {"container:search-router": [(30, 200)]}
    out, _ = sim(300, {"workspace-mount": [(29, 290)], "service:docker": [(30, 60)], **search}, names=names)
    assert titles(out) == ["The Workspace disk is missing", "Web search is down", "Web search is back", "The Workspace disk is back"], titles(out)
    assert "Docker" in out[0]["message"], out[0]
    out, _ = sim(300, {"workspace-mount": [(31, 290)], "service:docker": [(30, 60)], **search}, names=names)
    assert titles(out) == ["Everything on Pitwall has stopped", "Docker is fine again, but the Workspace disk isn't",
                           "The Workspace disk is back"], titles(out)
    assert "Also failing: web search" in out[1]["message"] and "Also fine again: the Workspace and web search." in out[2]["message"], out[1:]


def test_the_dashboard_shows_what_is_wrong_now():
    down = {"mediaserver": [(10, 60)], "shakedown": [(10, 350)]}
    st = sim(100, down, do=[(5, lambda st, now: inc.quiet(st, now, "mediaserver"))])[1]
    shown = inc.view(st, T0 + 100 * M)["areas"]["mediaserver"]["incidents"]
    assert [x["title"] for x in shown] == ["Shakedown isn't answering"] and "Shakedown" in inc.summary_lines(st, T0 + 100 * M)[0], shown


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


class Owner:
    """Somebody who only sees the phone, and what they believe is wrong. Checked every minute: whatever has been wrong for long
    enough, they know about; no alert is about something that is fine; and quiet time ends."""

    def __init__(self, seed):
        self.seed, self.wrong = seed, set()

    def reads(self, x, checks):
        """The words of one message, nothing else: what it says is wrong, and what it says is fine again."""
        named = lambda y: {w[0].lower() + w[1:] for w in re.split(", | and ", y)}
        fine, wrong = set(), set()
        for y in x["message"].splitlines():
            if "ine again: " in y:
                fine |= named(y.partition("ine again: ")[2][:-1])
            if y.startswith("Also failing: "):
                wrong |= named(y[len("Also failing: "):-1])
            if y.startswith("Still open: ") and not y.endswith("(quiet)."):
                wrong |= {s.label[0].lower() + s.label[1:] for s in checks if y.startswith(f"Still open: {s.title} ")}
        for s in checks:
            label = s.label[0].lower() + s.label[1:]
            if s.over and x["title"].startswith((s.over, f"{inc.upper(s.label)} is fine again")) or s.over and f" {s.over}" in x["message"]:
                fine.add(label)
            if self.about(x, s):
                wrong.add(label)
        self.wrong = self.wrong - fine | wrong

    @staticmethod
    def about(x, s):
        return x["title"] == s.title or x["title"].endswith(f", but {s.label} isn't")

    def watch(self, st, now, m, out):
        checks = {n: inc.spec(n) for n in st["checks"]}
        for x in [x for x in out[-20:] if x["m"] == m]:
            if x["kind"] == "alert" and x["inc"]:
                assert any(self.about(x, s) for n, s in checks.items() if inc.bad(st, n)), (self.seed, "an alert, and it is fine", x)
            self.reads(x, checks.values())
        members = [n for i in st["incidents"] for n in i["checks"]]
        assert len(members) == len(set(members)), (self.seed, m, "one check in two incidents", members)
        full = len([t for t in st["sent"] if now - t < 3600]) >= inc.MAX_AN_HOUR
        knows = lambda n: checks[n].label[0].lower() + checks[n].label[1:] in self.wrong
        for n, s in checks.items():
            if s.priority > inc.SUMMARY and inc.due(st, n, now) and not inc.quiet_now(st, s.area, now):
                # Docker stops again and again: then the Workspace that stays away belongs to that, until Docker holds
                assert knows(n) or any(knows(up) for up in inc.upstream(n) if up in checks) or (full and s.priority < inc.HIGH), \
                    (self.seed, m, n, "is wrong and nobody was told")
        for area, q in st["quiet"].items():
            up = inc.fine_since(st, inc.MACHINE[area])
            if q["until"] is None and up is not None:
                assert now - max(up, q["from"]) <= (inc.SETTLED if up > q["from"] else inc.DAY) + M, (self.seed, m, area, "is still quiet")


FOUND = (74, 180, 188, 233, 236, 283, 288, 318, 383, 421, 456, 495, 576, 839, 932, 1280, 2939)       # each of these found a mistake once


def random_run(seed):
    """Whatever happens: no alert without cause, no all-clear without an alert, no silence about a long outage."""
    r = random.Random(seed)
    span = 3 * 24 * 60
    names = ["mediaserver", "shakedown", *PITWALL, "service:pitwall-workspace-firewall", "service:pitwall-dash", "workspace-mount",
             "backup-copy"]
    down = {}
    often, gap = r.choice([(0.8, 900), (0.8, 900), (0.97, 40)])             # one in three: things that keep failing
    for n in names:
        t = 0
        while r.random() < often and t < span:
            t += r.randint(2, gap)
            length = r.choice([1, 3, 8, 11, 13, 20, 45, 200, 900])
            down.setdefault(n, []).append((t, t + length))
            t += length
    for a, b in down.get("mediaserver", []):
        down.setdefault("shakedown", []).append((a, b + r.randint(0, 5)))
    kinds = [("Media server problem", "Failing: Plex"), ("Media server OK again", "Recovered: Plex"), ("Oracle relay DOWN", ""),
             ("Oracle relay back", ""), ("Mediaserver is DOWN", ""), ("MEDIASERVER is shutting down", "off"),
             ("MEDIASERVER is shutting down", "restart"), ("MEDIASERVER crashed and restarted", "It crashed."), ("Hello", "x"), ("", "")]
    events = [(r.randint(0, span), *r.choice(kinds)) for _ in range(r.randint(0, 40))]
    do = []
    for _ in range(r.randint(0, 5)):
        area, mins = r.choice(list(inc.AREAS)), r.choice([None, None, 30, 240])
        do.append((r.randint(0, span), lambda st, now, a=area, x=mins: inc.quiet(st, now, a, x)))
        if r.random() < 0.3:
            do.append((r.randint(0, span), lambda st, now, a=area: inc.resume(st, now, a)))
    end = [(span + 60, "Media server OK again", "Recovered: Plex"), (span + 60, "Oracle relay back", "")]
    owner = Owner(seed)
    out, st = sim(span + 2 * 24 * 60, down, events + end, do, names, watch=owner.watch)
    assert not owner.wrong, (seed, "everything is fine, but the owner was never told so", owner.wrong)
    told, cleared = set(), set()
    for x in out:
        if x["kind"] == "alert" and x["inc"]:
            told.add(x["inc"])
        if x["kind"] == "all clear":
            assert x["inc"] in told and x["inc"] not in cleared, (seed, x)
            cleared.add(x["inc"])
        assert x["message"] is not None and x["title"], (seed, x)
        assert len(x["title"]) < 75 and "None" not in x["title"] + x["message"], (seed, x)
        if x["kind"] == "alert" and "MEDIASERVER is down" == x["title"]:
            assert any(a <= x["m"] < b and x["m"] - a >= 12 for a, b in down["mediaserver"]), (seed, x)
    for title in {x["title"] for x in out if x["kind"] == "alert" and x["inc"]}:
        at = [x["m"] for x in out if x["title"] == title and x["kind"] == "alert"]
        assert all(sum(0 <= b - a < 180 for b in at) <= inc.AGAIN + 2 for a in at), (seed, title, "rings again and again", at)
    calm = [x for x in out if not (x["kind"] == "alert" and x["priority"] >= inc.HIGH)]
    for i in calm:
        assert sum(1 for x in calm if 0 <= x["m"] - i["m"] < 60) <= inc.MAX_AN_HOUR, seed
    assert st["incidents"] == [] and st["quiet"] == {}, (seed, st["incidents"], st["quiet"])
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
            total = sum(pool.map(random_run, [*range(runs), *FOUND], chunksize=2))
    print(f"{len(tests) - failed} of {len(tests)} rules hold" + (f"; {runs + len(FOUND)} random runs of 5 days, {total} messages, nothing wrong" if not failed else ""))
    sys.exit(bool(failed))
