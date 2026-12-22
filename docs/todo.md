# Pitwall — open tasks

## Built on 2026-12-22, not installed yet

Tested on copies only; nothing of it is on the real machines. In this order. Each page has a check and a way back.

From anywhere:

- [ ] GitHub: `pitwall` and `shelf` were made public on 21 December so that Claude's cloud sessions could read them. First link Claude's GitHub app, then set both back to private: open the repo on github.com, Settings > General > Danger Zone > Change visibility
- [ ] Put the branch `overnight-2026-12-22` on GitHub (a cloud session can push once the app is linked), and merge it into `main` there, with "Create a merge commit"

With the laptop on:

- [ ] Get it onto the laptop: "The laptop's repo" below. **Don't run `bootstrap.sh` from an older copy**
- [ ] Backups to the laptop: `docs/backups.md`, "Set up the laptop". First, because nothing has left pitwall since 20 December
- [ ] Phone alerts: `docs/alerts.md`, including "Three things only you can do"
- [ ] Your own notes, then the agents: `docs/agents.md`, "Putting it live". Then "Checks" there: one real task for each of the six. So far a stand-in played the engines
- [ ] The Workspace as a drive: `docs/samba.md`
- [ ] First real run of `bootstrap.sh`: `docs/deployment.md`, "Redeploy / update". So far only `--check` ran on pitwall, and files were installed by hand

When MEDIASERVER is back:

- [ ] Season pack limit: `docs/inventory.md`, "Season pack limit". Look at Seerr's "Anime Quality Profile" at the same time
- [ ] Its alerts to Pitwall instead of the phone, and the shutdown note: `docs/alerts.md`
- [ ] Try the alerts for real. Shut MEDIASERVER down from Windows for 20 minutes: no message (the shutdown note was never tried on Windows). Then, sitting at it, disconnect Tailscale for 20 minutes and connect it again: one "MEDIASERVER is down", and one "MEDIASERVER is back" about 15 minutes after it returns. Not while someone is watching something

When WORKSTATION is back:

- [ ] Ask Fettle · Redline something. It uses the second name Strata lists for the same engine, which was never tried live. Then run `scripts/owui_config.py` once, so that Isanne may use it too

### The laptop's repo

The laptop has a commit of its own (`13ecf52`) that was never pushed. All of it is in the branch, so where the two differ,
GitHub's side wins. In Git Bash, one line at a time:

```bash
cd ~/pitwall
git status                                         # must say: On branch main, and nothing to commit. If not, stop here
git pull --no-rebase --no-edit -X theirs origin main
ls deploy/laptop/pull_backup.py                    # must exist. If not, the branch isn't in main yet
git diff origin/main                               # must print nothing
git push
```

The first contact with GitHub may open a sign-in page in the browser: that is because the repo is private.

## Phase 1 — foundation (done)

- [x] Access to all hosts (SSH key, OCI CLI) — `docs/inventory.md`
- [x] Oracle A1 `pitwall` built, tailnet-only
- [x] Open WebUI v0.14.0 running, HTTPS via Tailscale Serve
- [x] Local connection to Unsloth Studio (own key)
- [x] Unsloth public tunnel switched off
- [x] Admin account created; local chat confirmed working (2026-12-17)
- [x] Model list cleaned: local model named "Redline · Qwen4 35B", duplicates hidden
- [x] Unsloth idle auto-unload 45 min
- [x] OpenRouter connected (workspace `pitwall`), three approved models, effort controls, Muse→DeepSeek→Qwen fallback
- [x] OpenRouter workspace guardrail: only approved models allowed (server-side, verified); no ZDR (user OK with retention). Five since 2026-12-19: Ember, DeepSeek V4.1 Flash, Qwen4, Muse Image 2, Gemini 4 Neon
- [x] Phone app working (2026-12-17)
- [x] Milestone test passed: local → WORKSTATION off → Slipstream (2026-12-17)
- [x] House style prompt, tool trim, follow-up chips off (2026-12-17)
- [x] House style refined from real use (2026-12-18): no closing offers, generic or specific; quote numbers exactly and never claim an error unchecked. Isanne's own prompt: conversational, no Nova
- [x] Automations switched off (no scheduled Python) before web search
- [x] Upgraded Open WebUI to v0.14.1 (security fixes; migrations clean; snapshot taken first) (2026-12-17)
- [x] Nightly encrypted backups → Google Drive via MEDIASERVER, restore-tested (2026-12-17) — `docs/backups.md`
- [x] **User:** put `.secrets/pitwall-backup-age.key` in the password manager (done 2026-12-18). Keep the file in `.secrets/` too: never delete it (user).
- [x] House style: Gauteng/South Africa context (2026-12-17)
- [x] Tailscale key expiry disabled for `pitwall` (2026-12-18)
- [x] pitwall: security updates nightly (01:30 UTC), automatic restart at 02:00 UTC only when needed; in bootstrap, no drift (2026-12-19)

