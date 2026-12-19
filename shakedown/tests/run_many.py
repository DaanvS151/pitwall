"""Call several Shakedown tools in one session and print each result. Approval dialogs are DECLINED unless
the case says "approve" (cases: [["tool", {args}], ["tool", {args}, "approve"], ...]).

  python tests/run_many.py URL TOKEN cases.json [--user=OPEN_WEBUI_USER_ID] [--list]

--user sends X-Shakedown-User like Open WebUI does (an owner id gets the owner's tools); --list prints the tool names.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import ElicitResult


if hasattr(sys.stdout, "reconfigure"):   # a Windows console is cp1252; tool answers can hold any script
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def main() -> None:
    url, token, cases = sys.argv[1], sys.argv[2], json.load(open(sys.argv[3], encoding="utf-8"))

    answer = {"now": "decline"}

    async def elicit(context, params):
        print(f"[dialog -> {answer['now'].upper()}] {params.message}")
        if answer["now"] == "approve":
            return ElicitResult(action="accept", content={})
        return ElicitResult(action="decline")

    headers = {"Authorization": f"Bearer {token}"}
    user = next((a.split("=", 1)[1] for a in sys.argv[4:] if a.startswith("--user=")), "")
    if user:  # what Open WebUI sends as X-Shakedown-User ({{USER_ID}}): an owner id gets the owner's tools
        headers["X-Shakedown-User"] = user
    async with httpx2.AsyncClient(headers=headers, timeout=200) as http:
        async with Client(streamable_http_client(url, http_client=http), elicitation_callback=elicit) as c:
            if "--list" in sys.argv[4:]:
                print("tools:", ", ".join(sorted(t.name for t in (await c.list_tools()).tools)))
            for case in cases:
                tool, args = case[0], case[1]
                answer["now"] = case[2] if len(case) > 2 else "decline"
                t0 = time.monotonic()
                print(f"\n===== {tool} {json.dumps(args)}")
                try:
                    res = await c.call_tool(tool, args)
                    for part in res.content:
                        print(getattr(part, "text", part))
                    if res.is_error:
                        print("[is_error]")
                except Exception as e:  # noqa: BLE001
                    print(f"[EXCEPTION] {type(e).__name__}: {e}")
                print(f"----- {time.monotonic() - t0:.1f}s")


asyncio.run(main())
