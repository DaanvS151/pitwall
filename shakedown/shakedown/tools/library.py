"""find_title, trace_title (where is X / why didn't X arrive), file_report (why is this copy bad)."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
from collections import Counter

from mcp_types import ToolAnnotations

from shakedown import evidence as ev
from shakedown import media, net, plex
from shakedown.tools.downloads import arr_searches, search_lines
from shakedown.util import lines, parse_time, safe, size, when

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


# --- find_title ---------------------------------------------------------------------------------------

async def find_title(name: str, kind: str = "any") -> str:
    """Find a movie or TV show by a loose name (add the year to narrow it). Shows matches, whether each is
    in the library, and its status. kind: "movie", "series" or "any"."""
    items = await media.find(name, None if kind == "any" else kind, limit=6)
    if not items:
        return media.choices_text(name, [])
    out = []
    for i in items:
        line = f"- {i.label} [{'movie' if i.kind == 'movie' else 'TV'}] "
        if not i.id:
            out.append(line + "not in the library (can be requested)")
            continue
        if i.kind == "movie":
            m, err = await safe(media.movie(i.id), "Radarr")
            if m:
                line += (f"in Radarr, {'has a file' if m.get('hasFile') else 'NO FILE'}, "
                         f"{'monitored' if m.get('monitored') else 'not monitored'}, "
                         f"{'released' if m.get('isAvailable') else 'not released yet'}")
        else:
            s, err = await safe(media.series(i.id), "Sonarr")
            if s:
                st = s.get("statistics") or {}
                line += (f"in Sonarr, {st.get('episodeFileCount', 0)} of {st.get('totalEpisodeCount', 0)} episodes "
                         f"on disk, {s.get('status', '?')}, {'monitored' if s.get('monitored') else 'not monitored'}")
        out.append(line)
    return "Matches for '" + name + "':\n" + "\n".join(out)


# --- trace_title --------------------------------------------------------------------------------------

def _flag(ok: bool | None) -> str:
    return "[ok]" if ok else ("[--]" if ok is None else "[!!]")


async def _trace_movie(item: media.Item) -> str:
    m = await media.movie(item.id)
    (hist, e1), (queue, e2), (seerr, e3), (baz, e4) = await asyncio.gather(
        safe(net.arr("radarr", "/history/movie", params={"movieId": item.id}), "Radarr history"),
        safe(net.arr("radarr", "/queue/details", params={"movieId": item.id}), "Radarr queue"),
        safe(ev.seerr_media("movie", item.tmdb), "Seerr"),
        safe(ev.bazarr_movie(item.id), "Bazarr"))
    hist = sorted(hist or [], key=lambda h: h.get("date", ""), reverse=True)
    queue = queue or []
    problems: list[str] = []
    out = [f"TRACE {item.label} (movie, Radarr id {item.id})"]

    # 1 request
    out += ev.seerr_lines(seerr) if not e3 else [e3]
    # 2 Radarr
    rel = [f"in cinemas {when(m.get('inCinemas'))}" if m.get("inCinemas") else "",
           f"digital {when(m.get('digitalRelease'))}" if m.get("digitalRelease") else "",
           f"physical {when(m.get('physicalRelease'))}" if m.get("physicalRelease") else ""]
    out.append(f"{_flag(m.get('monitored') or m.get('hasFile'))} Radarr: {'monitored' if m.get('monitored') else 'NOT monitored'}, "
               f"waits for '{m.get('minimumAvailability')}', {'released' if m.get('isAvailable') else 'NOT released yet'} "
               f"({', '.join(r for r in rel if r) or 'no release dates'}); folder {m.get('path')}")
    if not m.get("hasFile"):
        if not m.get("monitored"):
            problems.append("Radarr isn't monitoring it, so it will never search (only Seerr requests are monitored).")
        elif not m.get("isAvailable"):
            problems.append("Not released yet by Radarr's rule (waits for 'released'), so it doesn't search yet.")
    searches = await arr_searches("radarr", item.id)
    out += search_lines("radarr", searches)
    searching = any(s["running"] and not s["everything"] for s in searches)
    if searching and not m.get("hasFile"):
        problems.append("Radarr is still searching for it: wait for that search before concluding nothing was found.")
    # 3 history
    out.append("History (newest first):" if hist else "History: nothing grabbed or imported, ever.")
    out += ["  " + ev.history_line(h) for h in hist[:8]]
    grabs = [h for h in hist if h.get("eventType") == "grabbed"]
    if not hist and not searching and m.get("monitored") and m.get("isAvailable") and not m.get("hasFile"):
        problems.append("Monitored and released but never grabbed: searches found nothing acceptable. "
                        "Check release_options for what the indexers have and why each is rejected.")
    # 4 queue + qBittorrent
    hashes = [q.get("downloadId") for q in queue] + [grabs[0].get("downloadId")] if grabs else [q.get("downloadId") for q in queue]
    torrents, e5 = await safe(ev.qbit_torrents(hashes), "qBittorrent")
    for q in queue:
        out.append(f"{_flag(q.get('trackedDownloadStatus') == 'ok')} Radarr " + ev.queue_line(q))
        if q.get("trackedDownloadState") in ("importBlocked", "importPending", "failedPending") or q.get("trackedDownloadStatus") == "warning":
            problems.append("Download is in Radarr's queue with a problem: " + ev.queue_line(q))
    for t in torrents or []:
        out.append(f"{_flag(t.get('state') not in ('stalledDL', 'metaDL', 'error', 'missingFiles'))} " + ev.torrent_line(t))
        if t.get("state") in ("stalledDL", "metaDL", "error", "missingFiles"):
            problems.append("The torrent isn't progressing: " + ev.torrent_line(t))
    if e5:
        out.append(e5)
    if not queue and not m.get("hasFile") and grabs:
        last = [h for h in hist if h.get("eventType") in ("downloadFailed", "downloadIgnored")]
        if last and last[0].get("date", "") >= grabs[0].get("date", ""):
            problems.append("The last grab failed or was removed (" + ev.history_line(last[0]) + ").")
    # 5 file on disk
    mf = m.get("movieFile") or {}
    if m.get("hasFile"):
        exists = os.path.exists(mf.get("path", "")) if mf.get("path") else None
        out.append(f"{_flag(exists)} File: {mf.get('relativePath')} ({size(mf.get('size'))}, "
                   f"{((mf.get('quality') or {}).get('quality') or {}).get('name', '?')}), added {when(mf.get('dateAdded'))}"
                   + ("" if exists else " - NOT FOUND ON DISK"))
        if exists is False:
            problems.append(f"Radarr thinks the file is at {mf.get('path')}, but it isn't there.")
    # 6 Plex
    if m.get("hasFile"):
        pm, how = await plex.find_movie(m.get("title", ""), m.get("year"), m.get("tmdbId"), m.get("path"))
        if pm:
            detail, _ = await safe(net.plex(f"/library/metadata/{pm['ratingKey']}"), "Plex")
            pm_full = ((detail or {}).get("Metadata") or [pm])[0]
            files = plex.files(pm_full)
            same = any(f.lower() == (mf.get("path") or "").lower() for f in files)
            plex_subs = sorted({s.get("languageTag") or s.get("languageCode") or "?" for md in pm_full.get("Media", [])
                                for p in md.get("Part", []) for s in p.get("Stream", []) if s.get("streamType") == 3})
            out.append(f"{_flag(same)} Plex: in '{pm.get('_section')}' as \"{pm.get('title')} ({pm.get('year')})\" "
                       f"(matched by {how}), added {when(pm.get('addedAt'))}; {plex.media_summary(pm_full)}; "
                       f"subtitle tracks Plex lists: {', '.join(plex_subs) or 'none'}")
            if not same:
                problems.append(f"Plex has this movie, but not Radarr's file ({mf.get('path')}); Plex shows {files[:2]}. "
                                "Plex may hold an older copy, or matched the folder to another title.")
            if "possible wrong match" in how:
                problems.append("Plex matched it by title only (no TMDB id match): check it isn't a wrong match.")
        else:
            sec = await plex.section_for(m.get("path", ""))
            out.append(f"[!!] Plex: NOT FOUND in the library (folder belongs to "
                       f"{('Plex library ' + sec['title']) if sec else 'NO Plex library'}).")
            problems.append("Radarr has the file, but Plex doesn't list it. Look at plex-scan.log below; the fix is "
                            "refresh_plex for this title." + ("" if sec else " The folder isn't inside any Plex library."))
    # 7 subtitles
    out.append(ev.subs_line(baz) if not e4 else e4)
    if baz and baz.get("missing_subtitles") and m.get("hasFile"):
        problems.append("Subtitles missing in Bazarr: fetch_subtitles can search again.")
    # 8 the owner's script logs
    names = [g.get("sourceTitle", "") for g in grabs[:2]] + [m.get("path", "")]
    hits = await asyncio.to_thread(ev.mentions, m.get("title", ""), names)
    if hits:
        out += ["Script logs mentioning it:"] + hits
    out.append(("FIRST PROBLEM: " + problems[0] + ("\nAlso: " + " | ".join(problems[1:3]) if len(problems) > 1 else ""))
               if problems else ("No problem found: it's on disk and in Plex." if m.get("hasFile") else
                                 "No fault found yet: see history above."))
    return lines(out)


async def _trace_episode(item: media.Item, season: int, number: int) -> str:
    s = await media.series(item.id)
    e = await media.episode(item.id, season, number)
    code = f"S{season:02d}E{number:02d}"
    if not e:
        seasons = [x.get("seasonNumber") for x in s.get("seasons", []) if x.get("seasonNumber")]
        return f"Sonarr has no {code} for {item.label}. Seasons it knows: {seasons}."
    (hist, e1), (queue, e2), (seerr, e3), (baz, e4) = await asyncio.gather(
        safe(net.arr("sonarr", "/history", params={"episodeId": e["id"], "pageSize": 30, "sortKey": "date",
                                                    "sortDirection": "descending"}), "Sonarr history"),
        safe(net.arr("sonarr", "/queue/details", params={"seriesId": item.id}), "Sonarr queue"),
        safe(ev.seerr_media("series", s.get("tmdbId")), "Seerr"),
        safe(ev.bazarr_episode(e["id"]), "Bazarr"))
    hist = (hist or {}).get("records", []) if isinstance(hist, dict) else (hist or [])
    queue = [q for q in (queue or []) if q.get("episodeId") == e["id"]]
    problems: list[str] = []
    aired = parse_time(e.get("airDateUtc"))
    has_aired = bool(aired and aired <= dt.datetime.now().astimezone())
    out = [f"TRACE {item.title} {code} \"{e.get('title', '')}\" (Sonarr series {item.id}, episode {e['id']})"]
    out += ev.seerr_lines(seerr) if not e3 else [e3]
    sea = next((x for x in s.get("seasons", []) if x.get("seasonNumber") == season), {})
    out.append(f"{_flag(e.get('monitored') or e.get('hasFile'))} Sonarr: series {'monitored' if s.get('monitored') else 'NOT monitored'}, "
               f"season {season} {'monitored' if sea.get('monitored') else 'NOT monitored'}, episode "
               f"{'monitored' if e.get('monitored') else 'NOT monitored'}; airs {when(e.get('airDateUtc'))}"
               f"{'' if has_aired else ' (NOT AIRED YET)'}; series folder {s.get('path')}")
    if not e.get("hasFile"):
        if not has_aired:
            problems.append(f"It hasn't aired yet ({when(e.get('airDateUtc'))}). Anything offered before that is a fake.")
        elif not e.get("monitored"):
            problems.append("The episode isn't monitored, so Sonarr never searches for it (new seasons need a request).")
    searches = await arr_searches("sonarr", item.id, {e["id"]})
    out += search_lines("sonarr", searches)
    searching = any(x["running"] and not x["everything"] for x in searches)
    if searching and not e.get("hasFile"):
        problems.append("Sonarr is still searching for it: wait for that search before concluding nothing was found.")
    out.append("History (newest first):" if hist else "History: nothing grabbed or imported, ever.")
    out += ["  " + ev.history_line(h) for h in hist[:8]]
    grabs = [h for h in hist if h.get("eventType") == "grabbed"]
    if not hist and not searching and e.get("monitored") and has_aired and not e.get("hasFile"):
        problems.append("Monitored and aired but never grabbed: nothing acceptable found. Use release_options.")
    hashes = [q.get("downloadId") for q in queue] + ([grabs[0].get("downloadId")] if grabs else [])
    torrents, e5 = await safe(ev.qbit_torrents(hashes), "qBittorrent")
    for q in queue:
        out.append(f"{_flag(q.get('trackedDownloadStatus') == 'ok')} Sonarr " + ev.queue_line(q))
        if q.get("trackedDownloadState") in ("importBlocked", "importPending", "failedPending") or q.get("trackedDownloadStatus") == "warning":
            problems.append("Download is in Sonarr's queue with a problem: " + ev.queue_line(q))
    for t in torrents or []:
        out.append(f"{_flag(t.get('state') not in ('stalledDL', 'metaDL', 'error', 'missingFiles'))} " + ev.torrent_line(t))
        if t.get("state") in ("stalledDL", "metaDL", "error", "missingFiles"):
            problems.append("The torrent isn't progressing: " + ev.torrent_line(t))
    if e5:
        out.append(e5)
    if not queue and not e.get("hasFile") and grabs:
        last = [h for h in hist if h.get("eventType") in ("downloadFailed", "downloadIgnored")]
        if last and last[0].get("date", "") >= grabs[0].get("date", ""):
            problems.append("The last grab failed or was removed (" + ev.history_line(last[0]) + ").")
    ef = {}
    if e.get("hasFile") and e.get("episodeFileId"):
        ef, _ = await safe(net.arr("sonarr", f"/episodefile/{e['episodeFileId']}"), "Sonarr")
        ef = ef or {}
        exists = os.path.exists(ef.get("path", "")) if ef.get("path") else None
        out.append(f"{_flag(exists)} File: {ef.get('relativePath')} ({size(ef.get('size'))}, "
                   f"{((ef.get('quality') or {}).get('quality') or {}).get('name', '?')}), added {when(ef.get('dateAdded'))}"
                   + ("" if exists else " - NOT FOUND ON DISK"))
        if exists is False:
            problems.append(f"Sonarr thinks the file is at {ef.get('path')}, but it isn't there.")
        show, how = await plex.find_show(s.get("title", ""), s.get("tvdbId"), s.get("tmdbId"))
        if show:
            leaves, _ = await safe(plex.show_episodes(show["ratingKey"]), "Plex")
            pe = next((x for x in leaves or [] if x.get("parentIndex") == season and x.get("index") == number), None)
            by_file = next((x for x in leaves or [] if any(f.lower() == (ef.get("path") or "").lower() for f in plex.files(x))), None)
            if pe:
                same = any(f.lower() == (ef.get("path") or "").lower() for f in plex.files(pe))
                out.append(f"{_flag(same)} Plex: {code} is in '{show.get('_section')}' (show matched by {how}), "
                           f"added {when(pe.get('addedAt'))}; {plex.media_summary(pe)}")
                if not same:
                    problems.append(f"Plex's {code} points at another file {plex.files(pe)[:1]} than Sonarr's {ef.get('path')}.")
            elif by_file:
                out.append(f"[!!] Plex: the file is in Plex but filed as S{by_file.get('parentIndex', 0):02d}E{by_file.get('index', 0):02d}.")
                problems.append("Plex numbered the episode differently (file name without a usable SxxEyy?).")
            else:
                out.append(f"[!!] Plex: the show is there, but not {code}.")
                problems.append("Sonarr has the file but Plex doesn't list the episode: refresh_plex for the show; "
                                "if that doesn't help, the file name may not carry SxxEyy.")
        else:
            out.append("[!!] Plex: show NOT FOUND in the library.")
            problems.append("Sonarr has the file but Plex doesn't have the show: refresh_plex, then check the match.")
    out.append(ev.subs_line(baz) if not e4 else e4)
    if baz and baz.get("missing_subtitles") and e.get("hasFile"):
        problems.append("Subtitles missing in Bazarr: fetch_subtitles can search again (free subtitle sources "
                        "have daily limits).")
    names = [g.get("sourceTitle", "") for g in grabs[:2]]
    hits = await asyncio.to_thread(ev.mentions, f"{item.title} {code}", names + [f"{item.title} {code}".replace(" ", ".")])
    if hits:
        out += ["Script logs mentioning it:"] + hits
    out.append(("FIRST PROBLEM: " + problems[0] + ("\nAlso: " + " | ".join(problems[1:3]) if len(problems) > 1 else ""))
               if problems else ("No problem found: it's on disk and in Plex." if e.get("hasFile") else
                                 "No fault found yet: see history above."))
    return lines(out)


async def _trace_series(item: media.Item, season: int | None) -> str:
    s = await media.series(item.id)
    eps = await media.episodes(item.id, season)
    now = dt.datetime.now().astimezone()
    aired_missing = [e for e in eps if not e.get("hasFile") and e.get("seasonNumber")
                     and (parse_time(e.get("airDateUtc")) or now) <= now]
    seerr, e3 = await safe(ev.seerr_media("series", s.get("tmdbId")), "Seerr")
    queue, _ = await safe(net.arr("sonarr", "/queue/details", params={"seriesId": item.id}), "Sonarr queue")
    out = [f"TRACE {item.label} (TV, Sonarr id {item.id}) {s.get('status', '')}, folder {s.get('path')}"]
    out += ev.seerr_lines(seerr) if not e3 else [e3]
    out.append(f"Sonarr: series {'monitored' if s.get('monitored') else 'NOT monitored'}, new seasons: "
               f"{s.get('monitorNewItems', '?')}.")
    for x in s.get("seasons", []):
        if season is not None and x.get("seasonNumber") != season:
            continue
        st = x.get("statistics") or {}
        out.append(f"  Season {x.get('seasonNumber')}: {'monitored' if x.get('monitored') else 'not monitored'}, "
                   f"{st.get('episodeFileCount', 0)}/{st.get('episodeCount', 0)} aired episodes on disk "
                   f"({st.get('totalEpisodeCount', 0)} total)")
    if aired_missing:
        codes = [f"S{e['seasonNumber']:02d}E{e['episodeNumber']:02d}{'' if e.get('monitored') else '(unmonitored)'}"
                 for e in aired_missing[:15]]
        out.append(f"Aired but missing ({len(aired_missing)}): {', '.join(codes)}")
    for q in (queue or [])[:6]:
        out.append(f"In queue: {q.get('title', '?')[:80]}: " + ev.queue_line(q))
    files = sum((x.get("statistics") or {}).get("episodeFileCount", 0) for x in s.get("seasons", [])
                if season is None or x.get("seasonNumber") == season)
    found, _ = await safe(plex.find_show(item.title, s.get("tvdbId"), s.get("tmdbId")), "Plex")
    show = (found or (None, ""))[0]
    if show:   # a brand-new show sometimes needs a rescan before Plex lists it
        if season is None:
            n = int(show.get("leafCount") or 0)
        else:
            leaves = await plex.show_episodes(show["ratingKey"])
            n = sum(1 for e in leaves if int(e.get("parentIndex") or -1) == season)
        out.append(f"{_flag(n >= files)} Plex: show found, {n} episode(s)"
                   + ("" if n >= files else f"; Sonarr has {files} file(s), so {files - n} aren't in Plex yet: refresh_plex"))
    elif files:
        out.append(f"[!!] Plex: show NOT FOUND, though Sonarr has {files} episode file(s): refresh_plex, then check again")
    out += search_lines("sonarr", await arr_searches("sonarr", item.id, {e["id"] for e in eps if e.get("id")}))
    out.append("For one episode, call trace_title again with season and episode.")
    return lines(out)


async def trace_title(title: str, season: int | None = None, episode: int | None = None) -> str:
    """Follow one movie, show or episode through the whole chain and point at the first broken link:
    Seerr request > Radarr/Sonarr (monitored, released/aired) > grabs and failures > queue > qBittorrent >
    file on disk > Plex (found, right file, right match) > Bazarr subtitles > the owner's script logs.
    Use for "where is X", "why didn't X download", "it downloaded, why isn't it in Plex". For TV give
    season (and episode) when the question is about specific episodes."""
    kind = "series" if season is not None else None
    item, msg = await media.resolve(title, kind)
    if not item:
        return msg or "Not found."
    if not item.id:
        seerr, err = await safe(ev.seerr_media(item.kind, item.tmdb), "Seerr")
        return lines(f"{item.label} is not in {'Radarr' if item.kind == 'movie' else 'Sonarr'}.",
                     ev.seerr_lines(seerr) if not err else [err],
                     "It can be requested with request_title.")
    if item.kind == "movie":
        return await _trace_movie(item)
    if season is not None and episode is not None:
        return await _trace_episode(item, season, episode)
    return await _trace_series(item, season)


# --- file_report --------------------------------------------------------------------------------------

def _minutes(runtime: str | None) -> float:
    m = re.match(r"(?:(\d+):)?(\d+):(\d+)", runtime or "")
    if not m:
        return 0.0
    h, mi, se = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
    return h * 60 + mi + se / 60


def _cf_specs(cf: dict, langs: dict[int, str] | None = None) -> str:
    """One line per kind of condition; plain language lists are merged ("any of: ...")."""
    any_lang, parts, required = [], [], []
    for s in cf.get("specifications") or []:
        fields = {f.get("name"): f for f in s.get("fields") or []}
        field = fields.get("value") or {}
        val = field.get("value")
        kind = s.get("implementation", "").replace("Specification", "")
        if isinstance(val, (int, float)) and kind == "Language":
            val = (langs or {}).get(int(val)) or {-2: "Original", -1: "Any"}.get(int(val)) or f"language #{val}"
            if not s.get("negate") and not s.get("required"):
                any_lang.append(str(val))
                continue
        elif "min" in fields and "max" in fields:  # a range, not one value: Size (GB per release), Radarr's Year
            unit = fields["max"].get("unit") or ""
            val = f"{fields['min'].get('value')} to {fields['max'].get('value')} {unit}".strip()
        else:  # the app sends the names of its choices along: release type 3 is "Season Pack"
            val = next((o.get("name") for o in field.get("selectOptions") or [] if o.get("value") == val), val)
        text = f"{'NOT ' if s.get('negate') else ''}{kind} {str(val)[:200]}"
        (required if s.get("required") else parts).append(text)
    if any_lang:
        parts.insert(0, "release language is " + " or ".join(any_lang))
    out = []
    if required:
        out.append("ALL of: " + "; ".join(required))
    if parts:
        out.append(("AND any of: " if required else "any of: ") + "; ".join(parts))
    return " ".join(out)[:900]


async def _rules(app: str, profile_id: int, quality_name: str) -> tuple[list[str], dict | None]:
    (prof, _), (defs, _), (cfs, _), (lang, _) = await asyncio.gather(
        safe(net.arr(app, f"/qualityprofile/{profile_id}"), app), safe(net.arr(app, "/qualitydefinition"), app),
        safe(net.arr(app, "/customformat"), app), safe(net.arr(app, "/language"), app))
    langs = {int(x.get("id")): x.get("name") for x in lang or [] if x.get("id") is not None}
    out = []
    qdef = None
    if prof:
        allowed = []
        for it in prof.get("items", []):
            if it.get("allowed"):
                if it.get("items"):
                    allowed += [x["quality"]["name"] for x in it["items"] if x.get("allowed", True)]
                elif it.get("quality"):
                    allowed.append(it["quality"]["name"])
        fmts = ", ".join(f"{f.get('name')} {f.get('score'):+d}" for f in prof.get("formatItems", []) if f.get("score"))
        out.append(f"Profile '{prof.get('name')}': allows {', '.join(allowed)}; upgrades "
                   f"{'ON' if prof.get('upgradeAllowed') else 'OFF (the first acceptable copy is final)'}; minimum format "
                   f"score {prof.get('minFormatScore')}; format scores: {fmts or 'none'}.")
        neg = {f.get("format"): f.get("score") for f in prof.get("formatItems", []) if (f.get("score") or 0) < 0}
        for cf in cfs or []:
            if cf.get("id") in neg:
                out.append(f"  Rule '{cf.get('name')}' ({neg[cf['id']]:+d}) matches when: {_cf_specs(cf, langs)}")
    for d in defs or []:
        if (d.get("quality") or {}).get("name") == quality_name:
            qdef = d
            out.append(f"Size rule for {quality_name}: {d.get('minSize')}-{d.get('maxSize')} MB per minute "
                       f"(preferred {d.get('preferredSize')}).")
    return out, qdef


async def file_report(title: str, season: int | None = None, episode: int | None = None) -> str:
    """Why is this copy (bad)? For the file on disk: what it really is (resolution, codec, bitrate, audio,
    languages, size per minute), where it came from (release name, group, indexer, how and when grabbed),
    the quality rules it passed and how close it came to their limits. For TV give season and episode."""
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return msg or "Not found."
    if not item.id:
        return f"{item.label} is not in the library."
    if item.kind == "movie":
        m = await media.movie(item.id)
        f = m.get("movieFile") or {}
        if not f:
            return f"{item.label} has no file yet. Use trace_title to see why."
        full, _ = await safe(net.arr("radarr", f"/moviefile/{f['id']}"), "Radarr")
        f = full or f
        hist = await net.arr("radarr", "/history/movie", params={"movieId": item.id}) or []
        profile_id = m.get("qualityProfileId")
        app, label = "radarr", item.label
    else:
        if season is None or episode is None:
            return "For TV, give season and episode."
        e = await media.episode(item.id, season, episode)
        if not e or not e.get("episodeFileId"):
            return f"{item.title} S{season:02d}E{episode:02d} has no file. Use trace_title."
        f = await net.arr("sonarr", f"/episodefile/{e['episodeFileId']}")
        res = await net.arr("sonarr", "/history", params={"episodeId": e["id"], "pageSize": 30})
        hist = (res or {}).get("records", []) if isinstance(res, dict) else (res or [])
        profile_id = (await media.series(item.id)).get("qualityProfileId")
        app, label = "sonarr", f"{item.title} S{season:02d}E{episode:02d}"
    hist = sorted(hist, key=lambda h: h.get("date", ""), reverse=True)
    mi = f.get("mediaInfo") or {}
    q = ((f.get("quality") or {}).get("quality") or {}).get("name", "?")
    minutes = _minutes(mi.get("runTime"))
    mb_min = (f.get("size", 0) / 1048576 / minutes) if minutes else 0
    cfs = ", ".join(c.get("name") for c in f.get("customFormats") or []) or "none"
    out = [f"FILE REPORT {label}",
           f"File: {f.get('path') or f.get('relativePath')}",
           f"What it is: {mi.get('resolution', '?')} {mi.get('videoCodec', '?')} {mi.get('videoBitDepth', '')}bit "
           f"{mi.get('videoDynamicRangeType') or mi.get('videoDynamicRange') or 'SDR'}, video "
           f"{(mi.get('videoBitrate') or 0) / 1e6:.1f} Mbps, {mi.get('videoFps', '?')} fps; audio {mi.get('audioCodec', '?')} "
           f"{mi.get('audioChannels', '?')} ch ({mi.get('audioLanguages', '?')}), {mi.get('audioStreamCount', '?')} track(s); "
           f"embedded subtitles: {mi.get('subtitles') or 'none'}; runtime {mi.get('runTime', '?')}",
           f"Size: {size(f.get('size'))} = {mb_min:.1f} MB per minute.",
           f"Labelled: {q}; release group {f.get('releaseGroup') or '?'}; scene name {f.get('sceneName') or '?'}; "
           f"custom formats now: {cfs} (score {f.get('customFormatScore', '?')}); languages "
           f"{', '.join(l.get('name', '') for l in f.get('languages') or [])}.",
           f"Original file name: {f.get('originalFilePath') or '?'}"]
    grab = next((h for h in hist if h.get("eventType") == "grabbed"), None)
    imp = next((h for h in hist if h.get("eventType") in ("downloadFolderImported", "movieFolderImported", "seriesFolderImported")), None)
    out.append("Where it came from: " + (ev.history_line(grab) if grab else
               "no grab on record (imported from a folder by hand, or the history was cleared)."))
    if imp:
        out.append("Import: " + ev.history_line(imp))
    rules, qdef = await _rules(app, profile_id, q)
    out += rules
    notes = []
    if qdef and mb_min:
        lo, pref = qdef.get("minSize") or 0, qdef.get("preferredSize") or 0
        if mb_min < (lo or 0) * 1.5:
            notes.append(f"Very small for {q}: {mb_min:.1f} MB/min against a floor of {lo} (preferred {pref}): "
                         "a heavily compressed encode.")
    vb = (mi.get("videoBitrate") or 0) / 1e6
    if "1080" in q and 0 < vb < 3:
        notes.append(f"Video bitrate {vb:.1f} Mbps is low for 1080p (a typical WEB-DL is 5-10 Mbps).")
    width = int(re.match(r"(\d+)", mi.get("resolution") or "0").group(1)) if re.match(r"\d+", mi.get("resolution") or "") else 0
    if "1080" in q and 0 < width < 1700:
        notes.append(f"Labelled {q} but the picture is only {mi.get('resolution')} wide: an upscale or mislabel.")
    if grab and (grab.get("data") or {}).get("indexer", "").lower().startswith("yts"):
        notes.append("From YTS (Radarr priority 1): small encodes win ties.")
    if grab and grab.get("customFormatScore", 0) < 0:
        notes.append(f"It scored {grab.get('customFormatScore')} on custom formats but still passed the minimum.")
    if notes:
        out.append("Why it may look bad: " + " ".join(notes))
    return lines(out)


# --- languages --------------------------------------------------------------------------------------------------------

_LANGS = {"eng": "English", "jpn": "Japanese", "afr": "Afrikaans", "spa": "Spanish", "fra": "French", "fre": "French",
          "deu": "German", "ger": "German", "ita": "Italian", "por": "Portuguese", "rus": "Russian", "kor": "Korean",
          "zho": "Chinese", "chi": "Chinese", "hin": "Hindi", "tel": "Telugu", "tam": "Tamil", "ara": "Arabic",
          "nld": "Dutch", "dut": "Dutch", "swe": "Swedish", "nor": "Norwegian", "dan": "Danish", "fin": "Finnish",
          "pol": "Polish", "tur": "Turkish", "tha": "Thai", "vie": "Vietnamese", "ind": "Indonesian", "heb": "Hebrew",
          "und": "unknown"}


def _lang(s: dict) -> str:
    """The track's language in English (Plex sometimes names it in its own script, e.g. 日本語 for Japanese)."""
    code = (s.get("languageCode") or "").lower()
    return _LANGS.get(code) or s.get("language") or s.get("languageTag") or code or "unknown language"


