#!/usr/bin/env python3
"""MEDIASERVER watch: is the media server answering? Run as root every minute by mediaserver-watch.timer.

MEDIASERVER can't report its own freeze: on 2026-12-18 a GPU driver error froze it for 10 minutes with a black screen,
and its own 5-minute heartbeat to healthchecks.io is too slow to tell in time. This checks it from pitwall, over
Tailscale: ping (the Windows kernel answers while the OS runs), then `tailscale ping` as a second opinion. Two failed
checks in a row (about 2 minutes) -> one urgent phone alert; a reminder every hour while it stays down; one "back"
alert with how long it was down. Same ntfy topic as pitwall-health. Skipped while pitwall's own Tailscale isn't
running (pitwall-health reports that), so a pitwall problem isn't blamed on MEDIASERVER.

    mediaserver-watch            check, alert on changes
    mediaserver-watch --status   print the check, send nothing
    mediaserver-watch --test     send one test notification

State: /var/lib/pitwall-health/mediaserver.json. Topic: /etc/pitwall/alerts-topic (never logged). Stdlib only.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HOST = "100.87.88.99"   # MEDIASERVER's tailnet address
TOPIC_FILE = "/etc/pitwall/alerts-topic"
STATE_FILE = "/var/lib/pitwall-health/mediaserver.json"
NTFY = "https://ntfy.sh/"
FAILS_TO_ALERT = 2
REMIND_S = 3600
os.environ["TZ"] = "Africa/Johannesburg"
time.tzset()


def run(cmd, timeout=25):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def tailscale_up():
    rc, out = run(["tailscale", "status", "--json"])
    try:
        return rc == 0 and json.loads(out).get("BackendState") == "Running"
    except ValueError:
        return False


def answers():
    rc, _ = run(["ping", "-c", "3", "-W", "3", HOST])
    if rc == 0:
        return True, "answers ping"
    rc, out = run(["tailscale", "ping", "--c", "2", "--timeout", "5s", HOST])
    if rc == 0 and "pong" in out:
        return True, "answers tailscale ping (not plain ping)"
    return False, "no answer to ping or tailscale ping"


def notify(title, message, priority):
    with open(TOPIC_FILE, encoding="utf-8") as f:
        topic = f.read().strip()
    body = json.dumps({"topic": topic, "title": title, "message": message, "priority": priority,
                       "tags": ["desktop_computer"]}).encode()
    req = urllib.request.Request(NTFY, data=body, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=15).read()


def load():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"fails": 0}


def save(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


def hhmm(t):
    return time.strftime("%H:%M", time.localtime(t))


def main():
    if "--test" in sys.argv:
        notify("TEST: MEDIASERVER watch", "This is how the alert looks when MEDIASERVER stops answering. Checked from "
               "pitwall every minute; the alert comes after 2 missed checks.", 3)
        print("test notification sent")
        return
    if not tailscale_up():
        print("pitwall's Tailscale isn't running: not checking")
        return
    ok, detail = answers()
    if "--status" in sys.argv:
        print(f"MEDIASERVER: {'OK' if ok else 'DOWN'} ({detail}); state {load()}")
        return
    state, now = load(), time.time()
    if ok:
        if state.get("alerted"):
            mins = max(1, round((now - state["down_since"]) / 60))
            notify("MEDIASERVER is back", f"It answers again after about {mins} min (down since {hhmm(state['down_since'])}). "
                   "If it crashed, its own restart alert says why.", 3)
        save({"fails": 0})
        return
    state["fails"] = state.get("fails", 0) + 1
    state.setdefault("down_since", now - 60)
    if state["fails"] >= FAILS_TO_ALERT and now - state.get("last_alert", 0) >= REMIND_S:
        again = " (still)" if state.get("alerted") else ""
        notify(f"MEDIASERVER is not answering{again}",
               f"No answer since about {hhmm(state['down_since'])} ({detail}). Plex, downloads and Shakedown are down. "
               "If the screen is black it has frozen: hold the power button until it turns off, then start it.", 5)
        state["alerted"], state["last_alert"] = True, now
    save(state)


if __name__ == "__main__":
    main()
