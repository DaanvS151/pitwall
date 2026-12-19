"""Paths, ports and credentials. Credentials are read from where the apps keep them, at use time,
and never leave this machine (they are only sent to 127.0.0.1)."""

from __future__ import annotations

import os
import re
import secrets
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

ROOT = Path(os.environ.get("SHAKEDOWN_ROOT", r"C:\Users\MEDIASERVER\shakedown"))
LOGS = ROOT / "logs"
DOCKER = Path(r"C:\Users\MEDIASERVER\docker")  # the media-stack ops repo (logs and state files live here)
PORT = int(os.environ.get("SHAKEDOWN_PORT", "8765"))
TAILNET_HOST = "mediaserver.tailbd2723.ts.net"

HOST_METRICS = "http://127.0.0.1:9182"
QBIT = "http://127.0.0.1:8080"
PLEX = "http://127.0.0.1:32400"
SEERR = "http://127.0.0.1:5055"
BAZARR = "http://127.0.0.1:6767"
BAZARR_CONTAINER = "bazarr"

ARR_API = {"radarr": "v3", "sonarr": "v3", "prowlarr": "v1"}
ARR_DIR = {"radarr": "Radarr", "sonarr": "Sonarr", "prowlarr": "Prowlarr"}


def bearer_token() -> str:
    """The token Open WebUI must send. Created on first start; kept next to the app."""
    f = ROOT / "token.txt"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(32), encoding="ascii")
    return f.read_text(encoding="ascii").strip()


def wake_token() -> str:
    """Separate token for the Pitwall dashboard's Wake button: it opens only the two wake routes."""
    f = ROOT / "wake-token.txt"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(32), encoding="ascii")
    return f.read_text(encoding="ascii").strip()


def owner_ids() -> frozenset[str]:
    """Open WebUI user ids whose chats get the owner's tools (delete_media_file): one per line in owner-ids.txt next
    to the app (# comments allowed). Open WebUI sends the chatting user's id in X-Shakedown-User. Read at start-up;
    no file = nobody gets the owner's tools."""
    try:
        text = (ROOT / "owner-ids.txt").read_text(encoding="utf-8")
    except OSError:
        return frozenset()
    return frozenset(l.strip() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#"))


@lru_cache(maxsize=None)
def arr(app: str) -> tuple[str, str]:
    """(base_url, api_key) for radarr / sonarr / prowlarr, from the app's own config.xml."""
    root = ET.parse(Path(r"C:\ProgramData") / ARR_DIR[app] / "config.xml").getroot()
    port = (root.findtext("Port") or "").strip()
    base = (root.findtext("UrlBase") or "").strip().strip("/")
    key = (root.findtext("ApiKey") or "").strip()
    url = f"http://127.0.0.1:{port}" + (f"/{base}" if base else "") + f"/api/{ARR_API[app]}"
    return url, key


def _homepage_env(name: str) -> str:
    """A key from the dashboard's env file (written by write-homepage-env.ps1)."""
    text = (DOCKER / "homepage" / ".env").read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"^\s*{name}\s*=\s*\"?([^\"\r\n]+)", text, re.M)
    if not m:
        raise RuntimeError(f"{name} not found in homepage .env")
    return m.group(1).strip()


@lru_cache(maxsize=None)
def seerr_key() -> str:
    return _homepage_env("HOMEPAGE_VAR_SEERR_KEY")


@lru_cache(maxsize=None)
def bazarr_key() -> str:
    return _homepage_env("HOMEPAGE_VAR_BAZARR_KEY")


def plex_token() -> str:
    """Plex's own token from its registry key (Plex runs as this same user)."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Plex, Inc.\Plex Media Server") as k:
        return str(winreg.QueryValueEx(k, "PlexOnlineToken")[0])


def forget_credentials() -> None:
    """Re-read keys next time (after a 401: a key was rotated)."""
    arr.cache_clear()
    seerr_key.cache_clear()
    bazarr_key.cache_clear()
