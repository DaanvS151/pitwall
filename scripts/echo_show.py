"""Print what the echo debug model captured (run on pitwall): python3 echo_show.py [/tmp/echo-out/requests.jsonl]

Shows messages, then one row per tool: approx tokens (JSON chars / 4), name, first line of its description.
"""
import json
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "/tmp/echo-out/requests.jsonl"
reqs = [json.loads(line) for line in open(path)]
print(f"{len(reqs)} request(s) captured")
for n, r in enumerate(reqs, 1):
    b = r["body"]
    print(f"\n===== request {n}: {r['path']}  keys={sorted(b)}")
    for m in b.get("messages", []):
        c = m.get("content")
        c = c if isinstance(c, str) else json.dumps(c)
        print(f"--- {m['role']} ({len(c)} chars): {c[:300]}")
    tools = b.get("tools") or []
    total = sum(len(json.dumps(t)) for t in tools) // 4
    print(f"--- tools offered: {len(tools)}, ~{total} tokens total")
    for t in tools:
        f = t.get("function", {})
        desc = (f.get("description") or "").strip().splitlines()[0] if f.get("description") else ""
        print(f"{len(json.dumps(t)) // 4:5d}  {f.get('name')}: {desc[:150]}")
    print("other params:", {k: v for k, v in b.items() if k not in ("messages", "tools")})
