# Shakedown — the MEDIASERVER operator

Shakedown answers questions about the media server and makes small, approved fixes. In Pitwall it is a
**tool you switch on per chat** (the composer's + menu, off by default) with the agents that have it (`docs/agents.md`), for both users
(since 2026-12-17; before that it was two separate models). The tools and their instructions
(`shakedown/shakedown/instructions.md`, sent at MCP initialize) come from the Shakedown MCP server on
MEDIASERVER, so Open WebUI adds the instructions only to chats where Shakedown is on.

Design rule (owner, 2026-12-17): tools only where model judgement beats plain automation. Shakedown
investigates and explains; detection and routine fixes stay in the owner's scripts (check-stack, fake
remover, staging, watchdog). Tools are few, broad and return pre-digested evidence, not raw API dumps.

## Where it runs

| What | Value |
|---|---|
| Code | this repo, `shakedown/` (package `shakedown/shakedown`, tests `shakedown/tests`, deploy scripts `shakedown/deploy`) |
| On MEDIASERVER | `C:\Users\MEDIASERVER\shakedown\`: `app\` (code + `.venv`), `python\` (uv-managed Python 3.13), `bin\uv.exe`, `logs\`, `token.txt`, `owner-ids.txt` (owner routing, read at start-up) |
| Process | `pythonw -m shakedown` as MEDIASERVER, **no admin rights**, listens on 127.0.0.1:8765 only; ~55 MB RAM, idle when not asked |
| Start / recovery | Task **Shakedown - tool server**: at logon (+1 min; auto-logon is on) and every 5 min while not running (IgnoreNew). Measured: back 46 s after a kill. One instance only (named mutex + exclusive port bind) |
| Network | Tailscale Serve `https://mediaserver.tailbd2723.ts.net:8765/mcp`, tailnet only (no Funnel). Every request needs the bearer token; host header checked |
| Open WebUI | Admin > External tools: connection id `shakedown` (admins + Isanne can switch it on), set by `scripts/owui_config.py`; token in `.secrets/shakedown-token.txt`; custom header `X-Shakedown-User: {{USER_ID}}` (owner routing) |
| Dependencies | `mcp` 2.3.0 (official SDK, same as Open WebUI's client), `psutil`; pinned in `shakedown/uv.lock` |

## Wake routes (for the Pitwall dashboard)
Plain HTTP on the same port, no model involved: `GET /workstation` → `{"ok", "state": "On|Off"}` and
`POST /wake/workstation` → host-metrics `POST /wake/workstation` (sends nothing if WORKSTATION is already on;
at most one wake a minute; logged in `actions.log` as "wake (dashboard route)"). They take a separate
**wake-only token** (`C:\Users\MEDIASERVER\shakedown\wake-token.txt`, copy `.secrets/shakedown-wake-token.txt`)
that opens nothing else; the MCP endpoint refuses it. So WORKSTATION can be woken three ways, all through
MEDIASERVER's host-metrics: the MEDIASERVER dashboard tile, asking Shakedown in chat (approval dialog), and
the Pitwall dashboard button via these routes. Tested from pitwall 2026-12-17.

## Safety model
- **Read tools** change nothing. **Action tools** first make a plan (exact item, already done?, guards) and
  then ask the user in Open WebUI's approval dialog (MCP elicitation): **Submit** = go ahead, **Decline** /
  **Cancel** = nothing happens. The model never sees or fills the approval; a client that can't show the
  dialog gets an error, and an unanswered dialog (no browser) is a cancel: tested, fails closed.
- Only a real dialog answer counts as approval (the SDK would pass other resolver values as "accepted"; see
  `approval.py`). Every attempt, approved or not, is a line in `logs\actions.log`.
- No action changes the owner's rules. Only `delete_media_file` deletes media: the owner's chats only (below), one
  movie or episode file per approval, through Radarr/Sonarr (their recycle bin, 14 days), refused while it plays.
  Radarr/Sonarr entries are never deleted: "remove it" is `unmonitor_titles` (owner, 2026-12-18). Imported files
  are never replaced (upgrades are off; replacing needs the "new copy in place first" flow, planned with `grab`).
- **Owner routing** (2026-12-19): two MCP servers share the port. Open WebUI sends the chatting user's id in
  `X-Shakedown-User` (connection header `{{USER_ID}}`, filled in per request); an id in `owner-ids.txt` (Daan,
  `6bf3a108-…`) gets the owner app, everyone else and any request without the header the shared app, which has no
  owner tools at all ("Unknown tool" if called). Only Open WebUI holds the bearer token, so only it sets the header.
- Guards in code: Plex won't restart while anyone streams; one indexer search at a time (1337x rate limit);
  qBittorrent is only asked by hashes/filter/category (its full list leaks memory); keys and the history
  fields that can carry the Prowlarr key (`downloadUrl`, `guid`) are never returned; public IPs masked;
  titles, release names and logs are treated as data, never instructions (server instructions + prompt).

## Tools

| Tool | Answers |
|---|---|
| `server_overview` | "Is the server OK?": check-stack result, app health, CPU/RAM/GPU, disks, memory breakdown (commit vs programs vs kernel, top handle holders), remote route, downloads, who's watching |
| `find_title` | Which title is meant; in the library or not, status |
| `trace_title` | "Where is X / why didn't X arrive / it downloaded, why isn't it in Plex": Seerr request > Radarr/Sonarr (incl. their own search for it: running now, or when it last ran and how long it took) > grabs and failures > queue > qBittorrent > file on disk > Plex (found, right file, right match, subtitle tracks) > Bazarr > the owner's script logs; names the first broken link |
| `file_report` | "Why is this copy bad?": what the file really is (resolution, bitrate, audio, MB/min), where it came from (indexer, release, how grabbed, languages read from the name), the rules it passed and what each rejection rule looks for |
| `languages` | "English dub? English subtitles?": audio and subtitle languages read from the files in Plex, for a movie, one episode, or a season (which episodes have which audio) |
| `download_queue` | Everything downloading or waiting to import, stuck items flagged, the day cap; and what was imported in the last 24 h and whether Plex shows it yet (the daily health agent reads this; `refresh_plex` fixes a miss) |
| `release_options` | Search without grabbing: what the indexers have and why each release would be rejected. Runs in the background: answers within 40 s ("still searching, ask again in a minute or two"), keeps the result 30 min; doesn't start a second search while Radarr/Sonarr is already searching that title itself |
| `watching` | Who's watching now (route: LAN / Tailscale / Oracle relay / Plex relay; direct play or transcode and why; bandwidth), or who watched what: today, yesterday, weekend, this/last week, or N days; per account |
| `whats_new`, `requests` | Added to Plex lately and airing/releasing soon; Seerr requests and their state |
| `relay_status` | Oracle relay health: probe uptime/latency/outages, tunnel, VM, Plex relay state and switch log |
| `policy_audit` | The owner's rules checked live: upgrades off, "released", only requested items download (monitored films without a file; monitored series still airing or missing episodes, anime listed apart as possible exceptions), new seasons need a request, delay profile, propers, day cap, seeding limit, stall guard off, tasks, Plex relay state. Titles carry ids (`radarr:812`, `sonarr:45`) that `unmonitor_titles` takes as they are. If Seerr doesn't answer it says so instead of flagging everything |
| `suggest_media` | "Something like X / I'm in the mood for...": the model searches the web first, then this checks its candidates against the library: not in it, in it but unwatched, started, watched (main Plex account), requested. Refuses without the web pages' URLs (owner: "This must use web search"). A `[TV]` / `[movie]` tag per title stops a series matching a film; a different TMDB name shows "asked as ..." |
| `network_now` | "Internet is slow": qBittorrent vs cap, stream bandwidth, adapter traffic, ping |
| `logs_search` | One search over Radarr/Sonarr/Prowlarr (incl. debug), qBittorrent, Plex, Bazarr, Seerr, the owner's scripts and Windows events; grouped, masked |
| `ops_notes` | The owner's runbooks (RESTORE.md, TODO.md) and `notes/pipeline.md` (the mapped pipeline, rules, scripts, failure modes) |
| `search_now` * | Search now for a missing movie, one episode, or a season's missing aired episodes |
| `request_title` * | Request a title through Seerr (retries a failed request instead of duplicating) |
| `fetch_subtitles` * | Bazarr subtitle search for one movie/episode, then make Plex see it; says which subtitle sources are paused |
| `refresh_plex` * | Rescan one movie/show folder in Plex (marks it changed for exFAT drives) |
| `replace_download` * | Remove a stuck/fake download still in the queue, blocklist it, search again |
| `restart_app` * | Restart radarr, sonarr, prowlarr, bazarr, seerr, qbittorrent or plex |
| `plex_relay` * | Plex's own relay on by hand / back to auto (same as the dashboard button) |
| `wake_workstation` * | Wake-on-LAN for WORKSTATION |
| `run_health_check` * | Run check-stack now (waits for its 60 s re-check) |
| `unmonitor_titles` * | Stop titles downloading: Radarr/Sonarr monitoring off; the entry, files and Plex stay. `policy_audit` ids or "Title (Year)", up to 50 per approval, checked afterwards |
| `delete_media_file` * † | Delete one bad media file (cam, won't play, wrong language, broken) through Radarr/Sonarr; refused while playing; then `find_better` (blocklist that release + search) or `stop_monitoring`; Plex rescans the folder |

\* asks for approval first. † owner's chats only (owner routing above).

**What the model reads** (2026-12-19, "make Shakedown lighter"): short descriptions in `shakedown/descriptions.py` (the
functions' docstrings stay the maintainer notes), parameter schemas without the generator's noise (`server._slim`:
no per-parameter "title", no "anyOf [X, null]"; validation unchanged), `streams_now`+`watch_history` merged into
`watching` and `recently_added`+`upcoming` into `whats_new`. Tool definitions 3,900 → 2,340 tokens (owner, 27 tools;
shared 26: 2,180), instructions 660 → 420. Both engines cache this prefix within a chat, so the gain is mainly the
first message of a chat (or after a cache miss on Redline) and fewer, clearer tools to choose from, not cost per message.

## Operating it
- **Before any restart:** check nobody is mid-call (`sudo docker logs --since 5m open-webui | grep -c 8765/mcp` on
  pitwall should be 0); a restart kills calls in flight (2026-12-19 00:44). Build-check a staged copy first.
- **Deploy a change:** copy the changed files to `C:\Users\MEDIASERVER\shakedown\app\shakedown\...`, then run
  `C:\Users\MEDIASERVER\shakedown\restart.ps1` (stops only Shakedown's own Python by command line, never by
  port: Tailscale's helper also listens on 8765).
- **Dependencies:** `bin\uv.exe sync` in `app\` with `UV_PYTHON_INSTALL_DIR=...\shakedown\python`,
  `UV_CACHE_DIR=...\shakedown\.uv-cache`, `UV_PYTHON_PREFERENCE=only-managed`.
- **Reinstall the task:** `install-task.ps1` (same folder).
- **Logs:** `logs\shakedown.log` (rotating, 1 MB x 3), `logs\actions.log`, `logs\stdio.log`.
- **Tests:** `tests\run_many.py URL TOKEN cases.json` (dialogs auto-declined unless a case says "approve"),
  `tests\client_check.py`, `tests\probe.py` (API shapes). Use the `tests\cases-*.json` sets.
- **Open WebUI side:** `python -I scripts/owui_config.py` (the tool server connection and who may switch it on).
  Changing the instructions: edit `shakedown/shakedown/instructions.md`, deploy it next to `server.py`, restart.

## Tested (2026-12-17)
- Every read tool against live data; every action's plan/skip and decline paths; approved runs of
  refresh_plex, fetch_subtitles (x2), plex_relay auto, search_now, restart_app (prowlarr, radarr, bazarr,
  qbittorrent), run_health_check. The owner confirmed the approval dialog in the browser (test tool then removed). Kill-and-recover (46 s). Through Open WebUI on both models
  (weekend viewing, "it downloaded, is it in Plex", "why is Proxies bad", "S04E10 is missing, get it",
  approval without a browser = not done).
- Not run approved, on purpose: `request_title` (would create a real request), `replace_download` (nothing
  queued), `wake_workstation` (it was on), Plex restart (someone was streaming), `plex_relay on` (changes
  the remote route), seerr/sonarr restarts (same code paths as bazarr/radarr, which passed).

## Tested (2026-12-19: curation, suggestions, owner routing)
- MCP level, against the live server: owner id → 28 tools incl. `delete_media_file`; Isanne's id and no header →
  27 (counts before the same-day merge of four tools into two; now 27 and 26), `delete_media_file` = "Unknown tool". `policy_audit` ids; `ops_notes` "remove delete unmonitor" finds the new
  pipeline.md section; `unmonitor_titles` and `delete_media_file` plans, skips and declines (dialogs showed the
  exact items, ids, file, recycle bin; nothing changed, both logged "not approved"); `suggest_media` refuses
  without / with fake sources and sorts real candidates correctly.
- Through Open WebUI as the owner (Slipstream, web search on): "something like Sing Street" → search_web ×2 →
  suggest_media (16 candidates, 5 real sites) → owned-unwatched first, the rest "would need a request", no closing
  offer; "delete Road to Your Heart, it's a cam" → owner chat sees `delete_media_file` → "no file to delete";
  "stop the never-requested films downloading" → policy_audit → unmonitor_titles with exactly the 8 ids → no
  browser to approve → not done (fails closed).
- Not run approved, on purpose: unmonitoring or deleting anything real (the owner decides in the dialog).
- Owner's first real chat (00:20–00:31): approved unmonitoring the 8 never-requested films and requesting Heavenly
  Delusion in the browser. Its review found two tool gaps, fixed and re-tested the same night: `policy_audit` only
  checked series missing episodes, so "unmonitor the series not in Seerr" missed Tulsa King (all episodes on disk,
  still airing, never requested); it now finds 12 such series (11 + 1 anime). `suggest_media` matched
  "Ajin: Demi-Human" to a film; per-title `[TV]`/`[movie]` tags and "asked as" fix that.
- Tool calls timing out (00:42–00:53): my redeploy at 00:44 killed a running search (check for in-flight calls before
  restarting now); after that `release_options` hit its 150 s limit even for one episode. Cause: LimeTorrents took
  ~20 s a query (Prowlarr, last 45 min), and Sonarr searches an anime episode under every name. LimeTorrents is now
  off (Prowlarr, plus Radarr's own hand-added "LimeTorrents (movies)", which Prowlarr's sync doesn't manage), and
  `release_options` runs in the background. Tested 01:10: calls 1 and 2 answered "still searching" at 40 s, call 3
  returned the kept result at once (searched in 149 s); `trace_title` showed Sonarr's own search (00:31–01:06, 35 min).

## Later (v1.1 / v2)
- From the 2026-12-18 removal report (`shakedown-remove-title-failure-2026-12-18.md`, items 1–3 done): per-probe
  relay failure reasons (type, tunnel state, latency), `relay_diagnose(start, end)` from the VM's HAProxy/journal,
  `logs_search` with start/end windows, first/last times on collapsed repeats, Plex `/identity` debug noise out, a
  `relay` source; the relay failure list grouped per incident with counts.
- `stream_report` / `route_by_client`: rebuild one playback from Plex + HAProxy logs (port the analysis the
  MEDIASERVER Claude instance already wrote; HAProxy log access over the relay's SSH key).
- `library_gaps`, `plex_fix_match`; `crash_history`, `alerts_history`, `backup_status`, `drives`.
- `grab(release)` and replacing a bad imported copy with the old file kept until the new one is in place.
- `relay_outage_test` (causes a real outage; only after the basics are trusted).
