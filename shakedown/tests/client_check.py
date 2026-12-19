"""Talk to a running Shakedown the way Open WebUI does (mcp 2.3 Client over streamable HTTP).

  python tests/client_check.py URL TOKEN [tool [json-args]] [--approve|--decline|--no-dialog] [--user=OWUI_USER_ID]

Without a tool: lists the tools with their parameters. With --approve/--decline the elicitation
callback answers like the Open WebUI dialog would; --no-dialog connects without the capability.
"""

from __future__ import annotations

import asyncio
import json
import sys

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import ElicitResult


if hasattr(sys.stdout, "reconfigure"):   # a Windows console is cp1252; tool answers can hold any script
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    url, token = args[0], args[1]
    tool = args[2] if len(args) > 2 else None
    tool_args = json.loads(args[3]) if len(args) > 3 else {}

    async def elicit(context, params):
        print(f"\n[dialog] {params.message}\n[dialog schema] {json.dumps(params.requested_schema)}")
        if "--decline" in flags:
            return ElicitResult(action="decline")
        return ElicitResult(action="accept", content={})

    headers = {"Authorization": f"Bearer {token}"}
    user = next((a.split("=", 1)[1] for a in flags if a.startswith("--user=")), "")
    if user:  # what Open WebUI sends as X-Shakedown-User ({{USER_ID}}): an owner id gets the owner's tools
        headers["X-Shakedown-User"] = user
    async with httpx2.AsyncClient(headers=headers, timeout=120) as http:
        transport = streamable_http_client(url, http_client=http)
        callback = None if "--no-dialog" in flags else elicit
        async with Client(transport, elicitation_callback=callback) as c:
            if not tool:
                res = await c.list_tools()
                for t in res.tools:
                    props = (t.input_schema or {}).get("properties", {})
                    print(f"- {t.name}({', '.join(props)}): {(t.description or '').splitlines()[0][:110]}")
                return
            res = await c.call_tool(tool, tool_args)
            for part in res.content:
                print(getattr(part, "text", part))
            if res.is_error:
                print("[is_error]")


asyncio.run(main())
