"""download_queue (what's in flight and what's stuck) and release_options (search without grabbing), plus what
Radarr/Sonarr's own searches for a title are doing (trace_title shows it too)."""

from __future__ import annotations

import asyncio
import datetime as dt
import time

from mcp_types import ToolAnnotations

from shakedown import evidence as ev
from shakedown import media, net, plex
from shakedown.util import lines, parse_time, safe, size, when

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)

# One indexer search at a time: the public indexers (1337x through trawl) rate-limit, and a search can
# take a minute. Action tools that start searches share this lock.
SEARCH_LOCK = asyncio.Lock()

# release_options searches run in the background: Radarr/Sonarr answer only when every indexer has, which took minutes
# on 2026-12-19 (one slow indexer, and an anime episode is searched under every name). A call waits a little, then
# says "still searching"; asking again shows the result. Own lock, so an approved action never waits behind one.
RELEASE_LOCK = asyncio.Lock()
_JOBS: dict[tuple, dict] = {}
_WAIT = 40.0       # seconds a call waits for the search before answering "still searching"
_KEEP = 1800.0     # a finished result is kept this long
_LIMIT = 600       # give the indexers at most 10 minutes
_LIBRARY_WIDE = ("MissingEpisodeSearch", "MissingMoviesSearch", "CutoffUnmetEpisodeSearch", "CutoffUnmetMoviesSearch")


