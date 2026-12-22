"""Pitwall dashboard server: one small stdlib process on pitwall, behind Tailscale Serve (tailnet only).

    GET  /                 dashboard (money gates + usage)
    GET  /wake             one-button page to wake WORKSTATION (for the phone home screen)
    GET  /api/summary      everything, cached per source (?refresh=oracle forces the Oracle job)
                           (a background thread reads Redline's engine every minute so its daily totals stay complete)
    GET  /api/workstation  {"state": "On"|"Off"} via Shakedown on MEDIASERVER
    GET  /api/alerts       what is down, what is quiet, what reached the phone (alerts.py)
    POST /api/alerts       ask pitwall-health to be quiet about a machine, or to watch it again
    POST /api/wake         wake WORKSTATION via Shakedown -> host-metrics (Wake-on-LAN from MEDIASERVER)
    GET  /healthz

Binds 127.0.0.1 only (DASH_BIND). Tokens stay here; the browser never sees one.
"""
import http.server
import json
import os
import pathlib
import socketserver
import sys
import threading
import time
import urllib.parse

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alerts  # noqa: E402
import sources  # noqa: E402

STATIC = HERE / "static"
BIND = os.environ.get("DASH_BIND", "127.0.0.1:8090")
ORIGINS = {o.strip() for o in os.environ.get(
    "DASH_ORIGINS", "https://pitwall.tailbd2723.ts.net:8443,http://127.0.0.1:8090,http://localhost:8090").split(",") if o.strip()}
WAKE_GAP_S = 60
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".png": "image/png", ".webmanifest": "application/manifest+json", ".svg": "image/svg+xml", ".ico": "image/x-icon"}
PAGES = {"/": "index.html", "/wake": "wake.html"}
_wake = {"at": 0.0, "lock": threading.Lock()}


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "pitwall-dash"
    sys_version = ""

    def log_message(self, fmt, *args):   # quiet: only errors and wake presses are logged
        pass

    def _send(self, code, body, ctype="application/json", cache="no-store"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _user(self):
        return self.headers.get("Tailscale-User-Login") or "unknown"

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        try:
            if path == "/healthz":
                return self._send(200, {"ok": True})
            if path == "/api/summary":
                q = urllib.parse.parse_qs(url.query)
                if "oracle" in q.get("refresh", []):
                    sources.oracle(force=True)
                return self._send(200, {**sources.summary(), "alerts": alerts.view()})
            if path == "/api/alerts":
                return self._send(200, {"alerts": alerts.view()})
            if path == "/api/workstation":
                c = sources.CACHE.get("workstation", sources.workstation, sources.TTL["workstation"])
                v = c.get("value") or {}
                return self._send(200 if not c.get("error") else 502,
                                  {"ok": not c.get("error"), "state": v.get("state"), "error": c.get("error")})
            name = PAGES.get(path) or (path[len("/static/"):] if path.startswith("/static/") else None)
            if name and "/" not in name and not name.startswith("."):
                f = STATIC / name
                if f.is_file():
                    cache = "no-cache" if f.suffix in (".html", ".js", ".css", ".webmanifest") else "max-age=86400"
                    return self._send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"), cache)
            return self._send(404, {"ok": False, "error": "not found"})
        except Exception as e:  # noqa: BLE001
            log("ERROR", path, sources.scrub(f"{type(e).__name__}: {e}"))
            return self._send(500, {"ok": False, "error": "internal error"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/api/wake", "/api/alerts"):
            return self._send(404, {"ok": False, "error": "not found"})
        # Same-origin page only: a custom header forces a CORS preflight that we never answer, plus an Origin allowlist.
        origin = self.headers.get("Origin")
        if self.headers.get("X-Pitwall-Wake") != "1" or (origin and origin not in ORIGINS) \
                or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
            log(f"{path} refused (bad origin/header)", self._user(), origin)
            return self._send(403, {"ok": False, "message": "Not allowed."})
        if path == "/api/alerts":
            size = self.headers.get("Content-Length") or ""
            if not size.isdigit() or int(size) > 1000:
                return self._send(400, {"ok": False, "message": "That request didn't make sense."})
            try:
                raw = self.rfile.read(int(size))
                code, res = alerts.ask(raw)
            except OSError as e:
                code, res = 500, {"ok": False, "message": "Couldn't save that. Nothing has changed."}
                log("ERROR", path, type(e).__name__)
            log("ALERTS", self._user(), code, raw.decode("utf-8", "replace")[:120] if code == 200 else "")
            return self._send(code, res)
        with _wake["lock"]:
            gap = time.time() - _wake["at"]
            if gap < WAKE_GAP_S:
                return self._send(429, {"ok": False, "message": "Already asked a moment ago. Give it a minute."})
            _wake["at"] = time.time()
        code, res = sources.wake()
        log("WAKE", self._user(), code, res.get("message"))
        if code == 429:
            res["message"] = "Already asked a moment ago. Give it a minute."
        return self._send(200 if res["ok"] else (429 if code == 429 else 502), res)

    def do_OPTIONS(self):
        self._send(403, {"ok": False})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def poller():
    """Background: Redline's engine numbers every minute (sources.poll_engine)."""
    while True:
        try:
            sources.poll_engine()
        except Exception as e:  # noqa: BLE001 - keep polling
            log("engine poll:", sources.scrub(f"{type(e).__name__}: {e}"))
        time.sleep(60)


def main():
    host, port = BIND.rsplit(":", 1)
    threading.Thread(target=poller, name="engine-poller", daemon=True).start()
    srv = Server((host, int(port)), Handler)
    log(f"pitwall-dash listening on http://{host}:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
