"""Pitwall search router: Open WebUI's "external" web search + web loader, backed by Exa first, Keenable second.

    POST /search  {"query", "count"}  -> [{"link", "title", "snippet"}]        (Open WebUI external search)
    POST /fetch   {"urls": [...]}     -> [{"page_content", "metadata"}]         (Open WebUI external web loader)
    GET  /stats                       -> this month's counts and spend, for the Pitwall dashboard
    GET  /healthz

Order (owner, 2026-12-17): Exa's free $10/month first (slightly better on technical queries, returns page text),
then Keenable (100,000 free requests/month). Exa is skipped for the rest of the UTC month once it reports no
credit, or once this router's own Exa spend reaches EXA_BUDGET (it never drifts into paid Exa). Any Exa error or
timeout falls through to Keenable for that request. Queries are never logged: only counts and costs.
Standard library only. Secrets come from files (Docker secrets).
"""
import datetime
import http.server
import json
import os
import pathlib
import socketserver
import threading
import time
import urllib.error
import urllib.request

PORT = int(os.environ.get("PORT", "8091"))
STATE = pathlib.Path(os.environ.get("STATE_FILE", "/data/state.json"))
EXA_BUDGET = float(os.environ.get("EXA_BUDGET", "9.90"))          # USD per UTC month, under the $10 free credit
SNIPPET_CHARS = int(os.environ.get("SNIPPET_CHARS", "2000"))      # same as Open WebUI's EXA_MAX_CONTENT_LENGTH
PAGE_CHARS = int(os.environ.get("PAGE_CHARS", "15000"))           # same as WEB_FETCH_MAX_CONTENT_LENGTH
TIMEOUT = 20


def secret(name):
    for p in (pathlib.Path("/run/secrets") / name, pathlib.Path(os.environ.get("SECRETS_DIR", "/run/secrets")) / name):
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    raise RuntimeError(f"missing secret {name}")


TOKEN, EXA_KEY, KEEN_KEY = secret("router_token"), secret("exa_api_key"), secret("keenable_api_key")
_lock = threading.Lock()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# ---- state: this UTC month's counters (persisted) ------------------------------------------------------------
def _month():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")


def _blank():
    return {"month": _month(), "exa": {"searches": 0, "pages": 0, "spent": 0.0, "errors": 0, "off_reason": None},
            "keenable": {"searches": 0, "pages": 0, "errors": 0}, "fallbacks": 0, "last_fallback": None,
            "last_error": None}


def load_state():
    try:
        s = json.loads(STATE.read_text(encoding="utf-8"))
        return s if s.get("month") == _month() else _blank()
    except (OSError, ValueError):
        return _blank()


state = load_state()


def save():
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(STATE)
    except OSError as e:
        log("state not saved:", e)


def roll():
    global state
    if state.get("month") != _month():
        state = _blank()


# ---- HTTP to the providers -----------------------------------------------------------------------------------
class ProviderError(Exception):
    def __init__(self, status, text):
        super().__init__(f"HTTP {status}: {text[:160]}")
        self.status, self.text = status, text


def post(url, headers, body):
    req = urllib.request.Request(url, method="POST", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "pitwall-search-router",
                                          **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise ProviderError(e.code, e.read().decode(errors="replace")) from None


def get(url, headers):
    req = urllib.request.Request(url, headers={"User-Agent": "pitwall-search-router", **headers})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read() or b"null")


def exa_usable():
    e = state["exa"]
    if e["off_reason"]:
        return False
    if e["spent"] >= EXA_BUDGET:
        e["off_reason"] = f"monthly budget ${EXA_BUDGET:.2f} reached"
        save()
        return False
    return True


def exa_failed(err):
    e = state["exa"]
    e["errors"] += 1
    state["last_error"] = {"provider": "exa", "at": int(time.time()), "error": str(err)[:200]}
    text = getattr(err, "text", "").lower()
    if getattr(err, "status", None) in (401, 402, 403) or "credit" in text or "balance" in text or "quota" in text:
        e["off_reason"] = f"Exa refused (HTTP {getattr(err, 'status', '?')}); using Keenable until next month"
        log("Exa switched off for the month:", e["off_reason"])


def exa_search(q, n):
    d = post("https://api.exa.ai/search", {"x-api-key": EXA_KEY},
             {"query": q, "numResults": n, "type": "auto", "contents": {"text": {"maxCharacters": SNIPPET_CHARS}}})
    state["exa"]["searches"] += 1
    state["exa"]["spent"] = round(state["exa"]["spent"] + float((d.get("costDollars") or {}).get("total") or 0.007), 4)
    return [{"link": r.get("url"), "title": r.get("title") or r.get("url"), "snippet": (r.get("text") or "")[:SNIPPET_CHARS]}
            for r in d.get("results") or []]


def keen_search(q, n):
    d = post("https://api.keenable.ai/v1/search", {"X-API-Key": KEEN_KEY},
             {"query": q, "max_results": max(1, min(50, n)), "snippet_max_length": max(180, min(10000, SNIPPET_CHARS))})
    state["keenable"]["searches"] += 1
    return [{"link": r.get("url"), "title": r.get("title") or r.get("url"), "snippet": r.get("snippet") or ""}
            for r in d.get("results") or []]


