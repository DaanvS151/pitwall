"""
title: Agent limits
author: Pitwall
version: 1.0.0
description: For agents that only look things up, draw or give short answers: takes connected tool servers (Shakedown, which can delete media) out of the request, whatever is switched on in the chat, and tells the model so it can say so. No network calls, no secrets.
"""

from pydantic import BaseModel


NOTE = ("A connected tool server ({names}) is switched on in this chat, but you don't have it: it belongs to the everyday "
        "assistant. If {{USER_NAME}} needs it, say so in one sentence and suggest switching: they tap your name in the message box.")


class Filter:
    # No `toggle`: a filter with one becomes optional in the chat, and a limit must not be.
    class Valves(BaseModel):
        pass

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __user__=None) -> dict:
        ids = [str(i) for i in body.get("tool_ids") or []]
        blocked = [i for i in ids if i.startswith("server:")]
        if not blocked:
            return body
        body["tool_ids"] = [i for i in ids if i not in blocked]   # first, so nothing below can undo it
        try:
            from open_webui.utils.misc import add_or_update_system_message

            names = ", ".join(i.split(":")[-1].capitalize() for i in blocked)
            note = NOTE.format(names=names).replace("{USER_NAME}", (__user__ or {}).get("name") or "the user")
            body["messages"] = add_or_update_system_message(note, body.get("messages") or [], append=True)
        except Exception as e:  # never block the chat over the note
            print(f"agent_limits: {type(e).__name__}: {e}")
        return body