async def arr_searches(app: str, item_id: int, episode_ids: set[int] | None = None) -> list[dict]:
    """Radarr/Sonarr's own recent searches covering this title, newest first (their command list keeps recent ones).
    'everything' = a library-wide search, which slows every other search."""
    cmds, _ = await safe(net.arr(app, "/command"), app.capitalize())
    out = []
    for c in cmds if isinstance(cmds, list) else []:
        name, body = c.get("name") or "", c.get("body") or {}
        if "Search" not in name:
            continue
        ids = ({body.get("seriesId"), body.get("movieId")} | set(body.get("seriesIds") or [])
               | set(body.get("movieIds") or [])) - {None}
        everything = name in _LIBRARY_WIDE and not ids
        if not (item_id in ids or (episode_ids and set(body.get("episodeIds") or []) & episode_ids) or everything):
            continue
        out.append({"name": name, "running": c.get("status") in ("queued", "started"), "status": c.get("status"),
                    "started": parse_time(c.get("started") or c.get("queued")), "ended": parse_time(c.get("ended")),
                    "trigger": c.get("trigger"), "everything": everything})
    out.sort(key=lambda s: s["started"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    return out


def search_lines(app: str, searches: list[dict]) -> list[str]:
    """Running searches, plus the newest finished one (last 6 h), as plain lines."""
    who = {"manual": "by hand", "scheduled": "on its schedule"}
    now, out, shown_done = dt.datetime.now().astimezone(), [], False
    for s in searches:
        by = who.get(s["trigger"], "by a request or an API call")
        if s["running"]:
            what = "a library-wide search for everything missing" if s["everything"] else "its own search for this"
            out.append(f"{app.capitalize()} is running {what} now ({s['name']}, started {when(s['started'])} {by}); "
                       "grabs show up in download_queue.")
        elif not shown_done and not s["everything"] and s["ended"] and (now - s["ended"]).total_seconds() < 6 * 3600:
            took = f", took {max(1, round((s['ended'] - s['started']).total_seconds() / 60))} min" if s["started"] else ""
            out.append(f"{app.capitalize()} last searched for this {when(s['ended'])} ({s['name']} {s['status']}{took}, "
                       f"started {by}).")
            shown_done = True
    return out


async def _search(job: dict, app: str, params: dict) -> None:
    try:
        async with RELEASE_LOCK:
            job["started"] = time.monotonic()
            job["result"] = await net.arr(app, "/release", params=params, timeout=_LIMIT) or []
    except net.AppDown as e:
        job["error"] = str(e)
    except Exception as e:  # noqa: BLE001 - reported by the next call
        job["error"] = f"{type(e).__name__}: {str(e)[:150]}"
    finally:
        job["finished"] = time.monotonic()


async def download_queue() -> str:
    """Everything downloading or waiting to import: per item the app, title, progress, speed, seeds, ETA,
    and anything wrong (stalled, no seeds, import blocked and why, warnings). Also the speed cap state."""
    (rq, e1), (sq, e2), (mode, e3), (tr, e4) = await asyncio.gather(
        safe(net.arr("radarr", "/queue", params={"pageSize": 50, "includeMovie": "true"}), "Radarr"),
        safe(net.arr("sonarr", "/queue", params={"pageSize": 50, "includeSeries": "true", "includeEpisode": "true"}), "Sonarr"),
        safe(net.qbit("/api/v2/transfer/speedLimitsMode"), "qBittorrent"),
        safe(net.qbit("/api/v2/transfer/info"), "qBittorrent"))
    records = [("Radarr", r) for r in (rq or {}).get("records", [])] + [("Sonarr", r) for r in (sq or {}).get("records", [])]
    hashes = [r.get("downloadId") for _, r in records]
    downloading, _ = await safe(net.qbit("/api/v2/torrents/info", params={"filter": "downloading"}), "qBittorrent")
    torrents, e5 = await safe(ev.qbit_torrents(hashes), "qBittorrent")
    by_hash = {t.get("hash", "").lower(): t for t in (torrents or []) + (downloading or [])}
    out = []
    if tr:
        capped = str(mode).strip() == "1"
        out.append(f"qBittorrent now: down {size(tr.get('dl_info_speed', 0))}/s, up {size(tr.get('up_info_speed', 0))}/s; "
                   f"{'DAYTIME CAP on (05:00-22:00, about 80 Mbit/s)' if capped else 'no cap (night)'}.")
    if not records and not downloading:
        out.append("Nothing in the Radarr/Sonarr queues and nothing downloading.")
    seen = set()
    for app, r in records:
        h = (r.get("downloadId") or "").lower()
        seen.add(h)
        name = (r.get("movie") or {}).get("title") or (r.get("series") or {}).get("title") or "?"
        ep = r.get("episode") or {}
        code = f" S{ep.get('seasonNumber', 0):02d}E{ep.get('episodeNumber', 0):02d}" if ep else ""
        line = f"- {app}: {name}{code} - \"{r.get('title', '?')[:90]}\" ({size(r.get('size'))}); " + ev.queue_line(r)
        t = by_hash.get(h)
        if t:
            line += "; " + ev.torrent_line(t)
        flags = []
        if t and t.get("state") in ("stalledDL", "metaDL"):
            flags.append("STUCK")
        if r.get("trackedDownloadState") in ("importBlocked", "importPending", "failedPending"):
            flags.append("IMPORT PROBLEM")
        if r.get("trackedDownloadStatus") == "warning":
            flags.append("WARNING")
        out.append(("[" + ", ".join(flags) + "] " if flags else "") + line)
    for t in downloading or []:
        if t.get("hash", "").lower() not in seen:
            out.append(f"- not tracked by Radarr/Sonarr: \"{t.get('name', '?')[:90]}\" ({t.get('category') or 'no category'}); "
                       + ev.torrent_line(t))
    out += await _recent_imports()
    out += [x for x in (e1, e2, e3, e5) if x]
    return lines(out)


async def _recent_imports(hours: int = 24) -> list[str]:
    """What Radarr/Sonarr imported in the last `hours`, and whether Plex shows it yet (2026-12-19: a brand-new show
    was imported but missing from Plex until a rescan). The daily health agent reads this, and refresh_plex fixes it."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (rh, _), (sh, _) = await asyncio.gather(
        safe(net.arr("radarr", "/history/since", params={"date": since, "eventType": "downloadFolderImported",
                                                          "includeMovie": "true"}), "Radarr"),
        safe(net.arr("sonarr", "/history/since", params={"date": since, "eventType": "downloadFolderImported",
                                                          "includeSeries": "true", "includeEpisode": "true"}), "Sonarr"))
    out: list[str] = []
    movies: dict[int, tuple[dict, str]] = {}
    for h in rh or []:
        m = h.get("movie") or {}
        if m.get("id"):
            movies[m["id"]] = (m, h.get("date") or "")
    for m, date in list(movies.values())[:10]:
        found, _ = await safe(plex.find_movie(m.get("title", ""), m.get("year"), m.get("tmdbId"), m.get("path")), "Plex")
        in_plex = bool(found and found[0])
        out.append(f"- {m.get('title')} ({m.get('year')}), imported {when(date)}: "
                   + ("in Plex" if in_plex else "NOT in Plex yet (refresh_plex)"))
    shows: dict[int, tuple[dict, list]] = {}
    for h in sh or []:
        s, e = h.get("series") or {}, h.get("episode") or {}
        if s.get("id") and e.get("seasonNumber") is not None:
            shows.setdefault(s["id"], (s, []))[1].append((e["seasonNumber"], e.get("episodeNumber") or 0, h.get("date") or ""))
    for s, eps in list(shows.values())[:10]:
        found, _ = await safe(plex.find_show(s.get("title", ""), s.get("tvdbId"), s.get("tmdbId")), "Plex")
        show = (found or (None, ""))[0]
        have: set = set()
        if show:
            leaves, _ = await safe(plex.show_episodes(show["ratingKey"]), "Plex")
            have = {(int(x.get("parentIndex") or 0), int(x.get("index") or 0)) for x in leaves or []}
        got = sorted({(a, b) for a, b, _ in eps})
        missing = [x for x in got if x not in have]

        def codes(xs: list) -> str:
            return ", ".join(f"S{a:02d}E{b:02d}" for a, b in xs[:8]) + (" ..." if len(xs) > 8 else "")
        state = ("in Plex" if not missing else f"NOT in Plex yet: {codes(missing)} (refresh_plex)" if show
                 else "the show is NOT in Plex yet (refresh_plex)")
        out.append(f"- {s.get('title')} {codes(got)}, imported {when(max(d for _, _, d in eps))}: {state}")
    return ([f"Imported in the last {hours} h (and whether Plex shows it):"] + out) if out else []


async def release_options(title: str, season: int | None = None, episode: int | None = None) -> str:
    """Search the indexers for a movie, a TV episode, or a whole season (give season without episode),
    WITHOUT grabbing anything. Lists what's out there and why Radarr/Sonarr would reject each release
    (quality, size, format score, seeders, not aired...). Prefer one episode over a whole season. The search runs in
    the background: if it says "still searching", tell the user and call again later with the same arguments for the
    result; don't call it over and over. If Radarr/Sonarr is already searching this title itself, it says so instead."""
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return msg or "Not found."
    if not item.id:
        return f"{item.label} isn't in Radarr/Sonarr, so there is nothing to search against. Request it first."
    ep_ids: set[int] | None = None
    if item.kind == "movie":
        params, app, label = {"movieId": item.id}, "radarr", item.label
    else:
        if season is None:
            return "For TV, give a season (and an episode for one episode)."
        if episode is not None:
            e = await media.episode(item.id, season, episode)
            if not e:
                return f"Sonarr has no S{season:02d}E{episode:02d} for {item.title}."
            params, label, ep_ids = {"episodeId": e["id"]}, f"{item.title} S{season:02d}E{episode:02d}", {e["id"]}
        else:
            params, label = {"seriesId": item.id, "seasonNumber": season}, f"{item.title} season {season}"
        app = "sonarr"
    key = (app, tuple(sorted(params.items())))
    now = time.monotonic()
    for k in [k for k, j in _JOBS.items() if j["finished"] and now - j["finished"] > _KEEP]:
        _JOBS.pop(k, None)
    job = _JOBS.get(key)
    if job is None:
        searches = await arr_searches(app, item.id, ep_ids)
        own = [s for s in searches if s["running"] and not s["everything"]]
        if own:  # a second search would only compete with it for the same indexers
            return lines(f"Not searching again for {label}: " + search_lines(app, own)[0],
                         "Wait for it to finish, then trace_title shows what it grabbed (or call this again).")
        job = {"queued": now, "started": None, "finished": None, "result": None, "error": None}
        job["task"] = asyncio.create_task(_search(job, app, params))
        _JOBS[key] = job
    if not job["finished"]:
        try:
            await asyncio.wait_for(asyncio.shield(job["task"]), timeout=_WAIT)
        except asyncio.TimeoutError:
            pass
    if not job["finished"]:
        waited = round(time.monotonic() - job["queued"])
        behind = "" if job["started"] else ", waiting for another release search to finish first"
        busy = [x for x in search_lines(app, await arr_searches(app, item.id, ep_ids)) if "library-wide" in x]
        return lines(f"Still searching for {label} ({waited} s so far{behind}): the indexers are slow to answer. The "
                     "search carries on here; tell the user, and call release_options again with the same arguments in "
                     "a minute or two for the result (kept 30 minutes).", busy)
    if job["error"]:
        _JOBS.pop(key, None)  # the next call starts a fresh search
        return f"The search for {label} failed: {job['error']}"
    age = round((time.monotonic() - job["finished"]) / 60)
    res = job["result"] or []
    ok = [r for r in res if not r.get("rejected")]
    bad = [r for r in res if r.get("rejected")]
    key = lambda r: (r.get("customFormatScore", 0), r.get("seeders") or 0)  # noqa: E731

    def row(r: dict) -> str:
        q = ((r.get("quality") or {}).get("quality") or {}).get("name", "?")
        cf = r.get("customFormatScore", 0)
        line = (f"\"{r.get('title', '?')[:100]}\" {q}, {size(r.get('size'))}, {r.get('seeders', '?')} seeders, "
                f"{r.get('indexer', '?')}, format score {cf}, {r.get('ageHours', 0):.0f} h old")
        if r.get("rejected"):
            line += " - REJECTED: " + "; ".join(r.get("rejections") or [])[:220]
        return ev.mask(line)

    took = round(job["finished"] - (job["started"] or job["queued"]))
    out = [f"Search for {label}: {len(res)} results, {len(ok)} acceptable, {len(bad)} rejected (searched in {took} s"
           + (f", {age} min ago" if age else "") + ")."]
    if ok:
        out.append("Acceptable (best first; Radarr/Sonarr would pick the top one):")
        out += ["  " + row(r) for r in sorted(ok, key=key, reverse=True)[:8]]
    if bad:
        out.append("Rejected (most seeded first):")
        out += ["  " + row(r) for r in sorted(bad, key=lambda r: r.get("seeders") or 0, reverse=True)[:10]]
    if not res:
        out.append("The indexers returned nothing. Check logs_search source=prowlarr for indexer errors.")
    return lines(out)


def register(mcp) -> None:
    mcp.tool(annotations=READ, structured_output=False)(download_queue)
    mcp.tool(annotations=READ, structured_output=False)(release_options)
