"""relay_status, policy_audit, network_now."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time

from mcp_types import ToolAnnotations

from shakedown import config, net
from shakedown.evidence import mask, tail_lines
from shakedown.util import lines, safe, size

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
NO_WINDOW = 0x08000000


# --- relay_status -----------------------------------------------------------------------------------

def _probe_stats(hours: float) -> list[str]:
    rows = tail_lines(config.DOCKER / "relay-probe.log", 3_000_000)
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    rows = [r.split() for r in rows if r[:19] >= cutoff]
    rows = [r for r in rows if len(r) >= 4]
    if not rows:
        return ["Relay probes: none logged in that window."]
    ok = [r for r in rows if r[2] == "200"]
    ms = [int(r[3].rstrip("ms")) for r in ok if r[3].rstrip("ms").isdigit()]
    fails = [r for r in rows if r[2] != "200"]
    tunnels: dict[str, int] = {}
    for r in rows:
        tunnels[r[4] if len(r) > 4 else "?"] = tunnels.get(r[4] if len(r) > 4 else "?", 0) + 1
    out = [f"Relay probes, last {hours:g} h: {len(ok)}/{len(rows)} answered ({100 * len(ok) / len(rows):.1f}%), "
           f"median {sorted(ms)[len(ms) // 2] if ms else '?'} ms, worst {max(ms) if ms else '?'} ms; tunnel "
           + ", ".join(f"{k} {100 * v / len(rows):.0f}%" for k, v in sorted(tunnels.items(), key=lambda kv: -kv[1]))]
    if fails:
        # group consecutive failures into outages
        outages, start, prev = [], None, None
        for r in rows:
            t = f"{r[0]} {r[1]}"
            if r[2] != "200":
                start = start or t
                prev = t
            elif start:
                outages.append((start, prev))
                start = None
        if start:
            outages.append((start, "now"))
        out.append("Failures: " + "; ".join(f"{a[5:16]} to {b[11:16] if b != 'now' else 'now'}" for a, b in outages[-6:]))
    return out


async def relay_status(hours: float = 24) -> str:
    """Remote viewing health: the Oracle relay (public entry for remote viewers), its probe history and
    uptime, latency, whether the tunnel to this PC is direct or via a Tailscale relay (DERP), the VM, and
    Plex's own 2 Mbps relay (emergency route): its state, why it last switched, and streams on it."""
    hm, err = await safe(net.host_metrics("/"), "host-metrics")
    sessions, _ = await safe(net.plex("/status/sessions"), "Plex")
    r = (hm or {}).get("relay", {})
    out = []
    if hm:
        out.append(f"Now: Oracle relay {r.get('state')} ({r.get('response')}), tunnel {r.get('tunnel')}, VM {r.get('vm')} "
                   f"in Tailscale, last OK {r.get('lastOk')}; Plex's own relay {r.get('plexRelay')}; remote route "
                   f"{(hm.get('plex') or {}).get('remote')}.")
    else:
        out.append(err)
    manual = (config.DOCKER / "plex-relay-manual.flag").exists()
    hold = (config.DOCKER / "plex-relay-hold.flag").exists()
    if manual or hold:
        out.append(f"Flags: {'manual ON (set from the dashboard)' if manual else ''} {'HOLD (hands off)' if hold else ''}".strip())
    on_plex_relay = [m for m in (sessions or {}).get("Metadata", []) or []
                     if str((m.get("Player") or {}).get("relayed")) in ("1", "True", "true")]
    out.append(f"Streams on Plex's relay now: {len(on_plex_relay)}.")
    out += await asyncio.to_thread(_probe_stats, hours)
    switches = tail_lines(config.DOCKER / "plex-relay-switch.log", 200_000)[-5:]
    if switches:
        out.append("Plex relay switch log (last 5):")
        out += ["  " + s for s in switches]
    try:
        st = json.loads((config.DOCKER / "relay-state.json").read_text(encoding="ascii"))
        out.append(f"State file: fails in a row {st.get('fails')}, alerted {st.get('alerted')}, down since "
                   f"{st.get('downSince') or '-'}.")
    except (OSError, ValueError):
        pass
    out.append("Live HAProxy connections on the VM: not available yet (needs SSH to the relay; planned).")
    return mask(lines(out))


# --- policy_audit -----------------------------------------------------------------------------------

