"""suggest_media: check web-found suggestions against the library before the model suggests them.

The model does the finding: it searches the web (Open WebUI's search_web) for titles that fit what the user is in
the mood for, then calls this with those candidates and the URLs it used. Without web sources the tool refuses, so
suggestions come from the web, not from the model's memory (owner, 2026-12-18: "This must use web search").

Each candidate is identified on TMDB through Seerr's search (which also knows whether it is in Plex or requested),
then, when it is in the library, Plex says whether it has been watched (the main Plex account's view state).
"""

from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import quote, urlparse

from mcp_types import ToolAnnotations

from shakedown import media, net, plex
from shakedown.util import lines, safe, when

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
MAX_CANDIDATES = 25
log = logging.getLogger("shakedown.suggest")

GROUPS = [
    ("new", "Not in the library (would need a request):"),
    ("unwatched", "In the library, not watched yet:"),
    ("started", "In the library, started but not finished:"),
    ("watched", "Already watched:"),
    ("requested", "Already requested, on the way:"),
    ("unknown", "Couldn't identify (give the exact title and year):"),
]


def _web_sources(sources: list[str]) -> list[str]:
    """Real web page URLs only: http(s), a public-looking host name (no IPs, localhost, tailnet or example hosts)."""
    out: list[str] = []
    for s in sources or []:
        s = (s or "").strip()
        try:
            u = urlparse(s)
        except ValueError:
            continue
        host = (u.hostname or "").lower()
        if u.scheme not in ("http", "https") or "." not in host or re.fullmatch(r"[\d.:]+", host):
            continue
        if host in ("localhost",) or host.endswith((".local", ".internal", ".lan", ".ts.net", ".test", ".invalid")):
            continue
        if host.split(".")[-2] in ("example",) or host.startswith("example."):
            continue
        if s not in out:
            out.append(s)
    return out


