"""What's happening: streams_now, watch_history, recently_added, upcoming, requests."""

from __future__ import annotations

import asyncio
import datetime as dt
import time
from collections import defaultdict

from mcp_types import ToolAnnotations

from shakedown import net
from shakedown.evidence import SEERR_MEDIA, SEERR_REQUEST, mask
from shakedown.util import lines, safe, size, when

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
LAN_PREFIXES = ("10.", "192.168.", "127.", "::1", "fe80:")

_accounts: tuple[float, dict[int, str]] | None = None


async def accounts() -> dict[int, str]:
    global _accounts
    if _accounts and time.monotonic() - _accounts[0] < 3600:
        return _accounts[1]
    res = await net.plex("/accounts")
    names = {int(a.get("id")): a.get("name") or f"account {a.get('id')}" for a in (res or {}).get("Account", [])}
    _accounts = (time.monotonic(), names)
    return names


async def _relay_ip() -> str | None:
    import json

    from shakedown import config
    try:
        return json.loads((config.DOCKER / "oracle-relay.json").read_text(encoding="utf-8")).get("tailscaleIp")
    except (OSError, ValueError):
        return None


def _what(m: dict) -> str:
    if m.get("type") == "episode":
        return f"{m.get('grandparentTitle')} S{int(m.get('parentIndex', 0)):02d}E{int(m.get('index', 0)):02d}"
    if m.get("type") == "movie":
        return f"{m.get('title')} ({m.get('year')})" if m.get("year") else str(m.get("title"))
    return str(m.get("title"))


async def streams_now() -> str:
    """Who is watching right now: account, device, what, progress, local or remote and the ROUTE (LAN,
    Tailscale, Oracle relay, or Plex's slow 2 Mbps relay), direct play or transcode (and why: codec,
    bitrate, subtitles burned in), the quality and bandwidth asked for."""
    res = await net.plex("/status/sessions")
    relay_ip = await _relay_ip()
    items = (res or {}).get("Metadata", []) or []
    if not items:
        return "Nobody is watching right now."
    out = [f"{len(items)} stream(s) now:"]
    total = 0
    for m in items:
        p, sess = m.get("Player") or {}, m.get("Session") or {}
        addr = str(p.get("address") or "")
        if str(p.get("relayed")) in ("1", "True", "true"):
            route = "PLEX RELAY (2 Mbps cap, emergency route)"
        elif addr.startswith(LAN_PREFIXES) or str(p.get("local")) in ("1", "True", "true"):
            route = "LAN (home)"
        elif relay_ip and addr == relay_ip:
            route = "Oracle relay"
        elif addr.startswith("100."):
            route = "Tailscale device"
        else:
            route = f"internet direct ({mask(addr)})"
        ts = m.get("TranscodeSession") or {}
        media = (m.get("Media") or [{}])[0]
        part = (media.get("Part") or [{}])[0]
        streams = part.get("Stream") or []
        burn = [s for s in streams if s.get("streamType") == 3 and s.get("decision") == "burn"]
        if ts:
            dec = (f"TRANSCODE video {ts.get('videoDecision', '?')} ({ts.get('sourceVideoCodec', '?')} > "
                   f"{ts.get('videoCodec', '?')}), audio {ts.get('audioDecision', '?')}"
                   + (f", subtitles {ts.get('subtitleDecision')}" if ts.get("subtitleDecision") else "")
                   + (", hardware" if ts.get("transcodeHwFullPipeline") or ts.get("transcodeHwEncoding") else ", CPU")
                   + (f", speed {ts.get('speed')}x" if ts.get("speed") is not None else "")
                   + (", throttled" if ts.get("throttled") else ""))
        else:
            dec = "direct play"
        if burn:
            dec += f"; burning in {burn[0].get('displayTitle', 'a subtitle')} (forces a transcode)"
        kbps = int(sess.get("bandwidth") or 0)
        total += kbps
        pct = 100 * int(m.get("viewOffset") or 0) / max(1, int(m.get("duration") or 1))
        out.append(f"- {(m.get('User') or {}).get('title', '?')} on {p.get('title') or p.get('product')} "
                   f"({p.get('platform', '?')}, {p.get('state', '?')}): {_what(m)} at {pct:.0f}%; route {route}; {dec}; "
                   f"playing as {media.get('videoResolution', '?')} {media.get('bitrate', '?')} kbps; "
                   f"session bandwidth {kbps / 1000:.1f} Mbps ({sess.get('location', '?')})")
    out.append(f"Total stream bandwidth: {total / 1000:.1f} Mbps.")
    return lines(out)


