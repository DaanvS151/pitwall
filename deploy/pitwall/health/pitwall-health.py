#!/usr/bin/env python3
"""Pitwall's health check, and the one sender of phone alerts. Root, every minute (pitwall-health.timer).

    pitwall-health                             measure, decide (incidents.py), send
    pitwall-health --status                    every check, and what is open or quiet; sends nothing, changes nothing
    pitwall-health --test                      one test notification
    pitwall-health quiet mediaserver [3h] [why]   silence a machine: for that long, or until it has been back for an hour
    pitwall-health resume mediaserver          watch it again now

Installed as /usr/local/sbin/pitwall-health; the rules are in /usr/local/lib/pitwall-health/incidents.py. It measures
pitwall itself and whether MEDIASERVER answers (this replaced mediaserver-watch on 2026-12-22), and takes in:
  * messages other machines publish to the events topic (MEDIASERVER's scripts, healthchecks.io), so they no longer reach
    the phone directly;
  * the daily health agent's message, dropped into inbox/;
  * "quiet" and "resume" from the dashboard, which can only leave a request file.

Files, all optional except the first:
    /etc/pitwall/alerts-topic    the phone's ntfy topic          /etc/pitwall/events-topic   where other machines publish
    /etc/pitwall/deadman-url     pinged every 5 minutes while all is working; healthchecks.io speaks up when it stops
    /etc/pitwall/remote-url      Plex through the relay, as a viewer reaches it; if set, streaming away is checked from here
State: /var/lib/pitwall-health/alerts.json. Topics and URLs are never logged. Stdlib only.
"""
import concurrent.futures
import contextlib
import datetime
import fcntl
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.request

ROOT = os.environ.get("PITWALL_ROOT", "")                       # tests only: a folder that stands in for /
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), ROOT + "/usr/local/lib/pitwall-health"]
import incidents  # noqa: E402

NTFY = os.environ.get("PITWALL_NTFY", "https://ntfy.sh/")
NTFY_WAIT = float(os.environ.get("PITWALL_NTFY_WAIT", "15"))    # seconds. (env override for testing only)
ETC = ROOT + "/etc/pitwall/"
STATE_DIR = ROOT + "/var/lib/pitwall-health/"
STATE_FILE = STATE_DIR + "alerts.json"
VIEW_FILE = ROOT + "/run/pitwall-health/view.json"              # what the dashboard and the health agent may read
REQUEST_FILE = ROOT + "/var/lib/private/pitwall-dash/alerts-request.json"
CLICK = "https://pitwall.tailbd2723.ts.net:8443/#alerts"
HOST = "100.87.88.99"                                           # MEDIASERVER's tailnet address
DISK_PCT = int(os.environ.get("PITWALL_DISK_PCT", "80"))        # (env override for testing only)
WORKSPACE = ROOT + "/srv/pitwall/data/open-terminal"
BACKUPS = ROOT + "/srv/pitwall-backups"
BACKUP_MAX_AGE_H = 30
COPY_MAX_AGE_H = 72                                             # no copy off the server for this long
CONTAINERS = ["open-webui", "open-terminal", "search-router", "image-router"]
OPENROUTER_KEY_FILE = ROOT + "/srv/pitwall/secrets/openrouter-api-key"
# Alert when OpenRouter's binding budget (now the $2.50 weekly one) is this % used. A percentage of whatever limit
# OpenRouter reports, so it still works after the limit is raised. (Env override for testing only.)
BUDGET_ALERT_PCT = float(os.environ.get("PITWALL_BUDGET_ALERT_PCT", "95"))
SERVICES = ["pitwall-dash", "pitwall-workspace-firewall", "tailscaled", "docker"]
SLOW = {"openrouter budget": 300, "backup copy": 3600}          # these don't need asking every minute


def run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


# --- checks: each yields (name, fine, detail) -------------------------------------------------------------------------

def disk_pct(path):
    u = shutil.disk_usage(path)
    return round(100 * (u.total - u.free) / u.total)


def disks():
    pct = disk_pct(ROOT or "/")
    yield "disk", pct < DISK_PCT, f"pitwall disk {pct}% full"
    mounted = os.path.ismount(WORKSPACE) or bool(ROOT and os.path.exists(WORKSPACE + "/.mounted"))
    yield "workspace-mount", mounted, "Workspace volume is mounted" if mounted else "Workspace volume is NOT mounted"
    if mounted:
        pct = disk_pct(WORKSPACE)
        yield "workspace-disk", pct < DISK_PCT, f"Workspace volume {pct}% full (40 GB cap)"


