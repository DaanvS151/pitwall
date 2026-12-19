"""logs_search (one search across every log, masked) and ops_notes (the owner's runbooks)."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
import subprocess
from collections import OrderedDict
from pathlib import Path

from mcp_types import ToolAnnotations

from shakedown import config, net
from shakedown.evidence import mask, tail_lines
from shakedown.util import lines, safe

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
LOCAL = Path(os.environ.get("LOCALAPPDATA", r"C:\Users\MEDIASERVER\AppData\Local"))
INVENTORY = Path(r"C:\Users\MEDIASERVER\Documents\Media Inventory")

ARR_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+\|(\w+)\|([^|]*)\|(.*)$")
QBIT_LINE = re.compile(r"^\((\w)\) (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d) - (.*)$")
PLEX_LINE = re.compile(r"^(\w{3} \d{1,2}, \d{4} \d\d:\d\d:\d\d)\.\d+ \[\d+\] (\w+) - (.*)$")
SCRIPT_LINE = re.compile(r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\s+(.*)$")

ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Debug components that only echo API calls and title parsing (Shakedown's own lookups leave these too).
NOISE = {"Api", "Parser", "QualityParser", "LanguageParser", "ReleaseGroupParser", "Authentication", "ApiKeyAuthenticationHandler"}
SHAPE = re.compile(r"'[^']*'|\"[^\"]*\"|\[[^\]]*\]|[A-Z]:\\\S+|\d+")
SOURCES = ["radarr", "sonarr", "prowlarr", "qbittorrent", "plex", "bazarr", "seerr", "scripts", "windows"]


def _arr(app: str, since: dt.datetime, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    folder = Path(r"C:\ProgramData") / app.capitalize() / "logs"
    files = [folder / f"{app}.txt"] + ([folder / f"{app}.debug.txt", folder / f"{app}.debug.0.txt"] if rx else [])
    out = []
    for f in files:
        for l in tail_lines(f, 3_000_000):
            m = ARR_LINE.match(l)
            if not m:
                continue
            t = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
            if t < since:
                continue
            level, msg = m.group(2), f"{m.group(3)}: {m.group(4)}"
            if level in ("Debug", "Trace") and m.group(3) in NOISE:
                continue
            if rx is None and level not in ("Warn", "Error", "Fatal"):
                continue
            if rx is not None and not rx.search(msg):
                continue
            out.append((t, f"{app} {level} {msg}"))
    return out


def _qbit(since: dt.datetime, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    out = []
    for l in tail_lines(LOCAL / "qBittorrent" / "logs" / "qbittorrent.log", 2_000_000):
        m = QBIT_LINE.match(l)
        if not m:
            continue
        t = dt.datetime.strptime(m.group(2), "%Y-%m-%dT%H:%M:%S")
        if t < since or (rx is None and m.group(1) not in ("W", "C")) or (rx is not None and not rx.search(m.group(3))):
            continue
        out.append((t, f"qbittorrent {m.group(1)} {m.group(3)}"))
    return out


def _plex(since: dt.datetime, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    out = []
    folder = LOCAL / "Plex Media Server" / "Logs"
    for f in (folder / "Plex Media Server.log", folder / "Plex Media Scanner.log"):
        for l in tail_lines(f, 6_000_000):
            m = PLEX_LINE.match(l)
            if not m:
                continue
            level, msg = m.group(2), m.group(3)
            if rx is None and level not in ("WARN", "ERROR"):
                continue
            if rx is not None and not rx.search(msg):
                continue
            t = dt.datetime.strptime(m.group(1), "%b %d, %Y %H:%M:%S")
            if t >= since:
                out.append((t, f"plex {level} {msg}"))
    return out


SCRIPT_FILES = {
    "ssd-staging": config.DOCKER / "ssd-staging.log",
    "fake-downloads": config.DOCKER / "fake-downloads.log",
    "request-search": config.DOCKER / "request-search.log",
    "plex-scan": config.DOCKER / "backups" / "plex-scan.log",
    "plex-relay-switch": config.DOCKER / "plex-relay-switch.log",
    "stack-retry": config.DOCKER / "stack-retry.log",
    "apps-watchdog": INVENTORY / "media-apps-watchdog.log",
    "download-cleanup": INVENTORY / "download-cleanup.log",
}
SCRIPT_TROUBLE = re.compile(r"(?i)error|fail|removed fake|not reachable|nothing found|not running|no plex library|down")


def _scripts(since: dt.datetime, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    out = []
    for name, f in SCRIPT_FILES.items():
        for l in tail_lines(f, 800_000):
            m = SCRIPT_LINE.match(l)
            if not m:
                continue
            try:
                t = dt.datetime.strptime(m.group(1).replace("T", " "), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if t < since or not (rx.search(m.group(2)) if rx else SCRIPT_TROUBLE.search(m.group(2))):
                continue
            out.append((t, f"{name} {m.group(2)}"))
    return out


def _windows(hours: float, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    ms = int(hours * 3600 * 1000)
    query = f"*[System[(Level=1 or Level=2 or Level=3) and TimeCreated[timediff(@SystemTime) <= {ms}]]]"
    out = []
    for log in ("System", "Application"):
        try:
            res = subprocess.run(["wevtutil", "qe", log, f"/q:{query}", "/f:text", "/c:120", "/rd:true"],
                                 capture_output=True, text=True, timeout=30, creationflags=0x08000000)
        except (OSError, subprocess.TimeoutExpired):
            continue
        for block in res.stdout.split("Event["):
            src = re.search(r"Source:\s*(.+)", block)
            date = re.search(r"Date:\s*(\S+)", block)
            eid = re.search(r"Event ID:\s*(\d+)", block)
            level = re.search(r"Level:\s*(\w+)", block)
            desc = re.search(r"Description:\s*\n?(.+)", block)
            if not (src and date):
                continue
            msg = f"{src.group(1).strip()} ({eid.group(1) if eid else '?'}): {desc.group(1).strip() if desc else ''}"
            if rx is not None and not rx.search(msg):
                continue
            try:
                t = dt.datetime.fromisoformat(date.group(1)[:19])
            except ValueError:
                continue
            out.append((t, f"windows-{log.lower()} {level.group(1) if level else ''} {msg}"))
    return out


async def _bazarr(since: dt.datetime, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    res = await net.bazarr("/system/logs", timeout=20)
    out = []
    for e in (res or {}).get("data", []) if isinstance(res, dict) else []:
        level, msg = str(e.get("type", "")).upper(), f"{e.get('message', '')} {e.get('exception') or ''}".strip()
        if rx is None and level not in ("WARNING", "ERROR", "CRITICAL"):
            continue
        if rx is not None and not rx.search(msg):
            continue
        try:
            t = dt.datetime.strptime(str(e.get("timestamp", ""))[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if t >= since:
            out.append((t, f"bazarr {level} {msg}"))
    return out


def _seerr(hours: float, rx: re.Pattern | None) -> list[tuple[dt.datetime, str]]:
    try:
        res = subprocess.run(["docker", "logs", "--since", f"{int(hours * 60)}m", "--timestamps", "seerr"],
                             capture_output=True, text=True, timeout=30, creationflags=0x08000000, encoding="utf-8",
                             errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return [(dt.datetime.now(), "seerr: could not read docker logs")]
    out = []
    for l in (res.stdout + res.stderr).splitlines():
        ts, _, msg = l.partition(" ")
        if rx is None and not re.search(r"\[(warn|error)\]", msg, re.I):
            continue
        if rx is not None and not rx.search(msg):
            continue
        try:
            t = dt.datetime.fromisoformat(ts[:19]).replace(tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
        except ValueError:
            continue
        out.append((t, "seerr " + ANSI.sub("", msg)))
    return out


async def logs_search(source: str = "all", pattern: str = "", hours: float = 24) -> str:
    """Search the logs. source: all, radarr, sonarr, prowlarr, qbittorrent, plex, bazarr, seerr, scripts
    (the owner's: SSD staging, fake removal, request search, Plex scans, relay switch, watchdog, cleanup)
    or windows (event log). Without a pattern: warnings and errors only. pattern is a case-insensitive
    regular expression (e.g. a title, a release name, "import"). Repeats are counted; IPs and secrets masked."""
    since = dt.datetime.now() - dt.timedelta(hours=hours)
    try:
        rx = re.compile(pattern, re.I) if pattern else None
    except re.error:
        rx = re.compile(re.escape(pattern), re.I)
    want = SOURCES if source == "all" else [s.strip() for s in source.split(",")]
    unknown = [s for s in want if s not in SOURCES]
    if unknown:
        return f"Unknown source {unknown}. Use one of: all, {', '.join(SOURCES)}."
    jobs = []
    for s in want:
        if s in ("radarr", "sonarr", "prowlarr"):
            jobs.append(asyncio.to_thread(_arr, s, since, rx))
        elif s == "qbittorrent":
            jobs.append(asyncio.to_thread(_qbit, since, rx))
        elif s == "plex":
            jobs.append(asyncio.to_thread(_plex, since, rx))
        elif s == "scripts":
            jobs.append(asyncio.to_thread(_scripts, since, rx))
        elif s == "windows":
            jobs.append(asyncio.to_thread(_windows, hours, rx))
        elif s == "seerr":
            jobs.append(asyncio.to_thread(_seerr, hours, rx))
        elif s == "bazarr":
            jobs.append(_bazarr(since, rx))
    results = await asyncio.gather(*(safe(j, "logs") for j in jobs))
    found: list[tuple[dt.datetime, str]] = []
    notes = []
    for res, err in results:
        if err:
            notes.append(err)
        found += res or []
    found.sort(key=lambda x: x[0], reverse=True)
    groups: OrderedDict[str, list] = OrderedDict()
    per_source: dict[str, int] = {}
    for t, msg in found:
        src = msg.split(" ", 1)[0]
        per_source[src] = per_source.get(src, 0) + 1
        key = SHAPE.sub("~", msg)[:160]
        g = groups.setdefault(key, [0, t, msg])
        g[0] += 1
    if not groups:
        what = f"matching '{pattern}'" if pattern else "warnings or errors"
        return lines(f"No {what} in {', '.join(want)} in the last {hours:g} h.", notes)
    out = [f"{len(found)} line(s), {len(groups)} distinct, newest first, last {hours:g} h. By source: "
           + ", ".join(f"{k} {v}" for k, v in sorted(per_source.items(), key=lambda kv: -kv[1])) + "."]
    for count, t, msg in list(groups.values())[:40]:
        out.append(f"- {t:%d %b %H:%M}{f' (x{count}, e.g.)' if count > 1 else ''} {mask(msg)[:300]}")
    if len(groups) > 40:
        out.append(f"... {len(groups) - 40} more distinct lines; narrow the pattern or the hours.")
    return lines(out, notes)


NOTES = {
    "RESTORE.md": config.DOCKER / "RESTORE.md",
    "TODO.md": config.DOCKER / "TODO.md",
    "pipeline.md": Path(__file__).resolve().parent.parent / "notes" / "pipeline.md",
}


def _sections(text: str) -> list[tuple[str, str]]:
    parts, title, buf = [], "(top)", []
    for l in text.splitlines():
        if l.startswith("#"):
            if buf:
                parts.append((title, "\n".join(buf)))
            title, buf = l.lstrip("# ").strip(), [l]
        else:
            buf.append(l)
    if buf:
        parts.append((title, "\n".join(buf)))
    return parts


async def ops_notes(topic: str) -> str:
    """Look something up in the owner's runbooks and in the pipeline reference: how the media stack is
    set up and why (RESTORE.md rebuild steps, TODO.md decisions and known issues, pipeline.md: every
    step from request to Plex, the quality rules, the custom scripts, failure modes and where their
    evidence is). topic: a few words, e.g. "quality rules", "ssd staging", "plex relay", "fakes"."""
    stop = {"the", "and", "for", "why", "how", "what", "when", "where", "does", "with", "from", "this", "that",
            "through", "into", "not", "are", "was", "our", "get", "got", "its", "about", "some", "any", "all"}
    terms = [t for t in re.findall(r"\w+", topic.lower()) if len(t) > 2 and t not in stop]
    if not terms:
        return "Give a few specific words, e.g. 'quality rules' or 'ssd staging'."
    scored = []
    for name, path in NOTES.items():
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for title, body in _sections(text):
            # rank short passages (a bullet with its continuation lines), not whole sections
            chunks, cur = [], []
            for l in body.splitlines():
                if (l.startswith(("- ", "* ", "#")) or not l.strip() or l[:3].strip().rstrip(".").isdigit()) and cur:
                    chunks.append(cur)
                    cur = []
                if l.strip():
                    cur.append(l)
            if cur:
                chunks.append(cur)
            for ch in chunks:
                low = "\n".join(ch).lower()
                hits = sum(low.count(t) for t in terms)
                if not hits:
                    continue
                score = hits + 3 * sum(t in title.lower() for t in terms) + 2 * all(t in low for t in terms)
                score = score / (1 + len(ch) / 8) * (1.5 if name == "pipeline.md" else 1.0)
                scored.append((score, name, title, "\n".join(ch[:25])))
    if not scored:
        return f"Nothing about '{topic}' in {', '.join(NOTES)}."
    scored.sort(key=lambda x: -x[0])
    top = scored[0][0]
    out, budget = [], 60
    for score, name, title, body in scored[:6]:
        if score < top * 0.4 or budget <= 5:
            break
        chunk = body.splitlines()[:budget]
        out.append(f"--- {name} / {title}\n" + "\n".join(chunk))
        budget -= len(chunk)
    return mask("\n".join(out))


def register(mcp) -> None:
    mcp.tool(annotations=READ, structured_output=False)(logs_search)
    mcp.tool(annotations=READ, structured_output=False)(ops_notes)
