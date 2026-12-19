"""Print the SHAPE (keys + a few short values) of the app APIs Shakedown uses. Read-only.
Run on MEDIASERVER from the app folder: .venv\\Scripts\\python.exe tests\\probe.py [name ...]"""

from __future__ import annotations

import asyncio
import json
import sys
import time

sys.path.insert(0, ".")
from shakedown import net  # noqa: E402


def shape(x, depth=0, maxd=3):
    if depth >= maxd:
        return type(x).__name__
    if isinstance(x, dict):
        return {k: shape(v, depth + 1, maxd) for k, v in list(x.items())[:40]}
    if isinstance(x, list):
        return [shape(x[0], depth + 1, maxd), f"... {len(x)} items"] if x else []
    if isinstance(x, str):
        return x[:40]
    return x


PROBES = {
    "plex_history": lambda: net.plex("/status/sessions/history/all",
                                     params={"sort": "viewedAt:desc", "viewedAt>": int(time.time()) - 3 * 86400,
                                             "X-Plex-Container-Size": 2, "X-Plex-Container-Start": 0}),
    "plex_accounts": lambda: net.plex("/accounts"),
    "plex_sections": lambda: net.plex("/library/sections"),
    "plex_recent": lambda: net.plex("/library/recentlyAdded", params={"X-Plex-Container-Size": 1, "X-Plex-Container-Start": 0}),
    "plex_sessions": lambda: net.plex("/status/sessions"),
    "seerr_requests": lambda: net.seerr("/request", params={"take": 2, "skip": 0, "sort": "added"}),
    "radarr_calendar": lambda: net.arr("radarr", "/calendar", params={"start": "2026-12-01", "end": "2027-01-31"}),
    "sonarr_calendar": lambda: net.arr("sonarr", "/calendar", params={"start": "2026-12-17", "end": "2026-12-24", "includeSeries": "true"}),
    "sonarr_queue": lambda: net.arr("sonarr", "/queue", params={"pageSize": 2, "includeSeries": "true", "includeEpisode": "true"}),
    "radarr_queue": lambda: net.arr("radarr", "/queue", params={"pageSize": 2, "includeMovie": "true"}),
    "radarr_history": lambda: net.arr("radarr", "/history", params={"pageSize": 3, "sortKey": "date", "sortDirection": "descending"}),
    "radarr_moviefile": lambda: net.arr("radarr", "/moviefile", params={"movieId": 1}),
    "bazarr_movies": lambda: net.bazarr("/movies", params={"start": 0, "length": 1}),
    "bazarr_episodes_wanted": lambda: net.bazarr("/episodes/wanted", params={"start": 0, "length": 1}),
    "bazarr_providers": lambda: net.bazarr("/providers"),
    "bazarr_languages": lambda: net.bazarr("/system/languages/profiles"),
}


async def main() -> None:
    names = sys.argv[1:] or list(PROBES)
    for n in names:
        try:
            res = await PROBES[n]()
            print(f"=== {n}\n{json.dumps(shape(res), ensure_ascii=True)[:2500]}")
        except Exception as e:  # noqa: BLE001
            print(f"=== {n}\nERROR {type(e).__name__}: {e}")
    await net.close()


asyncio.run(main())