def _site(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


async def _watch_state(mi: dict, mtype: str, name: str, year: int | None, tmdb: int | None) -> tuple[str, str]:
    """(group, note) for something Seerr says is in Plex: unwatched / started / watched, from Plex's view counts."""
    key = mi.get("ratingKey")
    md = None
    if key:
        res, _ = await safe(net.plex(f"/library/metadata/{key}"), "Plex")
        md = ((res or {}).get("Metadata") or [None])[0]
    if not md:  # Seerr's link to Plex is missing or stale: find it in Plex directly
        found, _ = await safe(plex.find_movie(name, year, tmdb) if mtype == "movie"
                              else plex.find_show(name, mi.get("tvdbId"), tmdb), "Plex")
        md = (found or (None, ""))[0]
    if not md:
        return "unwatched", "Seerr says it's in Plex, but Plex didn't confirm (watch state unknown)"
    if mtype == "movie":
        if int(md.get("viewCount") or 0) > 0:
            return "watched", f"last watched {when(int(md.get('lastViewedAt') or 0) or None)}"
        if int(md.get("viewOffset") or 0) > 0:
            return "started", "started, not finished"
        return "unwatched", ""
    leaves, seen = int(md.get("leafCount") or 0), int(md.get("viewedLeafCount") or 0)
    if leaves and seen >= leaves:
        return "watched", f"all {leaves} episodes in the library watched"
    if seen:
        return "started", f"{seen} of {leaves} episodes in the library watched"
    return "unwatched", f"{leaves} episodes in the library" if leaves else ""


_KIND_TAG = re.compile(r"\s*[\[(](tv|tv series|tv show|series|show|movie|film)[\])]", re.I)


async def _check(cand: str, kind: str, sem: asyncio.Semaphore) -> dict:
    hint = _KIND_TAG.search(cand)  # "Ajin: Demi-Human (2016) [TV]": that title is the series, never the film
    if hint:
        kind = "movie" if hint.group(1).lower() in ("movie", "film") else "series"
        cand = (cand[:hint.start()] + cand[hint.end():]).strip()
    q, year = media.split_year(cand)
    async with sem:
        res, err = await safe(net.seerr(f"/search?query={quote(q, safe='')}&page=1&language=en"), "Seerr")
    if err:
        return {"group": "unknown", "line": f"{cand}: {err}"}
    scored = []
    for r in (res or {}).get("results", []):
        mtype = r.get("mediaType")
        if mtype not in ("movie", "tv") or (kind == "movie" and mtype != "movie") or (kind == "series" and mtype != "tv"):
            continue
        name = r.get("title") or r.get("name") or ""
        y = int((r.get("releaseDate") or r.get("firstAirDate") or "0")[:4] or 0) or None
        s = media._score(q, name, y, year, False, [r.get("originalTitle") or r.get("originalName") or ""])
        s += min(r.get("popularity", 0) or 0, 50) / 500  # tie-break towards the well-known one
        # TMDB's own order counts a little: it also matches translated and alternative titles, which aren't in the
        # result ("Heavenly Delusion" comes back as "Tengoku Daimakyo")
        s += 0.4 / (1 + len(scored))
        scored.append((s, r, name, y))
    scored.sort(key=lambda c: -c[0])
    if not scored or scored[0][0] < 1.0:
        return {"group": "unknown", "line": f"{cand}: not found on TMDB (through Seerr's search)"}
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.3 and not year:
        alts = ", ".join(f"{n} ({y or '?'}, {'movie' if r['mediaType'] == 'movie' else 'TV'})" for _, r, n, y in scored[:3])
        return {"group": "unknown", "line": f"{cand}: could be {alts}"}
    _, r, name, y = scored[0]
    mtype = r["mediaType"]
    label = f"{name} ({y})" if y else name
    if media.norm(name) != media.norm(q):  # say what it was asked as, so a translated or wrong match is visible
        label += f" (asked as \"{q}\")"
    tag = "movie" if mtype == "movie" else "TV"
    mi = r.get("mediaInfo") or {}
    status = mi.get("status")  # Seerr: 2 pending, 3 processing, 4 partly available, 5 available
    out = {"tmdb": (mtype, r.get("id")), "label": label}
    if status in (4, 5):
        group, note = await _watch_state(mi, mtype, name, y, r.get("id"))
        if mtype == "tv" and status == 4:
            have = sorted(s.get("seasonNumber") for s in mi.get("seasons") or [] if s.get("status") in (4, 5)
                          and s.get("seasonNumber"))
            note = (f"seasons {', '.join(map(str, have))} in the library" if have else "partly in the library") + \
                   (f"; {note}" if note else "")
        return out | {"group": group, "line": f"{label} [{tag}]" + (f": {note}" if note else "")}
    if status in (2, 3):
        state = "requested, waiting for approval" if status == 2 else "requested, being fetched or not released yet"
        return out | {"group": "requested", "line": f"{label} [{tag}]: {state}"}
    return out | {"group": "new", "line": f"{label} [{tag}]"}


async def suggest_media(mood: str, candidates: list[str], sources: list[str], kind: str = "any") -> str:
    """Check suggestions against the library before you make them. FIRST search the web (search_web) for titles that
    fit what the user is in the mood for (same style, genre, tone or makers as what they named), THEN call this with:
    mood (their words), candidates ("Title (Year) [TV]" or "Title (Year) [movie]", up to 25; the tag stops a series
    matching a film of the same name) and sources (the URLs of the web pages the candidates came from; required, never
    made up). kind: "movie", "series" or "any" (for titles without a tag). Answers, for each: not in the library
    (would need a request), in the library and not watched yet, started, already watched, or already requested."""
    srcs = _web_sources(sources)
    if not srcs:
        return ("Not checked: suggestions must come from a web search. Search the web first (search_web) for titles "
                "like this, then call suggest_media again with the result pages' URLs in sources.")
    if not (mood or "").strip():
        return "Say what the user is in the mood for (mood), in their words."
    cands: list[str] = []
    for c in candidates or []:
        c = (c or "").strip()
        if c and media.norm(c) not in {media.norm(x) for x in cands}:
            cands.append(c)
    if not cands:
        return "Give the titles you found on the web as candidates (\"Title (Year)\")."
    extra = len(cands) - MAX_CANDIDATES
    cands = cands[:MAX_CANDIDATES]
    kind = kind if kind in ("movie", "series") else "any"
    sem = asyncio.Semaphore(5)
    results = await asyncio.gather(*(_check(c, kind, sem) for c in cands))
    groups: dict[str, list[str]] = {g: [] for g, _ in GROUPS}
    seen: set = set()
    for res in results:
        if res.get("tmdb") in seen:
            continue
        if res.get("tmdb"):
            seen.add(res["tmdb"])
        groups[res["group"]].append("- " + res["line"])
    sites = sorted({_site(s) for s in srcs})
    log.info("suggest_media: %d candidates, %d sources (%s)", len(cands), len(srcs), ", ".join(sites))
    out = [f"Checked {len(cands)} title(s) for \"{mood.strip()[:200]}\" against the library (found on "
           f"{len(srcs)} web page(s): {', '.join(sites[:6])}{' ...' if len(sites) > 6 else ''}). Watched = the main Plex "
           "account."]
    for g, head in GROUPS:
        if groups[g]:
            out += [head, *groups[g]]
    if extra > 0:
        out.append(f"({extra} more candidate(s) not checked: at most {MAX_CANDIDATES} per call.)")
    out.append("Suggest mainly what they haven't got or haven't watched; say which ones they already have and which "
               "would need a request. Request one (request_title) only when they ask; don't end by offering to.")
    return lines(out)


def register(mcp) -> None:
    mcp.tool(annotations=READ, structured_output=False)(suggest_media)
