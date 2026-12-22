"""20 December 2026, replayed: one power-off for BIOS work sent 13 notifications. What would the rules send now?

    python3 replay_2026_12_20.py          the timeline, and what reaches the phone
    python3 replay_2026_12_20.py --json   the same as data

Times of the outages, of healthchecks.io and of the relay are from the owner's to-do list. The minutes of the two Plex
messages and of the healthchecks.io DOWN are estimates (marked ~); the thirteenth message is unknown, so twelve are here.
"""
import json
import pathlib
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import incidents as inc  # noqa: E402

DAY = datetime(2026, 12, 20, tzinfo=inc.SAST)
OUTAGES = [("06:58", "07:07"), ("07:18", "07:22"), ("07:32", "08:02")]
RELAY = ("07:10", "07:22")
BEFORE = [      # (time, who, title): what the phone got
    ("07:00", "server watch", "MEDIASERVER is not answering"), ("07:07", "server watch", "MEDIASERVER is back"),
    ("07:14", "relay watcher", "Oracle relay DOWN"), ("~07:15", "hourly check", "Media server problem"),
    ("07:20", "server watch", "MEDIASERVER is not answering"), ("07:22", "server watch", "MEDIASERVER is back"),
    ("07:22", "relay watcher", "Oracle relay back"), ("~07:25", "hourly check", "Media server OK again"),
    ("07:34", "server watch", "MEDIASERVER is not answering"), ("~07:45", "healthchecks.io", "Mediaserver is DOWN"),
    ("08:03", "server watch", "MEDIASERVER is back"), ("08:04", "healthchecks.io", "Mediaserver is UP")]
TEXTS = {"Oracle relay DOWN": "Since 07:10: the VM is up, but HAProxy or the tunnel to Plex does not answer.",
         "Media server problem": "Failing: Plex", "Media server OK again": "Recovered: Plex"}


def at(hhmm: str) -> float:
    h, m = map(int, hhmm.strip("~").split(":"))
    return DAY.replace(hour=h, minute=m).timestamp()


def run(quiet_from: str | None = None, shutdown_note: bool = False, end: str = "12:00") -> list[dict]:
    st, out = inc.new_state(), []
    st["summary_day"] = "2026-12-20"        # this morning's summary has gone out; what is left belongs to the next one
    now, stop = at("05:00"), at(end)
    while now <= stop:
        down = any(at(a) <= now < at(b) for a, b in OUTAGES)
        events = [{"title": t, "message": TEXTS.get(t, ""), "time": at(w)} for w, who, t in BEFORE
                  if who != "server watch" and now - 60 < at(w) <= now]
        if shutdown_note and any(now - 60 < at(a) - 60 <= now for a, _ in OUTAGES):
            events.insert(0, {"title": "MEDIASERVER is shutting down", "message": "off", "time": now})
        if quiet_from and now == at(quiet_from):
            inc.quiet(st, now, "mediaserver", None, "BIOS work")
        inc.step(st, now, {"tailscale": (True, "Tailscale: Running"),
                           "mediaserver": (not down, "no answer" if down else "answers ping"),
                           "shakedown": (not down, "no answer" if down else "answers")}, events)
        out += st["outbox"]
        st["outbox"] = []
        now += 60
    run.left = inc.summary_lines(st, now)
    return out


def main() -> None:
    cases = [("Nobody says anything beforehand", {}), ("One tap on 'I'm working on it' at 06:55", {"quiet_from": "06:55"}),
             ("Windows says it is being switched off", {"shutdown_note": True})]
    res = {"before": [{"at": w, "from": f, "title": t} for w, f, t in BEFORE], "after": {}}
    for name, kw in cases:
        msgs = run(**kw)
        res["after"][name] = {"phone": [{"at": f"{datetime.fromtimestamp(m['at'], inc.SAST):%H:%M}", "title": m["title"],
                                         "message": m["message"], "priority": m["priority"]} for m in msgs], "summary": run.left}
    if "--json" in sys.argv:
        print(json.dumps(res, indent=1, ensure_ascii=False))
        return
    print(f"Then: {len(BEFORE)} of the 13 messages are known")
    for w, f, t in BEFORE:
        print(f"  {w:>6}  {t}  ({f})")
    for name, r in res["after"].items():
        print(f"\nNow, {name[0].lower() + name[1:]}: {len(r['phone'])}")
        for m in r["phone"]:
            print(f"  {m['at']:>6}  {m['title']}\n          " + m["message"].replace("\n", "\n          "))
        print("  in the next morning's summary: " + (" | ".join(r["summary"]) or "nothing"))


if __name__ == "__main__":
    main()
