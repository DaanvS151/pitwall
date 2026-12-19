"""The MCP server: tools, bearer-token check, host check, owner routing. Built once at start-up.

Two MCP servers share the port. Open WebUI sends the chatting user's id in the X-Shakedown-User header (set on the
connection as {{USER_ID}}, filled in per request by Open WebUI). An owner id (owner-ids.txt) gets the owner app; every
other user, and any request without the header, gets the shared app. The owner app adds the owner-only tools
(delete_media_file); the shared app doesn't have them at all, so nobody else's chat can see or call them.
"""

from __future__ import annotations

import contextlib
import hmac
import inspect
import json
import logging
import pathlib
import time

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from shakedown import __version__, config

# Sent to the client at initialize. Open WebUI adds it to the system prompt only in chats where Shakedown is switched
# on (the tool toggle), so general chat carries none of it. Edit instructions.md, then redeploy + restart.
INSTRUCTIONS = (pathlib.Path(__file__).with_name("instructions.md")).read_text(encoding="utf-8").strip()

USER_HEADER = b"x-shakedown-user"
WAKE_PATHS = ("/workstation", "/wake/workstation")
_last_wake = 0.0
log = logging.getLogger("shakedown")


async def _reply(send, status: int, body: dict | bytes, ctype: bytes = b"application/json") -> None:
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    headers = [(b"content-type", ctype), (b"cache-control", b"no-store")]
    if status == 401:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


async def _wake_route(scope, send) -> None:
    """Plain routes for the Pitwall dashboard (no model involved): GET /workstation = on/off,
    POST /wake/workstation = Wake-on-LAN through host-metrics (at most once a minute)."""
    global _last_wake
    from shakedown import net
    from shakedown.approval import record
    path, method = scope.get("path"), scope.get("method")
    try:
        if path == "/workstation" and method == "GET":
            st = await net.host_metrics("/workstation")
            return await _reply(send, 200, {"ok": True, "state": (st or {}).get("state", "unknown")})
        if path == "/wake/workstation" and method == "POST":
            if time.monotonic() - _last_wake < 60:
                return await _reply(send, 429, {"ok": False, "message": "A wake signal was sent less than a minute ago."})
            _last_wake = time.monotonic()
            res = await net.host_metrics("/wake/workstation", "POST")
            msg = (res or {}).get("message") or (res or {}).get("error") or "sent"
            record("wake (dashboard route)", {}, msg)
            return await _reply(send, 200, {"ok": bool((res or {}).get("ok", True)), "message": msg})
        return await _reply(send, 405, {"ok": False, "message": "GET /workstation or POST /wake/workstation"})
    except net.AppDown as e:
        return await _reply(send, 502, {"ok": False, "message": str(e)})


class BearerAuth:
    """Plain ASGI gate (constant-time compares) and router. MCP needs the MCP token. The two wake routes accept the
    wake-only token (or the MCP token), so the dashboard's key can't reach any Shakedown tool. An authorised MCP
    request goes to the owner app only when X-Shakedown-User is an owner id; otherwise to the shared app."""

    def __init__(self, owner_app, shared_app, managers: list, token: str, wake_token: str, hosts: list[str],
                 owners: frozenset[str]):
        self.owner_app = owner_app
        self.shared_app = shared_app
        self.managers = managers
        self.expected = f"Bearer {token}".encode()
        self.wake = f"Bearer {wake_token}".encode()
        self.hosts = {h.encode() for h in hosts}
        self.owners = {o.encode() for o in owners}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self._lifespan(receive, send)
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            got = headers.get(b"authorization", b"")
            if scope.get("path") in WAKE_PATHS:
                if headers.get(b"host", b"") not in self.hosts:
                    return await _reply(send, 421, b"wrong host", b"text/plain")
                if not (hmac.compare_digest(got, self.wake) or hmac.compare_digest(got, self.expected)):
                    return await _reply(send, 401, b"unauthorized", b"text/plain")
                return await _wake_route(scope, send)
            if not hmac.compare_digest(got, self.expected):
                return await _reply(send, 401, b"unauthorized", b"text/plain")
            user = headers.get(USER_HEADER, b"").strip()
            app = self.owner_app if user and user in self.owners else self.shared_app
            return await app(scope, receive, send)
        await self.shared_app(scope, receive, send)

    async def _lifespan(self, receive, send) -> None:
        """Both apps' MCP session managers run for the life of the process (the SDK's way to serve two MCPServers;
        each Starlette app's own lifespan would only start its own)."""
        async with contextlib.AsyncExitStack() as stack:
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    try:
                        for manager in self.managers:
                            await stack.enter_async_context(manager.run())
                    except Exception as e:  # noqa: BLE001
                        log.exception("start-up failed")
                        await send({"type": "lifespan.startup.failed", "message": str(e)})
                        return
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await stack.aclose()
                    await send({"type": "lifespan.shutdown.complete"})
                    return


