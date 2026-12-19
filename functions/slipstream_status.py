"""
title: Slipstream status
author: Pitwall
version: 1.0.0
description: Shows which OpenRouter model answered a Slipstream message, and flags fallbacks. No network calls, no secrets.
"""

from pydantic import BaseModel, Field


class Filter:
    class Valves(BaseModel):
        primary_model: str = Field(default="meta/muse-ember-1.1", description="First model in the chain.")
        display_names: dict[str, str] = Field(
            default={
                "meta/muse-ember-1.1": "Muse Ember 1.1",
                "deepseek/deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
                "qwen/qwen4-35b-a3b": "Qwen4 35B",
            },
            description="Model id prefix -> name shown in the status line.",
        )

    def __init__(self):
        self.valves = self.Valves()
        self._announced: dict[str, str] = {}  # message id -> model already announced for it

    def _name(self, model_id: str) -> str:
        for prefix, name in self.valves.display_names.items():
            if model_id.startswith(prefix):
                return name
        return model_id

    async def stream(self, event: dict, __event_emitter__=None, __message_id__=None, __metadata__=None) -> dict:
        served = event.get("model") if isinstance(event, dict) else None
        if not isinstance(served, str) or not served or __event_emitter__ is None:
            return event
        key = __message_id__ or (__metadata__ or {}).get("message_id") or "-"
        if self._announced.get(key) == served:
            return event
        self._announced[key] = served
        while len(self._announced) > 500:
            self._announced.pop(next(iter(self._announced)))

        primary = self.valves.primary_model
        if served.startswith(primary):
            text = f"Answered by {self._name(served)}"
        else:
            text = f"Fallback: answered by {self._name(served)} ({self._name(primary)} unavailable)"
        await __event_emitter__({"type": "status", "data": {"description": text, "done": True}})
        return event
