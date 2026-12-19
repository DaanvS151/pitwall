"""Collector core for the Pitwall dashboard: cached, read-only sources and the "money gates". Stdlib only.

Each source has a max age. A page load refreshes only what is older than that; nothing polls in the background.
Oracle runs as a separate job (oracle_job.py, OCI SDK) that writes a cache file; it is started when that file is stale.
Secrets: systemd credentials ($CREDENTIALS_DIRECTORY/<name>), else DASH_SECRETS/<name>.txt (dev: ../.secrets).
"""
import calendar
import concurrent.futures
import datetime
import json
import os
import pathlib
import subprocess
import sys
import threading
import time

SAST_TZ = datetime.timezone(datetime.timedelta(hours=2))   # South Africa, no daylight saving
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
STATE = pathlib.Path(os.environ.get("DASH_STATE", HERE / ".state"))
SECRETS = pathlib.Path(os.environ.get("DASH_SECRETS", HERE.parent / ".secrets"))
SHAKEDOWN = os.environ.get("DASH_SHAKEDOWN", "https://mediaserver.tailbd2723.ts.net:8765")
OCI_PYTHON = os.environ.get("DASH_OCI_PYTHON", sys.executable)
OCI_AUTH = os.environ.get("DASH_OCI_AUTH", "instance_principal")
DEV_SSH = os.environ.get("DASH_DEV_SSH")          # dev only: run the pitwall-side sources over `ssh <host>`
UA = "pitwall-dashboard/0.2"

# Limits and targets. Oracle: docs.oracle.com .../FreeTier/freetier_topic-Always_Free_Resources.htm (read 2026-12-17).
OR_MONTH_TARGET = 10.0           # owner: OpenRouter (Slipstream, and Scramble since 2026-12-19) ~$10 a month at most
EXA_MONTHLY_FREE = 10.0
EXA_PRICE = {"search_web": 0.007, "fetch_url": 0.001}     # exa.ai/docs/reference/pricing: $7/1k searches, $1/1k pages
OCI = {"egress": 10 * 10**12, "a1_ocpu": 2, "a1_mem": 12, "micro": 2, "block_gb": 200, "backups": 5, "vpu": 10,
       "obj_bytes": 10 * 10**9, "obj_requests": 50_000, "mon_retrieval_m": 1000, "mon_ingestion_m": 500}
RELAY_CAP_BPS = 50e6 / 8                                   # plex-relay's 50 Mbps cap
MIN_ELAPSED = 0.2                # projections only after 20% of the period (early projections are noise)
TTL = {"openrouter": 600, "owui": 300, "host": 30, "engine": 120, "workstation": 10, "router": 60, "images": 60,
       "redline": 60}
ROUTER = os.environ.get("DASH_ROUTER", "http://127.0.0.1:8091")   # search router (Exa first, then Keenable)
IMAGES = os.environ.get("DASH_IMAGES", "http://127.0.0.1:8092")   # image router (Muse Image 2 via OpenRouter)
KEENABLE_FREE = 100_000                                           # requests a month, worth $400 at $4 per 1,000
ORACLE_MAX_AGE = {"metrics": 3600, "inventory": 6 * 3600, "usage": 6 * 3600, "budgets": 6 * 3600}

_SECRETS = []


def secret(name):
    cred = os.environ.get("CREDENTIALS_DIRECTORY")
    for p in ([pathlib.Path(cred) / name] if cred else []) + [SECRETS / f"{name}.txt", SECRETS / name]:
        if p.is_file():
            v = p.read_text(encoding="utf-8").strip()
            if v:
                _SECRETS.append(v)
                return v
    return None


def scrub(text):
    s = str(text)
    for v in _SECRETS:
        s = s.replace(v, "***")
    return s.strip()[:300]


