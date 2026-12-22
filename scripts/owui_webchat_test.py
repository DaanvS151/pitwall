"""Chat with a Pitwall model the way the web UI does (saved chat -> built-in tools attached) and report the result.

Usage: python -I scripts/owui_webchat_test.py <model_id> "<prompt>" ["<follow-up>" ...] [--effort X] [--search] [--image]
       [--machine ID] [--tools ID,ID] [--keep]
--search / --image turn on web search / image generation (the web UI does this via the model's default features).
--machine ID attaches a machine (the web UI sends the model's default machine, e.g. "workspace").
Prints reply, tools called, status lines, tool/system context sizes and cost. Deletes the chat unless --keep.
"""
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = "https://pitwall.tailbd2723.ts.net"
KEY = (ROOT / ".secrets" / "openwebui-api-key.txt").read_text().strip()


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]


args = [a for a in sys.argv[1:] if not a.startswith("--")]
keep = "--keep" in sys.argv
features = {"web_search": True} if "--search" in sys.argv else {}
if "--image" in sys.argv:
    features["image_generation"] = True
machine = sys.argv[sys.argv.index("--machine") + 1] if "--machine" in sys.argv else None
if machine:
    args.remove(machine)
effort = sys.argv[sys.argv.index("--effort") + 1] if "--effort" in sys.argv else None
if effort:
    args.remove(effort)
tools = sys.argv[sys.argv.index("--tools") + 1].split(",") if "--tools" in sys.argv else None
if tools:
    args.remove(",".join(tools))
model, prompts = args[0], args[1:]

messages, history, parent, chat_id = [], {}, None, None
for prompt in prompts:
    uid, aid, now = str(uuid.uuid4()), str(uuid.uuid4()), int(time.time())
    history[uid] = {"id": uid, "parentId": parent, "childrenIds": [aid], "role": "user", "content": prompt,
                    "timestamp": now, "models": [model]}
    history[aid] = {"id": aid, "parentId": uid, "childrenIds": [], "role": "assistant", "content": "", "model": model,
                    "timestamp": now}
    if parent:
        history[parent]["childrenIds"] = [uid]
    messages.append({"role": "user", "content": prompt})
    chat = {"title": "pitwall test (auto-delete)", "models": [model], "history": {"messages": history, "currentId": aid}}
    if chat_id is None:
        status, res = call("POST", "/api/v1/chats/new", {"chat": chat})
        chat_id = res["id"]
    else:
        call("POST", f"/api/v1/chats/{chat_id}", {"chat": chat})
    body = {"model": model, "stream": True, "chat_id": chat_id, "id": aid, "session_id": "pitwall-test",
            "messages": messages, "features": features, "params": {}}
    if effort:
        body["params"] = {"model_controls": {model: {"effort": effort}}}
    if tools:  # what the web UI sends for the chat's selected tools (a model's toolIds are preselected)
        body["tool_ids"] = tools
    if machine:  # what the web UI sends for the chat's machine
        body["machine_id"] = machine
    t0 = time.time()
    status, res = call("POST", "/api/chat/completions", body)
    if status != 200:
        sys.exit(f"completion HTTP {status}: {res}")
    msg = {}
    while time.time() - t0 < 600:
        time.sleep(2)
        _, c = call("GET", f"/api/v1/chats/{chat_id}")
        msg = c["chat"]["history"]["messages"].get(aid, {})
        if msg.get("done"):
            break
    history[aid] = msg
    called = [o["name"] for o in msg.get("output", []) if o.get("type") == "function_call"]
    sources = [x.get("source", {}).get("name") or x.get("source", {}).get("id") for x in msg.get("sources", []) or []]
    usage, ctx = msg.get("usage") or {}, msg.get("contextBreakdown") or {}
    print(f"\n>>> {prompt}")
    print(msg.get("content", "").strip())
    print(f"--- {time.time() - t0:.1f}s | tools called: {called or 'none'} | status: "
          f"{[s.get('description') for s in msg.get('statusHistory', [])]} | context: system={ctx.get('system')} "
          f"tools={ctx.get('tools')} | cost=${usage.get('cost', 0) or 0:.5f}")
    if sources:
        print(f"--- sources: {sources[:8]}")
    messages.append({"role": "assistant", "content": msg.get("content", "")})
    parent = aid

if keep:
    print(f"\nchat kept: {BASE}/c/{chat_id}")
else:
    call("DELETE", f"/api/v1/chats/{chat_id}")
