#!/opt/pitwall-health-agent/venv/bin/python
"""Pitwall's daily health agent. Run as root by pitwall-health-agent.timer at 09:00 SAST (07:00 UTC).

The chain, as agreed with the owner (2026-12-19):
 1. Engine: Redline when WORKSTATION is already awake and Strata isn't busy with a chat, otherwise Slipstream
    (OpenRouter). It never wakes WORKSTATION. If Redline fails mid-run, Slipstream takes over.
 2. Evidence by fixed steps, no model: Shakedown's server_overview, policy_audit, download_queue, relay_status, failed
    requests and the last 24 h of warnings and errors; pitwall's own checks (pitwall-health --status), uptime, failed
    units, pending reboot, and which machines Tailscale sees.
 3. Triage by the model: a JSON verdict (ok / attention / broken). Every finding must quote the evidence line it rests
    on; a quote that isn't in the evidence drops the finding, so the model can't invent causes.
 4. Self-heal from a short safe list only (see SAFE): rescan one title in Plex, retry a FAILED request, search for ONE
    movie or episode, restart one app (once per app per 24 h, one per run; Shakedown itself refuses Plex while someone
    watches). At most 3 per run, each checked afterwards. The agent approves Shakedown's dialog only when its plan
    says exactly that; anything else (delete, unmonitor, new requests, relay, ...) is the owner's.
 5. One message, only when needed, linking a report chat in Pitwall; silent when all is well; a short summary on
    Mondays. It goes to the phone through pitwall-health, which adds its morning summary to it. What pitwall-health
    alerts on itself (its own checks, MEDIASERVER down) is left out here, so nothing is said twice.
 MEDIASERVER off or broken is no reason to stop: then only pitwall is checked (2026-12-22; before, every morning ended in
 "couldn't finish").

    pitwall-health-agent                  the daily run
    pitwall-health-agent --dry-run        evidence + triage, printed; no fixes, alert, chat or state change
    pitwall-health-agent --engine redline|slipstream    force an engine (testing)
    pitwall-health-agent --force-report   make the report chat and alert even when all is well (testing)
    pitwall-health-agent --test-alert     one test notification

Secrets (root, never logged): /srv/pitwall/secrets/{shakedown-token,openwebui-agent-key,openrouter-api-key}, Strata's
key from /srv/pitwall/.env (the one Open WebUI uses). State and run records: /var/lib/pitwall-health/agent/.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from collections import Counter
from contextlib import asynccontextmanager

os.environ["TZ"] = "Africa/Johannesburg"
time.tzset()

SECRETS = "/srv/pitwall/secrets"
ENV_FILE = "/srv/pitwall/.env"
SHAKEDOWN_URL = "https://mediaserver.tailbd2723.ts.net:8765/mcp"   # no X-Shakedown-User: the shared app, no deleting
STRATA = "http://workstation.tailbd2723.ts.net:8888"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
SLIPSTREAM_MODELS = ["meta/muse-ember-1.1", "deepseek/deepseek-v4.1-flash-1214", "qwen/qwen4-35b-a3b"]  # as in Open WebUI
OWUI = "http://127.0.0.1:8080"
OWUI_PUBLIC = "https://pitwall.tailbd2723.ts.net"
# Open WebUI picker ids of the engines. A report chat carries the engine that ran the check, so the chat shows it and
# follow-up questions go to it. (Strata's own model id is a hidden duplicate in Open WebUI, so it isn't used here.)
OWUI_MODELS = {"Redline": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF", "Slipstream": "meta/muse-ember-1.1"}
TOPIC_FILE = "/etc/pitwall/alerts-topic"
NTFY = "https://ntfy.sh/"
RULES_FILE = "/usr/local/lib/pitwall-health/health-agent-rules.md"
STATE_DIR = "/var/lib/pitwall-health/agent"
INBOX = "/var/lib/pitwall-health/inbox"             # pitwall-health sends what is dropped here, within a minute
VIEW_FILE = "/run/pitwall-health/view.json"         # what pitwall-health knows and has told the owner
KEEP_DAYS = 60
MAX_FIXES = 3
RESTART_COOLDOWN_S = 24 * 3600

EVIDENCE = [
    ("server_overview", {}),
    ("policy_audit", {}),
    ("download_queue", {}),
    ("relay_status", {"hours": 24}),
    ("requests", {"status": "failed", "limit": 15}),
    ("logs_search", {"source": "all", "hours": 24}),   # without a pattern: warnings and errors only
]

APPS = ("radarr", "sonarr", "prowlarr", "bazarr", "seerr", "qbittorrent", "plex")
SAFE = {
    "refresh_plex": 'refresh_plex {"title": "Title (Year)"}: Plex is missing something that is already downloaded',
    "request_title": 'request_title {"title": "Title (Year)", "kind": "movie"|"series"}: ONLY to retry a request the '
                     'evidence shows as FAILED (never a new request)',
    "search_now": 'search_now {"title": "Title (Year)"} for ONE missing movie, or {"title": "Show", "season": N, '
                  '"episode": M} for ONE missing episode',
    "restart_app": 'restart_app {"app": "radarr"|"sonarr"|"prowlarr"|"bazarr"|"seerr"|"qbittorrent"|"plex"}: one app '
                   'that is not answering',
}
# The agent says yes to Shakedown's approval dialog only when the plan reads like this (tools/actions.py wording).
APPROVE = {
    "refresh_plex": lambda m: "rescan the folder of" in m,
    "request_title": lambda m: "retry the FAILED Seerr request" in m,
    "search_now": lambda m: "missing aired episodes" not in m
    and bool(re.search(r'search the indexers for ".+" now|search for .+ S\d{2}E\d{2} ', m)),
    "restart_app": lambda m: "wants to: restart " in m,
}
LEVEL = {"ok": "All good", "attention": "Needs your attention", "broken": "Something is broken"}

SCHEMA = """
Answer with ONE JSON object and nothing else:
{"status": "ok" | "attention" | "broken",
 "summary": "one plain sentence for the owner",
 "findings": [{"severity": "attention" | "broken", "title": "a few words",
               "evidence": "the exact line you rely on, copied word for word from the evidence",
               "detail": "what it means, one or two plain sentences",
               "owner_action": "what the owner should do, or empty when a fix below handles it"}],
 "fixes": [{"finding": <number of the finding it fixes, counting from 0>, "tool": "<safe fix>", "args": {...}}]}