def http_json(url, headers=None, method="GET", timeout=15):
    req = urllib.request.Request(url, method=method, headers={**(headers or {}), "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, {"ok": False, "message": scrub(body)}


# --- cache ------------------------------------------------------------------------------------------------------------

class Cache:
    """Last good value per source + when it was fetched. On failure the old value stays, marked with the error."""

    def __init__(self):
        self.data, self.locks = {}, {}
        self.guard = threading.Lock()

    def get(self, name, fn, ttl):
        with self.guard:
            lock = self.locks.setdefault(name, threading.Lock())
        with lock:
            cur = self.data.get(name)
            if cur and cur.get("at") and time.time() - cur["at"] < ttl:
                return cur
            # A source that just failed (e.g. MEDIASERVER down) isn't retried for a minute: the page stays fast
            # and shows the last known value with the error, instead of waiting on a timeout every load.
            if cur and cur.get("error") and time.time() - cur.get("tried", 0) < max(ttl, FAIL_BACKOFF):
                return cur
            try:
                val = fn()
                ok = bool(val.get("ok", True)) if isinstance(val, dict) else True
                err = None if ok else (val or {}).get("error")
            except Exception as e:  # noqa: BLE001 - a dashboard shows the reason instead of crashing
                val, ok, err = None, False, scrub(f"{type(e).__name__}: {e}")
            if ok:
                cur = {"at": time.time(), "value": val, "error": None}
            elif cur:
                cur = {**cur, "error": err, "tried": time.time()}
            else:
                cur = {"at": None, "value": val, "error": err, "tried": time.time()}
            self.data[name] = cur
            return cur


FAIL_BACKOFF = 60
CACHE = Cache()


# --- OpenRouter -------------------------------------------------------------------------------------------------------

def openrouter():
    key = secret("openrouter-api-key")
    if not key:
        return {"ok": False, "error": "no OpenRouter key"}
    auth = {"Authorization": f"Bearer {key}"}
    st, k = http_json("https://openrouter.ai/api/v1/key", auth)
    if st != 200:
        return {"ok": False, "error": f"/key HTTP {st}"}
    k = k["data"]
    week = next((b for b in k.get("budgets") or [] if b.get("scope") == "workspace"), None)
    out = {
        "ok": True,
        "today": k.get("usage_daily"), "week": k.get("usage_weekly"), "month": k.get("usage_monthly"),
        "week_budget": {"limit": week.get("limit_usd"), "spent": week.get("spend_usd"), "left": week.get("remaining_usd"),
                        "resets_at": week.get("resets_at"), "interval": week.get("reset_interval")} if week else None,
        "key_cap": {"limit": k.get("limit"), "left": k.get("limit_remaining")},
    }
    st, c = http_json("https://openrouter.ai/api/v1/credits", auth)
    if st == 200:
        c = c["data"]
        out["credit"] = {"total": c["total_credits"], "used": c["total_usage"],
                         "left": round(c["total_credits"] - c["total_usage"], 4)}
    # Per-model spend: read-only management key (Activity). Without a filter it aggregates ALL workspaces, so always
    # pass pitwall's workspace id (from /key above). Completed UTC days only; today's split comes from Open WebUI.
    akey = secret("openrouter-activity-key")
    if akey and k.get("workspace_id"):
        st, a = http_json(f"https://openrouter.ai/api/v1/activity?workspace_id={k['workspace_id']}",
                          {"Authorization": f"Bearer {akey}"})
        if st == 200:
            now = datetime.datetime.now(datetime.timezone.utc)
            month = now.strftime("%Y-%m")
            # The budget week, as OpenRouter counts it (from Monday 00:00 UTC): the 7 days before the next reset.
            wk_start = None
            if week and week.get("resets_at"):
                try:
                    wk_start = (datetime.datetime.fromisoformat(week["resets_at"].replace("Z", "+00:00"))
                                - datetime.timedelta(days=7)).date().isoformat()
                except ValueError:
                    pass
            wk_start = wk_start or (now - datetime.timedelta(days=now.weekday())).date().isoformat()
            by, wby, through = {}, {}, None
            for r in a.get("data", []):
                d = str(r.get("date", ""))[:10]
                for bucket, keep in ((by, d[:7] == month), (wby, d >= wk_start)):
                    if keep:
                        m = bucket.setdefault(r["model"], {"requests": 0, "usd": 0.0, "tokens": 0})
                        m["requests"] += r.get("requests") or 0
                        m["usd"] = round(m["usd"] + (r.get("usage") or 0), 6)
                        m["tokens"] += (r.get("prompt_tokens") or 0) + (r.get("completion_tokens") or 0)
                if d >= wk_start and (through is None or d > through):
                    through = d
            out["by_model"] = by
            out["week_by_model"] = wby                  # completed UTC days of this budget week, per model
            out["week_start"], out["week_itemised_through"] = wk_start, through
        else:
            out["by_model_error"] = f"/activity HTTP {st}"
    return out


# --- Shakedown (wake WORKSTATION, via MEDIASERVER) --------------------------------------------------------------------

def _shakedown(path, method, timeout=15):
    tok = secret("shakedown-wake-token")
    if not tok:
        return 500, {"ok": False, "message": "wake token missing on pitwall"}
    try:
        return http_json(SHAKEDOWN + path, {"Authorization": f"Bearer {tok}"}, method=method, timeout=timeout)
    except OSError as e:
        return 502, {"ok": False, "message": f"media server not reachable ({type(e).__name__})"}


def workstation():
    st, j = _shakedown("/workstation", "GET", timeout=4)   # a status check: fail fast if MEDIASERVER is down
    if st != 200 or not j.get("ok"):
        return {"ok": False, "error": j.get("message") or f"HTTP {st}"}
    return {"ok": True, "state": j.get("state")}


def router():
    """The search router's own month counters: exact Exa spend (from Exa's per-call cost) and Keenable's balance."""
    tok = secret("search-router-token")
    if not tok:
        return {"ok": False, "error": "router token missing on pitwall"}
    try:
        st, j = http_json(ROUTER + "/stats", {"Authorization": f"Bearer {tok}"}, timeout=10)
    except OSError as e:
        return {"ok": False, "error": f"search router not reachable ({type(e).__name__})"}
    if st != 200:
        return {"ok": False, "error": f"HTTP {st}"}
    return {"ok": True, **j}


def images():
    """The image router's counters: images today / this month and their cost (Muse Image 2, $0.01 each)."""
    tok = secret("image-router-token")
    if not tok:
        return {"ok": False, "error": "image router token missing on pitwall"}
    try:
        st, j = http_json(IMAGES + "/stats", {"Authorization": f"Bearer {tok}"}, timeout=10)
    except OSError as e:
        return {"ok": False, "error": f"image router not reachable ({type(e).__name__})"}
    if st != 200:
        return {"ok": False, "error": f"HTTP {st}"}
    return {"ok": True, **j}


def wake():
    st, j = _shakedown("/wake/workstation", "POST")
    CACHE.data.pop("workstation", None)       # next state read is fresh
    return st, {"ok": bool(j.get("ok")) and st == 200, "message": j.get("message") or f"HTTP {st}"}


# --- pitwall-side sources (Open WebUI, host, local engine) --------------------------------------------------------------

def poll_engine():
    """Called every minute by server.py: while WORKSTATION is on, read Redline's engine so its per-day totals are
    tallied whether or not anyone has the page open (Strata itself only counts since its last start)."""
    ws = CACHE.get("workstation", workstation, TTL["workstation"])
    if ((ws or {}).get("value") or {}).get("state") == "On":
        CACHE.get("engine", lambda: local("engine"), 50)


def local(name):
    if DEV_SSH:
        src = (HERE / "local_sources.py").read_text(encoding="utf-8")
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", DEV_SSH, f"python3 - {name}"], input=src,
                           capture_output=True, text=True, timeout=90)
        if r.returncode:
            return {"ok": False, "error": scrub(r.stderr or r.stdout)}
        return json.loads(r.stdout)
    sys.path.insert(0, str(HERE))
    import local_sources
    return getattr(local_sources, name)()


# --- Oracle (cache file written by oracle_job.py) ---------------------------------------------------------------------

_oracle_job = {"proc": None, "started": 0}


def oracle(force=False):
    path = STATE / "oracle.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    now = time.time()
    stale = force or data is None or any(
        not data.get(p) or now - data[p].get("at", 0) > age for p, age in ORACLE_MAX_AGE.items())
    # retry a failed run at most every 15 min
    if data and data.get("errors", {}).get("_") and now - _oracle_job["started"] < 900:
        stale = False
    proc = _oracle_job["proc"]
    running = proc is not None and proc.poll() is None
    full = force and now - _oracle_job["started"] > 600      # Refresh button: everything, at most every 10 min
    if (stale or full) and not running:
        STATE.mkdir(parents=True, exist_ok=True)
        cmd = [OCI_PYTHON, str(HERE / "oracle_job.py"), "--out", str(path), "--auth", OCI_AUTH,
               "--parts", "all" if full else "auto"]
        if OCI_AUTH == "security_token":
            cmd += ["--profile", os.environ.get("DASH_OCI_PROFILE", "pitwall")]
        _oracle_job["proc"] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                               stdin=subprocess.DEVNULL)
        _oracle_job["started"] = now
        running = True
    ats = [data[p]["at"] for p in ORACLE_MAX_AGE if data and data.get(p)]
    return {"ok": data is not None and not (data.get("errors") or {}).get("_"), "data": data,
            "at": min(ats) if ats else None,
            "refreshing": running, "error": (data or {}).get("errors", {}).get("_") if data else "first run pending"}


