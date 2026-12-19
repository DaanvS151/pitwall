"""Pitwall-side sources: Open WebUI usage, the pitwall host, the local engine (Redline: Strata). Stdlib only, read-only.

The service imports this. It also runs standalone, so it can be piped to pitwall over SSH for testing:
    python3 local_sources.py owui|host|engine        -> one JSON object on stdout
Never returns chat content, prompts, titles, names or emails: only counts, sums and model ids.
"""
import datetime
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request

OWUI_DB = os.environ.get("DASH_OWUI_DB", "/srv/pitwall/data/open-webui/webui.db")
ENGINE_URL = os.environ.get("DASH_ENGINE_URL", "http://workstation.tailbd2723.ts.net:8888")   # Redline (Strata)
REDLINE_MODEL = "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF"
SAST = datetime.timezone(datetime.timedelta(hours=2))
EXA_TOOLS = ("search_web", "fetch_url")   # Open WebUI's web search tools; Exa serves both here


def _secret(name, env_file_var=None):
    """systemd credential first, then (dev) the key in /srv/pitwall/.env."""
    cred = os.environ.get("CREDENTIALS_DIRECTORY")
    if cred and os.path.isfile(os.path.join(cred, name)):
        return open(os.path.join(cred, name), encoding="utf-8").read().strip().strip("\"'") or None
    if env_file_var:
        try:
            for line in open("/srv/pitwall/.env", encoding="utf-8"):
                if line.startswith(env_file_var + "="):
                    return line.split("=", 1)[1].strip().strip("\"'") or None
        except OSError:
            pass
    return None


# --- Open WebUI -------------------------------------------------------------------------------------------------------

def _json(v):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def owui(db_path=OWUI_DB, days=14):
    now = datetime.datetime.now(datetime.timezone.utc)
    month0 = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    today0_local = datetime.datetime.now(SAST).replace(hour=0, minute=0, second=0, microsecond=0)
    since = min(month0, today0_local - datetime.timedelta(days=days - 1)).timestamp()
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        rows = con.execute("select created_at, chat_id, user_id, role, model_id, output, usage from chat_message "
                           "where created_at >= ?", (since,)).fetchall()
        ucols = {r[1] for r in con.execute("pragma table_info(user)")}
        users = con.execute("select count(*) from user").fetchone()[0]
        active7 = None
        if "last_active_at" in ucols:
            active7 = con.execute("select count(*) from user where last_active_at >= ?",
                                  (int(time.time()) - 7 * 86400,)).fetchone()[0]
        chats_total = con.execute("select count(*) from chat").fetchone()[0]
    finally:
        con.close()

    day_keys = [(today0_local - datetime.timedelta(days=i)).date().isoformat() for i in range(days - 1, -1, -1)]
    daily = {d: {"date": d, "messages": 0, "chats": set(), "users": set(), "exa": dict.fromkeys(EXA_TOOLS, 0)}
             for d in day_keys}
    today_key = day_keys[-1]
    exa_month = dict.fromkeys(EXA_TOOLS, 0)
    exa_today = dict.fromkeys(EXA_TOOLS, 0)
    models = {}

    for created, chat_id, user_id, role, model_id, output, usage in rows:
        local_day = datetime.datetime.fromtimestamp(created, SAST).date().isoformat()
        in_month = created >= month0.timestamp()
        if role == "user" and local_day in daily:
            d = daily[local_day]
            d["messages"] += 1
            d["chats"].add(chat_id)
            d["users"].add(user_id)
        if role != "assistant":
            continue
        for it in _json(output) or []:
            if isinstance(it, dict) and it.get("type") == "function_call" and it.get("name") in EXA_TOOLS:
                if local_day in daily:
                    daily[local_day]["exa"][it["name"]] += 1
                if in_month:
                    exa_month[it["name"]] += 1
                if local_day == today_key:
                    exa_today[it["name"]] += 1
        if not in_month:
            continue
        u = _json(usage) or {}
        m = models.setdefault(model_id or "?", {"replies": 0, "prompt_tokens": 0, "completion_tokens": 0,
                                                "cost": 0.0, "cloud": False, "replies_today": 0, "cost_today": 0.0})
        m["replies"] += 1
        m["prompt_tokens"] += int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        m["completion_tokens"] += int(u.get("completion_tokens") or u.get("output_tokens") or 0)
        cost = u.get("cost")
        if isinstance(cost, (int, float)):
            m["cloud"] = True             # only OpenRouter reports a cost
            m["cost"] = round(m["cost"] + cost, 6)
        if local_day == today_key:
            m["replies_today"] += 1
            if isinstance(cost, (int, float)):
                m["cost_today"] = round(m["cost_today"] + cost, 6)

    return {
        "ok": True,
        "daily": [{"date": d["date"], "messages": d["messages"], "chats": len(d["chats"]), "users": len(d["users"]),
                   "exa": d["exa"]} for d in daily.values()],
        "models_month": models,
        "exa_month": exa_month, "exa_today": exa_today,
        "users": users, "active_users_7d": active7, "chats_total": chats_total,
        "note": "deleted and temporary chats are not counted",
    }


