# MEDIASERVER pipeline reference (mapped 2026-12-17, read-only survey)

## Drives
- C: WD SN570 SSD (NTFS): OS + SSD staging `C:\qBittorrent-incomplete\<category>`.
- F: ST5000LM000 SMR (NTFS): qBittorrent save path `F:\Downloads\<category>`.
- G: ST6000DM003 SMR (exFAT): movies `G:\#Movies`.
- I: ST8000DM004 SMR (exFAT): series 1 `I:\# Series` (93-96% full; older shows).
- K: ST8000DM004 SMR (NTFS): series 2 `K:\# Series 2` (default for new series since 12-11).
- exFAT (G:, I:) means no hardlinks and no folder-change events: every import is a cross-volume copy and Plex needs an explicit scan (plex-scan).

## Flow: movie
1. Seerr (Docker, 127.0.0.1:5055) sends to Radarr with profile 8 "HD 1080p", root `G:\#Movies`, minimum availability "released"; Radarr searches on add.
2. Radarr (service): only requested films are monitored (owner policy since 2026-12-10; 225 of ~2,400 monitored). RSS every 30 min. Delay profile: anything below 1080p waits 120 min; 1080p is grabbed at once.
3. Indexers via Prowlarr only: YTS (Radarr priority 1), 1337x (5), LimeTorrents (40), TPB (40). All public, all through the "trawl" FlareSolverr replacement (127.0.0.1:8191, 60 s timeout). minimumSeeders 1.
4. qBittorrent (desktop app, 127.0.0.1:8080): category `radarr` saves to `F:\Downloads\radarr`.
5. SSD staging: qBittorrent's "run on torrent added" hook (ssd-staging.ps1, also every 10 min) points new downloads at `C:\qBittorrent-incomplete\<cat>` while C: keeps 40 GB free; qBittorrent moves them to F: on completion. Otherwise they stay on F:.
6. Import: completed-download handling every minute; copy F: -> G: (hardlink fails cross-volume). Folder `{Movie Title} ({Release Year})`. RENAMING IS OFF: files keep release names. Imports need 50 GB free. Recycle bin `G:\_Duplicates_Quarantine\_radarr-recycle-bin` (14 days).
7. After import qBittorrent's 1-minute seeding limit stops the torrent and Radarr removes it with its files (clear-imported-downloads.ps1 is the 15-min backstop). So after import, evidence is in *arr history (droppedPath/importedPath) and qbittorrent.log, not in qBittorrent.
8. Plex: Radarr Connect runs plex-scan.cmd (as SYSTEM) on Download/Upgrade/Rename/Delete: partial scan of that folder in library 4 "Movies". Log `docker\backups\plex-scan.log`.
9. Seerr's "Plex Recently Added Scan" (every few minutes) then marks the request available.
10. Bazarr (Docker) fetches English subtitles on Radarr's event. Paths: `G:\#Movies\` = `/media/movies/`.

