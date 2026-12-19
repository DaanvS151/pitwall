"""Find a movie or show from a loose name, and fetch what the tools need about it.

Radarr/Sonarr's own lookup search is used (0.2 s; library items come back with their id) instead of
listing the whole library (Radarr: 10 MB / 10 s). Sonarr's full series list (2 MB) is the fallback
when the lookup's metadata service is unreachable, cached for 10 minutes.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import time
from dataclasses import dataclass, field
from typing import Any

from shakedown import net

_YEAR_RE = re.compile(r"\s*[\(\[]?((?:19|20)\d{2})[\)\]]?\s*$")


@dataclass
class Item:
    kind: str                       # "movie" | "series"
    id: int | None                  # Radarr / Sonarr id; None = not in the library
    title: str
    year: int | None
    tmdb: int | None = None
    tvdb: int | None = None
    path: str | None = None
    monitored: bool | None = None
    score: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def label(self) -> str:
        return f"{self.title} ({self.year})" if self.year and str(self.year) not in self.title else self.title

    @property
    def app(self) -> str:
        return "radarr" if self.kind == "movie" else "sonarr"


def norm(s: str | None) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"^(the|a|an) ", "", s.strip())


def split_year(query: str) -> tuple[str, int | None]:
    m = _YEAR_RE.search(query)
    if m and len(query.strip()) > 4:
        return query[: m.start()].strip(), int(m.group(1))
    return query.strip(), None


def _score(q: str, title: str, year: int | None, qyear: int | None, in_lib: bool, alts: list[str]) -> float:
    nq = norm(q)
    best = 0.0
    for t in [title, *alts]:
        nt = norm(t)
        s = difflib.SequenceMatcher(None, nq, nt).ratio()
        if nq == nt:
            s += 1.0
        elif nt.startswith(nq) or nq in nt:
            s += 0.25
        best = max(best, s)
    if qyear:
        best += 0.6 if year == qyear else -0.4
    if in_lib:
        best += 0.35
    return best


def _movie(x: dict, q: str, qyear: int | None) -> Item:
    alts = [a.get("title", "") for a in (x.get("alternateTitles") or [])][:10]
    return Item("movie", x.get("id") or None, x.get("title", "?"), x.get("year") or None, tmdb=x.get("tmdbId"),
                path=x.get("path") or None, monitored=x.get("monitored"), raw=x,
                score=_score(q, x.get("title", ""), x.get("year"), qyear, bool(x.get("id")), alts))


def _series(x: dict, q: str, qyear: int | None) -> Item:
    alts = [a.get("title", "") for a in (x.get("alternateTitles") or [])][:10]
    return Item("series", x.get("id") or None, x.get("title", "?"), x.get("year") or None, tmdb=x.get("tmdbId"),
                tvdb=x.get("tvdbId"), path=x.get("path") or None, monitored=x.get("monitored"), raw=x,
                score=_score(q, x.get("title", ""), x.get("year"), qyear, bool(x.get("id")), alts))


_series_cache: tuple[float, list[dict]] | None = None


async def _all_series() -> list[dict]:
    global _series_cache
    if _series_cache and time.monotonic() - _series_cache[0] < 600:
        return _series_cache[1]
    data = await net.arr("sonarr", "/series", timeout=30)
    keep = ("id", "title", "year", "tvdbId", "tmdbId", "path", "monitored", "alternateTitles", "statistics", "status")
    slim = [{k: s.get(k) for k in keep} for s in data or []]
    _series_cache = (time.monotonic(), slim)
    return slim


async def find(query: str, kind: str | None = None, limit: int = 5) -> list[Item]:
    """Best matches for a loose name across Radarr (movies) and Sonarr (series), library items first."""
    q, qyear = split_year(query)
    jobs = []
    if kind in (None, "movie"):
        jobs.append(("movie", net.arr("radarr", "/movie/lookup", params={"term": q}, timeout=20)))
    if kind in (None, "series"):
        jobs.append(("series", net.arr("sonarr", "/series/lookup", params={"term": q}, timeout=20)))
    results = await asyncio.gather(*(j for _, j in jobs), return_exceptions=True)
    items: list[Item] = []
    for (k, _), res in zip(jobs, results):
        if isinstance(res, Exception):
            if k == "series":  # metadata service down: search the local list instead
                try:
                    items += [_series(s, q, qyear) for s in await _all_series()]
                except Exception:  # noqa: BLE001
                    pass
            continue
        conv = _movie if k == "movie" else _series
        items += [conv(x, q, qyear) for x in (res or [])[:15]]
    items.sort(key=lambda i: -i.score)
    return [i for i in items if i.score > 0.45][:limit]


def choose(items: list[Item]) -> Item | None:
    """The clear winner, or None when the top matches are too close to call."""
    if not items:
        return None
    if len(items) == 1 or items[0].score - items[1].score >= 0.3 or norm(items[0].title) != norm(items[1].title) and items[0].score >= 1.6:
        return items[0]
    return None


def choices_text(query: str, items: list[Item]) -> str:
    if not items:
        return f"Nothing matches '{query}' in Radarr or Sonarr (or their search). Check the spelling, or give a year."
    rows = [f"- {i.label} [{'movie' if i.kind == 'movie' else 'TV'}"
            + (", in library" if i.id else ", not in library") + "]" for i in items]
    return f"'{query}' could be several things. Ask the user which one, then call again with the exact title and year:\n" + "\n".join(rows)


async def resolve(query: str, kind: str | None = None) -> tuple[Item | None, str | None]:
    """(item, None) for a clear match, or (None, text for the user) when ambiguous / not found."""
    items = await find(query, kind)
    best = choose(items)
    return (best, None) if best else (None, choices_text(query, items))


# --- details ----------------------------------------------------------------------------------------

async def movie(item_id: int) -> dict:
    return await net.arr("radarr", f"/movie/{item_id}")


async def series(item_id: int) -> dict:
    return await net.arr("sonarr", f"/series/{item_id}")


async def episodes(series_id: int, season: int | None = None) -> list[dict]:
    params: dict[str, Any] = {"seriesId": series_id}
    if season is not None:
        params["seasonNumber"] = season
    return await net.arr("sonarr", "/episode", params=params) or []


async def episode(series_id: int, season: int, number: int) -> dict | None:
    for e in await episodes(series_id, season):
        if e.get("seasonNumber") == season and e.get("episodeNumber") == number:
            return e
    return None


def media_label(item: Item, season: int | None = None, number: int | None = None) -> str:
    if item.kind == "series" and season is not None:
        return f"{item.title} S{season:02d}" + (f"E{number:02d}" if number is not None else "")
    return item.label
