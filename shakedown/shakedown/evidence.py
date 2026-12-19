"""Shared evidence gathering: *arr history/queue, qBittorrent, Seerr, Bazarr, logs, privacy filters."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from shakedown import config, net
from shakedown.media import norm
from shakedown.util import ago, size, when

# History `data` fields that are safe to show. Never downloadUrl / guid / nzbInfoUrl: they can carry the
# Prowlarr API key.
SAFE_DATA = ("indexer", "releaseGroup", "size", "releaseSource", "indexerFlags", "publishedDate", "ageHours",
             "releaseType", "droppedPath", "importedPath", "message", "reason", "downloadClientName", "protocol")

EVENT_NAMES = {
    "grabbed": "grabbed", "downloadFolderImported": "imported", "downloadFailed": "download failed",
    "movieFileDeleted": "file deleted", "episodeFileDeleted": "file deleted", "downloadIgnored": "download ignored",
    "movieFileRenamed": "renamed", "episodeFileRenamed": "renamed", "movieFolderImported": "folder imported",
    "seriesFolderImported": "folder imported",
}

SEERR_MEDIA = {1: "unknown", 2: "pending", 3: "processing (sent to Radarr/Sonarr, not in Plex yet)",
               4: "partly available", 5: "available", 6: "blocklisted", 7: "deleted"}
SEERR_REQUEST = {1: "waiting for approval", 2: "approved", 3: "declined", 4: "FAILED", 5: "completed"}

_IPV4 = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
_SECRETS = re.compile(r"(?i)(api[_-]?key|apikey|x-plex-token|token|passkey|password|authorization)([\"'=:\s]+)([^\s\"'&,;]+)")


def mask(text: str) -> str:
    """Hide public IP addresses (keep the first two parts) and anything that looks like a credential."""
    def ip(m: re.Match) -> str:
        a, b = int(m.group(1)), int(m.group(2))
        private = a in (0, 10, 127) or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31) or (a == 100 and 64 <= b <= 127)
        return m.group(0) if private else f"{a}.{b}.x.x"
    text = _SECRETS.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    return _IPV4.sub(ip, text)


def num(v) -> float:
    """Numbers from the *arr apps come with this PC's decimal comma ('91459,9')."""
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def history_line(h: dict) -> str:
    ev = EVENT_NAMES.get(h.get("eventType", ""), h.get("eventType", "?"))
    d = {k: v for k, v in (h.get("data") or {}).items() if k in SAFE_DATA and v not in (None, "", "0")}
    q = ((h.get("quality") or {}).get("quality") or {}).get("name")
    cfs = [c.get("name") for c in h.get("customFormats") or []]
    bits = [f"{when(h.get('date'))} {ev}: \"{h.get('sourceTitle', '?')}\""]
    if ev == "grabbed":
        bits.append(f"from {d.get('indexer', '?')} via {d.get('releaseSource', '?')}")
        if d.get("size"):
            bits.append(size(num(d["size"])))
        if q:
            bits.append(q)
        bits.append(f"format score {h.get('customFormatScore', 0)}" + (f" ({', '.join(cfs)})" if cfs else ""))
        langs = [l.get("name") for l in h.get("languages") or [] if l.get("name")]
        if langs:
            bits.append(f"languages read from the name: {', '.join(langs)}")
        if d.get("ageHours"):
            bits.append(f"release {num(d['ageHours']):.0f} h old")
    elif ev == "imported":
        bits.append(f"from {d.get('droppedPath', '?')} to {d.get('importedPath', '?')}")
    elif d.get("message") or d.get("reason"):
        bits.append(f"reason: {d.get('message') or d.get('reason')}")
    return mask(", ".join(bits))


async def qbit_torrents(hashes: list[str]) -> list[dict]:
    hs = sorted({h.lower() for h in hashes if h})
    if not hs:
        return []
    return await net.qbit("/api/v2/torrents/info", params={"hashes": "|".join(hs)}) or []


QBIT_STATES = {"stalledDL": "STALLED (no data coming in)", "metaDL": "finding peers / fetching metadata",
               "queuedDL": "queued (waiting for a download slot)", "pausedDL": "paused", "stoppedDL": "stopped",
               "downloading": "downloading", "forcedDL": "downloading (forced)", "moving": "moving files",
               "checkingDL": "checking", "error": "ERROR", "missingFiles": "MISSING FILES",
               "uploading": "finished (seeding)", "stalledUP": "finished", "stoppedUP": "finished (stopped)",
               "pausedUP": "finished (stopped)", "queuedUP": "finished"}


