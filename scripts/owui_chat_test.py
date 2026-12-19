"""Send a test chat through Pitwall's Open WebUI API and report answer, serving model, reasoning and cost.

Usage: python -I scripts/owui_chat_test.py <model_id> [effort_option]
Omitting effort_option uses the model's default control setting.
"""
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEY = (ROOT / ".secrets" / "openwebui-api-key.txt").read_text().strip()
QUESTION = "Three friends split a bill. Ann pays twice what Ben pays, and Cat pays 15 more than Ben. The total is 215. How much does Cat pay? Answer with the number only."

model = sys.argv[1]
body = {"model": model, "stream": False, "messages": [{"role": "user", "content": QUESTION}]}
if len(sys.argv) > 2:
    body["params"] = {"model_controls": {model: {"effort": sys.argv[2]}}}
req = urllib.request.Request("https://pitwall.tailbd2723.ts.net/api/chat/completions", data=json.dumps(body).encode(),
                             headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
t = time.time()
try:
    d = json.load(urllib.request.urlopen(req, timeout=600))
except urllib.error.HTTPError as e:
    sys.exit(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}")
m, u = d["choices"][0]["message"], d.get("usage") or {}
reasoning = m.get("reasoning_content") or m.get("reasoning") or ""
details = u.get("completion_tokens_details") or {}
print(f"model={d.get('model')} effort={sys.argv[2] if len(sys.argv) > 2 else 'default'} "
      f"answer={str(m.get('content')).strip()[:40]!r} reasoning_tokens={details.get('reasoning_tokens')} "
      f"reasoning_chars={len(reasoning)} completion_tokens={u.get('completion_tokens')} "
      f"cost={u.get('cost')} time={time.time() - t:.1f}s")
