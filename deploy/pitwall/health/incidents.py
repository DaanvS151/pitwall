"""What reaches the phone, and when. Rules only: no clock, no files, no network, so all of it can be tested
(tests/test_incidents.py, tests/replay_2026_12_20.py).

pitwall-health calls step() once a minute with what it measured. step() updates the state and leaves the messages to send
in st["outbox"]. Why it exists (owner's to-do, 2026-12-20): one power-off for BIOS work had sent 13 notifications.

  * One incident: one alert, and one all-clear when it is over.
  * A symptom is not an incident. While something a check runs on is down, the check is part of that.
  * A short outage is not an incident. Every check has its own patience; only a run of short ones is reported.
  * Quiet time silences one machine and ends by itself once the machine has answered for an hour.
  * What nobody has to act on now goes into one summary in the morning.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

SAST = timezone(timedelta(hours=2))
MIN, HOUR, DAY = 60, 3600, 86400
URGENT, HIGH, NORMAL, SUMMARY = 5, 4, 3, 2      # ntfy priorities. SUMMARY: never an alert, only the morning summary
AREAS = {"mediaserver": "MEDIASERVER", "pitwall": "Pitwall"}

JOIN = 15 * MIN               # another problem on the same machine this soon after an alert is the same incident
SIGNAL = 15 * MIN             # a shutdown note explains an outage that starts within this time
RESTART = 30                  # minutes a machine gets when it said it was restarting
SETTLED = HOUR                # quiet time ends, and a silenced incident closes, after this long without trouble
QUIET_UNUSED = 12 * HOUR      # quiet time that nothing happened in
SHORT_RUN, SHORT_WINDOW = 4, 3 * HOUR           # this many short outages in this time is worth one message
GAP = 10 * MIN                # longer than this between two runs: this script wasn't watching, so clocks start again
STALE = 2 * DAY               # a check nobody has reported on for this long is forgotten
MAX_AN_HOUR = 8               # a fault in these rules must not become another flood
MORNING = (9, 20)             # SAST. The daily health check runs at 09:00; its message carries the summary if it has one


@dataclass(frozen=True)
class Check:
    area: str
    label: str                          # how it reads in a sentence
    title: str = ""                     # headline of the alert when this is the cause
    over: str = ""                      # headline of the all-clear
    say: str = ""                       # what it means and what to do
    priority: int = NORMAL
    after: int = 6                      # minutes it has to stay bad before it counts
    clear: int = 6                      # minutes it has to stay good before it is over
    needs: tuple[str, ...] = ()         # what it runs on


CHECKS = {
    # MEDIASERVER. On 2026-12-20 outages of 4 and 9 minutes had to stay silent, and came 10 and 11 minutes apart.
    "mediaserver": Check(
        "mediaserver", "MEDIASERVER", "MEDIASERVER is down", "MEDIASERVER is back",
        "Plex, downloads, Shakedown and streaming away from home are down with it. If it froze, switch its plug off and "
        "on in the app, or hold the power button until it turns off and start it again.",
        URGENT, after=12, clear=15, needs=("tailscale",)),
    "shakedown": Check(
        "mediaserver", "Shakedown", "Shakedown isn't answering", "Shakedown answers again",
        "MEDIASERVER is up, but chats can't see Plex or the downloads.", after=20, needs=("mediaserver",)),
    "remote": Check(
        "mediaserver", "streaming away from home", "Streaming away from home is down", "Streaming away from home works again",
        "Plex works at home. Away from home the apps fall back to Plex's own relay, which is slower.",
        after=20, needs=("mediaserver", "stack:Plex")),

    # pitwall
    "service:tailscaled": Check("pitwall", "Tailscale", "Pitwall is off your private network", "Pitwall is reachable again",
                                "The server is running, but no device can open it.", HIGH),
    "tailscale": Check("pitwall", "Tailscale", "Pitwall is off your private network", "Pitwall is reachable again",
                       "The server is running, but no device can open it.", HIGH, needs=("service:tailscaled",)),
    "service:docker": Check("pitwall", "Docker", "Everything on Pitwall has stopped", "Pitwall is running again",
                            "Docker isn't running, so chat, the Workspace, web search and pictures are down.", HIGH),
    "container:open-webui": Check("pitwall", "chat", "Pitwall chat is down", "Pitwall chat is back", "", HIGH,
                                  needs=("service:docker",)),
    "open-webui-http": Check("pitwall", "chat", "Pitwall chat isn't answering", "Pitwall chat is back",
                             "It is running but doesn't respond.", HIGH, after=8, needs=("container:open-webui",)),
    "workspace-mount": Check("pitwall", "the Workspace disk", "The Workspace disk is missing", "The Workspace disk is back",
                             "Files in the Workspace can't be opened or saved.", HIGH),
    "container:open-terminal": Check("pitwall", "the Workspace", "The Workspace is down", "The Workspace is back",
                                     "Documents, files and code don't work until it is.",
                                     needs=("service:docker", "workspace-mount")),
    "container:search-router": Check("pitwall", "web search", "Web search is down", "Web search is back",
                                     needs=("service:docker",)),
    "container:image-router": Check("pitwall", "making pictures", "Making pictures doesn't work", "Making pictures works again",
                                    needs=("service:docker",)),
    "service:pitwall-dash": Check("pitwall", "the dashboard", "The dashboard is down", "The dashboard is back"),
    "service:pitwall-workspace-firewall": Check(
        "pitwall", "the Workspace firewall", "The Workspace firewall is off", "The Workspace firewall is on again",
        "Code in the Workspace may reach your home network. Don't run anything you don't trust until this is fixed.", HIGH),
    "workspace-firewall-rule": Check(
        "pitwall", "the Workspace firewall", "The Workspace firewall is off", "The Workspace firewall is on again",
        "Code in the Workspace may reach your home network. Don't run anything you don't trust until this is fixed.", HIGH,
        needs=("service:pitwall-workspace-firewall",)),
    "disk": Check("pitwall", "Pitwall's disk", "Pitwall's disk is filling up", "Pitwall's disk has room again", clear=60),
    "workspace-disk": Check("pitwall", "the Workspace disk", "The Workspace is nearly full", "The Workspace has room again",
                            clear=60, needs=("workspace-mount",)),
    "memory": Check("pitwall", "Pitwall's memory", "Pitwall is almost out of memory", "Pitwall has memory to spare again",
                    after=10, clear=30),
    "backup-age": Check("pitwall", "the backup", "Pitwall hasn't been backed up", "Pitwall is backed up again", after=0, clear=0),
    "backup-copy": Check("pitwall", "the backup copy", "Pitwall's backups aren't leaving the server",
                         "Pitwall's backups are being copied again",
                         "The only copies are on Pitwall itself. MEDIASERVER normally copies them to Google Drive every night.",
                         after=0, clear=0),
    "openrouter-budget": Check("pitwall", "the OpenRouter budget", "The OpenRouter budget is nearly used up",
                               "The OpenRouter budget has reset", after=0, clear=0),
}
# Items of MEDIASERVER's own hourly check (check-stack.ps1). It only reports changes, so a failure counts once the next
# hourly run has come and gone without a "Recovered".
STACK = Check("mediaserver", "", "", "", "", after=65, clear=2, needs=("mediaserver",))
FEEDS = re.compile(r"\(24 h\)|1337x|trawl|feed|indexer", re.I)      # history counts and feeds: morning summary
ALIASES = {"Plex public (Oracle relay)": "remote"}


def spec(name: str) -> Check:
    if name in CHECKS:
        return CHECKS[name]
    area, _, item = name.partition(":")
    if area == "stack":
        item = re.sub(r"^container ", "", item)
        return replace(STACK, label=item, title=f"{item} is down on MEDIASERVER", over=f"{item} is back",
                       priority=SUMMARY if FEEDS.search(item) else NORMAL)
    if area == "self":
        return Check("pitwall", f"the check of {item}", f"Pitwall can't check {item}", f"Pitwall can check {item} again",
                     "Until this is fixed, a problem there would go unnoticed.", after=30)
    return Check("pitwall", name, f"{name} has a problem", f"{name} is fine again")


def upstream(name: str) -> list[str]:
    """Everything this check runs on, directly or not."""
    out, todo = [], list(spec(name).needs)
    while todo:
        n = todo.pop()
        if n not in out:
            out.append(n)
            todo += spec(n).needs
    return out


# --- wording ----------------------------------------------------------------------------------------------------------

def clock(t: float, now: float) -> str:
    a, b = datetime.fromtimestamp(t, SAST), datetime.fromtimestamp(now, SAST)
    if a.date() == b.date():
        return f"{a:%H:%M}"
    return f"{a:%a %H:%M}" if (b.date() - a.date()).days < 6 else f"{a:%a} {a.day} {a:%b %H:%M}"


def span(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} day{'s' * (d > 1)}" + (f" {h} h" if h else "")


def listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def upper(s: str) -> str:
    return s[:1].upper() + s[1:]


# --- state ------------------------------------------------------------------------------------------------------------

def new_state() -> dict:
    return {"checks": {}, "incidents": [], "quiet": {}, "planned": {}, "short": [], "short_told": {}, "summary": [],
            "summary_day": "", "gpu": 0, "outbox": [], "sent": [], "recent": [], "next": 1, "last": 0}


def bad(st: dict, name: str) -> bool:
    c = st["checks"].get(name)
    return bool(c) and c["bad"] is not None


def quiet_now(st: dict, area: str, now: float) -> bool:
    q = st["quiet"].get(area)
    return bool(q) and q["from"] <= now and (q["until"] is None or now < q["until"])


def trouble_since(st: dict, name: str, now: float) -> float | None:
    """When this check's own trouble started. None if it is fine, or if something it runs on is down: then it is a
    symptom. When that comes back its time starts again, because a service needs a moment to start."""
    if not bad(st, name):
        return None
    start = st["checks"][name]["bad"]
    for up in upstream(name):
        if bad(st, up):
            return None
        start = max(start, (st["checks"].get(up) or {}).get("back", 0))
    return start


def patience(st: dict, name: str) -> int:
    p = st["planned"].get(name)
    return RESTART if p and p["kind"] == "restart" else spec(name).after


def note(st: dict, now: float, text: str) -> None:
    if not any(s["text"] == text for s in st["summary"]):
        st["summary"].append({"at": now, "text": text})


def push(st: dict, now: float, kind: str, title: str, lines: list[str], priority: int, inc: int | None = None,
         click: str = "alerts") -> None:
    """Hand one message over for sending. pitwall-health sends the outbox and keeps what it couldn't deliver."""
    st["sent"] = [t for t in st["sent"] if now - t < HOUR]
    if len(st["sent"]) >= MAX_AN_HOUR:
        note(st, now, f"{clock(now, now)} {title}")
        return
    st["sent"].append(now)
    if len(st["sent"]) == MAX_AN_HOUR:
        lines = [*lines, "That is a lot for one hour, so the rest waits for the morning summary."]
    msg = {"kind": kind, "inc": inc, "title": title, "message": "\n".join(x for x in lines if x), "priority": priority,
           "click": click, "at": now}
    st["outbox"].append(msg)
    st["recent"] = [*st["recent"], {"at": now, "kind": kind, "title": title, "message": msg["message"]}][-20:]


