"""Shakedown: MCP tool server for the MEDIASERVER media stack.

Runs on MEDIASERVER as the logged-on user (no admin rights), listens on 127.0.0.1 only and is
published to the tailnet by Tailscale Serve. Pitwall's Open WebUI connects with a bearer token.
Read tools gather evidence; action tools only run after the user approves them in Open WebUI.
"""

__version__ = "0.1.0"
