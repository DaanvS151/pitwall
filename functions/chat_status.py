"""
title: Chat status
author: Pitwall
version: 1.0.0
description: Tells the model, in one short system line, whether image generation is switched on for this chat, so it uses generate_image instead of guessing from a long tool list (Redline once mistook the skills list for its tools and said it couldn't make images). Reads only the chat's own toggles; no network calls, no secrets.
"""

from pydantic import BaseModel


ON = ("Image generation is ON in this chat: `generate_image` is one of your functions (a function, not a skill: "
      "the skills list never includes it). For any request for a picture, photo, illustration or image, photorealistic "
      "included, call `generate_image`; to change an image, pass its URL or path in `image_urls`.")
OFF = ("Image generation is OFF in this chat (the user switched it off), so you have no `generate_image`. If they ask "
       "for an image, say it's switched off for this chat and that they can switch it on.")


class Filter:
    class Valves(BaseModel):
        pass

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __metadata__=None) -> dict:
        try:
            from open_webui.utils.misc import add_or_update_system_message

            features = body.get("features")
            if not isinstance(features, dict):
                features = (__metadata__ or {}).get("features") or {}
            note = ON if features.get("image_generation") else OFF
            body["messages"] = add_or_update_system_message(note, body.get("messages") or [], append=True)
        except Exception as e:  # never block the chat over this
            print(f"chat_status: {type(e).__name__}: {e}")
        return body