class _Guarded:
    """Hands modules an mcp whose .tool() wraps every tool in util.guard and gives it its short description
    (descriptions.py) instead of the longer docstring."""

    def __init__(self, mcp: MCPServer):
        self.mcp = mcp

    def tool(self, **kwargs):
        from shakedown.descriptions import DESCRIPTIONS
        from shakedown.util import guard

        def register(fn):
            desc = DESCRIPTIONS.get(fn.__name__)
            return self.mcp.tool(**({"description": desc} if desc else {}), **kwargs)(guard(fn))
        return register


def _slim(node):
    """The parameter schema the model reads, without the generator's noise: a "title" on every parameter (it repeats
    the name) and "anyOf [X, null]" for optional ones (the default says it's optional). Only what's advertised
    changes; the SDK still validates arguments against the function's own signature."""
    if isinstance(node, list):
        return [_slim(x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k == "title":
            continue
        if k in ("properties", "$defs") and isinstance(v, dict):   # keys here are names (a parameter may be "title")
            out[k] = {name: _slim(sub) for name, sub in v.items()}
        else:
            out[k] = _slim(v)
    any_of = out.get("anyOf")
    if isinstance(any_of, list) and len(any_of) == 2 and {"type": "null"} in any_of:
        other = next(x for x in any_of if x != {"type": "null"})
        out.pop("anyOf")
        out = {**other, **out}
    return out


def build_mcp(owner: bool = False) -> MCPServer:
    """All tools; the owner's server also gets the owner-only ones (modules whose register() takes `owner`)."""
    from shakedown.tools import ALL

    mcp = MCPServer(name="shakedown", title="Shakedown", version=__version__, instructions=INSTRUCTIONS,
                    log_level="WARNING")
    guarded = _Guarded(mcp)
    for module in ALL:
        if "owner" in inspect.signature(module.register).parameters:
            module.register(guarded, owner=owner)
        else:
            module.register(guarded)
    for tool in mcp._tool_manager.list_tools():   # SDK 2.3.0: what list_tools advertises as the input schema
        try:
            tool.parameters = _slim(tool.parameters)
        except (TypeError, ValueError):            # a frozen model: set it underneath
            object.__setattr__(tool, "parameters", _slim(tool.parameters))
    return mcp


def build_app():
    host = config.TAILNET_HOST
    hosts = [host, f"{host}:{config.PORT}", f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}"]
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=[])
    owner_mcp, shared_mcp = build_mcp(owner=True), build_mcp(owner=False)
    owner_app = owner_mcp.streamable_http_app(transport_security=security, host="127.0.0.1")
    shared_app = shared_mcp.streamable_http_app(transport_security=security, host="127.0.0.1")
    owners = config.owner_ids()
    log.info("owner ids loaded: %d (owner-only tools %s)", len(owners), "available" if owners else "OFF for everyone")
    return BearerAuth(owner_app, shared_app, [owner_mcp.session_manager, shared_mcp.session_manager],
                      config.bearer_token(), config.wake_token(), hosts, owners)
