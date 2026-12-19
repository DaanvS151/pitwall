"""Approvals and the action log.

Every action tool takes an `approval` parameter filled by the MCP SDK's resolver (Resolve + Elicit):
the model never sees or fills it. Open WebUI shows the question in a dialog (Submit / Decline /
Cancel) and only a Submit lets the tool body run. Clients that can't show the dialog get an error,
so actions fail closed.

Each action first makes a *plan* (find the exact item, check it isn't already done). The resolver
asks about the plan; when there is nothing to approve (ambiguous name, not found, already there) it
returns Skip instead of asking. NOTE: the SDK hands any non-question value from a resolver to the tool
as an "accepted" result, so approval is only ever `AcceptedElicitation` carrying an `Approve` - the
schema-validated answer of a real dialog. Skip can never pass as approval.

Approval questions must render identically on every round of the 2026-07-28 protocol, so plans are
cached briefly per tool+arguments and only contain stable facts (names, years, episode numbers).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from mcp.server.mcpserver import AcceptedElicitation, Elicit

from shakedown import config

log = logging.getLogger("shakedown.actions")


class Approve(BaseModel):
    """No fields: the dialog shows only the message and Submit / Decline / Cancel."""


@dataclass
class Plan:
    """What an approved action will do. `question` is shown in the dialog; `data` drives the action."""

    question: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Skip:
    """Nothing to approve: the tool answers with `reason` (choices, not found, already done)."""

    reason: str


_PLANS: dict[tuple, tuple[float, Plan | Skip]] = {}
_PLAN_TTL = 300.0


async def plan_once(key: tuple, make: Callable[[], Awaitable[Plan | Skip]]) -> Plan | Skip:
    """Same plan for the resolver and the tool body (and every protocol round) for a few minutes."""
    now = time.monotonic()
    for k in [k for k, (t, _) in _PLANS.items() if now - t > _PLAN_TTL]:
        _PLANS.pop(k, None)
    hit = _PLANS.get(key)
    if hit:
        return hit[1]
    try:
        plan = await make()
    except Exception as e:  # noqa: BLE001 - the resolver runs outside the tool's guard
        from shakedown.net import AppDown
        if not isinstance(e, AppDown):
            log.exception("planning %s failed", key[0])
        return Skip(f"Couldn't check this before acting: {e if isinstance(e, AppDown) else type(e).__name__ + ': ' + str(e)[:200]}")
    _PLANS[key] = (now, plan)
    return plan


def ask_or_skip(plan: Plan | Skip) -> Elicit[Approve] | Skip:
    if isinstance(plan, Skip):
        return plan
    return Elicit(f"Shakedown wants to: {plan.question}\n\nSubmit = go ahead. Decline = don't.", Approve)


def ask(what: str) -> Elicit[Approve]:
    return ask_or_skip(Plan(what))  # type: ignore[return-value]


def approved(result: object) -> bool:
    return isinstance(result, AcceptedElicitation) and isinstance(result.data, Approve)


def record(tool: str, args: dict, outcome: str) -> None:
    """One JSON line per action attempt (approved or not) in logs\\actions.log."""
    line = {"time": dt.datetime.now().isoformat(timespec="seconds"), "tool": tool, "args": args, "outcome": outcome}
    try:
        config.LOGS.mkdir(parents=True, exist_ok=True)
        with open(config.LOGS / "actions.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("could not write actions.log")


def gate(tool: str, args: dict, plan: Plan | Skip, approval: object) -> str | None:
    """None = approved, go ahead. Otherwise the text the tool should return."""
    if isinstance(plan, Skip):
        return plan.reason
    if not approved(approval):
        record(tool, args, "not approved")
        return "Not done: the user did not approve it. Don't retry unless they ask."
    return None
