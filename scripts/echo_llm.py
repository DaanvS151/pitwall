"""Debug helper: a fake OpenAI-compatible model ("echo") that records every request Open WebUI sends.

Run next to Open WebUI on pitwall (same compose network), add http://pitwall-echo:9999/v1 as a temporary
connection, chat with model "echo", then read /out/requests.jsonl. Remove the connection afterwards
(re-running scripts/owui_config.py does that).
"""
import http.server
import json
import time

LOG = "/out/requests.jsonl"
REPLY = "echo: request captured"


class Handler(http.server.BaseHTTPRequestHandler):
    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list", "data": [{"id": "echo", "object": "model", "owned_by": "pitwall"}]})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        with open(LOG, "a") as f:
            f.write(json.dumps({"time": time.time(), "path": self.path, "body": body}) + "\n")
        now = int(time.time())
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in (({"role": "assistant", "content": REPLY}, None), ({}, "stop")):
                chunk = {"id": "echo", "object": "chat.completion.chunk", "created": now, "model": "echo",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self._json(200, {"id": "echo", "object": "chat.completion", "created": now, "model": "echo",
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": REPLY}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", 9999), Handler).serve_forever()