# --- money gates ------------------------------------------------------------------------------------------------------

def _period_month(now):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    days = calendar.monthrange(now.year, now.month)[1]
    return (now - start).total_seconds() / (days * 86400)


def _state(kind, used, limit, elapsed=None):
    """flow gates: amber at >=70% used or projected >=90%; red at >=90% used or projected >100%.
    stock gates (allocations): red only when over the free limit; at 100% they are 'full' but still free."""
    if used is None or not limit:
        return "grey", None, None
    pct = 100 * used / limit
    if kind == "stock":
        return ("red" if used > limit else "green"), pct, None
    proj = 100 * used / elapsed / limit if elapsed and elapsed >= MIN_ELAPSED else None
    if pct >= 90 or (proj is not None and proj > 100):
        return "red", pct, proj
    if pct >= 70 or (proj is not None and proj >= 90):
        return "amber", pct, proj
    return "green", pct, proj


def _pace(used, limit, pace_per_day, period_end, now):
    """Projection by recent pace (not by calendar fraction): value at period end, % of limit, run-out time."""
    if used is None or not limit or pace_per_day is None or period_end is None:
        return None
    days_left = max(0.0, (period_end - now).total_seconds() / 86400)
    end_value = used + pace_per_day * days_left
    runout = None
    if pace_per_day > 0 and end_value > limit:
        runout = now + datetime.timedelta(days=max(0.0, (limit - used) / pace_per_day))
    return {"pace_per_day": pace_per_day, "end_value": end_value, "projected_pct": 100 * end_value / limit,
            "runout_at": runout.isoformat(timespec="minutes") if runout else None,
            "resets_at": period_end.isoformat(timespec="minutes")}


