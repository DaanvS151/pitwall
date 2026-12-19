"""server_overview: one call for "how's the server?" - checks, app health, system, memory, activity."""

from __future__ import annotations

import asyncio
import ctypes
import datetime as dt
from ctypes import wintypes

from mcp_types import ToolAnnotations

from shakedown import config, net
from shakedown.util import lines, safe, size, when

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


class _PerfInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
                ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
                ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t), ("HandleCount", wintypes.DWORD),
                ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]


def memory_lines() -> list[str]:
    """Commit vs what programs and the kernel explain, plus top private-memory and handle holders.
    A big unexplained part or one process with tens of thousands of handles points at a leak
    (2026-12-17: ASUS ArmourySocketServer held 45,000 shared-memory handles = 6.7 GB of commit)."""
    import psutil

    pi = _PerfInfo()
    pi.cb = ctypes.sizeof(pi)
    ctypes.WinDLL("psapi").GetPerformanceInfo(ctypes.byref(pi), pi.cb)
    page = pi.PageSize
    commit, limit = pi.CommitTotal * page, pi.CommitLimit * page
    ram, ram_free = pi.PhysicalTotal * page, pi.PhysicalAvailable * page
    kpaged, knp = pi.KernelPaged * page, pi.KernelNonpaged * page
    procs = []
    for p in psutil.process_iter(["name"]):
        try:
            procs.append((p.info["name"] or "?", p.memory_info().private, p.num_handles()))
        except (psutil.Error, OSError):
            continue
    private = sum(x[1] for x in procs)
    other = max(0, commit - private - kpaged - knp)
    top_mem = ", ".join(f"{n} {size(b)}" for n, b, _ in sorted(procs, key=lambda x: -x[1])[:4])
    top_h = ", ".join(f"{n} {h:,}" for n, _, h in sorted(procs, key=lambda x: -x[2])[:3])
    free_pct = 100 * (limit - commit) / limit if limit else 0
    out = [
        f"Memory: RAM {size(ram - ram_free)} of {size(ram)} in use. Commit (promised memory) {size(commit)} of "
        f"{size(limit)} ({free_pct:.0f}% free; check-stack alarms below 15%).",
        f"  Commit explained: programs {size(private)}, kernel pools {size(kpaged + knp)}, "
        f"other (shared memory, drivers) {size(other)}.",
        f"  Most private memory: {top_mem}. Most handles: {top_h}.",
    ]
    if other > 4 * 1024**3:
        out.append("  NOTE: over 4 GB of commit not owned by any program: look for a process holding many "
                   "handles (shared-memory leak).")
    return out


def _check_stack() -> list[str]:
    f = config.DOCKER / "stack-report.txt"
    text = f.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    head = next((l for l in text if l.startswith("Media stack report")), "")
    fails = [l.strip() for l in text if l.startswith("FAIL")]
    stamp = head.replace("Media stack report", "").split("(")[0].strip()
    out = [f"check-stack ({stamp or '?'}): " + (f"{len(fails)} FAILED" if fails else "all checks passed")]
    out += ["  " + " ".join(l.split()) for l in fails]
    return out


async def _health() -> list[str]:
    out = []
    for app in ("radarr", "sonarr", "prowlarr"):
        res, err = await safe(net.arr(app, "/health", timeout=8), app.capitalize())
        if err:
            out.append(err)
        elif not res:
            out.append(f"{app.capitalize()}: OK")
        else:
            msgs = "; ".join(f"{h.get('type', '?')}: {h.get('message', '')}" for h in res[:4])
            out.append(f"{app.capitalize()}: {msgs}")
    res, err = await safe(net.bazarr("/system/health", timeout=8), "Bazarr")
    if err:
        out.append(err)
    else:
        items = (res or {}).get("data", res) if isinstance(res, dict) else res
        out.append("Bazarr: OK" if not items else "Bazarr: " + "; ".join(
            f"{i.get('object', '')} {i.get('issue', '')}".strip() for i in items[:4]))
    return ["App health: " + " | ".join(out)]


def _metrics(m: dict) -> list[str]:
    cpu, mem, gpu = m.get("cpu", {}), m.get("mem", {}), m.get("gpu", {})
    disks = m.get("disks", {}) or {}
    dk = ", ".join(f"{k}: {d.get('freeText', '?')} free" + ("" if d.get("health") == "Healthy" else f" [{d.get('health')}]")
                   for k, d in sorted(disks.items()))
    relay, ws, dock = m.get("relay", {}), m.get("workstation", {}), m.get("docker", {})
    plex = m.get("plex", {})
    return [
        f"System: CPU {cpu.get('load', '?')}%, RAM {mem.get('usedPct', '?')}%, GPU {gpu.get('util', '?')}% "
        f"{gpu.get('temp', '?')}°C with {gpu.get('transcodes', 0)} transcode(s); up {int(cpu.get('uptimeSec', 0)) // 3600} h; "
        f"Docker {dock.get('upText', '?')} up; Tailscale {m.get('tailscale', {}).get('state', '?')}.",
        f"Disks: {dk}.",
        f"Remote viewing: Oracle relay {relay.get('state', '?')} ({relay.get('response', '-')}), Plex's own relay "
        f"{relay.get('plexRelay', '-')}, route {plex.get('remote', '?')}. Plex {plex.get('version', '?')}. "
        f"WORKSTATION {ws.get('state', '?')}. Backups {m.get('backups', {}).get('lastOk', '?')}.",
    ]


async def server_overview() -> str:
    """How is MEDIASERVER doing right now: failed checks, app health warnings, CPU/RAM/GPU, disks,
    memory breakdown, remote-viewing route, downloads and who is watching. Start here for "is the server OK?"."""
    metrics, health, active, watching, checks, mem = await asyncio.gather(
        safe(net.host_metrics("/"), "host-metrics"),
        _health(),
        safe(net.host_metrics("/downloads/active"), "host-metrics"),
        safe(net.host_metrics("/plex/watching"), "host-metrics"),
        safe(asyncio.to_thread(_check_stack), "check-stack report"),
        safe(asyncio.to_thread(memory_lines), "memory"),
    )
    def rows(label: str, res: tuple) -> list[str]:
        if res[1]:
            return [f"{label} {res[1]}"]
        return [label] + [f"  {x.get('title', '')}: {x.get('info', '')}".rstrip(": ") for x in (res[0] or [])]

    return lines(
        f"MEDIASERVER at {when(dt.datetime.now().astimezone())}",
        checks[0] if checks[0] else [checks[1] or "check-stack: no report"],
        health,
        _metrics(metrics[0]) if metrics[0] else [metrics[1] or "host-metrics: empty answer"],
        mem[0] if mem[0] else [mem[1] or "memory: unavailable"],
        rows("Downloading:", active),
        rows("Watching now:", watching),
    )


def register(mcp) -> None:
    mcp.tool(annotations=READ, structured_output=False)(server_overview)
