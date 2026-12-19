"""Compare reasoning effort settings against an OpenAI-compatible endpoint (run on pitwall).

Usage: python3 effort_test.py <base_url> <env_var_with_key> <model> [variant ...]
Variants: low, medium, high, off (enable_thinking=false), or/ low|medium|high via OpenRouter `reasoning`.
Reads the key from /srv/pitwall/.env. Override the question with env var Q.
"""
import json
import os
import sys
import time
import urllib.request

QUESTION = os.environ.get("Q") or "A train leaves at 09:40 and arrives at 13:05. How many minutes is the trip? Answer with the number only."
VARIANTS = {
    "low": {"reasoning_effort": "low"},
    "medium": {"reasoning_effort": "medium"},
    "high": {"reasoning_effort": "high"},
    "off": {"chat_template_kwargs": {"enable_thinking": False}},
    "effort-off": {"reasoning_effort": "off"},
    "xhigh": {"reasoning_effort": "xhigh"},
    "or-low": {"reasoning": {"effort": "low"}},
    "or-high": {"reasoning": {"effort": "high"}},
    "or-none": {"reasoning": {"effort": "none"}},
}


def env_value(name):
    for line in open("/srv/pitwall/.env"):
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    raise SystemExit(f"{name} not in .env")


base, key_name, model, *names = sys.argv[1:]
key = env_value(key_name)
for name in names or ["low", "high", "off"]:
    body = {"model": model, "messages": [{"role": "user", "content": QUESTION}], "max_tokens": 4000}
    body.update(VARIANTS[name])
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    t = time.time()
    try:
        d = json.load(urllib.request.urlopen(req, timeout=300))
    except urllib.error.HTTPError as e:
        print(f"{name:8} HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
        continue
    m, u = d["choices"][0]["message"], d.get("usage", {})
    rc = m.get("reasoning_content") or m.get("reasoning") or ""
    rt = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
    print(f"{name:8} answer={str(m.get('content')).strip()!r:8} reasoning_chars={len(rc):5} "
          f"reasoning_tokens={rt} completion_tokens={u.get('completion_tokens')} time={time.time() - t:.1f}s")
