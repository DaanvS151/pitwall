"""What the model reads about each tool: short and plain, so it picks the right one (2026-12-19, "make Shakedown
lighter"). The functions' own docstrings stay the fuller notes for whoever maintains the code; server.py applies these
at registration. Action tools say "Approval dialog." (the instructions explain the dialog)."""

DESCRIPTIONS = {
    # look
    "server_overview": "Is the server OK? check-stack result, app health, CPU/RAM/GPU, disks, memory, remote route, "
                       "downloads, who's watching.",
    "find_title": "Find a movie or show by a loose name (add the year to narrow it): matches, in the library or not, "
                  "status. kind: movie, series or any.",
    "trace_title": "Where is X / why didn't X arrive / why isn't it in Plex: follows it from request to Plex (Radarr/"
                   "Sonarr and their own searches, grabs, queue, file, Plex, subtitles) and names the first broken "
                   "link. One episode: season and episode.",
    "file_report": "Why is this copy bad: what the file really is (resolution, bitrate, audio, size per minute), where "
                   "it came from, and which rule let it through. TV: season and episode.",
    "languages": "Audio and subtitle languages read from the files in Plex (English dub? English subtitles?): a movie, "
                 "one episode, or a season (TV without season: the newest).",
    "download_queue": "What's downloading or waiting to import (stuck items flagged, the speed cap), and what was "
                      "imported in the last 24 h and whether Plex shows it yet.",
    "release_options": "Search the indexers WITHOUT grabbing: what's out there and why each release would be "
                       "rejected. A movie, one episode (season + episode) or a season. Runs in the background: on "
                       "\"still searching\", tell the user and call again later with the same arguments.",
    "watching": "Who is watching now (period \"now\"), or who watched what: period today, yesterday, weekend, this "
                "week, last week, or \"days\" for the last N days. account: part of a name.",
    "whats_new": "Added to Plex in the last N days, and airing or releasing in the next N days.",
    "requests": "Seerr requests and where each stands. status: recent, pending, processing, available or failed.",
    "relay_status": "Remote viewing: the Oracle relay's health (uptime, latency, outages, tunnel) and Plex's own "
                    "emergency relay.",
    "policy_audit": "The owner's media rules checked live (upgrades off, \"released\", only requested items download, "
                    "new seasons need a request, delays, day cap, seeding, tasks, relay): OK or DRIFT, with ids "
                    "(radarr:812, sonarr:45) for unmonitor_titles.",
    "network_now": "\"The internet is slow\": qBittorrent against its cap, Plex stream bandwidth, adapter traffic, "
                   "ping.",
    "logs_search": "Search the logs. source: all, radarr, sonarr, prowlarr, qbittorrent, plex, bazarr, seerr, scripts "
                   "or windows. pattern: case-insensitive regex (empty: warnings and errors). hours: how far back.",
    "ops_notes": "The owner's runbooks and the pipeline reference: setup, rules, scripts, failure modes, how to remove "
                 "a title. topic: a few words.",
    "suggest_media": "Check suggestions against the library. FIRST search the web for titles that fit the user's mood; "
                     "THEN call with mood (their words), candidates (\"Title (Year) [TV]\" or \"[movie]\", up to 25) "
                     "and sources (the URLs you used; required). Says what they don't have, haven't watched, watched "
                     "or requested.",
    # act
    "search_now": "Search now and download the best acceptable release: a missing movie, one episode, or a season's "
                  "missing aired episodes. Approval dialog.",
    "request_title": "Request a movie or show in Seerr (a FAILED request is retried, not duplicated). kind: movie, "
                     "series or any. seasons for TV (default: all not yet requested). Approval dialog.",
    "fetch_subtitles": "Bazarr subtitle search for one movie or episode, then Plex picks it up. language: e.g. en. "
                       "Approval dialog.",
    "refresh_plex": "Plex rescans one movie's or show's folder (it downloaded but Plex doesn't show it). Approval "
                    "dialog.",
    "replace_download": "Remove a stuck or fake download still in the queue, blocklist it and search again. Never "
                        "touches imported files. Approval dialog.",
    "restart_app": "Restart one stuck app: radarr, sonarr, prowlarr, bazarr, seerr, qbittorrent or plex (never Plex "
                   "while someone watches). Approval dialog.",
    "plex_relay": "Plex's own relay: \"on\" by hand (2 Mbps emergency route for remote viewers) or back to \"auto\". "
                  "Approval dialog.",
    "wake_workstation": "Wake-on-LAN for WORKSTATION, the local AI PC. Approval dialog.",
    "run_health_check": "Run check-stack now and report (waits for its 60 s re-check). Approval dialog.",
    "unmonitor_titles": "Stop titles downloading (\"remove from Radarr/Sonarr\"): monitoring off; entry, files and Plex "
                        "stay. items: ids from policy_audit (radarr:812) or \"Title (Year)\", up to 50. Approval dialog.",
    "delete_media_file": "Delete ONE bad media file (cam, won't play, wrong language, broken) through Radarr/Sonarr; "
                         "refused while playing. reason: the user's words. afterwards: find_better (blocklist + search "
                         "again) or stop_monitoring. Not for queued downloads. Approval dialog.",
}