# --- what comes in ----------------------------------------------------------------------------------------------------

def untold(st: dict, name: str, start: float, end: float, counts: bool) -> None:
    """Keep an outage nobody was told about: for the morning summary, and (counts) to notice a run of them."""
    if spec(name).priority > SUMMARY and name not in st["planned"]:
        st["short"].append([name, start, end, counts])


def observe(st: dict, now: float, seen: dict[str, tuple[bool, str]]) -> None:
    """This minute's readings: {name: (fine, detail)}. Leave a check out when it couldn't be read; it keeps its state."""
    was_down = {n for n in st["checks"] if bad(st, n)}
    for name, (fine, detail) in seen.items():
        c = st["checks"].setdefault(name, {"bad": None, "good": now, "back": 0, "detail": "", "read": now})
        c["detail"], c["read"] = detail, now
        if fine and c["bad"] is not None:
            above = upstream(name)
            symptom = any(up in was_down or (st["checks"].get(up) or {}).get("back", 0) >= c["bad"] for up in above)
            if not symptom and not any({name, *above} & set(i["checks"]) for i in st["incidents"]):
                untold(st, name, c["bad"], now, not quiet_now(st, spec(name).area, now))
            c.update(bad=None, good=now, back=now, noted=False)
        elif not fine and c["bad"] is None:
            c.update(bad=now, good=None)