def _home_first(names: list[str]) -> list[str]:
    """English and Afrikaans first (the household's languages), the rest in their order."""
    return sorted(names, key=lambda x: (not x.startswith("English"), not x.startswith("Afrikaans")))


async def _tracks(rating_key: str) -> tuple[list[dict], list[dict]]:
    """(audio, subtitle) streams of one Plex item, read from the file Plex has (not from the release name)."""
    res = await net.plex(f"/library/metadata/{rating_key}")
    md = ((res or {}).get("Metadata") or [{}])[0]
    audio, subs = [], []
    for med in md.get("Media") or []:
        for part in med.get("Part") or []:
            for s in part.get("Stream") or []:
                if s.get("streamType") == 2:
                    audio.append(s)
                elif s.get("streamType") == 3:
                    subs.append(s)
    return audio, subs


def _audio_text(audio: list[dict]) -> str:
    return ", ".join(f"{_lang(a)} ({(a.get('codec') or '?').upper()} {a.get('channels', '?')}ch"
                     f"{', default' if a.get('default') else ''})" for a in audio) or "none listed"


def _subs_text(subs: list[dict]) -> str:
    names: list[str] = []
    for s in subs:
        name = f"{_lang(s)}{' (forced)' if s.get('forced') else ''}{' (separate file)' if s.get('key') else ''}"
        if name not in names:
            names.append(name)
    names = _home_first(names)
    return (", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")) or "none"