def containers():
    _, out = run(["docker", "inspect", "-f", "{{.Name}} {{.State.Status}}", *CONTAINERS])
    state = dict(line.lstrip("/").split(None, 1) for line in out.splitlines() if line.startswith("/") and " " in line)
    for c in CONTAINERS:
        yield f"container:{c}", state.get(c) == "running", f"container {c}: {state.get(c, 'missing')}"


def chat():
    try:
        with urllib.request.urlopen(os.environ.get("PITWALL_OWUI", "http://127.0.0.1:8080") + "/health", timeout=10) as r:
            ok = r.status == 200
    except Exception:  # noqa: BLE001
        ok = False
    yield "open-webui-http", ok, "Open WebUI answers" if ok else "Open WebUI does not answer on :8080"


def services():
    for s in SERVICES:
        _, out = run(["systemctl", "is-active", s])
        yield f"service:{s}", out == "active", f"service {s}: {out or 'unknown'}"
    rc, _ = run(["iptables", "-t", "mangle", "-C", "PREROUTING", "-s", "172.30.0.10", "-j", "PITWALL-WS"])
    yield "workspace-firewall-rule", rc == 0, ("Workspace firewall rule in place" if rc == 0
                                               else "Workspace firewall rule MISSING: the sandbox may reach private networks")


def backups():
    files = [e.stat() for e in os.scandir(BACKUPS) if e.name.startswith("pitwall-") and e.name.endswith(".tar.gz.age")] \
        if os.path.isdir(BACKUPS) else []
    newest = max([s.st_mtime for s in files if s.st_size], default=0)     # a crash can leave an empty one: that is no backup
    age_h = (time.time() - newest) / 3600 if newest else 1e9
    yield "backup-age", age_h < BACKUP_MAX_AGE_H, f"newest backup {age_h:.0f} h old" if newest else "no backups found"


def backup_copy():
    """When a backup last left the server. MEDIASERVER's nightly pull shows up as a sign-in of its read-only account; the
    laptop's leaves a note. From 2026-12-20, with MEDIASERVER dead, nothing left the server and nothing said so."""
    last = 0.0
    with contextlib.suppress(ValueError, TypeError, KeyError):
        last = float(json.loads(read(STATE_DIR + "backup-copied.json") or "{}")["at"])
    rc, out = run(["journalctl", "-t", "sshd", "-t", "sshd-session", "--since", "-30d", "-g", "Accepted publickey for pitbackup", "-n", "1",
                   "-o", "short-unix", "--no-pager"], 40)
    m = re.match(r"(\d{9,})\.", out.splitlines()[-1]) if out else None
    if m:
        last = max(last, float(m.group(1)))
    if not last:
        yield "backup-copy", False, "no sign that a backup has left the server in the last 30 days"
        return
    age_h = (time.time() - last) / 3600
    yield "backup-copy", age_h < COPY_MAX_AGE_H, (f"last copied off the server {age_h:.0f} h ago" if age_h < 48
                                                  else f"last copied off the server {age_h / 24:.0f} days ago")


def memory():
    with open("/proc/meminfo", encoding="utf-8") as f:
        mem = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in f)}
    pct = round(100 * mem["MemAvailable"] / mem["MemTotal"])
    yield "memory", pct >= 5, f"memory available {pct}%"