def items(text: str) -> set[str]:
    return {ALIASES.get(x, f"stack:{x}") for x in (y.strip(" .") for y in text.split(",")) if x}


def set_stack(st: dict, at: float, failing: set[str], recovered: set[str]) -> None:
    """check-stack names everything that is failing now, so any item of its own that it doesn't name is fine. The relay is
    the exception: it leaves that to the relay watcher, so only an explicit "Recovered" counts."""
    fine = ({n for n in st["checks"] if n.startswith("stack:")} | recovered) - failing
    observe(st, at, {n: (False, "failing in MEDIASERVER's hourly check") for n in failing} | {n: (True, "fine") for n in fine})


def take(st: dict, now: float, ev: dict) -> None:
    """A message from another machine, in ntfy's shape. Fold it in, keep it for the summary, or pass it on."""
    title, text = str(ev.get("title") or ""), str(ev.get("message") or "")
    at = min(now, float(ev.get("time") or now))
    host = next((i for i in st["incidents"] if "mediaserver" in i["checks"]), None)
    if title == "Media server problem":
        set_stack(st, at, items(text.partition("Failing:")[2]), set())
    elif title == "Media server OK again":
        done, _, left = text.partition("(still failing:")
        set_stack(st, at, items(left.strip().removesuffix(")")), items(done.partition("Recovered:")[2]))
    elif title in ("Oracle relay DOWN", "Oracle relay back"):
        observe(st, at, {"remote": (title.endswith("back"), "Plex didn't answer through the Oracle relay")})
    elif title in ("MEDIASERVER crashed and restarted", "MEDIASERVER restarted unexpectedly"):
        if host:
            host["why"] = text
        else:
            note(st, now, f"MEDIASERVER: {text[:1].lower()}{text[1:]}")
    elif title == "MEDIASERVER: graphics card error":
        st["gpu"] = at
        note(st, now, f"MEDIASERVER's graphics driver logged an error at {clock(at, now)}.")
    elif title == "MEDIASERVER is shutting down":
        st["planned"]["mediaserver"] = {"at": at, "kind": "restart" if text.lower().startswith("restart") else "off"}
    elif re.match(r"(?i)media ?server is (down|up)\b", title) or title in ("Pitwall: unreachable", "Pitwall: back"):
        pass    # healthchecks.io and the old Windows watch: both are measured here directly
    elif ev.get("from") == "health check":
        lines = [text]
        if st["summary_day"] != f"{datetime.fromtimestamp(now, SAST):%F}":
            st["summary_day"] = f"{datetime.fromtimestamp(now, SAST):%F}"
            lines += summary_lines(st, now)
            st["summary"], st["short"] = [], []
        push(st, now, "health check", title, lines, min(HIGH, int(ev.get("priority") or NORMAL)), click=ev.get("click") or "alerts")
    elif quiet_now(st, "mediaserver", now) or now - at > 3 * HOUR:
        note(st, now, f"{title}: {text}"[:300])
    else:
        push(st, now, "passed on", title or "MEDIASERVER", [text], min(HIGH, int(ev.get("priority") or NORMAL)), click="")


