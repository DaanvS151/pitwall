#!/usr/bin/env python3
"""Pitwall health check -> phone alerts through the media stack's ntfy topic (same topic as MEDIASERVER's notify.ps1).

Installed as /usr/local/sbin/pitwall-health, run as root every 5 minutes by pitwall-health.timer.
    pitwall-health            run the checks, alert on changes
    pitwall-health --status   print every check, send nothing
    pitwall-health --test     send one test notification

Alerting: one notification when a check goes bad, a reminder every 12 h while it stays bad, one "resolved" when it
recovers. State: /var/lib/pitwall-health/state.json. Topic: /etc/pitwall/alerts-topic (root, 600; never logged).
Stdlib only.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

TOPIC_FILE = "/etc/pitwall/alerts-topic"
STATE_FILE = "/var/lib/pitwall-health/state.json"
NTFY = "https://ntfy.sh/"
REMIND_S = 12 * 3600
DISK_PCT = 80
WORKSPACE = "/srv/pitwall/data/open-terminal"
BACKUPS = "/srv/pitwall-backups"
BACKUP_MAX_AGE_H = 30
CONTAINERS = ["open-webui", "open-terminal", "search-router", "image-router"]
SERVICES = ["pitwall-dash", "pitwall-workspace-firewall", "tailscaled", "docker"]


def run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def disk_pct(path):
    u = shutil.disk_usage(path)
    return round(100 * (u.total - u.free) / u.total)


def checks():
    """Yield (name, ok, detail)."""
    pct = disk_pct("/")
    yield "disk", pct < DISK_PCT, f"pitwall disk {pct}% full"

    mounted = os.path.ismount(WORKSPACE)
    yield "workspace-mount", mounted, "Workspace volume is mounted" if mounted else "Workspace volume is NOT mounted"
    if mounted:
        pct = disk_pct(WORKSPACE)
        yield "workspace-disk", pct < DISK_PCT, f"Workspace volume {pct}% full (40 GB cap)"

    for c in CONTAINERS:
        rc, out = run(["docker", "inspect", "-f", "{{.State.Status}} {{.RestartCount}}", c])
        state = out.split()[0] if rc == 0 and out else "missing"
        yield f"container:{c}", state == "running", f"container {c}: {state}"

    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=10) as r:
            ok = r.status == 200
    except Exception as e:  # noqa: BLE001
        ok = False
    yield "open-webui-http", ok, "Open WebUI answers" if ok else "Open WebUI does not answer on :8080"

    for s in SERVICES:
        rc, out = run(["systemctl", "is-active", s])
        yield f"service:{s}", out == "active", f"service {s}: {out or 'unknown'}"

    rc, out = run(["iptables", "-t", "mangle", "-C", "PREROUTING", "-s", "172.30.0.10", "-j", "PITWALL-WS"])
    yield "workspace-firewall-rule", rc == 0, ("Workspace firewall rule in place" if rc == 0
                                               else "Workspace firewall rule MISSING: the sandbox may reach private networks")

    rc, out = run(["tailscale", "status", "--json"])
    try:
        state = json.loads(out).get("BackendState") if rc == 0 else "unknown"
    except ValueError:
        state = "unknown"
    yield "tailscale", state == "Running", f"Tailscale: {state}"

    newest = 0
    try:
        for f in os.listdir(BACKUPS):
            if f.startswith("pitwall-") and f.endswith(".tar.gz.age"):
                newest = max(newest, os.path.getmtime(os.path.join(BACKUPS, f)))
    except OSError:
        pass
    age_h = (time.time() - newest) / 3600 if newest else 1e9
    yield "backup-age", age_h < BACKUP_MAX_AGE_H, (f"newest backup {age_h:.0f} h old" if newest else "no backups found")

    with open("/proc/meminfo") as f:
        mem = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in f)}
    avail_pct = round(100 * mem["MemAvailable"] / mem["MemTotal"])
    yield "memory", avail_pct >= 5, f"memory available {avail_pct}%"


def notify(title, message, priority=4, tags=("warning",)):
    with open(TOPIC_FILE) as f:
        topic = f.read().strip()
    body = json.dumps({"topic": topic, "title": title, "message": message, "priority": priority,
                       "tags": list(tags)}).encode()
    req = urllib.request.Request(NTFY, data=body, method="POST", headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=15).read()


def main():
    if "--test" in sys.argv:
        notify("Pitwall: test alert", "Pitwall's health check can reach your phone. Nothing is wrong.", 3, ("white_check_mark",))
        print("test notification sent")
        return
    results = list(checks())
    if "--status" in sys.argv:
        for name, ok, detail in results:
            print(f"{'ok ' if ok else 'BAD'}  {name:28} {detail}")
        return

    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    now = time.time()
    bad_new, bad_remind, resolved = [], [], []
    for name, ok, detail in results:
        prev = state.get(name, {"ok": True, "alerted": 0})
        if not ok:
            if prev["ok"]:
                bad_new.append(detail)
                prev = {"ok": False, "alerted": now, "since": now}
            elif now - prev.get("alerted", 0) >= REMIND_S:
                bad_remind.append(detail)
                prev["alerted"] = now
        elif not prev["ok"]:
            resolved.append(detail)
            prev = {"ok": True, "alerted": 0}
        state[name] = prev
    # forget checks that no longer exist (e.g. workspace-disk while unmounted)
    names = {n for n, _, _ in results}
    for gone in [n for n in state if n not in names]:
        state.pop(gone)

    try:
        if bad_new:
            notify("Pitwall: problem", "\n".join(bad_new), 4, ("warning",))
        if bad_remind:
            notify("Pitwall: still a problem", "\n".join(bad_remind), 3, ("hourglass",))
        if resolved:
            notify("Pitwall: resolved", "\n".join(resolved), 2, ("white_check_mark",))
    except Exception as e:  # noqa: BLE001  (ntfy down / no internet: try again next run)
        print(f"notify failed: {type(e).__name__}", file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE + ".tmp", "w") as f:
        json.dump(state, f)
    os.replace(STATE_FILE + ".tmp", STATE_FILE)
    bad = [d for _, ok, d in results if not ok]
    print("all ok" if not bad else "bad: " + "; ".join(bad))


if __name__ == "__main__":
    sys.exit(main())