def torrent_line(t: dict) -> str:
    state = QBIT_STATES.get(t.get("state", ""), t.get("state", "?"))
    eta = t.get("eta", 8640000)
    eta_txt = "" if not eta or eta >= 8640000 else f", about {eta // 3600} h {eta % 3600 // 60} min left"
    where = t.get("download_path") or t.get("save_path") or ""
    return (f"qBittorrent: {state}, {t.get('progress', 0) * 100:.0f}% of {size(t.get('size'))}, "
            f"{size(t.get('dlspeed', 0))}/s, seeds connected {t.get('num_seeds', 0)} of {t.get('num_complete', 0)} "
            f"in the swarm, availability {t.get('availability', 0):.2f}{eta_txt}; added {ago_ts(t.get('added_on'))}; "
            f"writing to {where}")


def ago_ts(epoch: int | None) -> str:
    import datetime as dt
    if not epoch:
        return "?"
    return ago(dt.datetime.fromtimestamp(epoch).astimezone())


def queue_line(q: dict) -> str:
    msgs = "; ".join(m for s in q.get("statusMessages") or [] for m in (s.get("messages") or []))
    parts = [f"queue: {q.get('status', '?')}", f"tracked state {q.get('trackedDownloadState', '?')} / "
             f"{q.get('trackedDownloadStatus', '?')}"]
    if q.get("timeleft"):
        parts.append(f"time left {q['timeleft']}")
    if q.get("errorMessage"):
        parts.append(f"error: {q['errorMessage']}")
    if msgs:
        parts.append(f"messages: {msgs}")
    return mask(", ".join(parts))


# --- Seerr ------------------------------------------------------------------------------------------

async def seerr_media(kind: str, tmdb: int | None) -> dict | None:
    if not tmdb:
        return None
    return await net.seerr(f"/{'movie' if kind == 'movie' else 'tv'}/{tmdb}")


def seerr_lines(info: dict | None) -> list[str]:
    if not info:
        return ["Seerr: no record of this title (never requested there)."]
    mi = info.get("mediaInfo") or {}
    if not mi:
        return ["Seerr: never requested."]
    out = [f"Seerr: media status {SEERR_MEDIA.get(mi.get('status'), mi.get('status'))}."]
    for r in (mi.get("requests") or [])[:3]:
        who = (r.get("requestedBy") or {}).get("displayName") or "?"
        seasons = [s.get("seasonNumber") for s in r.get("seasons") or []]
        out.append(f"  request #{r.get('id')} by {who} {when(r.get('createdAt'))}: "
                   f"{SEERR_REQUEST.get(r.get('status'), r.get('status'))}" + (f", seasons {seasons}" if seasons else ""))
    return out


# --- Bazarr -----------------------------------------------------------------------------------------

async def bazarr_movie(radarr_id: int) -> dict | None:
    res = await net.bazarr("/movies", params={"radarrid[]": radarr_id})
    data = (res or {}).get("data") or []
    return data[0] if data else None


async def bazarr_episode(episode_id: int) -> dict | None:
    res = await net.bazarr("/episodes", params={"episodeid[]": episode_id})
    data = (res or {}).get("data") or []
    return data[0] if data else None


def subs_line(b: dict | None) -> str:
    if not b:
        return "Bazarr: doesn't know this item yet (it syncs from Radarr/Sonarr)."
    have = [f"{s.get('code2') or s.get('name')}{' forced' if s.get('forced') else ''}{' HI' if s.get('hi') else ''}"
            for s in b.get("subtitles") or [] if s.get("path")]
    embedded = [s.get("code2") or s.get("name") for s in b.get("subtitles") or [] if not s.get("path")]
    missing = [s.get("code2") or s.get("name") for s in b.get("missing_subtitles") or []]
    bits = [f"external {', '.join(have)}" if have else "no external subtitles"]
    if embedded:
        bits.append(f"embedded {', '.join(embedded)}")
    bits.append(f"MISSING {', '.join(missing)}" if missing else "nothing missing")
    return "Bazarr: " + "; ".join(bits) + "."


# --- logs -------------------------------------------------------------------------------------------

def tail_lines(path: Path, max_bytes: int = 2_000_000) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            n = f.tell()
            f.seek(max(0, n - max_bytes))
            data = f.read()
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    return lines[1:] if n > max_bytes else lines


SCRIPT_LOGS = {
    "ssd-staging": config.DOCKER / "ssd-staging.log",
    "fake-downloads": config.DOCKER / "fake-downloads.log",
    "request-search": config.DOCKER / "request-search.log",
    "plex-scan": config.DOCKER / "backups" / "plex-scan.log",
}


def mentions(title: str, extra: list[str] | None = None, logs: dict[str, Path] | None = None, limit: int = 3) -> list[str]:
    """Last lines in the owner's script logs that mention the title (or a release name / folder)."""
    keys = [norm(title)] + [norm(e) for e in (extra or []) if e]
    keys = [k for k in keys if len(k) >= 4]
    out: list[str] = []
    for name, path in (logs or SCRIPT_LOGS).items():
        hits = [l for l in tail_lines(path, 600_000) if any(k in norm(l) for k in keys)]
        out += [f"  {name}.log: {mask(l.strip())[:260]}" for l in hits[-limit:]]
    return out
