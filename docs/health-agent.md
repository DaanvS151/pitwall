# Health agent — Pitwall's daily check (09:00 SAST)

Built 2026-12-19 at the owner's request ("Build the automated agent based health monitoring exactly as described. Run
it daily at 9am, better chance for the workstation to be available then"). It runs on pitwall, as root, from
`pitwall-health-agent.timer` (07:00 UTC). Alerts for hard failures come from `pitwall-health` (`docs/alerts.md`); this is
the judgement layer on top, and it doesn't repeat them.

## The chain
1. **Engine:** Redline when WORKSTATION is already awake and Strata isn't busy with a chat (`/health`, then `/status`:
   `busy`/`queued`), otherwise Slipstream (OpenRouter: Ember, with Slipstream's OpenRouter-side fallbacks DeepSeek V4.1 Flash, then
   Qwen4; spend counts against the $2.50 weekly budget). It never wakes
   WORKSTATION; if Redline fails mid-run, Slipstream takes over.
2. **Evidence by fixed steps** (no model): Shakedown's `server_overview`, `policy_audit`, `download_queue` (includes
   "imported in the last 24 h, and whether Plex shows it"), `relay_status`, failed `requests`, and `logs_search`
   (warnings and errors, 24 h); pitwall's own `pitwall-health --status`, uptime, failed units, pending reboot, and
   which machines Tailscale sees (names and online state only: no account names leave pitwall). Checks that are failing
   are left out, because they have their own alert, and the model is told what the owner already heard.
   **MEDIASERVER off, or Shakedown not answering:** only pitwall is checked, and the report says so. (Until 2026-12-22
   that ended every run in "couldn't finish".)
3. **Triage:** the model returns JSON (ok / attention / broken). Each finding must quote the evidence line it rests on;
   a quote that isn't in the evidence drops the finding (`validate`), so it can't invent causes. Rules and the known
   noise list: `deploy/pitwall/health/health-agent-rules.md` (edit it to silence something, then redeploy).
4. **Safe fixes only** (at most 3 a run, each re-checked): `refresh_plex` (rescan one title), `request_title` only to
   retry a FAILED request, `search_now` for ONE movie or episode, `restart_app` for one app (once per app per 24 h, one
   per run; Shakedown refuses Plex while anyone watches). The agent answers Shakedown's approval dialog itself, and
   only says yes when the plan reads like one of those (`APPROVE`); anything else is declined and goes to the owner.
   It uses the shared Shakedown app (no owner header), so it can't delete media.
5. **One message, only when needed:** when something is broken, needs a decision, or a fix didn't work, with a link to a
   **report chat** in the owner's Pitwall (follow-up questions there, Shakedown on).
   The chat carries the engine that ran the check, so follow-ups go to it; a Redline report's footer says to pick
   Slipstream if WORKSTATION is off. (Until 2026-12-19 every report chat said Slipstream, even when Redline wrote
   it; the two reports of that morning were relabelled.)
   Silent when all is well or everything was fixed; on Mondays a short weekly summary (checks, alerts, fixes).
   It goes out through `pitwall-health`, which adds its own small things, so mornings are one message at most. If no
   engine answers, that is said once, quietly, and not again until a check has worked.

## Files
| What | Where |
|---|---|
| Agent | repo `deploy/pitwall/health/health-agent.py` → `/usr/local/sbin/pitwall-health-agent` (venv `/opt/pitwall-health-agent/venv`, `mcp==2.3.0`) |
| Rules + known noise | `health-agent-rules.md` → `/usr/local/lib/pitwall-health/health-agent-rules.md` |
| Units | `pitwall-health-agent.service` / `.timer` (all via `infra/pitwall/bootstrap.sh`, drift-checked) |
| Secrets (root, 600, backed up) | `/srv/pitwall/secrets/shakedown-token`, `openwebui-agent-key`; OpenRouter key and Strata key (from `.env`) as Open WebUI uses them |
| Records | `/var/lib/pitwall-health/agent/runs/YYYY-MM-DD.json` (evidence size, verdict, fixes, model text; 60 days), `state.json` (restart cooldowns) |

## Running it by hand
```
sudo pitwall-health-agent --dry-run                  # evidence + triage, printed; no fixes, alert or chat
sudo pitwall-health-agent --dry-run --engine redline # or slipstream
sudo pitwall-health-agent --force-report             # report chat + alert even when all is well
sudo pitwall-health-agent --test-alert               # one test notification (arrives within a minute)
journalctl -u pitwall-health-agent                   # the daily runs
```

## Tested (2026-12-19)
- Dry run on Slipstream: 11 s, $0.0014 (after giving Ember room: it first spent 8,000 tokens thinking and never
  answered). Dry run on Redline: 74 s including loading the model. Both found the same three real things (two stuck
  Heavenly Delusion downloads, two Sonarr import warnings, The Pirate Bay unavailable); nothing dropped.
- Real run: Redline chosen automatically, 38 s, "needs your attention", report chat created and linked, alert sent.
- Self-heal: a Plex rescan of Heavenly Delusion approved and done; a brand-new request declined by the agent
  ("Not done"), as it must be.
- Known limits: the same evidence can come back "broken" one run and "attention" the next (judgement varies); a
  check-stack failure is quoted, not re-diagnosed.