# --- quiet time and shutdown notes --------------------------------------------------------------------------------------

def quiet(st: dict, now: float, area: str, minutes: int | None = None, why: str = "", start: float | None = None) -> None:
    """Silence one machine for some minutes, or (None) until it has been fine for an hour."""
    start = start or now
    st["quiet"][area] = {"from": start, "until": None if minutes is None else start + minutes * MIN, "why": why,
                         "used": any(bad(st, n) for n in st["checks"] if spec(n).area == area and spec(n).priority > SUMMARY)}


def resume(st: dict, now: float, area: str) -> None:
    """Watch it again, and say what is still wrong and was kept quiet."""
    st["quiet"].pop(area, None)
    for inc in [i for i in st["incidents"] if i["area"] == area and not i["told"]]:
        if any(bad(st, n) for n in inc["checks"]):
            tell(st, inc, now, "Quiet time is over and this is still going on. ")


def fine_since(st: dict, area: str) -> float | None:
    """Since when nothing on this machine that could raise an alert has been wrong."""
    names = [n for n in st["checks"] if spec(n).area == area and spec(n).priority > SUMMARY]
    return None if any(bad(st, n) for n in names) else max([st["checks"][n]["back"] for n in names], default=0)


def end_quiet(st: dict, now: float) -> None:
    for area, q in list(st["quiet"].items()):
        if now < q["from"]:
            continue
        fine = fine_since(st, area)
        q["used"] = q["used"] or fine is None
        if q["until"] is not None:
            if now >= q["until"]:
                resume(st, now, area)
        elif (q["used"] and fine is not None and now - fine >= SETTLED) or (not q["used"] and now - q["from"] >= QUIET_UNUSED):
            del st["quiet"][area]
            known = [i for i in st["incidents"] if i["area"] == area and i["told"]]
            for i in known:
                i["was_quiet"] = True                   # the all-clear says it
            if not known:
                note(st, now, f"Quiet time for {AREAS[area]} ended at {clock(now, now)}"
                              + (", after an hour without trouble." if q["used"] else ": nothing had happened."))