def _month_end(now):
    days = calendar.monthrange(now.year, now.month)[1]
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=days)


def _gate(gid, group, title, used, limit, unit, kind, text, elapsed=None, detail=None, as_of=None, stale_after=None,
          estimate=False, state=None, period="month", pace=None):
    st, pct, proj = _state(kind, used, limit, elapsed)
    if pace and used is not None and limit:   # pace-based projection replaces the calendar-fraction one
        proj = pace["projected_pct"]
        pct = 100 * used / limit
        st = "red" if pct >= 90 or proj > 100 else "amber" if pct >= 70 or proj >= 90 else "green"
    if state:
        st = state
    age = time.time() - as_of if as_of else None
    if used is not None and stale_after and (age is None or age > stale_after):
        st = "grey"
    return {"id": gid, "group": group, "title": title, "used": used, "limit": limit, "unit": unit, "kind": kind,
            "pct": None if pct is None else round(pct, 1), "projected_pct": None if proj is None else round(proj, 1),
            "full": kind == "stock" and used is not None and limit and used == limit,
            "state": st, "text": text, "detail": detail, "estimate": estimate, "period": period,
            "age_s": None if age is None else round(age),
            "pace_per_day": pace and pace["pace_per_day"], "end_value": pace and pace["end_value"],
            "runout_at": pace and pace["runout_at"], "resets_at": pace and pace["resets_at"]}