Safe fixes, the only ones allowed (at most 3, each for a finding the evidence shows):
""" + "\n".join(f"- {v}" for v in SAFE.values()) + """
When nothing needs the owner: {"status": "ok", "summary": "...", "findings": [], "fixes": []}
"""


# --- small helpers ----------------------------------------------------------------------------------------------------

def run(cmd: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, f"{type(e).__name__}: {e}"


def http_json(url: str, body: dict | None = None, headers: dict | None = None, timeout: float = 30) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def secret(name: str) -> str:
    with open(os.path.join(SECRETS, name), encoding="utf-8") as f:
        return f.read().strip()


def strata_key() -> str:
    """The key Open WebUI uses for Redline (Strata accepts it), so WORKSTATION needs nothing new."""
    with open(ENV_FILE, encoding="utf-8") as f:
        for line in f:
            if line.startswith("UNSLOTH_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("UNSLOTH_API_KEY not in " + ENV_FILE)


def alerts_view() -> dict:
    """What pitwall-health knows. Empty when it hasn't run for ten minutes: then it can't be relied on."""
    try:
        with open(VIEW_FILE, encoding="utf-8") as f:
            v = json.load(f)
        return v if time.time() - v["at"] < 600 else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def notify(title: str, message: str, priority: int, click: str | None = None) -> None:
    """Through pitwall-health, the one sender of phone messages; straight to the phone if that isn't running."""
    body = {"title": title, "message": message[:3000], "priority": priority, **({"click": click} if click else {})}
    if alerts_view():
        save_json(os.path.join(INBOX, f"{int(time.time())}-{uuid.uuid4().hex[:6]}.json"), {"from": "health check", **body})
        return
    with open(TOPIC_FILE, encoding="utf-8") as f:
        body["topic"] = f.read().strip()
    body["message"] += "\n(Pitwall's alert job isn't running: check pitwall-health.timer.)"
    req = urllib.request.Request(NTFY, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=20).read()


