"""Pitwall image router: Open WebUI's built-in image engine (OpenAI flavour) -> OpenRouter's Images API.

Open WebUI's "openai" image connection calls  POST <url>/images/generations  (JSON) and  POST <url>/images/edits
(multipart: image / image[] files, optional mask). OpenRouter serves image-only models such as Muse Image 2 only
at  POST /api/v1/images  (prompt, n, aspect_ratio, output_format, input_references). This translates between the
two, so image generation and editing work in normal chat without an extra model in the picker.

Endpoints (all but /healthz need  Authorization: Bearer <router token>):
  GET  /models               the allowed image models (OpenAI list format)
  POST /images/generations   -> OpenRouter, returns {"data": [{"b64_json": ...}]}
  POST /images/edits         -> OpenRouter with the uploaded image(s) as input_references
  GET  /stats                today's and this month's images and cost (for the dashboard)
  GET  /healthz
Safety: a per-request cap; the OpenRouter workspace's weekly budget is the spending limit. An optional daily cap
(DAILY_IMAGE_LIMIT, 0 = off) is off since 2026-12-18 (user's choice).
Never logs prompts or images. Stdlib only.
"""
import base64
import datetime
import email.parser
import email.policy
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8092"))
DEFAULT_MODEL = os.environ.get("IMAGE_MODEL", "meta/muse-image-2")
ALLOWED = [m.strip() for m in os.environ.get("ALLOWED_MODELS", DEFAULT_MODEL).split(",") if m.strip()]
DAILY_LIMIT = int(os.environ.get("DAILY_IMAGE_LIMIT", "0"))   # 0 = no daily cap (user, 2026-12-18): the weekly budget rules
MAX_N = int(os.environ.get("MAX_N", "4"))
OPENROUTER = os.environ.get("OPENROUTER_IMAGES_URL", "https://openrouter.ai/api/v1/images")
STATE_FILE = os.environ.get("STATE_FILE", "/data/state.json")
MAX_BODY = 40 * 1024 * 1024
# Muse Image 2's aspect ratios (OpenRouter /api/v1/images/models/meta/muse-image-2/endpoints)
RATIOS = ["1:1", "1:2", "1:3", "1:4", "1:8", "2:1", "2:3", "3:1", "2.35:1", "3:2", "3:4", "4:1", "4:3", "4:5", "5:2",
          "5:4", "5:7", "7:5", "8:1", "9:16", "16:9", "9:19.5", "19.5:9", "9:20", "20:9", "9:21", "21:9"]


def secret(name):
    with open(f"/run/secrets/{name}", encoding="utf-8") as f:
        return f.read().strip()


TOKEN = secret("image_router_token")
OR_KEY = secret("openrouter_api_key")
lock = threading.Lock()


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    d, m = today(), today()[:7]
    if s.get("day") != d:
        s.update(day=d, day_images=0)
    if s.get("month") != m:
        s.update(month=m, month_images=0, month_cost=0.0, month_errors=0)
    return s


def save_state(s):
    """Best effort: counters must never stop an image from being returned."""
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        print(f"state not saved: {e}", flush=True)


def ratio_for(size):
    """'1792x1024' -> the closest supported ratio ('16:9'); anything else -> '1:1'."""
    try:
        w, h = (int(x) for x in str(size).lower().split("x"))
        target = math.log(w / h)
    except (ValueError, ZeroDivisionError):
        return "1:1"

    def val(r):
        a, b = (float(x) for x in r.split(":"))
        return math.log(a / b)
    return min(RATIOS, key=lambda r: abs(val(r) - target))