def _task_enabled(name: str) -> bool | None:
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        svc = win32com.client.Dispatch("Schedule.Service")
        svc.Connect()
        try:
            return bool(svc.GetFolder("\\").GetTask(name).Enabled)
        except Exception:  # noqa: BLE001
            return None
    finally:
        pythoncom.CoUninitialize()


async def policy_audit() -> str:
    """Check the owner's media rules haven't drifted: upgrades off, films wait for "released", only
    requested items download (monitored films without a file, and monitored series that are still airing or missing
    episodes), new seasons need a request, delay profile, propers, stall guard off, the
    qBittorrent day cap and seeding limit, Plex relay emergency-only. Lists each rule as OK or DRIFT; titles carry
    their ids (radarr:812, sonarr:45), which unmonitor_titles takes as they are."""
    checks: list[tuple[bool | None, str]] = []

    def add(ok: bool | None, text: str) -> None:
        checks.append((ok, text))

    for app in ("radarr", "sonarr"):
        prof, err = await safe(net.arr(app, "/qualityprofile/8"), app)
        if prof:
            add(not prof.get("upgradeAllowed"), f"{app} profile 8 '{prof.get('name')}': upgrades "
                f"{'ON' if prof.get('upgradeAllowed') else 'off'} (rule: off)")
        else:
            add(None, err or f"{app}: profile 8 missing")
        dp, _ = await safe(net.arr(app, "/delayprofile"), app)
        if dp:
            d = dp[0]
            add(d.get("torrentDelay") == 120 and d.get("bypassIfHighestQuality") is True,
                f"{app} delay profile: torrents wait {d.get('torrentDelay')} min, 1080p bypass "
                f"{d.get('bypassIfHighestQuality')} (rule: 120 min, bypass on)")
        mm, _ = await safe(net.arr(app, "/config/mediamanagement"), app)
        if mm:
            add(mm.get("downloadPropersAndRepacks") == "doNotUpgrade",
                f"{app} propers/repacks: {mm.get('downloadPropersAndRepacks')} (rule: doNotUpgrade)")
    rad, _ = await safe(net.seerr("/settings/radarr"), "Seerr")
    for s in rad or []:
        add(s.get("minimumAvailability") == "released",
            f"Seerr -> Radarr '{s.get('name')}': films wait for '{s.get('minimumAvailability')}' (rule: released)")
    # only requested items download: everything monitored that can still download should come from a Seerr request.
    # Films: monitored without a file. Series: monitored and still airing (new episodes and seasons come by themselves)
    # or missing episodes now; a series with every episode on disk still downloads what airs next.
    (wm, _), (ws, _), (reqs, req_err), (all_series, _) = await asyncio.gather(
        safe(net.arr("radarr", "/wanted/missing", params={"pageSize": 300, "monitored": "true"}), "Radarr"),
        safe(net.arr("sonarr", "/wanted/missing", params={"pageSize": 500, "monitored": "true", "includeSeries": "true"}), "Sonarr"),
        _seerr_requests(),
        safe(net.arr("sonarr", "/series", timeout=30), "Sonarr"))
    never_requested: list[str] = []  # ids for unmonitor_titles, so "remove the ones you listed" is exact
    anime_refs: list[str] = []
    if reqs is None:  # without the requests everything would look unrequested: say so instead of a false drift
        add(None, f"Requests: {req_err or 'Seerr did not answer'}; which titles were requested can't be checked now")
    else:
        requested = {((r.get("media") or {}).get("tmdbId"), r.get("type")) for r in reqs}
        req_tvdb = {(r.get("media") or {}).get("tvdbId") for r in reqs if r.get("type") == "tv"} - {None}
        if wm is not None:
            stray = [(f"{m.get('title')} ({m.get('year')})", f"radarr:{m.get('id')}") for m in wm.get("records", [])
                     if (m.get("tmdbId"), "movie") not in requested]
            add(not stray, f"Radarr: {wm.get('totalRecords', 0)} monitored films without a file; {len(stray)} of them "
                "were never requested in Seerr (they would download without a request): " + _named(stray))
            never_requested += [ref for _, ref in stray]
        if all_series is not None:
            missing = {e.get("seriesId") or (e.get("series") or {}).get("id") for e in (ws or {}).get("records", [])}
            stray, anime = [], []
            for s in all_series:
                asked = s.get("tvdbId") in req_tvdb or (bool(s.get("tmdbId")) and (s.get("tmdbId"), "tv") in requested)
                airing, gaps = s.get("status") in ("continuing", "upcoming"), s.get("id") in missing
                if not s.get("monitored") or asked or not (airing or gaps):
                    continue
                why = " and ".join(w for w, on in (("still airing", airing), ("missing episodes", gaps)) if on)
                (anime if s.get("seriesType") == "anime" else stray).append(
                    (f"{s.get('title')} ({why})", f"sonarr:{s.get('id')}"))
            add(False if stray else (None if anime else True),
                f"Sonarr: {len(stray) + len(anime)} monitored series were never requested in Seerr, so their new or "
                "missing episodes download without a request: " + _named(stray)
                + (f"; anime (may be the owner's exceptions): {_named(anime)}" if anime else ""))
            never_requested += [ref for _, ref in stray]
            anime_refs += [ref for _, ref in anime]
    if all_series:
        auto = [(s.get("title"), f"sonarr:{s.get('id')}") for s in all_series   # unmonitored series fetch nothing
                if s.get("monitored") and s.get("monitorNewItems") not in (None, "none")]
        add(None if auto else True, f"Sonarr: {len(auto)} series take new seasons automatically "
            f"(rule: new seasons need a request; the owner's anime may be exceptions): {_named(auto)}")
    prefs, err = await safe(net.qbit("/api/v2/app/preferences"), "qBittorrent")
    if prefs:
        sched = (prefs.get("scheduler_enabled"), prefs.get("schedule_from_hour"), prefs.get("schedule_to_hour"))
        add(sched == (True, 5, 22), f"qBittorrent day cap: scheduler {'on' if sched[0] else 'OFF'} "
            f"{sched[1]}:00-{sched[2]}:00 at {size(prefs.get('alt_dl_limit', 0))}/s (rule: on, 05-22, ~80 Mbit/s)")
        add(prefs.get("max_seeding_time_enabled") and prefs.get("max_seeding_time") == 1,
            f"qBittorrent seeding limit: {prefs.get('max_seeding_time')} min "
            f"({'on' if prefs.get('max_seeding_time_enabled') else 'OFF'}) (rule: 1 min, so imports clear)")
    else:
        add(None, err or "qBittorrent: no answer")
    stall = await asyncio.to_thread(_task_enabled, "Media - stall guard")
    add(stall is not True, f"Stall guard task: {'ENABLED' if stall else 'disabled' if stall is False else 'not found'} (rule: disabled)")
    for task in ("Media - post-boot check", "Media - SSD staging", "Media - clear imported downloads",
                 "Media - keep apps running", "Media - host metrics"):
        en = await asyncio.to_thread(_task_enabled, task)
        add(en is True, f"Task '{task}': {'enabled' if en else 'DISABLED' if en is False else 'MISSING'}")
    sub = await asyncio.to_thread(_task_enabled, "Media - subtitle refresh")
    add(None if sub is None else sub, "Task 'Media - subtitle refresh' (lets Plex see Bazarr's new subtitles): "
        + ("does not exist (known gap)" if sub is None else "enabled" if sub else "disabled"))
    hm, _ = await safe(net.host_metrics("/"), "host-metrics")
    if hm:
        r = hm.get("relay", {})
        manual = (config.DOCKER / "plex-relay-manual.flag").exists()
        want_on = r.get("state") != "Online" or manual
        is_on = r.get("plexRelay") in ("On", "Manual")
        add(want_on == is_on, f"Plex relay: {r.get('plexRelay')} while the Oracle relay is {r.get('state')} "
            "(rule: off while Oracle answers, on as emergency or by hand)")
    marks = {True: "OK   ", False: "DRIFT", None: "NOTE "}
    drift = sum(1 for ok, _ in checks if ok is False)
    fix: list[str] = []
    if never_requested:
        fix.append("Never-requested items, all ids: " + ", ".join(never_requested) + ". To stop them downloading: "
                   "unmonitor_titles with these ids (one approval for the list; entries, files and Plex stay). To keep "
                   "them the normal way instead: request_title.")
    if anime_refs:
        fix.append("Never-requested anime, ids: " + ", ".join(anime_refs) + ". The owner may keep these on purpose: "
                   "ask before unmonitoring them.")
    return lines(f"Policy audit: {drift} drift(s).", [f"{marks[ok]} {t}" for ok, t in checks], fix)