async def languages(title: str, season: int | None = None, episode: int | None = None) -> str:
    """Audio and subtitle languages of what's in Plex, read from the files themselves: a movie, one episode, or a season
    (TV without season: the newest season in Plex). For "does it have the English dub / English subtitles?"."""
    item, msg = await media.resolve(title, "series" if season is not None else None)
    if not item:
        return msg or "Not found."
    gone = f"{item.label} isn't in Plex yet, so its tracks can't be read (trace_title shows where it is)."
    if item.kind == "movie":
        m, _ = await plex.find_movie(item.title, item.year, item.tmdb, item.path)
        if not m:
            return gone
        audio, subs = await _tracks(m["ratingKey"])
        return f"{item.label}: audio {_audio_text(audio)}; subtitles {_subs_text(subs)}."
    show, _ = await plex.find_show(item.title, item.tvdb, item.tmdb)
    if not show:
        return gone
    leaves = await plex.show_episodes(show["ratingKey"])
    seasons = sorted({int(e.get("parentIndex") or 0) for e in leaves})
    if season is None and seasons:
        season = seasons[-1]
    eps = sorted((e for e in leaves if int(e.get("parentIndex") or -1) == season
                  and (episode is None or int(e.get("index") or -1) == episode)), key=lambda e: int(e.get("index") or 0))
    if not eps:
        code = f"S{season:02d}" + (f"E{episode:02d}" if episode is not None else "") if season is not None else "anything"
        return f"Plex has no {code} of {item.title} (seasons in Plex: {seasons or 'none'})."
    tracks = await asyncio.gather(*(_tracks(e["ratingKey"]) for e in eps[:40]))
    if episode is not None:
        audio, subs = tracks[0]
        return f"{item.title} S{season:02d}E{episode:02d}: audio {_audio_text(audio)}; subtitles {_subs_text(subs)}."
    n, a_count, s_count = len(tracks), Counter(), Counter()
    codes = [f"E{int(e.get('index') or 0):02d}" for e in eps[:n]]
    for audio, subs in tracks:
        a_count.update({_lang(a) for a in audio})
        s_count.update({_lang(s) for s in subs})

    def which(lang: str, kind: int) -> str:   # the episodes that have it, when not all do
        have = [c for c, t in zip(codes, tracks) if lang in {_lang(x) for x in t[kind]}]
        return f" ({', '.join(have[:10])}{' ...' if len(have) > 10 else ''})" if len(have) < n else ""
    audio_line = ", ".join(f"{lang} {c}/{n}{which(lang, 0)}" for lang, c in a_count.most_common()) or "none listed"
    subs_langs = _home_first([lang for lang, _ in s_count.most_common()])
    subs_line = (", ".join(f"{lang} {s_count[lang]}/{n}{which(lang, 1)}" for lang in subs_langs[:4])
                 + (f", and {len(subs_langs) - 4} other languages" if len(subs_langs) > 4 else "")) or "none"
    return lines(f"{item.title} season {season}, {n} episode(s) in Plex.", f"Audio: {audio_line}.",
                 f"Subtitles: {subs_line}.")


def register(mcp) -> None:
    for fn in (find_title, trace_title, file_report, languages):
        mcp.tool(annotations=READ, structured_output=False)(fn)