## Phase 2 — capabilities

- [x] Web search live (Exa search + page reader), on by default, tested on both models (2026-12-17)
- [x] Search router on pitwall: Exa until $9.90 a month, then Keenable (2026-12-17). Parallel / home SearXNG only if both run short
- [-] Dropped: Open Terminal (the Workspace) runs on pitwall instead, with its own volume and firewall
- [x] Redline's native tool calling verified on Strata (benchmarks and Pitwall end-to-end, 2026-12-18)

- [x] Branding options 1–3: icons, favicons, splash, app name "Pitwall" on phone, model avatars, katakana chat background (2026-12-17)
- [x] Sidebar wordmark (2-rule custom.css), circle-safe favicon, short model descriptions (2026-12-17)
- [x] Branding option 4: warm cream/charcoal palette + green accent via theme variables only (2026-12-17). Fonts left stock.

## Phase 3 — abilities (in progress)

- [-] Dropped on 2026-12-17: separate assistant models (the picker held engines only). Replaced on 2026-12-22 by six agents, `docs/agents.md`. Deep research: see deferred.md
- [x] Shakedown as a + menu toggle: new `instructions.md` deployed, toggle tested in a Slipstream chat (read question) (2026-12-18)
- [x] Shakedown approval dialog through the toggle: works in the browser (owner, 2026-12-19: unmonitor + request approved)
- [x] Documents and graphics in general chat: Open Terminal on pitwall, tested with Ember (CSV, SVG/PNG, Word, Excel, PowerPoint, PDF, follow-up edit, two at once) (2026-12-17)
- [x] Shakedown v1: MCP server on MEDIASERVER (25 tools, approvals via MCP elicitation, auto-start/recovery), two models in Open WebUI, tested end to end (2026-12-17) — `docs/shakedown.md`
- [x] Approval dialog confirmed by the owner in the browser; test tool removed (2026-12-17)
- [x] Shakedown curation (2026-12-19): `unmonitor_titles` (policy_audit ids), owner-only `delete_media_file` (owner routing via the `{{USER_ID}}` header), `suggest_media` (web search required), removal section in the ops notes; deployed, tested at MCP level and through Open WebUI
- [x] Shakedown: first real approvals by the owner in the browser (2026-12-19 00:25–00:31, Slipstream): `unmonitor_titles` on the 8 never-requested films (audit 0 drifts after), `request_title` Heavenly Delusion (#157)
- [ ] LimeTorrents: switched off 2026-12-19 01:00 (~20 s a query). Re-check it in a few days; to re-enable, switch it on in Prowlarr AND Radarr's own "LimeTorrents (movies)" entry (Radarr > Indexers; not synced by Prowlarr)
- [ ] Shakedown v1.1: stream_report / route_by_client (HAProxy logs), library_gaps, plex_fix_match, crash/alerts/backup history, relay failure reasons + `relay_diagnose`, `logs_search` time windows and less noise (removal report items 4–7); v2: grab + replace a bad copy (old file kept until the new one is in)
- [x] Tailscale policy tightened (2026-12-19): people's devices keep full access; pitwall, MEDIASERVER and plex-relay tagged and limited to what they use; Funnel kept; tests in the policy; every connection re-checked. Done in the admin console (signed in on the laptop), so no API token exists — `infra/tailscale/policy.hujson`

## Found / done 2026-12-18

- [x] Workspace files in the nightly backup (+ secrets, /etc/pitwall*, router counters); full restore test passed
- [x] Date-only system prompt (prompt cache now works: 27K-token chat follow-ups 3.4 s)
- [x] Workspace 40 GB volume + 80% alerts; pitwall-health (5 min) + MEDIASERVER "Pitwall - watch" (10 min) via ntfy
- [x] Infrastructure as code: `infra/oracle/*`, `infra/pitwall/bootstrap.sh` (`--check`: no drift), `docs/rebuild.md`
- [x] WORKSTATION engine settings backup + real restore drill; `engine-switch.ps1` (one engine at a time)
- [x] Documents: `officekit doc` (6 types, 5 themes, brand kits) + on-demand skills; Workspace prompt halved
- [ ] Deferred (owner, 2026-12-19; deferred.md §1): Oracle login (`oci session authenticate --profile pitwall`), then `bash infra/oracle/verify-oracle.sh` (Oracle-side drift check; never run yet)
- [x] Redline moved to Strata (192K, MTP, vision, RDNA2 preset off): saved setup, logon task, Unsloth Studio left installed (not running); Pitwall, Pi and the dashboard tested (`docs/workstation-engine.md`)
- [x] Context compaction on (Redline 140K of 196K, Slipstream 950K of 1M since the user's call on 2026-12-18; 200K when tested), tested through Pitwall
- [x] Title/tags prompts trimmed; Strata conversation-cache floor 5 GB (follow-ups after a title 43 s → 3.4 s)
- [x] Pi on DAAN_CANVAS: expired `gaming-pc` key replaced by `pi-remote`; context 196,608
- [x] Tailscale key expiry off for pitwall (admin console, 2026-12-18)
- [x] Isanne: phone on the tailnet (Galaxy A24, key expiry off), account set up like the user's, suggested prompts hidden; memories + personal system prompt handed over as text
- [x] WORKSTATION restart test: auto-login → Strata logon task → model loads on the first message (user tested, 2026-12-18)
- [ ] Watch Strata in daily use for a week (docs say long-running servers can slow down until restarted; the 45-min idle unload restarts the engine regularly)
- [ ] Optional: Strata's tuner (`strata launch --tune quick`) on a copy of the setup, compared with the tested numbers
- [ ] Remove `/srv/pitwall/data/open-terminal.pre-volume-20261218` after a week of the new volume (kept as a safety copy)
- [ ] Deferred (owner; deferred.md §2): Isanne's documents: collect her real document types/examples and add them to the document test set
- [x] OCR: `officekit ocr` (Tesseract 5.5, best English/Afrikaans models) → Word, skill `scanned-documents`; tested on five scan/photo types and end to end in chats (Workspace kit8)
- [x] Attached files keep their real names in the Workspace (percent-encoding fix, kit7)
- [ ] Optional: rename the user's older attachments that still have percent-encoded names (e.g. `Canvas%20Intelligence…`)
- [x] Strata web page key saved for the user: `.secrets/strata-api-key.txt` (About → Settings)
- [x] Smart plug for MEDIASERVER (BNETA/Tuya, installed 2026-12-18; switched by hand in its app, user's choice)
- [x] MEDIASERVER's BIOS powers on after power loss (user, 2026-12-18: "set for years"), so a power-cycle from the plug brings it back
- [x] Media-stack `TODO.md` updated for 10.0.0.50 (port-forward note; router-reservation item closed: no router access, and the MAC it named was the Wi-Fi card's)
- [ ] Optional: make the media stack's `set-static-ip.ps1` give the wired gateway route metric 1 itself (it still makes a 256 route; re-run with Wi-Fi connected, Wi-Fi would win)
- [x] Restart test of MEDIASERVER's saved network settings (10.0.0.50, route metric 1): passed 2026-12-18 23:51
- [ ] Optional: self-reverting test of whether Wi-Fi takes over by itself when the wired connection drops (Windows' default should allow it; unproven)
- [ ] Early Jan 2027: review the CPU-only transcoding test (GPU transcoding off since 2026-12-18): any crashes or GPU alerts? Then decide: GPU back on with a clean driver install / card check, or stay on CPU
- [x] OCR safeguard: `officekit ocr-check` + `officekit check` ERROR until every difference from the OCR text is listed for the user (kit9); hard test PDF + answer key + scorer in `tests/ocr/`

## Housekeeping found during discovery

- [x] WORKSTATION: stale Tailscale Serve TCP 8000 → localhost:54927 removed; Redline on 8888 still answers (2026-12-19)
- [x] Strata accepts only the two keys in use: Open WebUI's and `pi-remote` (2026-12-19)
- [ ] Optional: Unsloth Studio's old keys (`cli` ×3, expired `gaming-pc`) are still in its `auth.db`, inert while Studio isn't running; revoke them if Studio is ever started again
- [x] plex-relay: public SSH closed on the VM's own firewall (2026-12-19; SSH over Tailscale only), refused from two outside networks; media stack RESTORE.md updated (emergency access: Oracle console > Run command)
- [ ] Deferred (owner; deferred.md §1): at the next Oracle login, also remove TCP 22 from the relay's security list (a second layer if the VM's rules are ever reset)

## Found / done 2026-12-19

- [x] Daily health agent at 09:00 SAST (Redline if awake, else Slipstream; safe fixes only; alerts only when needed) — `docs/health-agent.md`
- [x] 12 never-requested series unmonitored (one approval); `policy_audit` at 0 drifts
- [x] Shakedown lighter: tool definitions about 3,900 → 2,340 tokens, 27 tools (owner) / 26 (shared)
- [x] Shakedown media answers: `languages` (dubs, subtitles), imports + whether Plex shows them, Plex lookups by TVDB/TMDB id
- [x] Scramble · Gemini 4 Neon: break-glass engine (both users, no fallback, compacts at 200K, effort default Medium), added to OpenRouter's "Pitwall approved models" guardrail; tested through Pitwall (plain + web search); dashboard gauges now read "Slipstream + Scramble"; OpenRouter card shows this week's spend per model and the total (2026-12-19)
- [ ] Optional: head-to-head of Gemini 4 Neon vs Gemini Pro Latest on 3–5 real hard questions (under $1) before settling Scramble's model
- [x] New chats: Redline when available, else Slipstream, never Scramble (both users; Isanne's personal Slipstream default removed) (2026-12-19)
- [x] Open WebUI upgraded 0.14.1 → 0.14.3 (2026-12-19): snapshot first, one clean migration, ~75 s down; full regression test passed (docs/decisions.md). Both users sign in again once (browser and phone)
- [ ] After a quiet week: remove the rollback snapshot `/srv/pitwall/data/open-webui.pre-0.14.3-20261219` (1.3 GB) and the old `open-webui:v0.14.1` image
- [x] Repo in git and on GitHub: private DaanvS151/pitwall, one-off push (no automatic sync, owner's choice) (2026-12-19)
- [x] Alert at 95% of OpenRouter's budget (percentage of whatever limit is set; pitwall-health, every 5 min) (2026-12-19)
- [ ] Watch the health agent's first week of daily runs; silence repeat noise in `health-agent-rules.md`
- [ ] When MEDIASERVER is back: confirm that its nightly backup pull runs under the new tailnet policy (tested by hand 2026-12-19)
- [ ] Check pitwall came back from its first automatic restart (Sun 2026-12-20 02:00 UTC)
- [x] `bootstrap.sh` restarts or rebuilds only what a changed file needs, refuses an older Open WebUI, installs the two Workspace build files it forgot (a rebuild would have failed) and `python3-venv`, and can retire old units and files; tested in `infra/pitwall/tests/` (2026-12-22)