def norm(s: object) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def first_line(s: str, n: int = 220) -> str:
    line = next((x.strip() for x in (s or "").splitlines() if x.strip()), "")
    return line if len(line) <= n else line[:n] + "..."


def load_state() -> dict:
    try:
        with open(os.path.join(STATE_DIR, "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)
    os.replace(path + ".tmp", path)


# --- 1. engine ----------------------------------------------------------------------------------------------------------

class Engine:
    def __init__(self, name: str, kind: str, model: str):
        self.name, self.kind, self.model = name, kind, model


SLIPSTREAM = Engine("Slipstream", "openrouter", SLIPSTREAM_MODELS[0])


def redline() -> Engine | str:
    """Redline if it can take this now, else why not. Never wakes WORKSTATION; never competes with a chat."""
    try:
        h = http_json(STRATA + "/health", timeout=5)
    except Exception as e:  # noqa: BLE001
        return f"WORKSTATION is asleep or Strata isn't answering ({type(e).__name__})"
    if (h or {}).get("status") != "ok":
        return f"Strata isn't ready ({h})"
    try:
        auth = {"Authorization": f"Bearer {strata_key()}"}
        st = http_json(STRATA + "/status", headers=auth, timeout=5)
        if st.get("busy") or st.get("queued"):
            return "Redline is busy with a chat"
        models = http_json(STRATA + "/v1/models", headers=auth, timeout=10)
        return Engine("Redline", "strata", models["data"][0]["id"])
    except Exception as e:  # noqa: BLE001 - Strata half up
        return f"Strata answers, but not properly ({type(e).__name__})"


def complete(engine: Engine, messages: list[dict], effort: str = "medium") -> tuple[str, dict]:
    """The model's answer. Both engines think before answering; on 2026-12-19 Ember spent a whole 8000-token budget
    thinking and never answered, so the budget is roomier and the thinking effort is set (lower on a retry)."""
    if engine.kind == "strata":
        res = http_json(STRATA + "/v1/chat/completions",
                        {"model": engine.model, "messages": messages, "temperature": 0.2, "max_tokens": 16000},
                        {"Authorization": f"Bearer {strata_key()}"}, timeout=900)
    else:
        res = http_json(OPENROUTER,
                        {"model": SLIPSTREAM_MODELS[0], "models": SLIPSTREAM_MODELS, "messages": messages,
                         "temperature": 0.2, "max_tokens": 16000, "reasoning": {"effort": effort},
                         "usage": {"include": True}},
                        {"Authorization": f"Bearer {secret('openrouter-api-key')}", "X-Title": "Pitwall"},
                        timeout=300)
    choice = (res.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    usage = res.get("usage") or {}
    usage["model"] = res.get("model") or engine.model
    if not msg.get("content") and choice.get("finish_reason") == "length":
        raise ValueError(f"used all {usage.get('completion_tokens', '?')} tokens thinking and never answered")
    return msg.get("content") or "", usage


# --- 2. evidence --------------------------------------------------------------------------------------------------------

@asynccontextmanager
async def shakedown(token: str, elicit=None):
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=300) as http:
        async with Client(streamable_http_client(SHAKEDOWN_URL, http_client=http), elicitation_callback=elicit) as c:
            yield c


async def call(c, tool: str, args: dict, timeout: float = 300) -> str:
    try:
        res = await asyncio.wait_for(c.call_tool(tool, args), timeout)
    except Exception as e:  # noqa: BLE001 - a failed call is evidence too
        return f"[tool error] {tool}: {type(e).__name__}: {str(e)[:200]}"
    text = "\n".join(getattr(p, "text", str(p)) for p in res.content)
    return text + ("\n[tool error]" if res.is_error else "")


async def shakedown_evidence(token: str) -> list[tuple[str, str]]:
    out = []
    try:
        async with shakedown(token) as c:
            for tool, args in EVIDENCE:
                out.append((f"{tool} {json.dumps(args)}" if args else tool, await call(c, tool, args, 240)))
    except Exception as e:  # noqa: BLE001
        out.append(("shakedown", f"[tool error] Shakedown didn't answer: {type(e).__name__}: {str(e)[:200]}"))
    return out


def told_evidence(view: dict) -> str:
    """What the owner has already heard, so the model doesn't bring it up again."""
    rows = [f"{dt.datetime.fromtimestamp(m['at']):%a %H:%M} {m['title']}" for m in view.get("recent") or []]
    rows += [f"still open: {i['title']}" for a in (view.get("areas") or {}).values() for i in a["incidents"] if i["told"]]
    return "\n".join(rows)


def pitwall_evidence() -> str:
    """pitwall-health sends its own alert for a failing check, so those lines stay out: two messages about one thing was
    the complaint (owner, 2026-12-20)."""
    lines = []
    rc, txt = run(["/usr/local/sbin/pitwall-health", "--status"], 120)
    status = [l for l in txt.splitlines() if l.strip()]
    lines += [l for l in status if not l.startswith("BAD")] or [f"pitwall-health --status failed (exit {rc})"]
    failing = sum(l.startswith("BAD") for l in status)
    if failing:
        lines.append(f"({failing} failing check{'s' * (failing > 1)} left out: pitwall-health sends the alert for "
                     f"{'those' if failing > 1 else 'that'} itself)")
    _, boot = run(["uptime", "-s"])
    _, up = run(["uptime", "-p"])
    lines.append(f"pitwall up since {boot.strip()} ({up.strip()})")
    _, failed = run(["systemctl", "--failed", "--no-legend", "--plain"])
    units = [l.split()[0] for l in failed.splitlines() if l.strip()]
    lines.append("failed units: " + (", ".join(units) or "none"))
    reboot = "a reboot is pending" if os.path.exists("/var/run/reboot-required") else "no reboot pending"
    try:
        with open("/run/systemd/shutdown/scheduled", encoding="utf-8") as f:
            usec = int(re.search(r"USEC=(\d+)", f.read()).group(1))
        reboot += f", scheduled {dt.datetime.fromtimestamp(usec / 1e6):%a %d %b %H:%M}"
    except (OSError, AttributeError, ValueError):
        pass
    lines.append(reboot)
    rc, ts = run(["tailscale", "status", "--json"])
    try:   # names and online state only: no account names or e-mail addresses leave pitwall
        for p in (json.loads(ts).get("Peer") or {}).values():
            if p.get("HostName", "").lower() in ("workstation", "plex-relay"):   # mediaserver has its own alert
                seen = "" if p.get("Online") else f", last seen {p.get('LastSeen', '?')[:16]}"
                lines.append(f"tailscale: {p['HostName'].lower()} {'online' if p.get('Online') else 'offline'}{seen}")
    except (ValueError, AttributeError):
        lines.append("tailscale status unreadable")
    return "\n".join(lines)


# --- 3. triage ----------------------------------------------------------------------------------------------------------

def parse_verdict(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(obj, dict) and "status" in obj:
            return obj
    raise ValueError("no JSON verdict in the model's answer")


def quoted(quote: str, corpus: str) -> bool:
    """The quote (or each part between '...') appears word for word in the evidence."""
    parts = [p.strip() for p in re.split(r"\.\.\.|…", norm(quote)) if len(p.strip()) >= 8]
    return bool(parts) and all(p in corpus for p in parts)


def clean_fix(fx: dict) -> tuple[dict | None, str]:
    tool, args = fx.get("tool"), fx.get("args") or {}
    if tool not in SAFE:
        return None, f"{tool!r} isn't a safe fix"
    if not isinstance(args, dict):
        return None, "args aren't an object"
    if tool == "restart_app":
        return ({"app": args["app"]}, "") if args.get("app") in APPS else (None, f"unknown app {args.get('app')!r}")
    title = str(args.get("title") or "").strip()
    if not title:
        return None, "no title"
    out: dict = {"title": title}
    if tool == "request_title":
        out["kind"] = args.get("kind") if args.get("kind") in ("movie", "series") else "any"
    if tool == "search_now":
        s, e = args.get("season"), args.get("episode")
        if (s is None) != (e is None):
            return None, "for TV, both season and episode (one episode only)"
        if s is not None:
            try:
                out.update(season=int(s), episode=int(e))
            except (TypeError, ValueError):
                return None, "season and episode must be numbers"
    return out, ""


def validate(raw: dict, corpus: str) -> dict:
    findings, dropped, refused, index = [], [], [], {}
    for i, f in enumerate(raw.get("findings") or []):
        if not isinstance(f, dict):
            continue
        if not quoted(f.get("evidence", ""), corpus):
            dropped.append(str(f.get("title") or "untitled"))
            continue
        index[i] = len(findings)
        findings.append({"severity": f.get("severity") if f.get("severity") in ("attention", "broken") else "attention",
                         "title": str(f.get("title") or "")[:120], "evidence": str(f.get("evidence"))[:400],
                         "detail": str(f.get("detail") or "")[:700], "owner_action": str(f.get("owner_action") or "")[:400]})
    fixes = []
    for fx in raw.get("fixes") or []:
        if not isinstance(fx, dict):
            continue
        n = fx.get("finding")
        n = int(n) if isinstance(n, (int, str)) and str(n).isdigit() else None
        if n not in index:
            refused.append(f"{fx.get('tool')}: its finding was left out or missing")
            continue
        args, why = clean_fix(fx)
        if args is None:
            refused.append(f"{fx.get('tool')}: {why}")
            continue
        fixes.append({"tool": fx["tool"], "args": args, "finding": index[n]})
    status = "broken" if any(f["severity"] == "broken" for f in findings) else ("attention" if findings else "ok")
    return {"status": status, "summary": str(raw.get("summary") or "")[:400], "findings": findings,
            "fixes": fixes[:MAX_FIXES], "dropped": dropped, "refused": refused}


def messages_for(rules: str, evidence: list[tuple[str, str]], when: dt.datetime, engine_note: str) -> list[dict]:
    body = "\n\n".join(f"### {name}\n{text.strip()}" for name, text in evidence)
    return [{"role": "system", "content": rules.strip() + "\n" + SCHEMA},
            {"role": "user", "content": f"Health check evidence, {when:%a %d %b %Y %H:%M} SAST ({engine_note}).\n\n{body}"}]


# --- 4. safe fixes ------------------------------------------------------------------------------------------------------

def recheck(tool: str, args: dict) -> tuple[str, dict]:
    if tool == "restart_app":
        return "server_overview", {}
    return "trace_title", {k: v for k, v in args.items() if k in ("title", "season", "episode")}


async def apply_fixes(token: str, fixes: list[dict], state: dict) -> list[dict]:
    pending: dict = {"tool": None, "dialog": ""}

    async def elicit(context, params):
        from mcp.types import ElicitResult
        msg = getattr(params, "message", "") or ""
        pending["dialog"] = msg
        ok = bool(pending["tool"]) and APPROVE[pending["tool"]](msg)
        return ElicitResult(action="accept", content={}) if ok else ElicitResult(action="decline")

    results, restarted = [], False
    async with shakedown(token, elicit) as c:
        for fx in fixes:
            tool, args = fx["tool"], fx["args"]
            if tool == "restart_app" and (restarted or time.time() - state.get("restarts", {}).get(args["app"], 0)
                                          < RESTART_COOLDOWN_S):
                results.append({**fx, "outcome": "skipped", "result": "Not restarted again: once per app per day, "
                                "one restart per run.", "recheck": ""})
                continue
            pending.update(tool=tool, dialog="")
            text = await call(c, tool, args, 600)
            pending["tool"] = None
            if not pending["dialog"]:
                outcome = "skipped"   # Shakedown found nothing to do (its answer says why)
            elif not APPROVE[tool](pending["dialog"]):
                outcome = "declined"  # the plan wasn't one of the safe kinds: the owner decides
            elif re.match(r"\s*(Not done|Couldn't|Shakedown hit an internal error)", text) or "[tool error]" in text \
                    or "FAILED" in text:
                outcome = "failed"
            else:
                outcome = "done"
            if tool == "restart_app" and outcome == "done":
                restarted = True
                state.setdefault("restarts", {})[args["app"]] = time.time()
            rtool, rargs = recheck(tool, args)
            after = await call(c, rtool, rargs, 300) if outcome in ("done", "failed") else ""
            results.append({**fx, "outcome": outcome, "dialog": pending["dialog"][:600], "result": text[:1500],
                            "recheck": after[:2000]})
    return results


def describe(fx: dict) -> str:
    a = fx["args"]
    if fx["tool"] == "restart_app":
        return f"restart {a['app']}"
    what = a["title"] + (f" S{a['season']:02d}E{a['episode']:02d}" if "season" in a else "")
    return {"refresh_plex": f"Plex rescan of {what}", "request_title": f"retry of the failed request for {what}",
            "search_now": f"search for {what}"}[fx["tool"]]


# --- 5. report and alerts -----------------------------------------------------------------------------------------------

def report_markdown(when: dt.datetime, level: str, verdict: dict, results: list[dict], engine_note: str,
                    usage: dict) -> str:
    open_ = [f for f in verdict["findings"] if not f.get("fixed")]
    out = [f"**Daily health check, {when:%a %d %b %H:%M}** (automatic)", "",
           f"**{LEVEL[level]}.** {verdict['summary']}"]
    if open_:
        out += ["", "**Needs you**"]
        for i, f in enumerate(open_, 1):
            out.append(f"{i}. **{f['title']}** ({f['severity']}): {f['detail']}"
                       + (f" *What to do:* {f['owner_action']}" if f["owner_action"] else ""))
            out.append(f"   Evidence: `{f['evidence']}`")
    done = [r for r in results if r["outcome"] == "done"]
    if done:
        out += ["", "**Fixed automatically**"]
        out += [f"- {describe(r)}: {first_line(r['result'])} Re-check: {first_line(r['recheck'])}" for r in done]
    other = [r for r in results if r["outcome"] != "done"]
    if other:
        out += ["", "**Fixes that didn't happen**"]
        out += [f"- {describe(r)}: {r['outcome']}. {first_line(r['result'])}" for r in other]
    if verdict["dropped"]:
        out += ["", f"_Left out {len(verdict['dropped'])} claim(s) the model couldn't back with a quote from the "
                    f"evidence: {', '.join(verdict['dropped'])}._"]
    cost = usage.get("cost")
    out += ["", f"_{engine_note}; {usage.get('prompt_tokens', '?')} tokens in, {usage.get('completion_tokens', '?')} out"
                + (f", ${float(cost):.4f}" if cost else "") + ". Switch Shakedown on to ask follow-up questions"
                + ("; they go to Redline, so pick Slipstream at the top if WORKSTATION is off" if engine_note.startswith("Engine: Redline") else "")
                + "._"]
    return "\n".join(out)


def report_chat(title: str, markdown: str, model: str) -> str | None:
    """A chat in the owner's Pitwall holding the report, under the engine that wrote it; the alert links to it."""
    now = int(time.time())
    uid, aid = str(uuid.uuid4()), str(uuid.uuid4())
    user = {"id": uid, "parentId": None, "childrenIds": [aid], "role": "user", "timestamp": now,
            "content": "Daily health check (automatic)", "models": [model]}
    asst = {"id": aid, "parentId": uid, "childrenIds": [], "role": "assistant", "timestamp": now, "done": True,
            "content": markdown, "model": model}
    chat = {"title": title, "models": [model], "messages": [user, asst],
            "history": {"messages": {uid: user, aid: asst}, "currentId": aid}}
    try:
        res = http_json(OWUI + "/api/v1/chats/new", {"chat": chat},
                        {"Authorization": f"Bearer {secret('openwebui-agent-key')}"}, timeout=30)
        return f"{OWUI_PUBLIC}/c/{res['id']}"
    except Exception as e:  # noqa: BLE001 - the alert still goes out, with the summary in it
        print(f"report chat failed: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def weekly_line() -> str:
    recs = []
    for path in sorted(glob.glob(os.path.join(STATE_DIR, "runs", "*.json")))[-7:]:
        try:
            with open(path, encoding="utf-8") as f:
                recs.append(json.load(f))
        except (OSError, ValueError):
            pass
    if not recs:
        return ""
    alerts = [dt.datetime.fromisoformat(r["time"]).strftime("%a") for r in recs if r.get("alerted")]
    fixes = [describe(x) for r in recs for x in r.get("fixes", []) if x.get("outcome") == "done"]
    engines = Counter(r.get("engine", "?") for r in recs)
    return (f"This week: {len(recs)} daily check{'s' * (len(recs) != 1)}, "
            + (f"something to say on {', '.join(alerts)}" if alerts else "nothing that needed you") + ", "
            + (f"{len(fixes)} automatic fix{'es' * (len(fixes) != 1)} ({'; '.join(fixes[:5])})" if fixes else "no automatic fixes")
            + ". Engine: " + ", ".join(f"{k} {v}x" for k, v in engines.items()) + ".")


def prune_runs() -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    for path in glob.glob(os.path.join(STATE_DIR, "runs", "*.json")):
        if os.path.getmtime(path) < cutoff:
            os.remove(path)


def fail(reason: str, state: dict, started: dt.datetime, dry: bool) -> int:
    """No engine gave a usable answer. Quietly said once, not every morning; what is really broken has its own alert."""
    print("HEALTH CHECK COULDN'T FINISH: " + reason)
    if dry:
        return 1
    first = not state.get("failing_since")
    state.setdefault("failing_since", started.isoformat(timespec="seconds"))
    save_json(os.path.join(STATE_DIR, "runs", f"{started:%Y-%m-%d}.json"),
              {"time": started.isoformat(timespec="seconds"), "engine": "none", "engine_note": reason, "level": "unknown",
               "fixes": [], "alerted": False})
    save_json(os.path.join(STATE_DIR, "state.json"), state)
    if first:
        notify("The daily check couldn't finish", f"{reason} The alerts still work. You won't hear this again until it has "
               "worked once.", 2)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Pitwall's daily health agent")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--engine", choices=["redline", "slipstream"])
    ap.add_argument("--force-report", action="store_true")
    ap.add_argument("--test-alert", action="store_true")
    a = ap.parse_args()
    if a.test_alert:
        notify("Pitwall daily check: test", "The daily check can reach your phone. Nothing is wrong.", 3)
        print("test notification handed to pitwall-health: it arrives within a minute" if alerts_view()
              else "pitwall-health isn't running, so this went straight to the phone")
        return 0
    started, t0 = dt.datetime.now(), time.monotonic()
    state = load_state()
    with open(RULES_FILE, encoding="utf-8") as f:
        rules = f.read()
    token = secret("shakedown-token")

    # 1 engine
    if a.engine == "slipstream":
        engine, why_not = SLIPSTREAM, ""
    else:
        r = redline()
        engine, why_not = (r, "") if isinstance(r, Engine) else (SLIPSTREAM, r)
        if a.engine == "redline" and not isinstance(r, Engine):
            print(f"Redline isn't available: {r}")
            return 2
    engine_note = f"Engine: {engine.name}" + (" (chosen by hand)" if a.engine else f" (Redline: {why_not})" if why_not else "")

    # 2 evidence. MEDIASERVER is skipped when pitwall-health knows it is down, or that Shakedown is.
    view = alerts_view()
    home = (view.get("areas") or {}).get("mediaserver") or {}
    down = [n for n in ("mediaserver", "shakedown") if n in (home.get("failing") or [])]
    evidence, broken_shakedown = [], ""
    if not down:
        evidence = asyncio.run(shakedown_evidence(token))
        if all("[tool error]" in t for _, t in evidence):       # it is up, but its tools don't work: nobody else says so
            broken_shakedown = first_line(evidence[0][1])
            evidence = []
    if not evidence:
        engine_note += "; only pitwall was checked, because " + (
            "Shakedown's tools gave an error" if broken_shakedown else
            f"{'MEDIASERVER' if 'mediaserver' in down else 'Shakedown'} isn't answering")
    evidence.append(("pitwall", pitwall_evidence()))
    corpus = norm("\n".join(t for _, t in evidence))
    if told_evidence(view):
        evidence.append(("already told to the owner", told_evidence(view)))

    # 3 triage (Redline falls back to Slipstream; a reply without a usable verdict gets one more try)
    messages = messages_for(rules, evidence, started, engine_note)
    text, usage = "", {}
    for attempt in range(2):
        try:
            text = ""
            text, usage = complete(engine, messages, "medium" if attempt == 0 else "low")
            verdict_raw = parse_verdict(text)
            break
        except Exception as e:  # noqa: BLE001
            print(f"{engine.name}: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
            if engine is not SLIPSTREAM and a.engine != "redline":
                engine_note = f"Engine: Slipstream (Redline failed: {type(e).__name__})"
                engine = SLIPSTREAM
                messages = messages_for(rules, evidence, started, engine_note)
            elif attempt == 0:
                if text:   # it answered, but not with the JSON: ask once more (and think less)
                    messages = messages + [{"role": "assistant", "content": text},
                                           {"role": "user", "content": "Answer with the JSON object only."}]
            else:
                return fail(f"No usable answer from {engine.name} ({type(e).__name__}).", state, started, a.dry_run)
    else:
        return fail(f"No usable answer from {engine.name}.", state, started, a.dry_run)
    verdict = validate(verdict_raw, corpus)
    state.pop("failing_since", None)
    if broken_shakedown:
        verdict["findings"].insert(0, {"severity": "attention", "title": "Shakedown's tools give an error", "evidence": broken_shakedown,
                                       "detail": "It answers, but its tools failed for this check, so MEDIASERVER wasn't checked.",
                                       "owner_action": "Ask something about the media server in a chat. If that fails too, restart Shakedown."})
        for fx in verdict["fixes"]:
            fx["finding"] += 1

    # 4 safe fixes
    results = []
    if verdict["fixes"] and not a.dry_run:
        results = asyncio.run(apply_fixes(token, verdict["fixes"], state))
        for r in results:
            if r["outcome"] == "done":
                verdict["findings"][r["finding"]]["fixed"] = describe(r)

    # 5 alert only when needed
    open_ = [f for f in verdict["findings"] if not f.get("fixed")]
    failed = [r for r in results if r["outcome"] in ("failed", "declined")]
    level = "broken" if failed or any(f["severity"] == "broken" for f in open_) else ("attention" if open_ else "ok")
    markdown = report_markdown(started, level, verdict, results, engine_note, usage)
    record = {"time": started.isoformat(timespec="seconds"), "engine": engine.name, "engine_note": engine_note,
              "level": level, "verdict": verdict, "fixes": results, "usage": usage, "alerted": False, "report": None,
              "duration_s": round(time.monotonic() - t0), "evidence_chars": len(corpus), "model_text": text[:20000]}
    if a.dry_run:
        print(json.dumps(record, indent=1, ensure_ascii=False, default=str)[:12000])
        print("\n---- report ----\n" + markdown)
        return 0
    weekly = weekly_line() if started.weekday() == 0 else ""
    if level != "ok" or a.force_report:
        title = f"Health check {started:%d %b}: {LEVEL[level].lower()}" + (" (test)" if a.force_report and level == "ok" else "")
        link = report_chat(title, markdown, OWUI_MODELS.get(engine.name, OWUI_MODELS["Slipstream"]))
        lines = [verdict["summary"]] + [f"- {f['title']}" for f in open_[:3]]
        lines += [f"Fixed: {f['fixed']}" for f in verdict["findings"] if f.get("fixed")][:2]
        lines += [f"Didn't work: {describe(r)} ({r['outcome']})" for r in failed][:2]
        notify(f"Pitwall: {LEVEL[level].lower()}", "\n".join(l for l in [*lines, weekly] if l), 4 if level == "broken" else 3, click=link)
        record.update(alerted=True, report=link)
    elif weekly:
        notify("Pitwall this week", weekly, 2)
    save_json(os.path.join(STATE_DIR, "runs", f"{started:%Y-%m-%d}.json"), record)
    save_json(os.path.join(STATE_DIR, "state.json"), state)
    prune_runs()
    print(f"{level}: {verdict['summary']} ({engine_note}; {len(verdict['findings'])} finding(s), {len(results)} fix(es), "
          f"alert {'sent' if record['alerted'] else 'not needed'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