def gates(src):
    now = datetime.datetime.now(datetime.timezone.utc)
    mfrac = _period_month(now)
    g = []
    od = (src.get("oracle") or {}).get("data") or {}
    inv, met, use, bud = (od.get("inventory") or {}), (od.get("metrics") or {}), (od.get("usage") or {}), (od.get("budgets") or {})
    inv_at, met_at, use_at = inv.get("at"), met.get("at"), use.get("at")

    # 1 Outbound data (live VNIC metrics; billing figure as a cross-check)
    vn = met.get("vnic") or {}
    per_vm = ", ".join(f"{k} {v.get('out_month', 0) / 1e9:.1f} GB" for k, v in vn.items())
    billed = next((q for q in use.get("quantities") or [] if "outbound data" in q["sku"].lower()), None)
    eg_pace = None
    if vn:
        per_day = {}
        for v in vn.values():                       # out_daily = [[date, bytes], ...], today last (partial)
            for dd, b in (v.get("out_daily") or [])[-7:]:
                per_day[dd] = per_day.get(dd, 0) + (b or 0)
        if per_day:
            eg_pace = _pace(met.get("egress_month"), OCI["egress"], sum(per_day.values()) / len(per_day), _month_end(now), now)
    g.append(_gate("oci_egress", "Oracle", "Outbound data", met.get("egress_month") if met else None, OCI["egress"],
                   "bytes", "flow", "Above 10 TB a month, Oracle bills internet egress. The relay's 50 Mbps cap allows "
                   f"about {RELAY_CAP_BPS * 30 * 86400 / 1e12:.0f} TB in a month at full saturation.",
                   elapsed=mfrac, as_of=met_at, stale_after=3 * 3600, pace=eg_pace,
                   detail=f"{per_vm}" + (f" | billing so far: {billed['qty']:.1f} GB (lags up to 48 h)" if billed else "")))
    # 2 A1 compute (allocation)
    a1 = inv.get("a1")
    a1_hours = next((q["qty"] for q in use.get("quantities") or [] if q["sku"] == "Standard - A1"), None)
    g.append(_gate("oci_a1", "Oracle", "A1 compute (OCPU)", a1["ocpus"] if a1 else None, OCI["a1_ocpu"], "OCPU", "stock",
                   "Full: any new A1 instance or a bigger pitwall costs money. Allowance: 1,500 OCPU-h + 9,000 GB-h "
                   "a month (= 2 OCPU / 12 GB running all month).", as_of=inv_at, stale_after=18 * 3600,
                   detail=(f"memory {a1['mem_gb']:g} of {OCI['a1_mem']} GB" if a1 else None)
                   + (f" | {a1_hours:.0f} OCPU-h used this month" if a1 and a1_hours is not None else "") if a1 else None))
    mem_state = "red" if a1 and a1["mem_gb"] > OCI["a1_mem"] else None
    if mem_state:
        g[-1]["state"] = mem_state
    # 3 E2.1.Micro
    mi = inv.get("e2_micro")
    g.append(_gate("oci_micro", "Oracle", "E2.1.Micro instances", mi["count"] if mi else None, OCI["micro"], "VMs",
                   "stock", "A third Micro instance costs money.", as_of=inv_at, stale_after=18 * 3600))
    # 4 Block storage
    bl = inv.get("block")
    g.append(_gate("oci_block", "Oracle", "Block storage", bl["gb"] if bl else None, OCI["block_gb"], "GB", "stock",
                   "Boot + block volumes above 200 GB cost money.", as_of=inv_at, stale_after=18 * 3600,
                   detail=", ".join(f"{v['name']} {v['gb']} GB" for v in inv.get("volumes") or [])))
    # 5 Volume performance
    vols = inv.get("volumes")
    fast = [v for v in vols or [] if (v.get("vpus_per_gb") or 0) > OCI["vpu"]]
    g.append(_gate("oci_vpu", "Oracle", "Volume performance", len(fast) if vols is not None else None, len(vols or []) or 1,
                   "faster than Balanced", "stock", "Volumes above Balanced (10 VPU/GB) cost money.",
                   state=("red" if fast else None) if vols is not None else "grey", as_of=inv_at, stale_after=18 * 3600,
                   detail=", ".join(f"{v['name']} {v['vpus_per_gb']} VPU/GB" for v in vols or [])))
    # 6 Backups
    bk = inv.get("backups")
    g.append(_gate("oci_backups", "Oracle", "Volume backups", bk["count"] if bk else None, OCI["backups"], "backups",
                   "stock", "More than 5 boot/block volume backups cost money.", as_of=inv_at, stale_after=18 * 3600))
    # 7 Object Storage (PAYG account: 10 GB per tier; we count all tiers against 10 GB to stay on the safe side)
    ob = met.get("objects") if met else None
    g.append(_gate("oci_objects", "Oracle", "Object Storage", ob["stored_bytes"] if ob else None, OCI["obj_bytes"],
                   "bytes", "stock", "Above 10 GB per tier (paid account) costs money.", as_of=met_at,
                   stale_after=3 * 3600, detail=f"{ob['buckets']} bucket(s) with data" if ob else None))
    g.append(_gate("oci_obj_req", "Oracle", "Object Storage requests", ob["requests_month"] if ob else None,
                   OCI["obj_requests"], "requests", "flow", "Above 50,000 requests a month cost money.",
                   elapsed=mfrac, as_of=met_at, stale_after=3 * 3600))
    # 8 Monitoring (billing quantities; our own queries are a few hundred datapoints per refresh)
    qs = use.get("quantities") if use else None
    retr = next((q["qty"] for q in qs or [] if "monitoring" in q["sku"].lower() and "retriev" in q["sku"].lower()), 0.0)
    ingest = next((q["qty"] for q in qs or [] if "monitoring" in q["sku"].lower() and "ingest" in q["sku"].lower()), 0.0)
    g.append(_gate("oci_monitoring", "Oracle", "Monitoring datapoints", retr if qs is not None else None,
                   OCI["mon_retrieval_m"], "million retrieved", "flow",
                   "Above 1 billion retrieved or 500 million ingested datapoints a month cost money.",
                   elapsed=mfrac, as_of=use_at, stale_after=18 * 3600,
                   detail=f"ingested {ingest:g} M of 500 M (agent metrics from 2 VMs are a few million a month)"))
    # 9 Backstop: billed cost and the $1 budget
    cost = use.get("cost_month") if use else None
    bs = [b for b in bud.get("budgets") or []]
    bstate = None
    if cost is not None:
        bstate = "red" if cost > 0 or any((b.get("actual") or 0) > 0 for b in bs) else (
            "amber" if any((b.get("forecast") or 0) > 0 for b in bs) else "green")
    g.append(_gate("oci_cost", "Oracle", "Billed this month", cost, 1.0, use.get("currency") or "", "stock",
                   "Must stay 0.00: anything above means something is already billed.", state=bstate or "grey",
                   as_of=use_at, stale_after=18 * 3600,
                   detail="; ".join(f"budget {b['name']}: {b['actual']} spent, forecast {b['forecast']} of {b['amount']}"
                                    for b in bs) or None))

    # 10/11 OpenRouter: weekly workspace budget (the real cap) and the monthly target
    o = (src.get("openrouter") or {}).get("value") or {}
    o_at = (src.get("openrouter") or {}).get("at")
    wb = o.get("week_budget")
    wfrac = None
    if wb and wb.get("resets_at"):
        end = datetime.datetime.fromisoformat(wb["resets_at"].replace("Z", "+00:00"))
        wfrac = 1 - (end - now).total_seconds() / (7 * 86400)
    credit = o.get("credit")
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)          # OpenRouter's days are UTC days
    today_days = max(0.5, (now - day0).total_seconds() / 86400)

    def or_pace(spent, start):
        if spent is None:
            return None
        only_today = abs((o.get("today") or 0) - spent) < 1e-9
        span = today_days if only_today else max(0.5, (now - start).total_seconds() / 86400)
        return spent / span
    w_pace = m_pace = None
    if wb and wb.get("resets_at"):
        w_pace = _pace(wb["spent"], wb["limit"], or_pace(wb["spent"], end - datetime.timedelta(days=7)), end, now)
    if o.get("month") is not None:
        m_pace = _pace(o["month"], OR_MONTH_TARGET, or_pace(o["month"], now.replace(day=1, hour=0, minute=0, second=0,
                                                                                     microsecond=0)), _month_end(now), now)
    g.append(_gate("or_week", "OpenRouter", "Slipstream + Scramble this week", wb["spent"] if wb else None,
                   wb["limit"] if wb else None, "USD", "flow",
                   "At $2.50 OpenRouter stops Slipstream and Scramble until the reset (Monday 00:00 UTC). Credit is prepaid, "
                   "so nothing is billed beyond it.", elapsed=wfrac, as_of=o_at, stale_after=3600, period="week",
                   pace=w_pace, detail=(f"credit left ${credit['left']:.2f} of ${credit['total']:.2f}" if credit else None)))
    g.append(_gate("or_month", "OpenRouter", "Slipstream + Scramble this month", o.get("month"), OR_MONTH_TARGET, "USD", "flow",
                   "Your target: about $10 a month.", elapsed=mfrac, as_of=o_at, stale_after=3600, pace=m_pace))
    if credit:
        g.append(_gate("or_credit", "OpenRouter", "Prepaid credit", credit["used"], credit["total"], "USD", "flow",
                       "When the prepaid credit is used up, Slipstream and Scramble stop until it's topped up (no surprise bill).",
                       as_of=o_at, stale_after=3600, period="credit",
                       pace=_pace(credit["used"], credit["total"], m_pace["pace_per_day"] if m_pace else None,
                                  _month_end(now), now) if m_pace else None))
    # 12 Exa (estimate from Open WebUI's tool calls)
    ow = (src.get("owui") or {}).get("value") or {}
    ow_at = (src.get("owui") or {}).get("at")
    em = ow.get("exa_month")
    spent = sum(em[t] * EXA_PRICE[t] for t in EXA_PRICE) if em else None
    rt = (src.get("router") or {}).get("value") or {}
    rt_at = (src.get("router") or {}).get("at")
    exa_exact = rt.get("ok") and rt.get("month") == now.strftime("%Y-%m")
    est_spent = spent
    if exa_exact:
        spent = rt["exa"]["spent"]
    exa_pace = None
    daily = ow.get("daily") or []
    if spent is not None and daily:
        local_now = datetime.datetime.now(SAST_TZ)
        cost = [(d["date"], sum((d.get("exa") or {}).get(t, 0) * EXA_PRICE[t] for t in EXA_PRICE)) for d in daily]
        used_days = [day for day, c in cost if c > 0]
        if used_days:
            first = max(datetime.date.fromisoformat(used_days[0]), local_now.date() - datetime.timedelta(days=6))
            win = sum(c for day, c in cost if datetime.date.fromisoformat(day) >= first)
            start = datetime.datetime.combine(first, datetime.time(), SAST_TZ)
            span = max(0.5, (local_now - start).total_seconds() / 86400)
            if exa_exact and est_spent:          # the pace comes from Open WebUI's daily counts; scale to real cost
                win = win * spent / est_spent if est_spent else win
            exa_pace = _pace(spent, EXA_MONTHLY_FREE, win / span, _month_end(now), now)
    exa_off = (rt.get("exa") or {}).get("off_reason") if exa_exact else None
    g.append(_gate("exa_month", "Exa", "Web search this month", None if spent is None else round(spent, 3),
                   EXA_MONTHLY_FREE, "USD", "flow",
                   "At $9.90 the search router switches to Keenable for the rest of the month, so the $10 free "
                   "credit is never exceeded." + (f" Exa is off now: {exa_off}." if exa_off else ""),
                   elapsed=mfrac, as_of=rt_at if exa_exact else ow_at, stale_after=3600, estimate=not exa_exact,
                   pace=exa_pace, state="amber" if exa_off else None,
                   detail=f"{em['search_web']} searches x $0.007 + {em['fetch_url']} pages x $0.001" if em else None))
    # 13 Keenable: Keenable's own balance (unused free allowance + prepaid) -> requests used this month
    kb = (rt.get("keenable") or {}).get("balance_available_usd") if rt.get("ok") else None
    k_used = None if kb is None else max(0, round((400.0 - kb) / 0.004))
    g.append(_gate("keenable_month", "Keenable", "Search fallback this month", k_used, KEENABLE_FREE, "requests", "flow",
                   "When the 100,000 free requests are used up, Keenable answers 'insufficient credits' (no bill) and "
                   "web search stops until the 1st, unless Exa still has credit.",
                   elapsed=mfrac, as_of=rt_at, stale_after=3600,
                   detail=(f"via the router this month: {rt['keenable']['searches']} searches, {rt['keenable']['pages']} "
                           f"pages; Exa fallbacks: {rt.get('fallbacks', 0)}") if rt.get("ok") else None))
    return g