class Upstream(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def call_openrouter(model, prompt, n, ratio, refs=None):
    body = {"model": model, "prompt": prompt, "n": n, "aspect_ratio": ratio, "output_format": "png"}
    if refs:
        body["input_references"] = [{"type": "image_url", "image_url": {"url": u}} for u in refs]
    req = urllib.request.Request(OPENROUTER, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {OR_KEY}", "Content-Type": "application/json", "X-Title": "Pitwall"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()[:2000].decode("utf-8", "replace")
        try:
            msg = json.loads(raw)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = raw
        raise Upstream(e.code, f"OpenRouter: {msg}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise Upstream(502, f"OpenRouter not reachable: {e}") from None


def fetch_url_as_b64(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return base64.b64encode(r.read()).decode()


def generate(model, prompt, n, size, refs=None):
    if not prompt or not str(prompt).strip():
        raise Upstream(400, "A prompt is required.")
    model = model if model in ALLOWED else DEFAULT_MODEL
    n = max(1, min(int(n or 1), MAX_N))
    with lock:
        s = load_state()
        if DAILY_LIMIT and s["day_images"] + n > DAILY_LIMIT:
            raise Upstream(429, f"Daily image limit reached ({DAILY_LIMIT} a day). It resets at 02:00 (midnight UTC).")
    res = call_openrouter(model, str(prompt), n, ratio_for(size), refs)
    data = []
    for item in res.get("data") or []:
        b64 = item.get("b64_json") or (fetch_url_as_b64(item["url"]) if item.get("url") else None)
        if b64:
            data.append({"b64_json": b64})
    cost = float((res.get("usage") or {}).get("cost") or 0)
    with lock:
        s = load_state()
        s["day_images"] += len(data)
        s["month_images"] += len(data)
        s["month_cost"] = round(s["month_cost"] + cost, 6)
        save_state(s)
    if not data:
        raise Upstream(502, "OpenRouter returned no image.")
    return {"created": int(time.time()), "data": data}


def parse_multipart(content_type, body):
    """Fields and files of a multipart/form-data body (stdlib email parser; cgi is gone in 3.13)."""
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    fields, files = {}, []
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if part.get_filename() is not None or name in ("image", "image[]", "mask"):
            files.append((name, part.get_content_type(), part.get_payload(decode=True) or b""))
        elif name:
            fields[name] = part.get_payload(decode=True).decode("utf-8", "replace")
    return fields, files


class Handler(BaseHTTPRequestHandler):
    server_version = "pitwall-image-router"

    def log_message(self, fmt, *args):   # method, path and status only; never bodies
        print(f"{self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}", flush=True)

    def reply(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, message):
        self.reply(status, {"error": {"message": message, "type": "image_router_error"}})

    def authed(self):
        if self.headers.get("Authorization", "") == f"Bearer {TOKEN}":
            return True
        self.error(401, "unauthorised")
        return False

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise Upstream(413, "Request too large.")
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path == "/healthz":
            return self.reply(200, {"ok": True})
        if not self.authed():
            return
        if path in ("/models", "/v1/models"):
            return self.reply(200, {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "openrouter"}
                                                              for m in ALLOWED]})
        if path == "/stats":
            with lock:
                s = load_state()
            return self.reply(200, {"ok": True, **s, "daily_limit": DAILY_LIMIT, "models": ALLOWED})
        self.error(404, "not found")

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        if not self.authed():
            return
        try:
            if path in ("/images/generations", "/v1/images/generations"):
                req = json.loads(self.body() or b"{}")
                return self.reply(200, generate(req.get("model"), req.get("prompt"), req.get("n"), req.get("size")))
            if path in ("/images/edits", "/v1/images/edits"):
                ctype = self.headers.get("Content-Type", "")
                if "multipart/form-data" not in ctype:
                    raise Upstream(400, "Edits must be multipart/form-data.")
                fields, files = parse_multipart(ctype, self.body())
                refs = [f"data:{ct};base64,{base64.b64encode(data).decode()}"
                        for name, ct, data in files if name in ("image", "image[]") and data][:10]
                if not refs:
                    raise Upstream(400, "No image to edit.")
                return self.reply(200, generate(fields.get("model"), fields.get("prompt"), fields.get("n"),
                                                fields.get("size"), refs))
            self.error(404, "not found")
        except Upstream as e:
            with lock:
                s = load_state()
                s["month_errors"] = s.get("month_errors", 0) + 1
                s["last_error"] = e.message[:300]
                save_state(s)
            self.error(e.status, e.message)
        except (ValueError, KeyError) as e:
            self.error(400, f"Bad request: {type(e).__name__}")


if __name__ == "__main__":
    print(f"image router on :{PORT} -> {OPENROUTER} ({', '.join(ALLOWED)}), {DAILY_LIMIT}/day", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
