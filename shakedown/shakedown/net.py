"""HTTP access to the local apps. Everything goes to 127.0.0.1 with short timeouts; a failing app
raises AppDown, which tools turn into one line ("Radarr: no answer") instead of failing whole."""

from __future__ import annotations

import logging
from typing import Any

import httpx2

from shakedown import config

log = logging.getLogger("shakedown.net")

_client: httpx2.AsyncClient | None = None


class AppDown(Exception):
    """An app did not answer (or answered with an error). str() is a short, user-facing reason."""

    def __init__(self, app: str, reason: str):
        super().__init__(f"{app}: {reason}")
        self.app = app
        self.reason = reason


def client() -> httpx2.AsyncClient:
    global _client
    if _client is None:
        _client = httpx2.AsyncClient(timeout=httpx2.Timeout(15.0, connect=3.0), follow_redirects=False)
    return _client


async def close() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def _request(app: str, method: str, url: str, *, headers: dict | None = None, params: Any = None,
                   json: Any = None, data: Any = None, timeout: float | None = None, expect_json: bool = True) -> Any:
    try:
        r = await client().request(method, url, headers=headers, params=params, json=json, data=data,
                                   timeout=timeout if timeout is not None else httpx2.USE_CLIENT_DEFAULT)
    except httpx2.TimeoutException:
        raise AppDown(app, "no answer (timed out)") from None
    except httpx2.RequestError as e:
        raise AppDown(app, f"no answer ({type(e).__name__})") from None
    if r.status_code == 401:
        config.forget_credentials()
        raise AppDown(app, "refused the API key (401)")
    if r.status_code >= 400:
        body = r.text[:200].replace("\n", " ")
        raise AppDown(app, f"HTTP {r.status_code}: {body}")
    if not expect_json:
        return r.text
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError:
        return r.text


# --- Radarr / Sonarr / Prowlarr -------------------------------------------------------------------

async def arr(app: str, path: str, method: str = "GET", *, params: Any = None, json: Any = None,
              timeout: float | None = None) -> Any:
    base, key = config.arr(app)
    return await _request(app.capitalize(), method, base + path, headers={"X-Api-Key": key}, params=params,
                          json=json, timeout=timeout)


# --- qBittorrent (loopback, no login) --------------------------------------------------------------

async def qbit(path: str, method: str = "GET", *, params: dict | None = None, data: dict | None = None) -> Any:
    # qBittorrent 5.x leaks memory on every full torrent-list call (51 GB froze the PC on 2026-12-05):
    # torrents/info is only ever asked for specific hashes, a filter or a category.
    if path.startswith("/api/v2/torrents/info") and not (params and ({"hashes", "filter", "category"} & set(params))):
        raise ValueError("refusing a full qBittorrent torrent list (memory leak)")
    return await _request("qBittorrent", method, config.QBIT + path, params=params, data=data)


# --- Plex (local API, JSON) ------------------------------------------------------------------------

async def plex(path: str, method: str = "GET", *, params: dict | None = None, timeout: float | None = None) -> Any:
    headers = {"X-Plex-Token": config.plex_token(), "Accept": "application/json"}
    res = await _request("Plex", method, config.PLEX + path, headers=headers, params=params, timeout=timeout)
    return (res or {}).get("MediaContainer", res) if isinstance(res, dict) else res


# --- Seerr ----------------------------------------------------------------------------------------

async def seerr(path: str, method: str = "GET", *, params: Any = None, json: Any = None) -> Any:
    return await _request("Seerr", method, config.SEERR + "/api/v1" + path,
                          headers={"X-Api-Key": config.seerr_key()}, params=params, json=json)


# --- Bazarr ---------------------------------------------------------------------------------------

async def bazarr(path: str, method: str = "GET", *, params: Any = None, data: Any = None,
                 timeout: float | None = None) -> Any:
    return await _request("Bazarr", method, config.BAZARR + "/api" + path,
                          headers={"X-API-KEY": config.bazarr_key()}, params=params, data=data, timeout=timeout)


# --- host-metrics (the dashboard's local API; already does WoL and the Plex relay switch) ---------

async def host_metrics(path: str, method: str = "GET") -> Any:
    return await _request("host-metrics", method, config.HOST_METRICS + path, timeout=20.0)