# --- summary ----------------------------------------------------------------------------------------------------------

def summary(sources=("openrouter", "owui", "host", "engine", "workstation", "oracle", "router", "images", "redline")):
    fns = {"openrouter": openrouter, "owui": lambda: local("owui"), "host": lambda: local("host"),
           "workstation": workstation, "router": router, "images": images, "redline": lambda: local("redline")}
    res = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {n: ex.submit(CACHE.get, n, fns[n], TTL[n]) for n in fns if n in sources}
        for n, f in futs.items():
            res[n] = f.result()
    if "engine" in sources:   # only ask the engine when WORKSTATION is on; otherwise keep the last known numbers
        ws_on = ((res.get("workstation") or {}).get("value") or {}).get("state") == "On"
        res["engine"] = CACHE.get("engine", lambda: local("engine"), TTL["engine"]) if ws_on else \
            {**CACHE.data.get("engine", {"at": None, "value": None}), "error": "WORKSTATION is off"}
    if "oracle" in sources:
        res["oracle"] = oracle()
    out = {"generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
           "gates": gates(res)}
    out["sources"] = {n: {"at": v.get("at"), "error": v.get("error"), **({"refreshing": v["refreshing"]}
                      if "refreshing" in v else {})} for n, v in res.items()}
    od = (res.get("oracle") or {}).get("data") or {}
    out["usage"] = {
        "openrouter": (res.get("openrouter") or {}).get("value"),
        "owui": (res.get("owui") or {}).get("value"),
        "host": (res.get("host") or {}).get("value"),
        "engine": (res.get("engine") or {}).get("value"),
        "workstation": (res.get("workstation") or {}).get("value"),
        "router": (res.get("router") or {}).get("value"),
        "images": (res.get("images") or {}).get("value"),
        "redline": (res.get("redline") or {}).get("value"),
        "oracle": {"instances": (od.get("inventory") or {}).get("instances"),
                   "vm": (od.get("metrics") or {}).get("vm"),
                   "vnic": (od.get("metrics") or {}).get("vnic"),
                   "quantities": (od.get("usage") or {}).get("quantities"),
                   "metric_errors": (od.get("metrics") or {}).get("errors"),
                   "errors": od.get("errors")},
    }
    for inst in out["usage"]["oracle"]["instances"] or []:   # OCIDs are not secrets, but the page doesn't need them
        inst.pop("vnics", None)
    return out
