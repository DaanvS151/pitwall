"""
title: Workspace attachments
author: Pitwall
version: 1.0.0
description: When a chat has the Workspace (Open Terminal) and the user attaches files, copies the original files into the user's ~/Documents/attachments/ and tells the model where they are, so edits work on the real file instead of a copy rebuilt from extracted text. Uses Open WebUI's own machine upload (the user's own files only); no network calls of its own, no secrets.
"""

from urllib.parse import quote

from pydantic import BaseModel, Field


class Filter:
    class Valves(BaseModel):
        folder: str = Field(default="Documents/attachments", description="Folder, under the user's Workspace home.")

    def __init__(self):
        self.valves = self.Valves()
        self._copied: dict[tuple, str] = {}   # (chat id, file id) -> path in the Workspace

    async def inlet(self, body: dict, __request__=None, __user__=None, __metadata__=None) -> dict:
        machine_id = body.get("machine_id") or body.get("terminal_id")
        files = [f for f in (body.get("files") or [])
                 if isinstance(f, dict) and f.get("id") and f.get("type") in ("file", None)]
        if not machine_id or not files or __request__ is None or not __user__:
            return body
        try:
            from open_webui.models.users import Users
            from open_webui.utils.machines import get_machine_json
            from open_webui.utils.misc import add_or_update_system_message

            user = await Users.get_user_by_id(__user__["id"])
            meta = {**(__metadata__ or {}), "machine_id": machine_id}
            chat = meta.get("chat_id") or "-"
            lines, home = [], None
            for f in files:
                name = f.get("name") or ((f.get("file") or {}).get("filename")) or f["id"]
                path = self._copied.get((chat, f["id"]))
                if not path:
                    if home is None:
                        cwd = await get_machine_json(__request__, user, meta, "/files/cwd", {})
                        home = cwd.get("cwd") if isinstance(cwd, dict) else None
                        if not home:
                            return body
                    directory = f"{home.rstrip('/')}/{self.valves.folder.strip('/')}"
                    res = await get_machine_json(__request__, user, meta,
                                                 f"/files/upload?directory={quote(directory, safe='')}", {},
                                                 file={"id": f["id"], "name": name})
                    path = res.get("path") if isinstance(res, dict) else None
                    if not path:
                        continue
                    self._copied[(chat, f["id"])] = path
                lines.append(f"- {name}: {path}")
            if lines:
                note = ("Files the user attached are already in the workspace (the original files):\n" + "\n".join(lines) +
                        "\nTo change one, open and edit that file itself, never a copy rebuilt from its text. Save the result "
                        "as a new file with a clear name (e.g. ...-edited.docx) next to it or in ~/Documents/<topic>/, keep "
                        "the original unless the user says otherwise, and show the result with display_file(inline=true).")
                body["messages"] = add_or_update_system_message(note, body.get("messages") or [], append=True)
        except Exception as e:  # never block the chat over this
            print(f"workspace_attachments: {type(e).__name__}: {e}")
        return body
