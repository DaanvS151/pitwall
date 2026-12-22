"""What reaches the phone, and when. Rules only: no clock, no files, no network, so all of it can be tested
(tests/test_incidents.py, tests/replay_2026_12_20.py).

pitwall-health calls step() once a minute with what it measured. step() updates the state and leaves the messages to send
in st["outbox"]. Why it exists (owner's to-do, 2026-12-20): one power-off for BIOS work had sent 13 notifications.

  * One incident: one alert, and one all-clear when it is over.
  * A symptom is not an incident. While something a check runs on is down, the check is part of that.
  * What has recovered leaves its incident, so the next time it fails is a new alert.
  * The third alert in three hours about the same thing is the last one until it has been fine for an hour.
  * A short outage is not an incident. Every check has its own patience; only a run of short ones is reported.
  * Quiet time silences one machine and ends by itself an hour after the machine is back, whatever else still fails on it.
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
MACHINE = {"mediaserver": ("mediaserver",),     # what has to be fine before the machine counts as back
           "pitwall": ("service:docker", "container:open-webui", "open-webui-http")}

SIGNAL = 15 * MIN             # a shutdown note explains an outage that starts within this time
RESTART = 30                  # minutes a machine gets when it said it was restarting
SETTLED = HOUR                # quiet time ends this long after the machine is back, or after the last trouble on it
QUIET_UNUSED = 12 * HOUR      # quiet time that nothing happened in
QUIET_MOST = DAY              # quiet time while the machine itself never went down, but something small on it fails
SHORT_RUN, SHORT_WINDOW = 4, 3 * HOUR           # this many short outages in this time is worth one message
AGAIN = 3                     # this many alerts about one thing in SHORT_WINDOW: silence until it has been fine for SETTLED
GAP = 10 * MIN                # longer than this between two runs: this script wasn't watching, so clocks start again
STALE = 2 * DAY               # a check nobody has reported on for this long is forgotten
STALE_CHANGES = 14 * DAY      # the same for what MEDIASERVER's scripts report: only changes, so silence is normal there
MAX_AN_HOUR = 8               # a fault in these rules must not become another flood. Loud alerts are never held back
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
    "workspace-disk": Check("pitwall", "the Workspace's free space", "The Workspace is nearly full", "The Workspace has room again",
                            clear=60, needs=("workspace-mount",)),
    "memory": Check("pitwall", "Pitwall's memory", "Pitwall is almost out of memory", "Pitwall has memory to spare again",
                    after=10, clear=30),
    "backup-age": Check("pitwall", "the backup", "Pitwall hasn't been backed up", "Pitwall is backed up again", after=0, clear=0),
    "backup-copy": Check("pitwall", "the backup copy", "Pitwall's backups aren't leaving the server",
                         "Pitwall's backups are being copied again",
                         "Newer backups are only on Pitwall itself. The laptop and MEDIASERVER fetch them: switch the laptop on, with "
                         "Tailscale and Google Drive running. If it was on, see docs/backups.md.",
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


def lasted(start: float, end: float, now: float) -> str:
    return f"from {clock(start, now)} to {clock(end, now)} ({span(end - start)})"


def listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def upper(s: str) -> str:
    return s[:1].upper() + s[1:]


# --- state ------------------------------------------------------------------------------------------------------------

def new_state() -> dict:
    return {"checks": {}, "incidents": [], "quiet": {}, "planned": {}, "short": [], "short_told": {}, "rang": [], "summary": [],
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


def due(st: dict, name: str, now: float) -> bool:
    """Its own trouble has lasted long enough to be told."""
    start = trouble_since(st, name, now)
    return start is not None and now - start >= patience(st, name) * MIN and not switched_off(st, name)


def note(st: dict, now: float, text: str, back: list[str] | None = None) -> None:
    """A line for the morning summary. back = what it says is fine again: small_things() leaves out what has an alert by then."""
    if not any(s["text"] == text for s in st["summary"]):
        st["summary"].append({"at": now, "text": text, **({"back": back} if back else {})})


def push(st: dict, now: float, kind: str, title: str, lines: list[str], priority: int, inc: int | None = None,
         click: str = "alerts", back: list[str] | None = None) -> bool:
    """Hand one message over for sending. pitwall-health sends the outbox and keeps what it couldn't deliver. False when there
    were too many this hour: an incident then tries again every minute, anything else goes into the morning summary."""
    st["sent"] = [t for t in st["sent"] if now - t < HOUR]
    if len(st["sent"]) >= MAX_AN_HOUR and not (kind == "alert" and priority >= HIGH):
        if not (kind == "alert" and inc):
            note(st, now, f"{clock(now, now)} {title}", back)
        return False
    st["sent"].append(now)
    if len(st["sent"]) == MAX_AN_HOUR:
        lines = [*lines, "That is a lot for one hour, so for now only loud alerts come through. The rest waits."]
    msg = {"kind": kind, "inc": inc, "title": title, "message": "\n".join(x for x in lines if x), "priority": priority,
           "click": click, "at": now}
    st["outbox"].append(msg)
    st["recent"] = [*st["recent"], {"at": now, "kind": kind, "title": title, "message": msg["message"]}][-20:]
    return True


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
        first = st["summary_day"] != f"{datetime.fromtimestamp(now, SAST):%F}"
        if push(st, now, "health check", title, [text, *(summary_lines(st, now) if first else [])],
                min(HIGH, int(ev.get("priority") or NORMAL)), click=ev.get("click") or "alerts") and first:
            summed_up(st, now)
    elif quiet_now(st, "mediaserver", now) or now - at > 3 * HOUR:
        note(st, now, f"{title}: {text}"[:300])
    else:
        push(st, now, "passed on", title or "MEDIASERVER", [text], min(HIGH, int(ev.get("priority") or NORMAL)), click="")


# --- quiet time and shutdown notes --------------------------------------------------------------------------------------

def quiet(st: dict, now: float, area: str, minutes: int | None = None, why: str = "", start: float | None = None) -> None:
    """Silence one machine for some minutes, or (None) until an hour after it is back."""
    start = start or now
    st["quiet"][area] = {"from": start, "until": None if minutes is None else start + minutes * MIN, "why": why,
                         "used": any(bad(st, n) for n in st["checks"] if spec(n).area == area and spec(n).priority > SUMMARY)}


def resume(st: dict, now: float, area: str) -> None:
    """Watch it again. catch_up() then says what is still wrong and was kept quiet."""
    if st["quiet"].pop(area, None):
        for inc in st["incidents"]:
            if inc["area"] == area:
                inc["was_quiet"] = True


def fine_since(st: dict, names) -> float | None:
    """Since when none of these checks has been wrong."""
    names = [n for n in names if n in st["checks"]]
    return None if any(bad(st, n) for n in names) else max([st["checks"][n]["back"] for n in names], default=0)


def end_quiet(st: dict, now: float) -> None:
    for area, q in list(st["quiet"].items()):
        if now < q["from"]:
            continue
        fine = fine_since(st, [n for n in st["checks"] if spec(n).area == area and spec(n).priority > SUMMARY])
        up = fine_since(st, MACHINE[area])              # the machine itself, whatever still fails on it
        q["used"] = q["used"] or fine is None
        if q["until"] is not None:
            over = now >= q["until"]
        elif not q["used"]:
            over = now - q["from"] >= QUIET_UNUSED
        elif up is not None and up > q["from"]:         # it was down, and is back
            over = now - up >= SETTLED
        else:
            over = (fine is not None and now - fine >= SETTLED) or (up is not None and now - q["from"] >= QUIET_MOST)
        if not over:
            continue
        resume(st, now, area)
        mine = [i for i in st["incidents"] if i["area"] == area]
        if q["until"] is None and not any(i["told"] or any(bad(st, n) for n in i["checks"]) for i in mine):
            note(st, now, f"Quiet time for {AREAS[area]} ended at {clock(now, now)}"
                          + (", after an hour without trouble." if q["used"] else ": nothing had happened."))


def shutdown_notes(st: dict, now: float) -> None:
    """A machine that says it is switching off is not an incident. One that says it is restarting gets longer."""
    for name, p in list(st["planned"].items()):
        c = st["checks"].get(name)
        down = c["bad"] if c else None
        again = p["kind"] == "off" and p.get("seen", down) != down      # it had been back: the note was about the first time
        if down is not None and (down - p["at"] > SIGNAL or again):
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

QUIET_IS_OVER = "Quiet time is over: you will hear about new trouble."


def still_wrong(st: dict) -> set[str]:
    """By name, because chat has two checks: it is back when both are."""
    return {spec(n).label for n in st["checks"] if bad(st, n)}


def enough(inc: dict, name: str) -> int:
    """How long this check must have been fine before it is over. Longer for something that keeps failing: a machine in a crash
    loop would ring all night."""
    return SETTLED if inc.get("often") and name == inc["checks"][0] else spec(name).clear * MIN


def covers(inc: dict, name: str) -> bool:
    """This incident's all-clear will name that check: it has it (or chat's other check), or something it runs on."""
    return any(spec(n).label == spec(name).label or n in upstream(name) for n in inc["checks"])


def twin_of(st: dict, inc: dict) -> dict | None:
    """Chat has two checks and can have two alerts. Another open one about the same thing: that one says when it is back."""
    label = spec(inc["checks"][0]).label
    return next((i for i in st["incidents"] if i["id"] != inc["id"] and i["told"] and any(spec(n).label == label for n in i["checks"])), None)


def tell(st: dict, inc: dict, now: float, lead: str = "", title: str = "") -> bool:
    """Send the alert: about the first of its checks, and naming what else is wrong on that machine by itself. That becomes
    part of this incident, unless it has one, or is louder than this and so gets an alert of its own."""
    if quiet_now(st, inc["area"], now):
        return False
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
    known = {n for i in st["incidents"] if i["id"] != inc["id"] and (i["told"] or i["priority"] > inc["priority"]) for n in i["checks"]}
    also = [n for n in st["checks"] if spec(n).area == inc["area"] and trouble_since(st, n, now) is not None and (n in known or (
        SUMMARY < spec(n).priority <= inc["priority"] and (due(st, n, now) or not n.startswith("stack:"))))]
    labels = {spec(n).label for n in also} - {s.label}
    before = [at for n, at in st["rang"] if n == name and now - at < SHORT_WINDOW]
    often = len(before) + 1 >= AGAIN
    if not push(st, now, "alert", title or s.title,
                [lead, first, s.say, f"Also failing: {listed(sorted(labels))}." if labels else "",
                 f"It keeps happening: this is alert {len(before) + 1} since {clock(before[0], now)}. You will hear again when it has "
                 "been fine for an hour." if often else ""], inc["priority"], inc["id"]):
        return False
    inc["told"], inc["often"] = now, often
    st["rang"] = [[n, at] for n, at in st["rang"] if now - at < SHORT_WINDOW] + [[name, now]]
    inc["checks"] = [*inc["checks"], *(n for n in also if n not in known and n not in inc["checks"])]
    for i in [i for i in st["incidents"] if i["id"] != inc["id"] and not i["told"]]:    # still waiting for its alert: this was it
        i["checks"] = [n for n in i["checks"] if n not in inc["checks"]]
        if not i["checks"]:
            st["incidents"].remove(i)
    return True


def catch_up(st: dict, inc: dict, now: float) -> None:
    """Outside quiet time, keep an open incident about what is wrong now. What has been fine for long enough leaves it, so
    that it can raise an alert again. If the alert was about that, say what is left; if there was no alert yet, send it."""
    here = [n for n in inc["checks"] if n in st["checks"]]
    left = sorted((n for n in here if due(st, n, now)), key=lambda n: -spec(n).priority)
    if not left:
        return                                          # all fine (close_incidents), or it may still be starting up
    wrong = still_wrong(st)
    over = [n for n in here if spec(n).label not in wrong and now - st["checks"][n]["back"] >= enough(inc, n)]
    head, start, was_quiet = here[0], trouble_since(st, left[0], now), inc.get("was_quiet")
    mine = [m for m in st["outbox"] if m["inc"] == inc["id"]]
    unsent = [m for m in mine if "wait" not in m]       # with "wait" it probably did arrive (pitwall-health)
    done = sorted({*inc.get("left", []), *over} - {head})        # the all-clear names them
    lead, title = "Quiet time is over and this is still going on." if was_quiet else "", ""
    heard = head in over and inc["told"] and not unsent
    twin = twin_of(st, {**inc, "checks": here}) if heard else None
    if heard and not twin:                              # MEDIASERVER is back, but Plex isn't
        s, what = spec(head), spec(left[0]).label
        title = f"{s.over if s.over.endswith('is back') else upper(s.label) + ' is fine again'}, but {what} isn't"
        verb = "was down" if head == "mediaserver" else "had trouble"
        lead = "\n".join(x for x in (f"{upper(s.label)} {verb} {lasted(inc['from'], st['checks'][head]['back'], now)}.",
                                     inc.get("why", ""), QUIET_IS_OVER if was_quiet else "") if x)
    elif inc["told"] and head not in over and not (was_quiet and start > inc["told"]):
        inc["checks"], inc["left"] = [n for n in here if n not in over], done       # what the phone was told still holds
        inc.pop("was_quiet", None)
        return
    # What may still be starting up, or hangs on something else, isn't in this message: it can raise its own alert.
    owed = sorted({*done, *(n for n in here if n not in left)} - ({head} if head in over else set())) if inc["told"] else []
    new = {**inc, "checks": left, "from": start, "priority": spec(left[0]).priority, "left": owed}
    if not tell(st, new, now, lead, title):
        return
    if head in over:                                    # what still waits to go out has been overtaken
        st["outbox"] = [m for m in st["outbox"] if m not in mine]
        if twin:
            twin["left"] = sorted({*twin.get("left", []), head})
        elif not title:                                 # nobody heard about that one: morning summary
            untold(st, head, inc["from"], st["checks"][head]["back"], bool(unsent))
    for k in ("why", "was_quiet"):
        new.pop(k, None), inc.pop(k, None)
    inc.update(new)


def raise_incidents(st: dict, now: float) -> None:
    new = [(-spec(n).priority, trouble_since(st, n, now), n) for n in st["checks"]
           if due(st, n, now) and not any(n in i["checks"] for i in st["incidents"])]
    for _, t, name in sorted(new):
        if any(name in i["checks"] for i in st["incidents"]):
            continue                                    # the alert sent just now named it
        s, c = spec(name), st["checks"][name]
        if s.priority == SUMMARY:
            if not c.get("noted"):
                c["noted"] = True
                note(st, now, f"{s.label}: failing since {clock(c['bad'], now)}.")
            continue
        behind = next((i for i in st["incidents"] if i["area"] == s.area and i["checks"][0] in upstream(name)), None)
        if behind:                                      # the machine is back, this isn't
            behind["checks"].append(name)               # catch_up() says so
            continue
        hushed = quiet_now(st, s.area, now)
        same = next((i for i in st["incidents"] if i["area"] == s.area and hushed and not i["told"]), None)
        if same:                                        # one message when quiet time is over
            same["checks"].insert(0 if s.priority > same["priority"] else len(same["checks"]), name)
            same["priority"] = max(same["priority"], s.priority)
            continue
        inc = {"id": st["next"], "area": s.area, "checks": [name], "from": t, "told": None, "priority": s.priority}
        st["next"] += 1
        for old in [i for i in st["incidents"] if i["area"] == s.area and all(name in upstream(n) for n in i["checks"])]:
            inc["checks"] += old["checks"]              # what was reported earlier turns out to be a symptom of this
            inc["left"] = [*inc.get("left", []), *old.get("left", [])]
            if old["told"]:
                inc["told"], inc["id"] = old["told"], old["id"]     # its all-clear is owed
            st["incidents"].remove(old)
        st["incidents"].append(inc)
        tell(st, inc, now)
    for inc in list(st["incidents"]):
        if inc in st["incidents"] and not quiet_now(st, inc["area"], now):
            catch_up(st, inc, now)


def close_incidents(st: dict, now: float) -> None:
    for inc in list(st["incidents"]):
        checks = [n for n in inc["checks"] if n in st["checks"]]
        below = [n for n in st["checks"] if spec(n).area == inc["area"] and spec(n).priority > SUMMARY
                 and set(upstream(n)) & set(checks) and not any(n in i["checks"] for i in st["incidents"] if i is not inc)]
        s, wrong = spec(inc["checks"][0]), still_wrong(st)
        told = [i for i in st["incidents"] if i is not inc and i["told"]]
        again = {n: next((i for i in told if covers(i, n)), None) for n in inc.get("left", []) if spec(n).label in wrong}
        if any(bad(st, n) for n in checks) or any(trouble_since(st, n, now) is not None for n in below) or s.label in wrong \
                or None in again.values():              # it still has to name that one, or see it become an alert
            continue
        end = max(st["checks"][n]["back"] for n in checks)
        calm = max(st["checks"][n]["back"] for n in checks + below)     # since when all of it has been fine
        hold = max(enough(inc, n) for n in checks)
        if now - calm < (max(hold, SETTLED) if quiet_now(st, inc["area"], now) else hold):
            continue
        st["incidents"].remove(inc)
        unsent = [m for m in st["outbox"] if m["inc"] == inc["id"] and "wait" not in m]
        st["outbox"] = [m for m in st["outbox"] if m["inc"] != inc["id"]]
        twin = twin_of(st, inc)
        if inc["told"] and not unsent and twin:         # chat has two checks and got two alerts: the last one says it is back
            twin["left"] = sorted({*twin.get("left", []), *inc["checks"], *below, *inc.get("left", [])})
        elif inc["told"] and not unsent:
            for n, i in again.items():
                i["left"] = sorted({*i.get("left", []), n})
            others = {spec(n).label for i in told for n in i["checks"]}
            also = sorted({spec(n).label for n in inc["checks"] + below + inc.get("left", [])} - wrong - others - {s.label})
            how = (f"On and off until {clock(end, now)}. It has been fine for an hour now." if inc.get("often") else
                   f"{'Down' if inc['area'] == 'mediaserver' else 'It lasted'} {lasted(inc['from'], end, now)}.")
            push(st, now, "all clear", s.over, [how, f"Also fine again: {listed(also)}." if also else "", inc.get("why", ""),
                                                QUIET_IS_OVER if inc.get("was_quiet") else ""],
                 max(SUMMARY, inc["priority"] - 2), inc["id"], back=[s.label, *also])
        else:                                           # never told, or the alert is still waiting to go out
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


def summed_up(st: dict, now: float) -> None:
    st["summary_day"], st["summary"], st["short"] = f"{datetime.fromtimestamp(now, SAST):%F}", [], []


def morning(st: dict, now: float) -> None:
    """Once a day, if there is anything in it. Known outages are added, but aren't a reason to send it on their own,
    except on Mondays. With too many messages this hour it waits."""
    local = datetime.fromtimestamp(now, SAST)
    if (local.hour, local.minute) < MORNING or st["summary_day"] == f"{local:%F}":
        return
    lines, news = summary_lines(st, now), bool(st["summary"] or st["short"])
    if news or (lines and local.weekday() == 0):
        if len([t for t in st["sent"] if now - t < HOUR]) >= MAX_AN_HOUR:
            return
        push(st, now, "summary", "Small things since yesterday" if news else "Still open", lines, SUMMARY)
    summed_up(st, now)


def small_things(st: dict, now: float) -> list[str]:
    lines = []
    for name in dict.fromkeys(x[0] for x in st["short"]):
        runs = [f"{clock(a, now)} ({span(b - a)})" for n, a, b, _ in st["short"] if n == name]
        often = {1: "once", 2: "twice"}.get(len(runs), f"{len(runs)} times")
        lines.append(f"{upper(spec(name).label)} had trouble {often}: {listed(runs[-6:])}.")
    alerted = {spec(n).label for i in st["incidents"] if i["told"] for n in i["checks"]}
    for s in st["summary"]:
        also = [x for x in s.get("back", [])[1:] if x not in alerted]
        if s.get("back", [""])[0] not in alerted:
            lines.append(s["text"] + (f". Also fine again: {listed(also)}." if also else ""))
        elif also:
            lines.append(f"{clock(s['at'], now)} Fine again: {listed(also)}.")
    return lines


def about(st: dict, inc: dict) -> tuple[Check, str, float]:
    """What an open incident is about right now, its title, and since when. In quiet time its first check may be fine again."""
    name = next((n for n in inc["checks"] if bad(st, n)), inc["checks"][0])
    s, first = spec(name), name == inc["checks"][0]
    return s, s.title + (" (on and off)" if first and inc.get("often") else ""), inc["from"] if first else st["checks"][name]["bad"]


def summary_lines(st: dict, now: float) -> list[str]:
    lines = small_things(st, now)
    lines += [f"{spec(n).label} has been switched off since {clock(p['at'], now)}." for n, p in st["planned"].items() if switched_off(st, n)]
    for inc in st["incidents"]:
        hushed, (_, title, since) = quiet_now(st, inc["area"], now), about(st, inc)
        if inc["told"] or hushed:                       # otherwise its own alert is still to come
            lines.append(f"Still open: {title} since {clock(since, now)}{' (quiet)' if hushed else ''}.")
    return lines


def tidy(st: dict, now: float) -> None:
    """Forget checks nobody reports on any more, so an incident can't hang on one. Silence isn't good news: no all-clear."""
    for name, c in list(st["checks"].items()):
        if now - c["read"] <= (STALE_CHANGES if name.startswith("stack:") or name == "remote" else STALE):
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
            "incidents": [{"title": title, "text": s.say, "since": since, "told": i["told"], "priority": s.priority,
                           "checks": i["checks"]} for i in inc for s, title, since in [about(st, i)]],
            "failing": sorted(n for n in st["checks"] if bad(st, n) and spec(n).area == area)}
    recent = [{k: r[k] for k in ("at", "kind", "title")} for r in st["recent"][-8:]]
    return {"at": now, "areas": areas, "recent": recent, "summary": small_things(st, now)}