def openrouter_budget():
    """OpenRouter's binding budget. Nothing when it can't be read: the check keeps its state and is asked again."""
    try:
        req = urllib.request.Request(os.environ.get("PITWALL_OPENROUTER", "https://openrouter.ai") + "/api/v1/key",
                                     headers={"Authorization": f"Bearer {read(OPENROUTER_KEY_FILE)}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            b = (json.load(r).get("data") or {}).get("effective_budget") or {}
    except Exception:  # noqa: BLE001
        return
    limit, spent = b.get("limit_usd"), b.get("spend_usd")
    if not limit or spent is None:
        return
    pct = 100 * spent / limit
    what = {"weekly": "weekly budget", "daily": "daily budget", "monthly": "monthly budget"}.get(b.get("reset_interval"), "spend limit")
    detail = f"OpenRouter {what} {pct:.0f}% used (${spent:.2f} of ${limit:.2f})"
    if pct >= BUDGET_ALERT_PCT:
        reset = ""
        try:
            when = datetime.datetime.fromisoformat(b["resets_at"].replace("Z", "+00:00")).astimezone(incidents.SAST)
            reset = f" until it resets {when:%a %d %b %H:%M}"
        except (KeyError, TypeError, ValueError):
            pass
        detail += f": at 100% Slipstream, Scramble and image generation stop{reset}"
    yield "openrouter-budget", pct < BUDGET_ALERT_PCT, detail


def network():
    """Tailscale first: without it MEDIASERVER can't be judged, so nothing is said about it. Then ping (the Windows kernel
    answers while the machine runs) and `tailscale ping` as a second opinion; then what runs on it."""
    rc, out = run(["tailscale", "status", "--json"])
    try:
        state = json.loads(out).get("BackendState") if rc == 0 else "unknown"
    except ValueError:
        state = "unknown"
    yield "tailscale", state == "Running", f"Tailscale: {state}"
    if state != "Running":
        return
    up = run(["ping", "-c", "3", "-W", "3", HOST], 25)[0] == 0
    if not up:
        rc, out = run(["tailscale", "ping", "--c", "2", "--timeout", "5s", HOST], 25)
        up = rc == 0 and "pong" in out
    yield "mediaserver", up, "MEDIASERVER answers" if up else "MEDIASERVER: no answer to ping or tailscale ping"
    if not up:
        return
    try:
        socket.create_connection((os.environ.get("PITWALL_SHAKEDOWN", HOST), 8765), timeout=8).close()
        ok = True
    except OSError:
        ok = False
    yield "shakedown", ok, "Shakedown answers" if ok else "Shakedown does not answer on :8765"
    url = read(ETC + "remote-url")
    if url:
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                ok = r.status == 200
        except Exception:  # noqa: BLE001
            ok = False
        yield "remote", ok, "Plex answers through the Oracle relay" if ok else "Plex doesn't answer through the Oracle relay"


PROBES = {"the disks": disks, "the containers": containers, "chat": chat, "the services": services, "the backups": backups,
          "backup copy": backup_copy, "memory": memory, "openrouter budget": openrouter_budget, "the network": network}


def measure(due=lambda label: True):
    """All checks at once: ({name: (fine, detail)}, [labels of checks that broke])."""
    def one(label):
        try:
            return label, list(PROBES[label]()), None
        except Exception as e:  # noqa: BLE001 - a check that can't run is reported as such, and stops nothing else
            return label, [], type(e).__name__
    seen, broken = {}, {}
    with concurrent.futures.ThreadPoolExecutor(len(PROBES)) as pool:
        for label, rows, err in pool.map(one, [p for p in PROBES if due(p)]):
            seen.update({n: (ok, detail) for n, ok, detail in rows})
            broken[label] = err
    return seen, broken


# --- state ------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def locked():
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_DIR + "lock", "w", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def load(now):
    try:
        raw = read(STATE_FILE)
        if raw:
            return {**incidents.new_state(), **json.loads(raw)}
    except (ValueError, TypeError):                 # not text, not JSON, or not a state
        os.replace(STATE_FILE, STATE_FILE + ".broken")
        print("state file unreadable: kept as alerts.json.broken, starting again", file=sys.stderr)
    return first_state(now)


def first_state(now):
    """First run: take over what the two old scripts had already told the phone, so installing this sends nothing new."""
    st = incidents.new_state()
    st["summary_day"] = f"{datetime.datetime.fromtimestamp(now, incidents.SAST):%F}"
    st["events_since"] = now
    old = {}
    with contextlib.suppress(ValueError):
        old = {n: v.get("since", now) for n, v in json.loads(read(STATE_DIR + "state.json") or "{}").items() if not v.get("ok")}
    with contextlib.suppress(ValueError):
        w = json.loads(read(STATE_DIR + "mediaserver.json") or "{}")
        if w.get("alerted"):
            old["mediaserver"] = w.get("down_since", now)
    for name, since in old.items():
        s = incidents.spec(name)
        st["checks"][name] = {"bad": since, "good": None, "back": 0, "detail": "reported before this version", "read": now}
        st["incidents"].append({"id": st["next"], "area": s.area, "checks": [name], "from": since, "told": since, "priority": s.priority})
        st["next"] += 1
    if "mediaserver" in old:
        incidents.quiet(st, now, "mediaserver", None, "already known")
    for name in ("state.json", "mediaserver.json"):             # once only: a later fresh start must not revive these
        with contextlib.suppress(OSError):
            os.replace(STATE_DIR + name, f"{STATE_DIR}{name}.old")
    return st


# --- in and out -------------------------------------------------------------------------------------------------------

def fetch_events(st, now):
    """New messages on the events topic. ntfy keeps them for 12 hours, so a short outage here loses nothing."""
    topic = read(ETC + "events-topic")
    if not topic:
        return []
    since, seen_ids = int(st.get("events_since") or now), set(st.get("event_ids") or [])
    try:
        with urllib.request.urlopen(f"{NTFY}{topic}/json?poll=1&since={since}", timeout=15) as r:
            rows = [json.loads(line) for line in r.read(400_000).decode("utf-8", "replace").splitlines() if line.strip()]
    except Exception as e:  # noqa: BLE001 - try again next minute
        print(f"events: {type(e).__name__}", file=sys.stderr)
        return []
    new = [r for r in rows if r.get("event") == "message" and r.get("id") not in seen_ids]
    if new:
        last = max(r["time"] for r in new)
        st["events_since"] = last
        st["event_ids"] = [r["id"] for r in rows if r.get("event") == "message" and r["time"] >= last]
    return [{k: r.get(k) for k in ("title", "message", "priority", "time")} for r in new]


def inbox():
    """Messages from pitwall's own scripts (the daily health agent)."""
    out, folder = [], STATE_DIR + "inbox"
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if name.endswith(".json"):
            with contextlib.suppress(ValueError):
                out.append(json.loads(read(f"{folder}/{name}")))
            os.remove(f"{folder}/{name}")
    return out


def dashboard_request(st, now):
    """The dashboard runs without rights, so its request is checked like any outside input."""
    try:
        fd = os.open(REQUEST_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):          # a pipe here would keep this job waiting for ever
                return
            q = json.loads(f.read(2000))
        rid, area, minutes, at = str(q["id"])[:40], str(q["area"]), q.get("minutes"), float(q["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return
    if rid == st.get("request_id") or not 0 <= now - at < 600 or area not in incidents.AREAS:
        return
    if q.get("action") == "quiet" and (minutes is None or (type(minutes) is int and 5 <= minutes <= 7 * 1440)):
        incidents.quiet(st, now, area, minutes, "from the dashboard")
    elif q.get("action") == "resume":
        incidents.resume(st, now, area)
    else:
        return
    st["request_id"] = rid


TAGS = {"alert": ["warning"], "all clear": ["white_check_mark"]}


def post(msg):
    body = {"topic": read(ETC + "alerts-topic"), "title": msg["title"], "message": msg["message"][:3500],
            "priority": msg["priority"], "tags": TAGS.get(msg["kind"], [])}
    if msg.get("click"):
        body["click"] = CLICK if msg["click"] == "alerts" else msg["click"]
    req = urllib.request.Request(NTFY, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=NTFY_WAIT).read()


def deadman(st, now):
    """Tell healthchecks.io all is well. It speaks up by itself when this stops: pitwall down, this script broken, or the
    phone out of reach for a while."""
    url = read(ETC + "deadman-url")
    stuck = st["outbox"] and now - st["outbox"][0]["at"] > 1800
    if url and not stuck and now - st.get("deadman_at", 0) >= 290:
        try:
            urllib.request.urlopen(url, timeout=10).read()
            st["deadman_at"] = now
        except Exception as e:  # noqa: BLE001
            print(f"dead man's switch: {type(e).__name__}", file=sys.stderr)


# --- commands ---------------------------------------------------------------------------------------------------------

def tick():
    now = time.time()
    asked = {}
    with contextlib.suppress(ValueError, AttributeError):
        asked = json.loads(read(STATE_FILE) or "{}").get("asked") or {}
    seen, broken = measure(lambda label: now - asked.get(label, 0) >= SLOW.get(label, 0) - 5)
    with locked():
        st = load(now)
        st["asked"] = {**(st.get("asked") or {}), **{p: now for p in SLOW if p in broken}}
        for label, err in broken.items():
            if err or f"self:{label}" in st["checks"]:
                seen[f"self:{label}"] = (not err, f"it stopped with {err}" if err else "it runs")
        if seen.get("remote", (False,))[0] and incidents.bad(st, "stack:Plex"):
            seen["stack:Plex"] = (True, "answers through the relay")
        dashboard_request(st, now)
        incidents.step(st, now, seen, fetch_events(st, now) + inbox())
        write(STATE_FILE, st)
        failed = 0
        for msg in [m for m in st["outbox"] if m.get("wait", 0) <= now]:
            try:
                post(msg)
            except Exception as e:  # noqa: BLE001 - ntfy down or no internet: it stays in the outbox for the next run
                print(f"notify failed: {type(e).__name__}", file=sys.stderr)
                if isinstance(e, TimeoutError):     # sent, only the answer is late: it probably arrived, so no repeat every minute
                    msg["wait"] = now + 600
                failed = 1
                break
            st["outbox"].remove(msg)
            print("sent:", msg["title"])
            write(STATE_FILE, st)
        deadman(st, now)
        write(STATE_FILE, st)
        publish(st, now)
    wrong = [f"{n}: {d}" for n, (ok, d) in seen.items() if not ok]
    print("all ok" if not wrong else "bad: " + "; ".join(wrong))
    return failed


def publish(st, now):
    v = incidents.view(st, now)
    v["request_id"] = st.get("request_id")
    v["deadman"] = bool(read(ETC + "deadman-url"))
    write(VIEW_FILE, v)
    os.chmod(VIEW_FILE, 0o644)


def status():
    now = time.time()
    seen, broken = measure()
    st = load(now) if os.path.exists(STATE_FILE) else incidents.new_state()
    told = {n: i for i in st["incidents"] if i["told"] for n in i["checks"]}
    for name, (ok, detail) in seen.items():
        extra = f" [the owner has known since {incidents.clock(told[name]['told'], now)}]" if name in told and not ok else ""
        print(f"{'ok ' if ok else 'BAD'}  {name:28} {detail}{extra}")
    for label, err in broken.items():
        if err:
            print(f"BAD  {'self:' + label:28} this check stopped with {err}")
    for area, q in st["quiet"].items():
        until = "it has been back for an hour" if q["until"] is None else incidents.clock(q["until"], now)
        print(f"     quiet: {incidents.AREAS[area]} until {until}" + (f" ({q['why']})" if q["why"] else ""))
    if not read(ETC + "deadman-url"):
        print("     nothing outside pitwall is watching pitwall (no /etc/pitwall/deadman-url)")


def set_quiet(args):
    area = args[1].lower() if len(args) > 1 else ""
    if area not in incidents.AREAS:
        print("usage: pitwall-health quiet|resume " + "|".join(incidents.AREAS) + " [3h|90m|2d] [why]")
        return 2
    now, rest, minutes = time.time(), args[2:], None
    m = re.fullmatch(r"(\d+)([mhd])", rest[0]) if rest else None
    if m:
        minutes, rest = int(m.group(1)) * {"m": 1, "h": 60, "d": 1440}[m.group(2)], rest[1:]
    with locked():
        st = load(now)
        if args[0] == "quiet":
            incidents.quiet(st, now, area, minutes, " ".join(rest))
        else:
            incidents.resume(st, now, area)
        write(STATE_FILE, st)
        publish(st, now)
    label = incidents.AREAS[area]
    if args[0] == "resume":
        print(f"Watching {label} again.")
    else:
        print(f"Quiet about {label} until " + (incidents.clock(now + minutes * 60, now) if minutes else "it has been back for an hour") + ".")
    return 0


def main():
    args = sys.argv[1:]
    if "--test" in args:
        post({"title": "Pitwall: test alert", "message": "Pitwall can reach your phone. Nothing is wrong.", "priority": 3,
              "kind": "all clear", "click": "alerts"})
        print("test notification sent")
        return 0
    if "--status" in args:
        return status()
    if args and args[0] in ("quiet", "resume"):
        return set_quiet(args)
    if args:
        print(__doc__)
        return 2
    return tick()


if __name__ == "__main__":
    sys.exit(main())