def shutdown_notes(st: dict, now: float) -> None:
    """A machine that says it is switching off is not an incident. One that says it is restarting gets longer."""
    for name, p in list(st["planned"].items()):
        c = st["checks"].get(name)
        down = c["bad"] if c else None
        if down is not None and down - p["at"] > SIGNAL:
            del st["planned"][name]                     # this outage is about something else
        elif down is not None:
            p["seen"] = down
        elif p.get("seen") and now - c["good"] >= spec(name).clear * MIN:
            del st["planned"][name]
            if p["kind"] == "off":
                note(st, now, f"{spec(name).label} was switched off at {clock(p['at'], now)} and has been back since "
                              f"{clock(c['good'], now)}.")
        elif not p.get("seen") and now - p["at"] > SIGNAL:
            del st["planned"][name]                     # it never went down


def switched_off(st: dict, name: str) -> bool:
    p = st["planned"].get(name)
    return bool(p) and p["kind"] == "off" and "seen" in p


# --- incidents --------------------------------------------------------------------------------------------------------

def tell(st: dict, inc: dict, now: float, lead: str = "") -> None:
    if quiet_now(st, inc["area"], now):
        return
    name = inc["checks"][0]
    s, c = spec(name), st["checks"][name]
    if name == "mediaserver":
        p = st["planned"].get(name)
        first = (f"It restarted at {clock(p['at'], now)} and hasn't come back." if p else
                 f"No answer since {clock(inc['from'], now)} ({span(now - inc['from'])}).")
        if 0 <= inc["from"] - st["gpu"] < SIGNAL:
            first += f" The graphics driver logged an error at {clock(st['gpu'], now)}, just before."
    else:
        first = f"Since {clock(inc['from'], now)}: {c['detail']}."
    others = [n for n in st["checks"] if n not in inc["checks"] and bad(st, n) and spec(n).area == inc["area"]
              and spec(n).priority > SUMMARY and name not in upstream(n)]
    also = f"Also failing: {listed(sorted({spec(n).label for n in others}))}." if others else ""
    push(st, now, "alert", s.title, [lead + first, s.say, also], inc["priority"], inc["id"])
    inc["told"] = now