## Flow: TV
- Same chain. Seerr -> Sonarr profile 8, root `K:\# Series 2`. Existing series keep their folder (206 on I:, 191 on K:).
- Sonarr: 24 of ~400 series monitored; monitorNewItems "none" for almost all: NEW SEASONS NEED A REQUEST. RSS every 15 min. Category `tv-sonarr` -> `F:\Downloads\tv-sonarr`. Folder `{Series Title}\Season {season}`. Renaming off.
- Sonarr indexers: 1337x, LimeTorrents, TPB (no YTS).
- plex-scan scans the series folder in library 5 "Series" (K:\# Series 2 and I:\# Series). Bazarr: `I:\# Series\` = `/media/tv1/`, `K:\# Series 2\` = `/media/tv2/`.

## qBittorrent
- Up to 8 active downloads (12 torrents, 4 uploads); slow torrents (<100 KiB/s for 60 s) don't count.
- Scheduler 05:00-22:00 daily: alternative limit ~80 Mbit/s down. Upload 2 MiB/s always.
- Log `C:\Users\MEDIASERVER\AppData\Local\qBittorrent\logs\qbittorrent.log`.
- NEVER list all torrents (memory leak): ask by hashes (*arr downloadId), filter or category.

## Quality rules (live, profile 8 "HD 1080p", Radarr and Sonarr)
- Allowed: 720p group (WEBDL, WEBRip, Bluray; Sonarr also HDTV-720p) and 1080p group (HDTV, WEBDL, WEBRip, Bluray). Not allowed: SD, DVD, 2160p, Remux, CAM/TS/TC.
- Cutoff 1080p. UPGRADES OFF: the first acceptable copy is final. minFormatScore -1000.
- Custom formats: "Reject hardcoded subs or cam" -10000 (title regex HC, HARDSUB, CAM, TS, TC, SCR, R5, VOSTFR...); "Reject foreign dub" -10000; "Extra dub languages" -500 (still allowed); "Prefer English" +10; "Prefer dual audio" +10; "Released before 1980" 0 (profile 9: -10000).
- Size (MB per minute, min/preferred/max): 1080p 2/95/150; 720p 1/50/80. A 2-hour film can legally be ~240 MB.
- Whole season packs (Sonarr): a ceiling is PREPARED, NOT APPLIED (2026-12-22). Until it is, only the MB per minute counts, so a pack of 25 x 24 min may be 88 GB (an 81.2 GB one was taken 2026-12-19). It will be the custom format "Season pack too big": season packs and batches of episodes over 40 GB (the owner may pick another number), -10000 in every Sonarr profile in use. It is on only if Sonarr has that custom format: file_report on a TV episode then lists it as a rule. Script: Pitwall repo, deploy/mediaserver/season_pack_limit.py.
- Propers/repacks: do not upgrade. Indexer minimum seeders 1.
- Why bad copies get through: every rule reads the release TITLE (a fake or upscale named "1080p WEB h264" passes); HD/HDRip/HDTV-1080p are allowed; multi-audio with English scores -500 and passes; YTS has priority 1 so small encodes win; 720p is taken after the 2 h delay when no 1080p exists; upgrades are off.
- set-quality-rules.ps1 is STALE (would turn upgrades on and availability "announced"): never re-run it blindly.

## Custom scripts (docker\scripts, scheduled as MEDIASERVER, hidden)
- ssd-staging.ps1: see flow. Log `docker\ssd-staging.log` ("SSD 1,6 GB <name> (room left ...)", "F: ... stays on F:", "ERROR moving").
- check-fakes-soon.ps1 -> remove-fake-downloads.ps1 ~20 s and 90 s after a torrent is added; also every 15 min and hourly. Fake = no video + a program file, a program >=1 MB next to a video, or (Sonarr) an episode airing >24 h after the grab. Removes via the *arr queue with blocklist and sends a phone note. Never touches imported files. Log `docker\fake-downloads.log` ("removed fake: ...").
- clear-imported-downloads.ps1 (every 15 min): removes finished, imported torrents; quarantines old loose copies to `<drive>:\_Duplicates_Quarantine\_replaced\`; starts search-open-requests once a day from 01:00. Log `Documents\Media Inventory\download-cleanup.log`.
- search-open-requests.ps1 (nightly from 01:00): re-searches approved, not-yet-available Seerr requests (max 20/night). Log `docker\request-search.log` ("searched: <title> (request #N by X): nothing found / grabbed ...", "note: not in Radarr / unmonitored / request failed").
- plex-scan.ps1/.cmd: see flow ("radarr Download : scan library 4 <folder>", "no Plex library contains <path>", "ERROR").
- ensure-media-apps.ps1 (every 5 min): starts qBittorrent/Docker if down; restarts Plex if missing twice. Log `Documents\Media Inventory\media-apps-watchdog.log`.
- check-stack.ps1 (hourly at :30 + logon): the health report `docker\stack-report.txt`, phone alerts on new failures. Runs the fake remover first.
- stall-guard.ps1: DISABLED since 2026-12-07 (removed downloads that were still progressing). No automatic removal of stalled torrents.
- plex-subtitle-refresh.ps1: touches folder times so Plex sees Bazarr's new subtitles (Docker writes don't change folder times on exFAT). Its scheduled task DOES NOT EXIST; last run 2026-12-14.
- k-readonly.ps1: K: read-only switch (admin); after toggling, restart Docker or Bazarr loses its mount.
- One-off history: organize-loose-movies / organize-series (2026-12-04), free-space-c (2026-12-12).

## Seerr
- Request status: 1 waiting for approval, 2 approved, 3 declined, 4 failed, 5 completed. Media status: 3 processing, 4 partly available, 5 available.
- Jobs: Recently Added Scan (minutes), Watchlist Sync, Download Sync; nightly Plex/Radarr/Sonarr scans 03:00-05:00.
- Quotas: movies 10 per 7 days, TV 5 per 7 days. Log inside the container: /app/config/logs/seerr.log.

## Removing a title (remove, delete, unmonitor, stop downloading)
- Owner's rule (2026-12-18): Radarr/Sonarr entries are never deleted; "remove it" means unmonitor. A media file is deleted only when the copy is bad, and only with the owner's approval.
- Stop a title downloading: Shakedown unmonitor_titles (monitoring off; the entry, any files and Plex stay). Batch: the ids policy_audit lists (radarr:812, sonarr:45), one approval for the whole list. By hand: Radarr/Sonarr > the title > monitored (bookmark icon) off, or the Movie/Series Editor > select > Monitored: off.
- Delete a bad copy (cam, won't play, wrong language, broken): Shakedown delete_media_file, the owner's chats only, one movie or episode file per approval, through Radarr/Sonarr (their records stay right; their recycle bin if one is set), refused while it is playing. Then find_better (blocklist that release, search again) or stop_monitoring; Plex rescans the folder.
- A download still in the queue is not a deletion: replace_download (remove it, blocklist, search again).
- Never: delete the Radarr/Sonarr entry together with its files, or remove a Plex library folder (Plex auto-empties trash).

## Failure modes and evidence
- Request never approved / failed: Seerr request status 1 or 4; request-search.log "request #N failed".
- Not in Radarr/Sonarr or unmonitored: the *arr item; request-search.log "not in Radarr" / "unmonitored".
- Film not "released": Radarr isAvailable=false (release dates); request-search.log "films not out yet".
- Nothing found / all rejected: request-search.log "nothing found"; release search rejections; Prowlarr indexer status; trawl /health; the 1337x feed check in stack-report.
- Delay profile hold (<1080p): queue status "delay" for up to 120 min.
- Stalled / no seeds / no metadata: qBittorrent state stalledDL / metaDL, seeds, availability. Nothing removes these automatically.
- Fake: fake-downloads.log "removed fake", *arr blocklist, history downloadFailed. A fake that already imported is not removed automatically (episode aired >24 h after the grab, no audio, program file in the folder).
- Stays on F: / staging move failed: ssd-staging.log " F: " or " ERROR "; qBittorrent state "moving" that never ends.
- Import blocked/pending: *arr queue trackedDownloadState importBlocked/importPending/failedPending + statusMessages; stack-report "Downloads needing you"; the app log "Import failed".
- Disk full / root folder missing / drive read-only: *arr rootfolder (imports need 50 GB free), health; K: read-only (k-readonly.txt).
- Import crawling (SMR drive choked): stack-report "Media drive speed".
- Imported but not in Plex: plex-scan.log has no line for the folder, "no Plex library contains", or ERROR; Plex file paths vs the *arr file path. Renaming off: Plex can misnumber episodes without SxxEyy.
- Wrong Plex match: Plex guids (tmdb://, tvdb://) vs the *arr ids.
- Seerr still "processing" while Plex has it: Seerr's Recently Added Scan.
- Subtitles missing: Bazarr wanted lists and log (e.g. OpenSubtitles download limit); and Plex not listing a subtitle Bazarr has (folder time not touched).

## Unusual things to remember
- Leftover staged fakes sat in `C:\qBittorrent-incomplete\tv-sonarr\` on 2026-12-17 (their torrents were removed, the files with .exe weren't): staging leftovers are deleted by hand (TODO.md).
- Plex library 5 lists a stale location `I:\# Series\Bones\Bones Season 2`.
- Libraries span the whole drive folders: 72 unmapped folders on G: are in Plex but not Radarr.
- Right after a Radarr/Sonarr restart their queue is empty for a while.
- dash-actions' findTorrent() lists all torrents (the leaking call) when a dashboard download button is pressed.
- Time windows: download cap 05:00-22:00, nightly searches from 01:00, backup 04:00, Seerr/Bazarr syncs 03:00-05:00, Plex butler 02:00-05:00, drives kept awake 17:00-23:00.