# --- pitwall host -----------------------------------------------------------------------------------------------------

def _cpu():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + (v[4] if len(v) > 4 else 0)
    return sum(v), idle


def _net():
    out = {}
    with open("/proc/net/dev") as f:
        for line in f.readlines()[2:]:
            name, data = line.split(":", 1)
            d = data.split()
            out[name.strip()] = (int(d[0]), int(d[8]))   # rx bytes, tx bytes
    return out


def _default_iface():
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                p = line.split()
                if p[1] == "00000000":
                    return p[0]
    except OSError:
        pass
    return None


def host(sample_s=1.0):
    t1, i1 = _cpu()
    n1 = _net()
    time.sleep(sample_s)
    t2, i2 = _cpu()
    n2 = _net()
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            mem[k] = int(v.split()[0]) * 1024
    st = os.statvfs("/")
    with open("/proc/loadavg") as f:
        load = [float(x) for x in f.read().split()[:3]]
    with open("/proc/uptime") as f:
        uptime = float(f.read().split()[0])
    nets = {}
    for name in (_default_iface(), "tailscale0"):
        if name and name in n1 and name in n2:
            nets[name] = {"rx_total": n2[name][0], "tx_total": n2[name][1],
                          "rx_per_s": round((n2[name][0] - n1[name][0]) / sample_s),
                          "tx_per_s": round((n2[name][1] - n1[name][1]) / sample_s)}
    containers, cmem = 0, 0
    base = "/sys/fs/cgroup/system.slice"
    try:
        for d in os.listdir(base):
            if d.startswith("docker-") and d.endswith(".scope"):
                try:
                    with open(os.path.join(base, d, "memory.current")) as f:
                        cmem += int(f.read())
                    containers += 1
                except OSError:
                    pass
    except OSError:
        pass
    return {
        "ok": True,
        "cpu_pct": round(100 * (1 - (i2 - i1) / max(1, t2 - t1)), 1), "cpus": os.cpu_count(), "load": load,
        "mem_total": mem["MemTotal"], "mem_used": mem["MemTotal"] - mem["MemAvailable"],
        "disk_total": st.f_blocks * st.f_frsize, "disk_used": (st.f_blocks - st.f_bfree) * st.f_frsize,
        "net": nets, "uptime_s": round(uptime),
        "containers": containers, "containers_mem": cmem,
    }


# --- Local engine: Redline on WORKSTATION (Strata since 2026-12-18) ------------------------------------------------------

ENGINE_STATE = os.path.join(os.environ.get("DASH_STATE", "/var/lib/pitwall-dash"), "engine-days.json")
# Strata's running totals (GET /metrics "totals"), kept per day in the state file
TALLY = ("requests", "prompt_tokens", "reused", "output_tokens", "prompt_ms", "decode_ms", "drafts_offered", "drafts_accepted")
REDLINE_IDS = (REDLINE_MODEL, REDLINE_MODEL + ":IQ3_XXS", "qwen4-35b-a3b-gsq-rco-iq3_xxs")   # every name the engine served
HISTORY_DAYS = 90