def raise_incidents(st: dict, now: float) -> None:
    due = []
    for name in st["checks"]:
        t = trouble_since(st, name, now)
        if t is not None and now - t >= patience(st, name) * MIN and not switched_off(st, name) \
                and not any(name in i["checks"] for i in st["incidents"]):
            due.append((-spec(name).priority, t, name))
    for _, t, name in sorted(due):
        s, c = spec(name), st["checks"][name]
        if s.priority == SUMMARY:
            if not c.get("noted"):
                c["noted"] = True
                note(st, now, f"{s.label}: failing since {clock(c['bad'], now)}.")
            continue
        behind = next((i for i in st["incidents"] if i["area"] == s.area and set(i["checks"]) & set(upstream(name))), None)
        if behind:                                      # the machine is back, this isn't
            root = spec(behind["checks"][0]).label
            behind["checks"].append(name)
            if behind["told"] and not quiet_now(st, s.area, now):
                push(st, now, "alert", f"{root} is back, but {s.label} isn't", [f"{upper(c['detail'])}.", s.say], s.priority,
                     behind["id"])
            continue
        hushed = quiet_now(st, s.area, now)
        near = next((i for i in st["incidents"] if i["area"] == s.area and (
            (hushed and not i["told"]) or (i["told"] and now - i["told"] < JOIN and i["priority"] >= s.priority))), None)
        if near and s.priority > near["priority"]:
            near["checks"].insert(0, name)
            near["priority"] = s.priority
        elif near:
            near["checks"].append(name)
        if near:
            continue
        inc = {"id": st["next"], "area": s.area, "checks": [name], "from": t, "told": None, "priority": s.priority}
        st["next"] += 1
        for old in [i for i in st["incidents"] if i["area"] == s.area and all(name in upstream(n) for n in i["checks"])]:
            inc["checks"] += old["checks"]              # what was reported earlier turns out to be a symptom of this
            inc["told"] = old["told"]
            st["incidents"].remove(old)
        st["incidents"].append(inc)
        tell(st, inc, now)


def close_incidents(st: dict, now: float) -> None:
    for inc in list(st["incidents"]):
        checks = [n for n in inc["checks"] if n in st["checks"]]
        below = [n for n in st["checks"] if spec(n).area == inc["area"] and spec(n).priority > SUMMARY
                 and set(upstream(n)) & set(checks)]
        if any(bad(st, n) for n in checks + below):
            continue
        end = max(st["checks"][n]["back"] for n in checks)
        calm = max(st["checks"][n]["back"] for n in checks + below)     # since when all of it has been fine
        hold = max(spec(n).clear * MIN for n in checks)
        if now - calm < (max(hold, SETTLED) if quiet_now(st, inc["area"], now) else hold):
            continue
        st["incidents"].remove(inc)
        s = spec(inc["checks"][0])
        times = f"from {clock(inc['from'], now)} to {clock(end, now)} ({span(end - inc['from'])})"
        unsent = [m for m in st["outbox"] if m["inc"] == inc["id"]]
        if inc["told"] and not unsent:
            also = sorted({spec(n).label for n in inc["checks"] + below} - {s.label})
            push(st, now, "all clear", s.over, [f"Down {times}." if inc["area"] == "mediaserver" else f"It lasted {times}.",
                                                f"{upper(listed(also))} {'work' if len(also) > 1 else 'works'} again." if also else "",
                                                inc.get("why", ""),
                                                "Quiet time is over: you will hear about new trouble." if inc.get("was_quiet") else ""],
                 max(SUMMARY, inc["priority"] - 2), inc["id"])
        else:                                           # never told, or the alert is still waiting to go out
            st["outbox"] = [m for m in st["outbox"] if m["inc"] != inc["id"]]
            untold(st, inc["checks"][0], inc["from"], end, bool(unsent))
            if inc.get("why"):
                note(st, now, inc["why"])


def short_outages(st: dict, now: float) -> None:
    """One short outage is nothing. Several in a row are a sign, and none of them alone would ever be reported."""
    st["short"] = [x for x in st["short"] if now - x[2] < DAY]
    for name in {x[0] for x in st["short"]}:
        runs = [x for x in st["short"] if x[0] == name and x[3] and now - x[2] < SHORT_WINDOW]
        area = spec(name).area
        if len(runs) >= SHORT_RUN and now - st["short_told"].get(name, 0) > DAY and not quiet_now(st, area, now) \
                and not any(name in i["checks"] for i in st["incidents"]):
            st["short_told"][name] = now
            push(st, now, "alert", f"{upper(spec(name).label)} keeps dropping out",
                 [f"{len(runs)} short outages since {clock(runs[0][1], now)}, the longest {span(max(x[2] - x[1] for x in runs))}. "
                  "It is answering right now."], NORMAL)