def _window(period: str, days: float) -> tuple[dt.datetime, dt.datetime, str]:
    now = dt.datetime.now().astimezone()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    p = (period or "").lower().strip()
    wd = today.weekday()  # Monday 0 .. Sunday 6
    if p == "today":
        return today, now, "today"
    if p == "yesterday":
        return today - dt.timedelta(days=1), today, "yesterday"
    if p in ("weekend", "this weekend", "last weekend", "the weekend"):
        sat = today - dt.timedelta(days=wd - 5) if wd >= 5 and p != "last weekend" else today - dt.timedelta(days=wd + 2)
        return sat, min(sat + dt.timedelta(days=2), now), f"the weekend of Sat {sat:%d %b}"
    if p in ("this week", "week"):
        return today - dt.timedelta(days=wd), now, "this week (since Monday)"
    if p == "last week":
        mon = today - dt.timedelta(days=wd + 7)
        return mon, mon + dt.timedelta(days=7), f"the week of Mon {mon:%d %b}"
    return now - dt.timedelta(days=days), now, f"the last {days:g} days"


async def watch_history(period: str = "", days: float = 3, account: str = "") -> str:
    """Who watched what, grouped by account. period: "today", "yesterday", "weekend" (the latest
    Saturday-Sunday), "this week", "last week"; or leave period empty and give days (back from now).
    account: only that account (part of the name is enough)."""
    start, end, label = _window(period, days)
    res, names = await asyncio.gather(
        net.plex("/status/sessions/history/all", params={"sort": "viewedAt:desc", "viewedAt>": int(start.timestamp()),
                                                         "viewedAt<": int(end.timestamp()),
                                                         "X-Plex-Container-Size": 400, "X-Plex-Container-Start": 0}),
        accounts())
    items = [m for m in (res or {}).get("Metadata", []) or []
             if int(start.timestamp()) <= int(m.get("viewedAt") or 0) <= int(end.timestamp())]
    days = (end - start).total_seconds() / 86400
    by: dict[str, list[dict]] = defaultdict(list)
    for m in items:
        who = names.get(int(m.get("accountID") or 0), f"account {m.get('accountID')}")
        if account and account.lower() not in who.lower():
            continue
        by[who].append(m)
    if not by:
        return f"Nothing watched in {label}" + (f" by '{account}'." if account else ".")
    out = [f"Watched in {label} ({sum(len(v) for v in by.values())} plays, newest first):"]
    for who, plays in sorted(by.items(), key=lambda kv: -len(kv[1])):
        shows: dict[str, list[str]] = defaultdict(list)
        for m in plays:
            key = m.get("grandparentTitle") or _what(m)
            day = dt.datetime.fromtimestamp(int(m.get("viewedAt") or 0)).strftime("%a %H:%M")
            shows[key].append((f"S{int(m.get('parentIndex', 0)):02d}E{int(m.get('index', 0)):02d} " if m.get("type") == "episode" else "") + day)
        summary = "; ".join(f"{k} ({', '.join(v[:20])}{' ...' if len(v) > 20 else ''})" for k, v in list(shows.items())[:12])
        out.append(f"- {who}: {len(plays)} plays: {summary}")
    return lines(out)


async def recently_added(days: float = 7) -> str:
    """What's new in Plex in the last N days (movies, and shows grouped by season)."""
    res = await net.plex("/library/recentlyAdded", params={"X-Plex-Container-Size": 80, "X-Plex-Container-Start": 0})
    since = time.time() - days * 86400
    items = [m for m in (res or {}).get("Metadata", []) or [] if int(m.get("addedAt") or 0) >= since]
    if not items:
        return f"Nothing added to Plex in the last {days:g} days."
    out = [f"Added to Plex in the last {days:g} days:"]
    for m in items[:40]:
        if m.get("type") == "season":
            out.append(f"- {m.get('parentTitle')} {m.get('title')} ({m.get('leafCount', '?')} episodes), {when(m.get('addedAt'))}")
        elif m.get("type") == "episode":
            out.append(f"- {_what(m)}, {when(m.get('addedAt'))}")
        else:
            out.append(f"- {m.get('title')} ({m.get('year')}), {when(m.get('addedAt'))}")
    return lines(out)


