"""Plex lookups for the tools: which library holds a path, find a movie / show / episode, scan a folder.
Libraries on this server: 4 "Movies" (G:\\#Movies), 5 "Series" (K:\\# Series 2 and I:\\# Series)."""

from __future__ import annotations

import time
from typing import Any

from shakedown import net
from shakedown.media import norm

_sections: tuple[float, list[dict]] | None = None


async def sections() -> list[dict]:
    global _sections
    if _sections and time.monotonic() - _sections[0] < 900:
        return _sections[1]
    res = await net.plex("/library/sections")
    out = [{"key": d.get("key"), "title": d.get("title"), "type": d.get("type"),
            "paths": [l.get("path", "") for l in d.get("Location", [])],
            "refreshing": d.get("refreshing")} for d in (res or {}).get("Directory", [])]
    _sections = (time.monotonic(), out)
    return out


async def section_for(path: str) -> dict | None:
    p = (path or "").rstrip("\\").lower()
    for s in await sections():
        for loc in s["paths"]:
            l = loc.rstrip("\\").lower()
            if p == l or p.startswith(l + "\\"):
                return s
    return None


def _guids(m: dict) -> set[str]:
    return {g.get("id", "") for g in m.get("Guid", []) or []}


def _files(m: dict) -> list[str]:
    return [p.get("file", "") for media in m.get("Media", []) or [] for p in media.get("Part", []) or []]


async def _search(section_type: str, title: str) -> list[dict]:
    secs = [s for s in await sections() if s["type"] == section_type]
    found: list[dict] = []
    words = " ".join(norm(title).split()[:4])
    for s in secs:
        for q in {title, words}:
            res = await net.plex(f"/library/sections/{s['key']}/all",
                                 params={"type": 1 if section_type == "movie" else 2, "title": q, "includeGuids": 1})
            for m in (res or {}).get("Metadata", []) or []:
                if all(m.get("ratingKey") != f.get("ratingKey") for f in found):
                    m["_section"] = s["title"]
                    found.append(m)
            if found:
                break
    return found


_every: dict[str, tuple[float, list[dict]]] = {}


async def _by_id(section_type: str, ids: set[str]) -> dict | None:
    """The item whose TMDB/TVDB id is one of `ids`, from the whole library (one call per library, kept 10 minutes;
    fetched again once if it's older than a minute and has no match). For titles Plex lists differently from
    Radarr/Sonarr: on 2026-12-19 Sonarr's "Heavenly Delusion" was "Tengoku Daimakyo" in Plex, so the title search
    missed it and Shakedown said a show Plex had wasn't there."""
    for attempt in range(2):
        hit = _every.get(section_type)
        if not hit or time.monotonic() - hit[0] > (600 if attempt == 0 else 60):
            items: list[dict] = []
            for s in [s for s in await sections() if s["type"] == section_type]:
                res = await net.plex(f"/library/sections/{s['key']}/all",
                                     params={"type": 1 if section_type == "movie" else 2, "includeGuids": 1}, timeout=60)
                for m in (res or {}).get("Metadata", []) or []:
                    m["_section"] = s["title"]
                    items.append(m)
            hit = _every[section_type] = (time.monotonic(), items)
        found = next((m for m in hit[1] if _guids(m) & ids), None)
        if found:
            return found
    return None


async def find_movie(title: str, year: int | None, tmdb: int | None, path: str | None = None) -> tuple[dict | None, str]:
    """(plex item, how it was matched). Prefers the TMDB id, then the file path, then title + year; if the title
    search finds nothing, looks the TMDB id up across the whole library."""
    found = await _find_movie(title, year, tmdb, path)
    if found[0] or not tmdb:
        return found
    m = await _by_id("movie", {f"tmdb://{tmdb}"})
    return (m, "tmdb id (Plex lists it under another title)") if m else (None, "")


async def _find_movie(title: str, year: int | None, tmdb: int | None, path: str | None = None) -> tuple[dict | None, str]:
    cands = await _search("movie", title)
    for m in cands:
        if tmdb and f"tmdb://{tmdb}" in _guids(m):
            return m, "tmdb id"
    if path:
        p = path.lower()
        for m in cands:
            if any(f.lower().startswith(p.rstrip("\\") + "\\") for f in _files(m)):
                return m, "file path"
    for m in cands:
        if norm(m.get("title")) == norm(title) and (not year or m.get("year") == year):
            return m, "title and year (no TMDB id match: possible wrong match)"
    return None, ""


async def find_show(title: str, tvdb: int | None, tmdb: int | None = None) -> tuple[dict | None, str]:
    """(plex show, how it was matched): the title search first, then the TVDB/TMDB id across the whole library."""
    cands = await _search("show", title)
    for m in cands:
        g = _guids(m)
        if (tvdb and f"tvdb://{tvdb}" in g) or (tmdb and f"tmdb://{tmdb}" in g):
            return m, "tvdb/tmdb id"
    for m in cands:
        if norm(m.get("title")) == norm(title):
            return m, "title (no id match: possible wrong match)"
    ids = {x for x in (f"tvdb://{tvdb}" if tvdb else "", f"tmdb://{tmdb}" if tmdb else "") if x}
    m = await _by_id("show", ids) if ids else None
    return (m, "tvdb/tmdb id (Plex lists it under another title)") if m else (None, "")


async def show_episodes(rating_key: str) -> list[dict]:
    res = await net.plex(f"/library/metadata/{rating_key}/allLeaves")
    return (res or {}).get("Metadata", []) or []


def files(m: dict) -> list[str]:
    return _files(m)


def media_summary(m: dict) -> str:
    media = (m.get("Media") or [{}])[0]
    res = str(media.get("videoResolution") or "")
    bits = [res + "p" if res.isdigit() else res.upper(),
            media.get("videoCodec"), media.get("bitrate") and f"{media['bitrate'] / 1000:.1f} Mbps",
            media.get("audioCodec"), media.get("container")]
    return ", ".join(str(b) for b in bits if b)


async def refresh(section_key: str, folder: str) -> Any:
    """Partial scan of one folder (what plex-scan.ps1 does for each *arr import)."""
    return await net.plex(f"/library/sections/{section_key}/refresh", params={"path": folder})