def morning(st: dict, now: float) -> None:
    """Once a day, if there is anything in it. Known outages are added, but aren't a reason to send it on their own,
    except on Mondays."""
    local = datetime.fromtimestamp(now, SAST)
    if (local.hour, local.minute) < MORNING or st["summary_day"] == f"{local:%F}":
        return
    st["summary_day"] = f"{local:%F}"
    lines, news = summary_lines(st, now), bool(st["summary"] or st["short"])
    if news or (lines and local.weekday() == 0):
        push(st, now, "summary", "Small things since yesterday" if news else "Still open", lines, SUMMARY)
    st["summary"], st["short"] = [], []


def small_things(st: dict, now: float) -> list[str]:
    lines = []
    for name in dict.fromkeys(x[0] for x in st["short"]):
        runs = [f"{clock(a, now)} ({span(b - a)})" for n, a, b, _ in st["short"] if n == name]
        often = {1: "once", 2: "twice"}.get(len(runs), f"{len(runs)} times")
        lines.append(f"{upper(spec(name).label)} had trouble {often}: {listed(runs[-6:])}.")
    return lines + [s["text"] for s in st["summary"]]


def summary_lines(st: dict, now: float) -> list[str]:
    lines = small_things(st, now)
    lines += [f"{spec(n).label} has been switched off since {clock(p['at'], now)}." for n, p in st["planned"].items() if switched_off(st, n)]
    for inc in st["incidents"]:
        s = spec(inc["checks"][0])
        lines.append(f"Still open: {s.title} since {clock(inc['from'], now)}"
                     + (" (quiet)" if quiet_now(st, inc["area"], now) else "") + ".")
    return lines


def tidy(st: dict, now: float) -> None:
    """Forget checks nobody reports on any more, so an incident can't hang on one. Silence isn't good news: no all-clear."""
    for name, c in list(st["checks"].items()):
        if now - c["read"] <= STALE:
            continue
        if c["bad"] is not None and spec(name).priority > SUMMARY and not any(bad(st, up) for up in upstream(name)):
            note(st, now, f"{upper(spec(name).label)} was failing on {clock(c['bad'], now)}, and nothing has been heard since.")
        del st["checks"][name]
        for inc in list(st["incidents"]):
            if name in inc["checks"]:
                inc["checks"].remove(name)
                if not inc["checks"]:
                    st["incidents"].remove(inc)


def step(st: dict, now: float, seen: dict[str, tuple[bool, str]], events: list[dict] | tuple = ()) -> None:
    if st["last"] and now - st["last"] > GAP:
        for name, c in st["checks"].items():
            if c["bad"] is not None and not any(name in i["checks"] for i in st["incidents"]):
                c["bad"] = now
    st["last"] = now
    for ev in events:
        take(st, now, ev)
    observe(st, now, seen)
    shutdown_notes(st, now)
    end_quiet(st, now)
    raise_incidents(st, now)
    close_incidents(st, now)
    short_outages(st, now)
    morning(st, now)
    tidy(st, now)


def view(st: dict, now: float) -> dict:
    """What the dashboard and the daily health check may read. No secrets in here."""
    areas = {}
    for area, label in AREAS.items():
        q = st["quiet"].get(area)
        inc = [i for i in st["incidents"] if i["area"] == area]
        areas[area] = {
            "label": label, "quiet": q and {k: q[k] for k in ("from", "until", "why")}, "quiet_now": quiet_now(st, area, now),
            "switched_off": switched_off(st, area),
            "incidents": [{"title": spec(i["checks"][0]).title, "text": spec(i["checks"][0]).say, "since": i["from"],
                           "told": i["told"], "priority": i["priority"], "checks": i["checks"]} for i in inc],
            "failing": sorted(n for n in st["checks"] if bad(st, n) and spec(n).area == area)}
    recent = [{k: r[k] for k in ("at", "kind", "title")} for r in st["recent"][-8:]]
    return {"at": now, "areas": areas, "recent": recent, "summary": small_things(st, now)}
