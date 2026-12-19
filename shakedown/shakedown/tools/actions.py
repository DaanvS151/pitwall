"""Actions. Each one: make a plan (exact item, already done?), ask the user in the approval dialog,
then act and report what happened. Nothing here deletes media or changes the owner's rules.

The `approval` parameter is filled by the MCP SDK (see approval.py); the model never supplies it.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import subprocess
import time
from typing import Annotated, Literal

from mcp.server.mcpserver import ElicitationResult, Resolve
from mcp_types import ToolAnnotations

from shakedown import evidence as ev
from shakedown import media, net, plex
from shakedown.approval import Approve, Plan, Skip, ask_or_skip, gate, plan_once, record
from shakedown.media import norm, split_year
from shakedown.tools.downloads import SEARCH_LOCK
from shakedown.util import lines, parse_time, safe, size, when

ACT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
NO_WINDOW = 0x08000000
Approval = ElicitationResult[Approve]


# --- search_now -------------------------------------------------------------------------------------

async def _plan_search(title: str, season: int | None, episode: int | None) -> Plan | Skip:
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return Skip(msg or "Not found.")
    if not item.id:
        return Skip(f"{item.label} isn't in {'Radarr' if item.kind == 'movie' else 'Sonarr'}: request it with request_title.")
    if item.kind == "movie":
        m = await media.movie(item.id)
        if m.get("hasFile"):
            return Skip(f"{item.label} already has a file. file_report shows what it is. Replacing an existing copy "
                        "isn't supported yet (upgrades are off by the owner's rule).")
        if not m.get("isAvailable"):
            return Skip(f"{item.label} isn't released yet by Radarr's rule (it waits for 'released'), so a search "
                        "wouldn't grab anything. Release dates: see trace_title.")
        note = "" if m.get("monitored") else (" It is not monitored, so if nothing turns up Radarr won't keep looking; "
                                              "request it in Seerr for that.")
        return Plan(f"search the indexers for \"{item.label}\" now and download the best acceptable release.{note}",
                    {"app": "radarr", "command": {"name": "MoviesSearch", "movieIds": [item.id]}, "label": item.label})
    if season is None:
        return Skip(f"Which season (and episode) of {item.label}? trace_title {item.title} shows what's missing.")
    if episode is not None:
        e = await media.episode(item.id, season, episode)
        code = f"S{season:02d}E{episode:02d}"
        if not e:
            return Skip(f"Sonarr has no {code} for {item.title}.")
        if e.get("hasFile"):
            return Skip(f"{item.title} {code} is already downloaded. trace_title shows whether Plex has it.")
        aired = parse_time(e.get("airDateUtc"))
        if not aired or aired > dt.datetime.now().astimezone():
            return Skip(f"{item.title} {code} hasn't aired yet ({when(e.get('airDateUtc'))}); anything offered "
                        "before that is a fake.")
        note = "" if e.get("monitored") else " (it isn't monitored, so Sonarr won't keep looking if nothing turns up)"
        return Plan(f"search for {item.title} {code} \"{e.get('title', '')}\" now and download the best acceptable "
                    f"release{note}.", {"app": "sonarr", "command": {"name": "EpisodeSearch", "episodeIds": [e["id"]]},
                                        "label": f"{item.title} {code}"})
    eps = await media.episodes(item.id, season)
    now = dt.datetime.now().astimezone()
    missing = [e for e in eps if not e.get("hasFile") and (parse_time(e.get("airDateUtc")) or now) < now]
    if not missing:
        return Skip(f"Nothing aired is missing in season {season} of {item.title}.")
    if len(missing) == 1:
        e = missing[0]
        return await _plan_search(title, season, e["episodeNumber"])
    unmon = sum(1 for e in missing if not e.get("monitored"))
    cmd = {"name": "EpisodeSearch", "episodeIds": [e["id"] for e in missing]}
    return Plan(f"search for the {len(missing)} missing aired episodes of {item.title} season {season} now"
                + (f" ({unmon} of them aren't monitored)" if unmon else "") + ".",
                {"app": "sonarr", "command": cmd, "label": f"{item.title} season {season}"})


async def _ask_search(title: str, season: int | None = None, episode: int | None = None) -> object:
    return ask_or_skip(await plan_once(("search_now", title, season, episode), lambda: _plan_search(title, season, episode)))


async def _run_command(app: str, command: dict, wait: float = 90) -> tuple[str, dict | None]:
    started = await net.arr(app, "/command", "POST", json=command)
    cid = (started or {}).get("id")
    deadline = time.monotonic() + wait
    status = started
    while cid and time.monotonic() < deadline:
        await asyncio.sleep(3)
        status, _ = await safe(net.arr(app, f"/command/{cid}"), app)
        if status and status.get("status") in ("completed", "failed", "aborted", "cancelled"):
            break
    return (status or {}).get("status", "?"), status


async def search_now(approval: Annotated[Approval, Resolve(_ask_search)], title: str, season: int | None = None,
                     episode: int | None = None) -> str:
    """Search now for something missing: a movie, one TV episode ("S04E03 of X is missing, get it"), or
    the missing aired episodes of a season (give season without episode). Downloads the best acceptable
    release. Asks the user to approve first. Not for titles outside the library (use request_title)."""
    args = {"title": title, "season": season, "episode": episode}
    plan = await plan_once(("search_now", title, season, episode), lambda: _plan_search(title, season, episode))
    stop = gate("search_now", args, plan, approval)
    if stop:
        return stop
    d = plan.data  # type: ignore[union-attr]
    t0 = dt.datetime.now(dt.timezone.utc)
    async with SEARCH_LOCK:
        status, res = await _run_command(d["app"], d["command"])
    await asyncio.sleep(2)
    queue, _ = await safe(net.arr(d["app"], "/queue", params={"pageSize": 50}), d["app"])
    ids = set(d["command"].get("movieIds") or d["command"].get("episodeIds") or [])
    new = [q for q in (queue or {}).get("records", [])
           if (q.get("movieId") in ids or q.get("episodeId") in ids)]
    record("search_now", args, f"search {status}; {len(new)} in queue")
    if new:
        return lines(f"Searched {d['label']}: grabbed and downloading:",
                     [f"- \"{q.get('title', '?')}\" ({size(q.get('size'))})" for q in new[:5]],
                     "Follow it with download_queue.")
    if status != "completed":
        return f"Search for {d['label']} is {status} (it can take a minute or two). Check download_queue shortly."
    return (f"Searched {d['label']}: nothing acceptable was grabbed. release_options shows what the indexers have "
            "and why each release is rejected.")


# --- request_title ----------------------------------------------------------------------------------

async def _plan_request(title: str, kind: str, seasons: list[int] | None) -> Plan | Skip:
    q, year = split_year(title)
    from urllib.parse import quote
    res = await net.seerr(f"/search?query={quote(q, safe='')}&page=1&language=en")  # Seerr rejects '+' for spaces
    cands = []
    for r in (res or {}).get("results", []):
        if r.get("mediaType") not in ("movie", "tv") or (kind == "movie" and r.get("mediaType") != "movie") or \
                (kind == "series" and r.get("mediaType") != "tv"):
            continue
        name = r.get("title") or r.get("name") or ""
        y = int((r.get("releaseDate") or r.get("firstAirDate") or "0")[:4] or 0) or None
        s = media._score(q, name, y, year, False, [r.get("originalTitle") or r.get("originalName") or ""])
        s += min(r.get("popularity", 0) or 0, 50) / 500  # tie-break towards the well-known one
        cands.append((s, r, name, y))
    cands.sort(key=lambda c: -c[0])
    if not cands:
        return Skip(f"Seerr finds nothing called '{title}'.")
    if len(cands) > 1 and cands[0][0] - cands[1][0] < 0.3 and not year:
        rows = [f"- {n} ({y or '?'}) [{'movie' if r['mediaType'] == 'movie' else 'TV'}]" for _, r, n, y in cands[:5]]
        return Skip(f"'{title}' could be several things. Ask which one, then call again with the year:\n" + "\n".join(rows))
    _, r, name, y = cands[0]
    label = f"{name} ({y})" if y else name
    mi = r.get("mediaInfo") or {}
    mtype = r["mediaType"]
    failed = [x for x in mi.get("requests") or [] if x.get("status") == 4]
    if failed:
        return Plan(f"retry the FAILED Seerr request #{failed[0]['id']} for \"{label}\" (it didn't reach "
                    f"{'Radarr' if mtype == 'movie' else 'Sonarr'} last time).", {"retry": failed[0]["id"], "label": label})
    if mi.get("status") == 5:
        return Skip(f"\"{label}\" is already available in Plex.")
    if mtype == "movie":
        if mi.get("status") in (2, 3):
            return Skip(f"\"{label}\" is already requested ({ev.SEERR_MEDIA.get(mi.get('status'))}). trace_title shows where it is.")
        return Plan(f"request the movie \"{label}\" in Seerr; Radarr then searches for it right away.",
                    {"body": {"mediaType": "movie", "mediaId": r["id"]}, "label": label})
    info = await net.seerr(f"/tv/{r['id']}")
    have = [s.get("seasonNumber") for s in info.get("seasons") or [] if s.get("seasonNumber")]
    done = {s.get("seasonNumber") for s in (mi.get("seasons") or []) if s.get("status") in (2, 3, 4, 5)}
    want = sorted(set(seasons or have) - done)
    bad = [s for s in (seasons or []) if s not in have]
    if bad:
        return Skip(f"\"{label}\" has seasons {have}; there is no season {bad}.")
    if not want:
        return Skip(f"All those seasons of \"{label}\" are already requested or available.")
    return Plan(f"request season{'s' if len(want) > 1 else ''} {', '.join(map(str, want))} of the show \"{label}\" in "
                "Seerr; Sonarr then searches for the aired episodes.",
                {"body": {"mediaType": "tv", "mediaId": r["id"], "seasons": want}, "label": label})


async def _ask_request(title: str, kind: str = "any", seasons: list[int] | None = None) -> object:
    key = ("request_title", title, kind, tuple(seasons or []))
    return ask_or_skip(await plan_once(key, lambda: _plan_request(title, kind, seasons)))


async def request_title(approval: Annotated[Approval, Resolve(_ask_request)], title: str, kind: str = "any",
                        seasons: list[int] | None = None) -> str:
    """Request a movie or show through Seerr (the normal request route and rules), e.g. after working out
    which title the user means. kind: "movie", "series" or "any". For TV, seasons (e.g. [4]); omit for all
    seasons not yet requested. Retries a FAILED request instead of making a duplicate. Asks approval first."""
    args = {"title": title, "kind": kind, "seasons": seasons}
    plan = await plan_once(("request_title", title, kind, tuple(seasons or [])), lambda: _plan_request(title, kind, seasons))
    stop = gate("request_title", args, plan, approval)
    if stop:
        return stop
    d = plan.data  # type: ignore[union-attr]
    if d.get("retry"):
        res = await net.seerr(f"/request/{d['retry']}/retry", "POST")
    else:
        res = await net.seerr("/request", "POST", json=d["body"])
    status = ev.SEERR_REQUEST.get((res or {}).get("status"), (res or {}).get("status"))
    record("request_title", args, f"request #{(res or {}).get('id')} {status}")
    return (f"Requested \"{d['label']}\" in Seerr (request #{(res or {}).get('id')}, {status}). "
            "Radarr/Sonarr will search for it; trace_title follows it.")


# --- fetch_subtitles --------------------------------------------------------------------------------

async def _plan_subs(title: str, season: int | None, episode: int | None, language: str) -> Plan | Skip:
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return Skip(msg or "Not found.")
    if not item.id:
        return Skip(f"{item.label} isn't in the library.")
    if item.kind == "movie":
        m = await media.movie(item.id)
        if not m.get("hasFile"):
            return Skip(f"{item.label} has no file yet, so there's nothing to subtitle.")
        return Plan(f"have Bazarr search and download '{language}' subtitles for \"{item.label}\", then let Plex "
                    "rescan its folder so the subtitle shows up.",
                    {"kind": "movie", "radarrid": item.id, "folder": m.get("path"), "label": item.label})
    if season is None or episode is None:
        return Skip("For TV, give season and episode.")
    e = await media.episode(item.id, season, episode)
    code = f"S{season:02d}E{episode:02d}"
    if not e or not e.get("hasFile"):
        return Skip(f"{item.title} {code} has no file yet.")
    s = await media.series(item.id)
    return Plan(f"have Bazarr search and download '{language}' subtitles for {item.title} {code}, then let Plex "
                "rescan the show's folder so the subtitle shows up.",
                {"kind": "episode", "seriesid": item.id, "episodeid": e["id"], "folder": s.get("path"),
                 "label": f"{item.title} {code}"})


async def _ask_subs(title: str, season: int | None = None, episode: int | None = None, language: str = "en") -> object:
    key = ("fetch_subtitles", title, season, episode, language)
    return ask_or_skip(await plan_once(key, lambda: _plan_subs(title, season, episode, language)))


def _touch_tree(folder: str) -> int:
    """Mark the folder (and its subfolders) as changed: Docker's writes on exFAT don't, so Plex skips it."""
    n = 0
    now = time.time()
    for root, dirs, _ in os.walk(folder):
        try:
            os.utime(root, (now, now))
            n += 1
        except OSError:
            pass
        if n > 200:
            break
    return n


async def fetch_subtitles(approval: Annotated[Approval, Resolve(_ask_subs)], title: str, season: int | None = None,
                          episode: int | None = None, language: str = "en") -> str:
    """Have Bazarr search for and download subtitles for one movie or one TV episode (language as a 2-letter
    code, default "en"), then make Plex pick them up. Asks approval first."""
    args = {"title": title, "season": season, "episode": episode, "language": language}
    plan = await plan_once(("fetch_subtitles", title, season, episode, language),
                           lambda: _plan_subs(title, season, episode, language))
    stop = gate("fetch_subtitles", args, plan, approval)
    if stop:
        return stop
    d = plan.data  # type: ignore[union-attr]
    common = {"language": language, "forced": "False", "hi": "False"}
    if d["kind"] == "movie":
        _, err = await safe(net.bazarr("/movies/subtitles", "PATCH", params={"radarrid": d["radarrid"], **common},
                                       timeout=180), "Bazarr")
        after, _ = await safe(ev.bazarr_movie(d["radarrid"]), "Bazarr")
    else:
        _, err = await safe(net.bazarr("/episodes/subtitles", "PATCH",
                                       params={"seriesid": d["seriesid"], "episodeid": d["episodeid"], **common},
                                       timeout=180), "Bazarr")
        after, _ = await safe(ev.bazarr_episode(d["episodeid"]), "Bazarr")
    providers_note = ""
    if after and after.get("missing_subtitles"):
        prov, _ = await safe(net.bazarr("/providers"), "Bazarr")
        rows = (prov or {}).get("data", []) if isinstance(prov, dict) else []
        down = [f"{p.get('name')} (retry {p.get('retry')}; {p.get('status')})" for p in rows
                if p.get("status") and str(p.get("status")).lower() not in ("good", "ok", "")]
        providers_note = ("Nothing found right now. Subtitle sources paused: " + "; ".join(down) + "."
                          if down else "Nothing found right now: none of the subtitle sources had a match.")
    touched = await asyncio.to_thread(_touch_tree, d["folder"]) if d.get("folder") else 0
    sec = await plex.section_for(d.get("folder") or "")
    if sec:
        await safe(plex.refresh(sec["key"], d["folder"]), "Plex")
    record("fetch_subtitles", args, f"bazarr {'error: ' + err if err else 'done'}; plex scan {'yes' if sec else 'no'}")
    return lines(f"Bazarr {'reported: ' + err if err else 'finished'} for {d['label']}.", ev.subs_line(after),
                 providers_note,
                 f"Plex asked to rescan {d['folder']} ({touched} folder(s) marked changed)." if sec else
                 "Plex not asked: the folder isn't in a Plex library.")


# --- refresh_plex -----------------------------------------------------------------------------------

async def _plan_refresh(title: str) -> Plan | Skip:
    item, msg = await media.resolve(title)
    if not item:
        return Skip(msg or "Not found.")
    if not item.id or not item.path:
        return Skip(f"{item.label} has no folder in the library.")
    sec = await plex.section_for(item.path)
    if not sec:
        return Skip(f"The folder {item.path} isn't inside any Plex library, so Plex can't see it. That's a library "
                    "setup issue for the owner.")
    if not os.path.isdir(item.path):
        return Skip(f"The folder {item.path} doesn't exist on disk.")
    return Plan(f"have Plex rescan the folder of \"{item.label}\" ({item.path}) in its '{sec['title']}' library, "
                "marking it changed so new files and subtitles are picked up.",
                {"section": sec["key"], "folder": item.path, "label": item.label})


async def _ask_refresh(title: str) -> object:
    return ask_or_skip(await plan_once(("refresh_plex", title), lambda: _plan_refresh(title)))


async def refresh_plex(approval: Annotated[Approval, Resolve(_ask_refresh)], title: str) -> str:
    """Make Plex rescan one movie's or show's folder (not the whole library): for "it downloaded but Plex
    doesn't show it" or a subtitle Plex doesn't list. Asks approval first."""
    plan = await plan_once(("refresh_plex", title), lambda: _plan_refresh(title))
    stop = gate("refresh_plex", {"title": title}, plan, approval)
    if stop:
        return stop
    d = plan.data  # type: ignore[union-attr]
    touched = await asyncio.to_thread(_touch_tree, d["folder"])
    _, err = await safe(plex.refresh(d["section"], d["folder"]), "Plex")
    record("refresh_plex", {"title": title}, err or "scan requested")
    if err:
        return f"Plex didn't accept the scan: {err}"
    return (f"Plex is rescanning {d['folder']} ({touched} folder(s) marked changed). It usually takes under a "
            "minute; trace_title then shows whether Plex lists it.")


# --- replace_download -------------------------------------------------------------------------------

async def _plan_replace(title: str, season: int | None, episode: int | None) -> Plan | Skip:
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return Skip(msg or "Not found.")
    if not item.id:
        return Skip(f"{item.label} isn't in the library.")
    if item.kind == "movie":
        queue = await net.arr("radarr", "/queue/details", params={"movieId": item.id}) or []
        app, label = "radarr", item.label
    else:
        queue = await net.arr("sonarr", "/queue/details", params={"seriesId": item.id}) or []
        if season is not None:
            queue = [q for q in queue if (q.get("episode") or {}).get("seasonNumber", q.get("seasonNumber")) == season
                     or q.get("seasonNumber") == season]
        if episode is not None:
            e = await media.episode(item.id, season or 0, episode)
            queue = [q for q in queue if e and q.get("episodeId") == e["id"]]
        app, label = "sonarr", media.media_label(item, season, episode)
    rels = {}
    for q in queue:
        rels.setdefault(q.get("downloadId"), q)
    if not rels:
        return Skip(f"Nothing for {label} is in the download queue.")
    if len(rels) > 1:
        rows = [f"- \"{q.get('title')}\"" for q in rels.values()]
        return Skip(f"{len(rels)} downloads match {label}; say which season/episode:\n" + "\n".join(rows))
    q = next(iter(rels.values()))
    return Plan(f"remove the download \"{q.get('title')}\" for {label} from qBittorrent (with its partial files), "
                "blocklist that release so it isn't picked again, and search for a different one.",
                {"app": app, "queue_id": q["id"], "release": q.get("title"), "label": label})


async def _ask_replace(title: str, season: int | None = None, episode: int | None = None) -> object:
    return ask_or_skip(await plan_once(("replace_download", title, season, episode),
                                       lambda: _plan_replace(title, season, episode)))


async def replace_download(approval: Annotated[Approval, Resolve(_ask_replace)], title: str, season: int | None = None,
                           episode: int | None = None) -> str:
    """For a download that is stuck, fake or bad while still in the queue: remove it, blocklist that release
    and search for another. Never touches files already imported. Asks approval first."""
    args = {"title": title, "season": season, "episode": episode}
    plan = await plan_once(("replace_download", title, season, episode), lambda: _plan_replace(title, season, episode))
    stop = gate("replace_download", args, plan, approval)
    if stop:
        return stop
    d = plan.data  # type: ignore[union-attr]
    async with SEARCH_LOCK:
        _, err = await safe(net.arr(d["app"], f"/queue/{d['queue_id']}", "DELETE",
                                    params={"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"}),
                            d["app"])
    record("replace_download", args, err or f"removed + blocklisted {d['release']}")
    if err:
        return f"Couldn't remove it: {err}"
    return (f"Removed and blocklisted \"{d['release']}\"; {d['app'].capitalize()} is searching for another release "
            f"of {d['label']}. download_queue shows what it picks.")


# --- restart_app ------------------------------------------------------------------------------------

AppName = Literal["radarr", "sonarr", "prowlarr", "bazarr", "seerr", "qbittorrent", "plex"]
EFFECT = {
    "radarr": "Radarr (Windows service; back in about 30 s, downloads keep going)",
    "sonarr": "Sonarr (Windows service; back in about 30 s, downloads keep going)",
    "prowlarr": "Prowlarr (indexer manager; searches pause for about 30 s)",
    "bazarr": "Bazarr (Docker container; subtitles pause for about 30 s)",
    "seerr": "Seerr (Docker container; requests pause for about 30 s, friends can't reach it meanwhile)",
    "qbittorrent": "qBittorrent (downloads pause for about a minute and resume after)",
    "plex": "Plex (nobody is watching now; Plex is unavailable for about a minute)",
}


async def _plan_restart(app: str) -> Plan | Skip:
    if app not in EFFECT:
        return Skip(f"Unknown app '{app}'. One of: {', '.join(EFFECT)}.")
    if app == "plex":
        res, err = await safe(net.plex("/status/sessions"), "Plex")
        if res and res.get("Metadata"):
            who = ", ".join(sorted({(m.get("User") or {}).get("title", "?") for m in res["Metadata"]}))
            return Skip(f"Not restarting Plex: {len(res['Metadata'])} stream(s) playing ({who}). Try when nobody is watching.")
    return Plan(f"restart {EFFECT[app]}.", {"app": app})


async def _ask_restart(app: str) -> object:
    return ask_or_skip(await plan_once(("restart_app", app), lambda: _plan_restart(app)))


def _proc_path(name: str) -> str | None:
    import psutil
    for p in psutil.process_iter(["name", "exe"]):
        if (p.info.get("name") or "").lower() == name.lower():
            return p.info.get("exe")
    return None


def _stop_and_start(name: str, default: str, graceful_cmd: list[str] | None) -> str:
    import psutil
    exe = _proc_path(name) or default
    procs = [p for p in psutil.process_iter(["name"]) if (p.info.get("name") or "").lower() == name.lower()]
    if graceful_cmd:
        subprocess.run(graceful_cmd, capture_output=True, timeout=30, creationflags=NO_WINDOW)
    gone, alive = psutil.wait_procs(procs, timeout=60)
    for p in alive:
        p.kill()
    # DETACHED_PROCESS + NORMAL_PRIORITY_CLASS: the scheduled task runs below normal priority, and a child
    # would inherit that (Plex transcoding slower under load).
    subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=0x00000008 | 0x00000020 | NO_WINDOW)
    return exe


async def _restart(app: str) -> str:
    if app in ("radarr", "sonarr", "prowlarr"):
        before = (await net.arr(app, "/system/status") or {}).get("startTime")
        await net.arr(app, "/system/restart", "POST")
        for _ in range(30):
            await asyncio.sleep(3)
            st, _ = await safe(net.arr(app, "/system/status", timeout=5), app)
            if st and st.get("startTime") != before:
                return f"{app.capitalize()} restarted and is answering again (version {st.get('version')})."
        return f"{app.capitalize()} was asked to restart but isn't answering yet after 90 s; check server_overview."
    if app in ("bazarr", "seerr"):
        res = await asyncio.to_thread(subprocess.run, ["docker", "restart", app], capture_output=True, text=True,
                                      timeout=120, creationflags=NO_WINDOW)
        return f"docker restart {app}: {'done' if res.returncode == 0 else 'FAILED ' + res.stderr.strip()[:200]}"
    if app == "qbittorrent":
        try:
            await net.qbit("/api/v2/app/shutdown", "POST")
        except Exception:  # noqa: BLE001
            pass
        exe = await asyncio.to_thread(_stop_and_start, "qbittorrent.exe", r"C:\Program Files\qBittorrent\qbittorrent.exe", None)
        for _ in range(20):
            await asyncio.sleep(3)
            v, _ = await safe(net.qbit("/api/v2/app/version"), "qBittorrent")
            if v:
                return f"qBittorrent restarted ({exe}), web API answering ({v})."
        return "qBittorrent was restarted but its web API isn't answering yet; the 5-minute watchdog also starts it."
    if app == "plex":
        exe = await asyncio.to_thread(_stop_and_start, "Plex Media Server.exe",
                                      r"C:\Program Files\Plex\Plex Media Server\Plex Media Server.exe",
                                      ["taskkill", "/im", "Plex Media Server.exe"])
        for _ in range(30):
            await asyncio.sleep(3)
            ok, _ = await safe(net.plex("/identity", timeout=5), "Plex")
            if ok:
                return f"Plex restarted ({exe}) and is answering again."
        return "Plex was restarted but isn't answering yet; the watchdog restarts it within 5 minutes if needed."
    return "Unknown app."


async def restart_app(approval: Annotated[Approval, Resolve(_ask_restart)], app: AppName) -> str:
    """Restart one app that is stuck or misbehaving: radarr, sonarr, prowlarr, bazarr, seerr, qbittorrent or
    plex. Refuses Plex while anyone is watching. Asks approval first."""
    plan = await plan_once(("restart_app", app), lambda: _plan_restart(app))
    stop = gate("restart_app", {"app": app}, plan, approval)
    if stop:
        return stop
    try:
        msg = await _restart(app)
    except Exception as e:  # noqa: BLE001
        msg = f"Restart of {app} failed: {type(e).__name__}: {str(e)[:200]}"
    record("restart_app", {"app": app}, msg)
    return msg


# --- Plex relay, wake WORKSTATION, health check ------------------------------------------------------

async def _plan_relay(mode: str) -> Plan | Skip:
    if mode == "on":
        return Plan("switch Plex's own relay ON by hand (the 2 Mbps emergency route for remote viewers). It stays on "
                    "until it's set back to auto.", {"path": "/plex-relay/on"})
    if mode == "auto":
        return Plan("hand Plex's own relay back to automatic: it goes off once the Oracle relay answers and nobody "
                    "has used Plex's relay for 10 minutes.", {"path": "/plex-relay/auto"})
    return Skip("mode must be 'on' or 'auto'.")


async def _ask_relay(mode: str) -> object:
    return ask_or_skip(await plan_once(("plex_relay", mode), lambda: _plan_relay(mode)))


async def plex_relay(approval: Annotated[Approval, Resolve(_ask_relay)], mode: Literal["on", "auto"]) -> str:
    """Plex's own relay (slow 2 Mbps emergency route for remote viewers): "on" by hand, or back to "auto"
    (host-metrics switches it on when the Oracle relay fails). Same as the dashboard button. Asks approval."""
    plan = await plan_once(("plex_relay", mode), lambda: _plan_relay(mode))
    stop = gate("plex_relay", {"mode": mode}, plan, approval)
    if stop:
        return stop
    res, err = await safe(net.host_metrics(plan.data["path"], "POST"), "host-metrics")  # type: ignore[union-attr]
    record("plex_relay", {"mode": mode}, err or str(res)[:200])
    return err or (res or {}).get("message") or str(res)


async def _plan_wake() -> Plan | Skip:
    st, err = await safe(net.host_metrics("/workstation"), "host-metrics")
    if st and st.get("state") == "On":
        return Skip("WORKSTATION is already on.")
    return Plan("wake WORKSTATION (Wake-on-LAN from MEDIASERVER). It takes about a minute to come up.", {})


async def _ask_wake() -> object:
    return ask_or_skip(await plan_once(("wake_workstation",), _plan_wake))


async def wake_workstation(approval: Annotated[Approval, Resolve(_ask_wake)]) -> str:
    """Wake the WORKSTATION PC (the local AI engine) with Wake-on-LAN. Asks approval first."""
    plan = await plan_once(("wake_workstation",), _plan_wake)
    stop = gate("wake_workstation", {}, plan, approval)
    if stop:
        return stop
    res, err = await safe(net.host_metrics("/wake/workstation", "POST"), "host-metrics")
    record("wake_workstation", {}, err or str(res)[:200])
    return err or (res or {}).get("message") or str(res)


def _run_task(name: str) -> None:
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        svc = win32com.client.Dispatch("Schedule.Service")
        svc.Connect()
        svc.GetFolder("\\").GetTask(name).Run(None)
    finally:
        pythoncom.CoUninitialize()


async def _plan_check() -> Plan | Skip:
    return Plan("run the full health check now (check-stack). It also removes any fake downloads it finds and sends "
                "a phone alert for anything newly failing. Takes 1-3 minutes.", {})


async def _ask_check() -> object:
    return ask_or_skip(await plan_once(("run_health_check",), _plan_check))


async def run_health_check(approval: Annotated[Approval, Resolve(_ask_check)]) -> str:
    """Run the owner's full hourly health check (check-stack) right now and return what fails. Use when
    the last report (in server_overview) is too old to trust. Asks approval first."""
    from shakedown import config
    plan = await plan_once(("run_health_check",), _plan_check)
    stop = gate("run_health_check", {}, plan, approval)
    if stop:
        return stop
    report = config.DOCKER / "stack-report.txt"
    before = report.stat().st_mtime if report.exists() else 0
    await asyncio.to_thread(_run_task, "Media - post-boot check")
    for _ in range(80):
        await asyncio.sleep(3)
        if report.exists() and report.stat().st_mtime > before:
            await asyncio.sleep(2)
            break
    else:
        record("run_health_check", {}, "no new report within 4 min")
        return "The check started but hasn't written a new report within 4 minutes; look again with server_overview later."
    text = report.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    if any(l.startswith("FAIL") for l in text) and "second try" not in (text[-1] if text else ""):
        # check-stack re-checks anything newly failing 60 s later and only alerts if it fails twice
        first = report.stat().st_mtime
        for _ in range(50):
            await asyncio.sleep(3)
            if report.stat().st_mtime > first:
                await asyncio.sleep(2)
                break
        text = report.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    fails = [" ".join(l.split()) for l in text if l.startswith("FAIL")]
    record("run_health_check", {}, f"{len(fails)} failed")
    return lines(f"Health check finished: {'ALL CHECKS PASSED' if not fails else str(len(fails)) + ' FAILED'}.",
                 fails, text[-1] if text else "")


def register(mcp) -> None:
    for fn in (search_now, request_title, fetch_subtitles, refresh_plex, replace_download, restart_app, plex_relay,
               wake_workstation, run_health_check):
        mcp.tool(annotations=ACT, structured_output=False)(fn)
