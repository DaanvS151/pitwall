"""Small formatting helpers: tool output is short plain text, because the local model reads it."""

from __future__ import annotations

import asyncio
import datetime as dt
import functools
import logging
from typing import Any, Awaitable

from shakedown.net import AppDown


def size(b: float | int | None) -> str:
    if not b:
        return "0 B"
    b = float(b)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or unit == "TB":
            return f"{b:.0f} {unit}" if unit in ("B", "KB", "MB") else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} TB"


def parse_time(s: str | None) -> dt.datetime | None:
    """ISO time from the *arr apps / Seerr (UTC 'Z') -> local aware datetime."""
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone()


def when(t: dt.datetime | str | int | float | None) -> str:
    """'today 21:36', 'yesterday 08:10', 'Mon 14 Dec 19:02', '3 Feb 2025'."""
    if t is None or t == "":
        return "?"
    if isinstance(t, (int, float)):
        t = dt.datetime.fromtimestamp(t).astimezone()
    elif isinstance(t, str):
        t = parse_time(t)
        if t is None:
            return "?"
    now = dt.datetime.now().astimezone()
    d = (now.date() - t.date()).days
    if d == 0:
        return "today " + t.strftime("%H:%M")
    if d == 1:
        return "yesterday " + t.strftime("%H:%M")
    if -1 < d < 7 or (d < 0 and d > -7):
        return t.strftime("%a %d %b %H:%M").replace(" 0", " ")
    if t.year == now.year:
        return t.strftime("%d %b").lstrip("0")
    return t.strftime("%d %b %Y").lstrip("0")


def ago(t: dt.datetime | str | None) -> str:
    if isinstance(t, str):
        t = parse_time(t)
    if t is None:
        return "?"
    s = (dt.datetime.now().astimezone() - t).total_seconds()
    if s < 0:
        return "in the future"
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{int(s // 60)} min ago"
    if s < 172800:
        return f"{s / 3600:.0f} h ago"
    return f"{s / 86400:.0f} days ago"


def episode_code(season: int | None, episode: int | None) -> str:
    if season is None:
        return ""
    return f"S{season:02d}" + (f"E{episode:02d}" if episode is not None else "")


async def safe(coro: Awaitable[Any], what: str) -> tuple[Any, str | None]:
    """Run one lookup; a down app becomes a one-line note instead of an exception."""
    try:
        return await coro, None
    except AppDown as e:
        return None, str(e)
    except asyncio.TimeoutError:
        return None, f"{what}: no answer (timed out)"
    except Exception as e:  # noqa: BLE001 - every tool must still answer
        return None, f"{what}: failed ({type(e).__name__}: {str(e)[:120]})"


def lines(*parts: str | list[str] | None) -> str:
    out: list[str] = []
    for p in parts:
        if not p:
            continue
        out.extend(p if isinstance(p, list) else [p])
    return "\n".join(out)


def guard(fn):
    """Every tool answers in words, even on an unexpected error (logged with its traceback)."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except AppDown as e:
            return f"Couldn't finish {fn.__name__}: {e}."
        except Exception as e:  # noqa: BLE001
            logging.getLogger("shakedown").exception("tool %s failed", fn.__name__)
            return (f"Shakedown hit an internal error in {fn.__name__} ({type(e).__name__}: {str(e)[:200]}). "
                    "The other tools still work; tell the user this one failed.")
    return wrapper