def exa_fetch(urls):
    d = post("https://api.exa.ai/contents", {"x-api-key": EXA_KEY}, {"urls": urls, "text": {"maxCharacters": PAGE_CHARS}})
    got = {r.get("url"): r for r in d.get("results") or []}
    state["exa"]["pages"] += len(got)
    state["exa"]["spent"] = round(state["exa"]["spent"] + float((d.get("costDollars") or {}).get("total") or 0.001 * len(got)), 4)
    out, missing = [], []
    for u in urls:
        r = got.get(u) or next((v for k, v in got.items() if k and k.rstrip("/") == u.rstrip("/")), None)
        if r and r.get("text"):
            out.append({"page_content": r["text"][:PAGE_CHARS], "metadata": {"source": u, "title": r.get("title") or ""}})
        else:
            missing.append(u)
    return out, missing


def keen_fetch(urls):
    d = post("https://api.keenable.ai/v1/fetch", {"X-API-Key": KEEN_KEY}, {"urls": urls[:20], "content": {"max_chars": PAGE_CHARS}})
    out = []
    for r in d.get("results") or []:
        if r.get("status") == "ok" and r.get("content"):
            state["keenable"]["pages"] += 1
            out.append({"page_content": r["content"][:PAGE_CHARS], "metadata": {"source": r.get("url"), "title": r.get("title") or ""}})
    return out


def search(q, n):
    n = max(1, min(20, int(n or 5)))
    with _lock:
        roll()
        use_exa = exa_usable()
    if use_exa:
        try:
            res = exa_search(q, n)
            with _lock:
                save()
            if res:
                return res, "exa"
        except Exception as e:  # noqa: BLE001 - any Exa failure falls through to Keenable
            with _lock:
                exa_failed(e)
                save()
    res = keen_search(q, n)
    with _lock:
        if use_exa:
            state["fallbacks"] += 1
            state["last_fallback"] = int(time.time())
        save()
    return res, "keenable"


def fetch(urls):
    urls = [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))][:20]
    if not urls:
        return [], "none"
    with _lock:
        roll()
        use_exa = exa_usable()
    out, missing, used = [], urls, "keenable"
    if use_exa:
        try:
            out, missing = exa_fetch(urls)
            used = "exa"
        except Exception as e:  # noqa: BLE001
            with _lock:
                exa_failed(e)
    if missing:
        try:
            out += keen_fetch(missing)
            used = used + "+keenable" if used == "exa" else "keenable"
        except Exception as e:  # noqa: BLE001
            with _lock:
                state["keenable"]["errors"] += 1
                state["last_error"] = {"provider": "keenable", "at": int(time.time()), "error": str(e)[:200]}
    with _lock:
        save()
    return out, used


_keen_bal = {"at": 0, "value": None}


def keen_balance():
    """Keenable's own figure: unused free allowance + prepaid balance (USD). Cached 10 minutes."""
    if time.time() - _keen_bal["at"] > 600:
        try:
            acct = (get("https://api.keenable.ai/v1/billing", {"X-API-Key": KEEN_KEY}) or {}).get("account") or {}
            _keen_bal["value"] = float(((acct.get("balance") or {}).get("available") or {}).get("amount_decimal") or 0)
        except Exception as e:  # noqa: BLE001
            log("keenable balance failed:", type(e).__name__)
        _keen_bal["at"] = time.time()
    return _keen_bal["value"]


# ---- HTTP server -----------------------------------------------------------------------------------------------
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "pitwall-search-router"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        import hmac
        return hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {TOKEN}")

    def do_GET(self):
        if self.path == "/healthz":
            return self._send(200, {"ok": True})
        if not self._authed():
            return self._send(401, {"error": "unauthorized"})
        if self.path == "/stats":
            with _lock:
                roll()
                s = json.loads(json.dumps(state))
            s["exa"]["budget"] = EXA_BUDGET
            s["keenable"]["balance_available_usd"] = keen_balance()
            return self._send(200, s)
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._authed():
            return self._send(401, {"error": "unauthorized"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        t = time.time()
        try:
            if self.path == "/search":
                res, used = search(str(body.get("query") or ""), body.get("count") or 5)
            elif self.path == "/fetch":
                res, used = fetch(body.get("urls") or [])
            else:
                return self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001 - both providers failed: Open WebUI treats [] as "no results"
            with _lock:
                state["keenable"]["errors"] += 1
                state["last_error"] = {"provider": "keenable", "at": int(time.time()), "error": str(e)[:200]}
                save()
            log(self.path, "FAILED", type(e).__name__, str(e)[:120])
            return self._send(200, [])
        log(self.path, used, f"{len(res)} result(s)", f"{time.time() - t:.1f}s")
        return self._send(200, res)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    log(f"search router on :{PORT} (Exa first up to ${EXA_BUDGET:.2f}/month, then Keenable)")
    Server(("0.0.0.0", PORT), Handler).serve_forever()