def _get(path, key, timeout=4):
    req = urllib.request.Request(ENGINE_URL + path, headers={"Authorization": f"Bearer {key}",
                                                             "User-Agent": "pitwall-dashboard/0.4"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode(errors="replace")
    return body


def _load_state():
    try:
        with open(ENGINE_STATE, encoding="utf-8") as fh:
            st = json.load(fh)
        if isinstance(st, dict) and st.get("v") == 2:
            return st
    except (OSError, ValueError):
        pass
    return {"v": 2, "days": {}}


def _save_state(st):
    try:
        tmp = ENGINE_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        os.replace(tmp, ENGINE_STATE)
    except OSError:
        pass                                   # dev runs over SSH cannot write the service's state folder


def _engine_tally(totals, loaded):
    """Strata counts only since its server started: add what it counted since the previous look to today's row (SAST)
    in the dashboard's state folder, and count model loads (unloaded -> loaded). The dashboard looks every minute."""
    st = _load_state()
    days, last = st["days"], st.get("last") or {}
    now = {f: float(totals.get(f) or 0) for f in TALLY}
    since = totals.get("since")
    same_run = since is not None and last.get("since") == since and all(now[f] >= last.get(f, 0) for f in TALLY)
    today = datetime.datetime.now(SAST).date().isoformat()
    row = days.get(today) or {}
    for f in TALLY:
        d = now[f] - last.get(f, 0) if same_run else now[f]
        if d > 0:
            row[f] = row.get(f, 0) + d
    if loaded and last.get("loaded") is False:
        row["loads"] = row.get("loads", 0) + 1
    if row:
        days[today] = row
    keep = sorted(days)[-(HISTORY_DAYS + 30):]
    _save_state({"v": 2, "days": {k: days[k] for k in keep}, "last": {"since": since, "loaded": bool(loaded), **now}})


def engine_history(days=HISTORY_DAYS):
    """The per-day engine numbers (all clients: Pitwall, Pi, ...), oldest first, zeros for days without use."""
    st = _load_state()
    first = datetime.datetime.now(SAST).date() - datetime.timedelta(days=days - 1)
    out = []
    for i in range(days):
        d = (first + datetime.timedelta(days=i)).isoformat()
        r = st["days"].get(d) or {}
        out.append({"date": d, "loads": int(r.get("loads", 0)), **{f: int(r.get(f, 0)) for f in TALLY}})
    return out


def engine(key=None):
    key = key or _secret("unsloth-api-key", "UNSLOTH_API_KEY")     # the key Pitwall uses for Redline (old name kept)
    if not key:
        return {"ok": False, "error": "no Redline key"}
    try:
        st = json.loads(_get("/v1/status", key))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": f"engine not reachable ({type(e).__name__})"}
    act = st.get("activity") or {}
    last = act.get("last_request_at")
    gpu = ((st.get("machine") or {}).get("gpu")) or {}
    out = {"ok": True, "engine": f"strata {st.get('engine', '')}".strip(),
           "loaded": [REDLINE_MODEL] if st.get("loaded") else [],
           "active_requests": act.get("in_flight"), "last_request_at": last,
           "idle_min": round((time.time() - last) / 60) if last else None,
           "context": (st.get("context") or {}).get("native"),
           "gpu_used_mib": gpu.get("used_mib"), "gpu_total_mib": gpu.get("total_mib"), "gpu_temp_c": gpu.get("temp_c"),
           "status": "loaded" if st.get("loaded") else "unloaded (loads on the next request)"}
    try:
        mt = json.loads(_get("/metrics", key, timeout=8))
        live, tot = mt.get("live") or {}, mt.get("totals") or {}
        out["queued"] = live.get("queued")
        if st.get("loaded") and live.get("state") not in (None, "idle"):
            out["status"] = "busy"
        reqs = mt.get("requests") or []
        firsts = [r["first_engine_token_s"] for r in reqs if isinstance(r.get("first_engine_token_s"), (int, float))]
        out["first_token_ms_avg"] = round(1000 * sum(firsts) / len(firsts)) if firsts else None
        if tot.get("decode_ms"):
            out["gen_tps_since_load"] = round(tot.get("output_tokens", 0) / (tot["decode_ms"] / 1000), 1)
            out["speed_avg_tps"] = out["gen_tps_since_load"]
        if tot.get("prompt_ms"):
            read = tot.get("prompt_tokens", 0) - tot.get("reused", 0)
            out["prompt_tps_since_load"] = round(read / (tot["prompt_ms"] / 1000)) if read > 0 else None
        out["tokens_since_load"] = int(tot.get("prompt_tokens", 0) + tot.get("output_tokens", 0))
        cc = mt.get("conversation_cache") or {}
        out["cache"] = {"parked": cc.get("parked"), "restores": cc.get("restores")}
        _engine_tally(tot, bool(st.get("loaded")))
    except (urllib.error.URLError, OSError, ValueError) as e:
        out["metrics_error"] = type(e).__name__
    return out


# --- Redline in Pitwall chats (Open WebUI's database): replies, tools, failures -------------------------------------

_ERR_PREFIX = ("error:", "exception:", "traceback", "http error!")


def _tool_failed(item):
    """Open WebUI's own rule (_is_tool_result_error): a failed/interrupted status, an error prefix, or a JSON result
    that carries an error, a failed status or success/ok false."""
    if item.get("status") in ("failed", "incomplete"):
        return True
    for part in item.get("output") or []:
        text = part.get("text") if isinstance(part, dict) else part if isinstance(part, str) else None
        if not isinstance(text, str):
            continue
        t = text.strip()
        if t.lower().startswith(_ERR_PREFIX):
            return True
        if t.startswith("{"):
            try:
                j = json.loads(t)
            except ValueError:
                continue
            if isinstance(j, dict) and (j.get("error") or str(j.get("status", "")).lower() in ("error", "failed")
                                        or j.get("success") is False or j.get("ok") is False):
                return True
    return False


def _error_kind(err):
    """A reply error as a category only (the text can quote the request)."""
    s = (err if isinstance(err, str) else json.dumps(err)).lower()
    if any(w in s for w in ("context", "too long", "maximum", "exceeds")):
        return "context too long"
    if "timed out" in s or "timeout" in s:
        return "timed out"
    if any(w in s for w in ("connect", "unreachable", "502", "503", "504", "refused")):
        return "engine not reachable"
    if any(w in s for w in ("401", "403", "api key", "unauthorized")):
        return "key refused"
    return "other error"


def redline_chats(db_path=OWUI_DB, days=HISTORY_DAYS):
    """Per day (SAST) for Redline's replies in Pitwall: replies, tool calls by tool, failures by kind, compactions,
    reply time. Counts only: no chat content, titles or names leave this function."""
    today = datetime.datetime.now(SAST).date()
    first = today - datetime.timedelta(days=days - 1)
    since = datetime.datetime.combine(first, datetime.time(), SAST).timestamp()
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        marks = ",".join("?" * len(REDLINE_IDS))
        rows = con.execute(f"select id, created_at, chat_id, user_id, output, usage, error, done, meta from chat_message "
                           f"where role = 'assistant' and created_at >= ? and model_id in ({marks})",
                           (since, *REDLINE_IDS)).fetchall()
        # compactions: the summary is kept on a message of the chat (the user message the kept history starts at);
        # it counts for Redline when that chat has Redline replies
        comp = con.execute(f"select c.id, c.created_at from chat_message c where c.context_summary is not null "
                           f"and c.created_at >= ? and c.chat_id in (select chat_id from chat_message where role = "
                           f"'assistant' and model_id in ({marks}))", (since, *REDLINE_IDS)).fetchall()
    finally:
        con.close()
    keys = [(first + datetime.timedelta(days=i)).isoformat() for i in range(days)]
    byday = {d: {"date": d, "replies": 0, "chats": set(), "users": set(), "tool_calls": 0, "tool_failed": 0,
                 "reply_errors": 0, "cut_off": 0, "unfinished": 0, "compactions": 0, "reply_s": 0.0, "timed": 0}
             for d in keys}
    tools = {d: {} for d in keys}
    failures = []
    now = time.time()
    for mid, created, chat_id, user_id, output, usage, error, done, meta in rows:
        d = datetime.datetime.fromtimestamp(created, SAST).date().isoformat()
        if d not in byday:
            continue
        row = byday[d]
        row["replies"] += 1
        row["chats"].add(chat_id)
        row["users"].add(user_id)
        items = _json(output) or []
        names = {}
        for it in items:
            if isinstance(it, dict) and it.get("type") == "function_call" and not it.get("hidden"):
                names[it.get("call_id")] = it.get("name") or "?"
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("type") == "open_webui:context_compaction":
                if it.get("status") == "completed":
                    row["compactions"] += 1          # a compaction between tool steps
                elif it.get("status") == "failed":
                    failures.append({"at": created, "kind": "compaction failed"})
            elif it.get("type") == "function_call" and not it.get("hidden"):
                row["tool_calls"] += 1
                t = tools[d].setdefault(it.get("name") or "?", [0, 0])
                t[0] += 1
            elif it.get("type") == "function_call_output" and it.get("call_id") in names and _tool_failed(it):
                name = names[it.get("call_id")]
                row["tool_failed"] += 1
                tools[d].setdefault(name, [0, 0])[1] += 1
                failures.append({"at": created, "kind": "tool failed", "tool": name})
        err = _json(error) if isinstance(error, str) else error
        if err:
            row["reply_errors"] += 1
            failures.append({"at": created, "kind": _error_kind(err)})
        u = _json(usage) or {}
        if u.get("incomplete"):
            row["cut_off"] += 1
            failures.append({"at": created, "kind": "reply cut off"})
        if not done and now - created > 900:
            row["unfinished"] += 1
            failures.append({"at": created, "kind": "reply never finished"})
        m = _json(meta) or {}
        a, b = m.get("response_started_at"), m.get("response_ended_at")
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b >= a:
            row["reply_s"] += b - a
            row["timed"] += 1
    for _, created in comp:
        d = datetime.datetime.fromtimestamp(created, SAST).date().isoformat()
        if d in byday:
            byday[d]["compactions"] += 1
    failures.sort(key=lambda f: f["at"], reverse=True)
    return {"days": [{**r, "chats": len(r["chats"]), "users": len(r["users"]), "reply_s": round(r["reply_s"], 1)}
                     for r in byday.values()],
            "tools": tools, "failures": failures[:30]}


def redline():
    """Everything the dashboard's Redline section shows besides the live status: engine history + Pitwall chats."""
    hist = engine_history()
    started = next((r["date"] for r in hist if r["requests"]), None)
    return {"ok": True, "engine_days": hist, "tracking_since": started, "chats": redline_chats()}


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "owui"
    fn = {"owui": owui, "host": host, "engine": engine, "redline": redline}[what]
    try:
        print(json.dumps(fn()))
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}))