async def _seerr_requests() -> tuple[list[dict] | None, str | None]:
    """Every Seerr request (all users, every state), page by page. (None, reason) when Seerr doesn't answer."""
    out: list[dict] = []
    while len(out) < 5000:
        page, err = await safe(net.seerr("/request", params={"take": 500, "skip": len(out), "filter": "all"}), "Seerr")
        if page is None:
            return None, err
        res = page.get("results") or []
        out += res
        if len(res) < 500 or len(out) >= ((page.get("pageInfo") or {}).get("results") or 0):
            break
    return out, None


def _named(items: list[tuple[str, str]], cap: int = 25) -> str:
    """'Title (Year) [radarr:812], ...' (the ids are what unmonitor_titles takes)."""
    if not items:
        return "none"
    text = ", ".join(f"{t} [{ref}]" for t, ref in items[:cap])
    return text + (f" ... and {len(items) - cap} more" if len(items) > cap else "")


# --- network_now ------------------------------------------------------------------------------------

def _ping(host: str) -> str:
    try:
        res = subprocess.run(["ping", "-n", "4", "-w", "1500", host], capture_output=True, text=True, timeout=20,
                             creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return f"{host}: ping failed"
    loss = re.search(r"\((\d+)% loss\)", res.stdout)
    avg = re.search(r"Average = (\d+)ms", res.stdout)
    return f"{host}: {avg.group(1) + ' ms' if avg else 'no reply'}, {loss.group(1) if loss else '?'}% loss"


def _gateway() -> str | None:
    try:
        res = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True, timeout=10,
                             creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", res.stdout, re.M)
    return m.group(1) if m else None


def _nic_rate() -> str:
    import psutil
    a = psutil.net_io_counters(pernic=True)
    time.sleep(2)
    b = psutil.net_io_counters(pernic=True)
    rates = []
    for nic, x in b.items():
        if nic not in a or "loopback" in nic.lower():
            continue
        down = (x.bytes_recv - a[nic].bytes_recv) * 8 / 2 / 1e6
        up = (x.bytes_sent - a[nic].bytes_sent) * 8 / 2 / 1e6
        if down + up > 0.05:
            rates.append(f"{nic}: down {down:.1f} Mbit/s, up {up:.1f} Mbit/s")
    return "; ".join(rates) or "all network adapters idle"


async def network_now() -> str:
    """Is the internet line busy, and by what? qBittorrent's speed against its cap, Plex streams'
    bandwidth, the adapters' real traffic, and ping to the router and the internet. For "it's slow"."""
    gw = await asyncio.to_thread(_gateway)
    (tr, e1), (mode, _), (sess, _), nic, pings = await asyncio.gather(
        safe(net.qbit("/api/v2/transfer/info"), "qBittorrent"),
        safe(net.qbit("/api/v2/transfer/speedLimitsMode"), "qBittorrent"),
        safe(net.plex("/status/sessions"), "Plex"),
        asyncio.to_thread(_nic_rate),
        asyncio.gather(*(asyncio.to_thread(_ping, h) for h in ([gw] if gw else []) + ["1.1.1.1"])))
    out = []
    if tr:
        out.append(f"qBittorrent: down {size(tr.get('dl_info_speed', 0))}/s (limit "
                   f"{size(tr.get('dl_rate_limit', 0)) + '/s' if tr.get('dl_rate_limit') else 'none'}), up "
                   f"{size(tr.get('up_info_speed', 0))}/s; day cap {'ON' if str(mode).strip() == '1' else 'off'}; "
                   f"{tr.get('dht_nodes', '?')} DHT nodes, connection {tr.get('connection_status', '?')}.")
    else:
        out.append(e1)
    items = (sess or {}).get("Metadata", []) or []
    mbps = sum(int((m.get("Session") or {}).get("bandwidth") or 0) for m in items) / 1000
    remote = sum(1 for m in items if (m.get("Session") or {}).get("location") == "wan")
    out.append(f"Plex: {len(items)} stream(s), {remote} remote, using {mbps:.1f} Mbit/s.")
    out.append(f"Adapters (2-second sample): {nic}.")
    out.append("Ping: " + "; ".join(pings) + ".")
    return lines(out)


def register(mcp) -> None:
    for fn in (relay_status, policy_audit, network_now):
        mcp.tool(annotations=READ, structured_output=False)(fn)
