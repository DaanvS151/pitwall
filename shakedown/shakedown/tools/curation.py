"""Library clean-up: stop titles downloading (unmonitor) and delete a bad media file (owner only).

Both follow the action pattern (approval.py): plan the exact items first, ask in the approval dialog, act, then
check what changed. unmonitor_titles never deletes anything. delete_media_file is the only tool that deletes media:
one movie file or one episode file per approval, through Radarr/Sonarr (so their records stay right), never while it
is playing, and it is only registered on the owner's server (server.py), so nobody else's chat can even call it.
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import Annotated, Literal

from mcp.server.mcpserver import ElicitationResult, Resolve
from mcp_types import ToolAnnotations

from shakedown import media, net, plex
from shakedown.approval import Approve, Plan, Skip, ask_or_skip, gate, plan_once, record
from shakedown.tools.actions import _run_command, _touch_tree
from shakedown.tools.downloads import SEARCH_LOCK
from shakedown.util import lines, safe, size

ACT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)
Approval = ElicitationResult[Approve]
_REF = re.compile(r"^\s*(radarr|sonarr)\s*:\s*(\d+)\s*$", re.I)


# --- unmonitor_titles -------------------------------------------------------------------------------

async def _library_item(ref: str) -> tuple[media.Item | None, str | None]:
    """An exact library item for "radarr:812" / "sonarr:45" (policy_audit shows these) or "Title (Year)"."""
    m = _REF.match(ref)
    if m:
        app, iid = m.group(1).lower(), int(m.group(2))
        x, err = await safe(media.movie(iid) if app == "radarr" else media.series(iid), app.capitalize())
        if not x or not x.get("id"):
            return None, f"{ref}: {err or 'no such item in ' + app.capitalize()}"
        conv = media._movie if app == "radarr" else media._series
        return conv(x, x.get("title", ""), x.get("year")), None
    item, msg = await media.resolve(ref)
    if not item:
        return None, f"{ref}: {msg}"
    if not item.id:
        return None, f"{ref}: {item.label} isn't in Radarr/Sonarr, so there is nothing to unmonitor"
    return item, None


async def _plan_unmonitor(refs: tuple[str, ...]) -> Plan | Skip:
    if not refs:
        return Skip("Give the titles: the ids policy_audit shows (radarr:812, sonarr:45) or \"Title (Year)\".")
    if len(refs) > 50:
        return Skip("At most 50 titles in one go.")
    found = await asyncio.gather(*(_library_item(r) for r in refs))
    problems = [msg for _, msg in found if msg]
    if problems:
        return Skip("Not done: these aren't an exact library match. Ask the user or use the ids from policy_audit, "
                    "then call again with the whole list:\n" + "\n".join(f"- {p}" for p in problems))
    todo, rows, already, seen = [], [], [], set()
    for item, _ in found:
        if (item.app, item.id) in seen:
            continue
        seen.add((item.app, item.id))
        d = await (media.movie(item.id) if item.kind == "movie" else media.series(item.id))
        label = f"{item.label} [{item.app}:{item.id}]"
        if item.kind == "movie":
            files = "has a file (it stays)" if d.get("hasFile") else "no file"
        else:
            n = (d.get("statistics") or {}).get("episodeFileCount", 0)
            files = f"{n} episode file(s) on disk (they stay, and stay in Plex)" if n else "no episodes on disk"
        if not d.get("monitored"):
            already.append(label)
            continue
        todo.append({"app": item.app, "id": item.id, "label": label})
        rows.append(f"- {label}: {'Radarr' if item.kind == 'movie' else 'Sonarr'}, {files}")
    if not todo:
        return Skip("Nothing to do: these are already unmonitored: " + ", ".join(already))
    q = (f"switch monitoring OFF for {len(todo)} title(s), so Radarr/Sonarr stop searching for and downloading them. "
         "Their entries, files and Plex stay as they are; nothing is deleted.\n" + "\n".join(rows)
         + (f"\nAlready unmonitored (unchanged): {', '.join(already)}" if already else ""))
    return Plan(q, {"todo": todo})


async def _ask_unmonitor(items: list[str]) -> object:
    refs = tuple(items or [])
    return ask_or_skip(await plan_once(("unmonitor_titles", refs), lambda: _plan_unmonitor(refs)))


async def unmonitor_titles(approval: Annotated[Approval, Resolve(_ask_unmonitor)], items: list[str]) -> str:
    """Stop Radarr/Sonarr from searching for and downloading titles: switches monitoring off. The entry, any files and
    Plex stay; nothing is deleted. This is what "remove these from Radarr/Sonarr" means here. items: the ids
    policy_audit shows (e.g. "radarr:812", "sonarr:45"), or "Title (Year)"; up to 50 in one approval. Asks the user to
    approve first."""
    refs = tuple(items or [])
    plan = await plan_once(("unmonitor_titles", refs), lambda: _plan_unmonitor(refs))
    stop = gate("unmonitor_titles", {"items": list(refs)}, plan, approval)
    if stop:
        return stop
    todo = plan.data["todo"]  # type: ignore[union-attr]
    errors = []
    movies = [t["id"] for t in todo if t["app"] == "radarr"]
    shows = [t["id"] for t in todo if t["app"] == "sonarr"]
    if movies:
        _, err = await safe(net.arr("radarr", "/movie/editor", "PUT", json={"movieIds": movies, "monitored": False}), "Radarr")
        errors += [err] if err else []
    if shows:
        _, err = await safe(net.arr("sonarr", "/series/editor", "PUT", json={"seriesIds": shows, "monitored": False}), "Sonarr")
        errors += [err] if err else []
    rows, ok = [], 0
    for t in todo:
        x, _ = await safe(media.movie(t["id"]) if t["app"] == "radarr" else media.series(t["id"]), t["app"])
        done = bool(x) and not x.get("monitored")
        ok += done
        rows.append(f"- {t['label']}: " + ("not monitored now" if done else "STILL MONITORED" if x else "couldn't check"))
    record("unmonitor_titles", {"items": list(refs)}, f"{ok}/{len(todo)} unmonitored" + (f"; {errors}" if errors else ""))
    return lines(f"Unmonitored {ok} of {len(todo)}:", rows, [f"Error: {e}" for e in errors],
                 "policy_audit shows whether that drift is gone.")


# --- delete_media_file (owner only) -----------------------------------------------------------------

async def _playing_files() -> list[str]:
    res, _ = await safe(net.plex("/status/sessions"), "Plex")
    return [p.get("file", "") for m in (res or {}).get("Metadata", []) or []
            for med in m.get("Media", []) or [] for p in med.get("Part", []) or [] if p.get("file")]


async def _recycle_note(app: str) -> str:
    mm, _ = await safe(net.arr(app, "/config/mediamanagement"), app.capitalize())
    bin_ = (mm or {}).get("recycleBin")
    if bin_:
        days = (mm or {}).get("recycleBinCleanupDays")
        return f"it goes to {app.capitalize()}'s recycle bin ({bin_}" + (f", emptied after {days} days" if days else "") + ")"
    return "it is deleted for good (no recycle bin is set)"


async def _plan_delete(title: str, reason: str, season: int | None, episode: int | None, afterwards: str) -> Plan | Skip:
    if not (reason or "").strip():
        return Skip("Say why the copy is bad (e.g. \"cam\", \"won't play\", \"wrong language\"); it goes in the log.")
    if afterwards not in ("find_better", "stop_monitoring"):
        return Skip("afterwards must be \"find_better\" or \"stop_monitoring\".")
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return Skip(msg or "Not found.")
    if not item.id:
        return Skip(f"{item.label} isn't in the library.")
    if item.kind == "movie":
        m = await media.movie(item.id)
        f = m.get("movieFile") or {}
        if not m.get("hasFile") or not f.get("id"):
            return Skip(f"{item.label} has no file to delete.")
        t = {"app": "radarr", "file_id": f["id"], "movie_id": item.id, "folder": m.get("path"), "label": item.label}
    else:
        if season is None or episode is None:
            return Skip("For TV, give season and episode: one episode file per approval.")
        e = await media.episode(item.id, season, episode)
        code = f"S{season:02d}E{episode:02d}"
        if not e or not e.get("hasFile") or not e.get("episodeFileId"):
            return Skip(f"{item.title} {code} has no file to delete.")
        f = await net.arr("sonarr", f"/episodefile/{e['episodeFileId']}") or {}
        same = [x for x in await media.episodes(item.id, season) if x.get("episodeFileId") == e["episodeFileId"]]
        label = f"{item.title} {code}"
        if len(same) > 1:
            label += " (the same file also holds " + ", ".join(
                f"E{x['episodeNumber']:02d}" for x in same if x["id"] != e["id"]) + ")"
        s = await media.series(item.id)
        t = {"app": "sonarr", "file_id": f.get("id") or e["episodeFileId"], "series_id": item.id,
             "episode_ids": [x["id"] for x in same] or [e["id"]], "folder": s.get("path"), "label": label}
    t["path"] = f.get("path") or ""
    t["release"] = f.get("sceneName") or os.path.basename(f.get("originalFilePath") or t["path"])
    quality = ((f.get("quality") or {}).get("quality") or {}).get("name") or "?"
    if any(os.path.normcase(p) == os.path.normcase(t["path"]) for p in await _playing_files()):
        return Skip(f"Not deleting {t['label']}: someone is playing it right now. Try again when it's stopped.")
    then = {"find_better": "Then blocklist that release so it isn't grabbed again, and search for a better copy.",
            "stop_monitoring": "Then stop monitoring it, so nothing downloads it again."}[afterwards]
    q = (f"DELETE this media file ({await _recycle_note(t['app'])}). Reason: {reason.strip()}\n"
         f"- {t['label']}\n- {t['path']}\n- {size(f.get('size'))}, {quality}, release \"{t['release']}\"\n"
         f"{then} Plex rescans the folder afterwards.")
    return Plan(q, t | {"afterwards": afterwards, "reason": reason.strip()})


def _delete_key(title, reason, season, episode, afterwards) -> tuple:
    return ("delete_media_file", title, (reason or "").strip(), season, episode, afterwards)


async def _ask_delete(title: str, reason: str, season: int | None = None, episode: int | None = None,
                      afterwards: str = "find_better") -> object:
    return ask_or_skip(await plan_once(_delete_key(title, reason, season, episode, afterwards),
                                       lambda: _plan_delete(title, reason, season, episode, afterwards)))


async def _grab_history_id(d: dict) -> int | None:
    """The 'grabbed' history record of the release this file came from (marking it failed blocklists it)."""
    if d["app"] == "radarr":
        hist = await net.arr("radarr", "/history/movie", params={"movieId": d["movie_id"]}) or []
    else:
        hist = [h for h in await net.arr("sonarr", "/history/series", params={"seriesId": d["series_id"]}) or []
                if h.get("episodeId") in d["episode_ids"]]
    imports = [h for h in hist if h.get("eventType") in ("downloadFolderImported", 3)]
    hit = next((h for h in imports if os.path.normcase((h.get("data") or {}).get("importedPath") or "")
                == os.path.normcase(d["path"])), None)
    hit = hit or next((h for h in imports if d.get("release") and h.get("sourceTitle") == d["release"]), None)
    dl = (hit or {}).get("downloadId")
    grab = next((h for h in hist if dl and h.get("downloadId") == dl and h.get("eventType") in ("grabbed", 1)), None)
    return (grab or {}).get("id")


async def delete_media_file(approval: Annotated[Approval, Resolve(_ask_delete)], title: str, reason: str,
                            season: int | None = None, episode: int | None = None,
                            afterwards: Literal["find_better", "stop_monitoring"] = "find_better") -> str:
    """Delete ONE bad media file from disk: a cam or other bad copy, a file that won't play, wrong language, broken or
    harmful. One movie file, or one episode file (give season and episode), per approval; through Radarr/Sonarr so
    their records stay right; refused while it is playing. reason: why, in the user's words (logged). afterwards:
    "find_better" (default: blocklist that release and search for another copy) or "stop_monitoring". Only the owner
    can use this, and only after approving it in the dialog. Not for downloads still in the queue (replace_download)."""
    args = {"title": title, "reason": reason, "season": season, "episode": episode, "afterwards": afterwards}
    plan = await plan_once(_delete_key(title, reason, season, episode, afterwards),
                           lambda: _plan_delete(title, reason, season, episode, afterwards))
    stop = gate("delete_media_file", args, plan, approval)
    if stop:
        return stop
    d = plan.data  # type: ignore[union-attr]
    grab_id = (await safe(_grab_history_id(d), d["app"]))[0] if d["afterwards"] == "find_better" else None
    kind = "moviefile" if d["app"] == "radarr" else "episodefile"
    _, err = await safe(net.arr(d["app"], f"/{kind}/{d['file_id']}", "DELETE"), d["app"].capitalize())
    if err:
        record("delete_media_file", args, f"NOT deleted: {err}")
        return f"Not deleted: {err}"
    await asyncio.sleep(2)
    gone = not os.path.exists(d["path"]) if d["path"] else None
    notes = []
    if d["afterwards"] == "find_better":
        if grab_id:
            _, e2 = await safe(net.arr(d["app"], f"/history/failed/{grab_id}", "POST"), d["app"].capitalize())
            notes.append("That release is blocklisted." if not e2 else f"Couldn't blocklist that release: {e2}")
        else:
            notes.append("The grab isn't in the history, so that release isn't blocklisted.")
        dc, _ = await safe(net.arr(d["app"], "/config/downloadclient"), d["app"].capitalize())
        if grab_id and (dc or {}).get("autoRedownloadFailed"):
            notes.append(f"{d['app'].capitalize()} searches for another copy by itself (redownload failed is on).")
        else:
            cmd = ({"name": "MoviesSearch", "movieIds": [d["movie_id"]]} if d["app"] == "radarr"
                   else {"name": "EpisodeSearch", "episodeIds": d["episode_ids"]})
            async with SEARCH_LOCK:
                status, _ = await _run_command(d["app"], cmd)
            notes.append(f"Search for another copy: {status}.")
    else:
        if d["app"] == "radarr":
            _, e3 = await safe(net.arr("radarr", "/movie/editor", "PUT",
                                       json={"movieIds": [d["movie_id"]], "monitored": False}), "Radarr")
        else:
            _, e3 = await safe(net.arr("sonarr", "/episode/monitor", "PUT",
                                       json={"episodeIds": d["episode_ids"], "monitored": False}), "Sonarr")
        notes.append("Monitoring is off now." if not e3 else f"Couldn't switch monitoring off: {e3}")
    sec = await plex.section_for(d.get("folder") or "")
    if sec:
        await asyncio.to_thread(_touch_tree, d["folder"])
        _, e4 = await safe(plex.refresh(sec["key"], d["folder"]), "Plex")
        notes.append("Plex is rescanning the folder." if not e4 else f"Plex rescan failed: {e4}")
    record("delete_media_file", args, f"deleted {d['path']} (gone from disk: {gone}); " + " ".join(notes))
    head = f"Deleted {d['label']}: {d['path']}"
    if gone is False:
        head += " (but the file is STILL ON DISK: check Radarr/Sonarr's log)"
    return lines(head, notes, "download_queue and trace_title follow the new copy." if d["afterwards"] == "find_better" else None)


def register(mcp, owner: bool = False) -> None:
    mcp.tool(annotations=ACT, structured_output=False)(unmonitor_titles)
    if owner:
        mcp.tool(annotations=DESTRUCTIVE, structured_output=False)(delete_media_file)