async def upcoming(days: int = 7) -> str:
    """Episodes airing and movies being released in the next N days for what's monitored, and whether
    each is already downloaded."""
    start = dt.date.today()
    end = start + dt.timedelta(days=days)
    (eps, e1), (movies, e2) = await asyncio.gather(
        safe(net.arr("sonarr", "/calendar", params={"start": start.isoformat(), "end": end.isoformat(),
                                                     "includeSeries": "true"}), "Sonarr"),
        safe(net.arr("radarr", "/calendar", params={"start": start.isoformat(), "end": end.isoformat()}), "Radarr"))
    out = [f"Next {days} days:"]
    for e in sorted(eps or [], key=lambda x: x.get("airDateUtc", "")):
        out.append(f"- {when(e.get('airDateUtc'))}: {(e.get('series') or {}).get('title', '?')} "
                   f"S{e.get('seasonNumber', 0):02d}E{e.get('episodeNumber', 0):02d} \"{e.get('title', '')}\""
                   f"{' (downloaded)' if e.get('hasFile') else ''}")
    for m in movies or []:
        dates = [(k, m.get(k)) for k in ("digitalRelease", "physicalRelease", "inCinemas") if m.get(k)]
        due = [f"{k.replace('Release', '')} {when(v)}" for k, v in dates if start.isoformat() <= v[:10] <= end.isoformat()]
        out.append(f"- movie {m.get('title')} ({m.get('year')}): {', '.join(due) or 'release in range'}"
                   f"{' (downloaded)' if m.get('hasFile') else ''}")
    out += [x for x in (e1, e2) if x]
    return lines(out) if len(out) > 1 else f"Nothing monitored airs or releases in the next {days} days."


async def requests(status: str = "recent", limit: int = 15) -> str:
    """Seerr requests: who asked for what, when, and where each one stands. status: "recent" (all),
    "pending" (waiting for approval), "processing" (approved, not in Plex yet), "available", "failed"."""
    filt = {"recent": "all", "pending": "pending", "processing": "processing", "available": "available",
            "failed": "failed"}.get(status, "all")
    res = await net.seerr("/request", params={"take": min(limit, 30), "skip": 0, "sort": "added", "filter": filt})
    reqs = (res or {}).get("results", []) or []
    if not reqs:
        return f"No {status} requests."

    async def title(r: dict) -> str:
        med = r.get("media") or {}
        kind = "movie" if r.get("type") == "movie" else "tv"
        info, _ = await safe(net.seerr(f"/{kind}/{med.get('tmdbId')}"), "Seerr")
        if not info:
            return f"TMDB {med.get('tmdbId')}"
        name = info.get("title") or info.get("name") or "?"
        year = (info.get("releaseDate") or info.get("firstAirDate") or "")[:4]
        return f"{name} ({year})" if year else name

    titles = await asyncio.gather(*(title(r) for r in reqs))
    out = [f"Seerr requests ({status}, newest first):"]
    for r, t in zip(reqs, titles):
        med = r.get("media") or {}
        seasons = [s.get("seasonNumber") for s in r.get("seasons") or []]
        out.append(f"- #{r.get('id')} {t}{' seasons ' + str(seasons) if seasons else ''} by "
                   f"{(r.get('requestedBy') or {}).get('displayName', '?')} {when(r.get('createdAt'))}: request "
                   f"{SEERR_REQUEST.get(r.get('status'), r.get('status'))}, media {SEERR_MEDIA.get(med.get('status'), med.get('status'))}")
    return lines(out)


async def watching(period: str = "now", days: float = 3, account: str = "") -> str:
    """Who is watching now (period "now"), or who watched what: period "today", "yesterday", "weekend", "this week",
    "last week", or "days" for the last N days. account: only that account (part of the name). One tool instead of
    streams_now + watch_history (2026-12-19: fewer, clearer tools)."""
    if (period or "now").strip().lower() in ("now", "right now", "live"):
        return await streams_now()
    return await watch_history(period, days, account)


async def whats_new(days: int = 7) -> str:
    """What was added to Plex in the last N days, and what airs or releases in the next N days (recently_added +
    upcoming in one tool)."""
    added, coming = await asyncio.gather(recently_added(days), upcoming(days))
    return lines(added, coming)


def register(mcp) -> None:
    for fn in (watching, whats_new, requests):
        mcp.tool(annotations=READ, structured_output=False)(fn)
