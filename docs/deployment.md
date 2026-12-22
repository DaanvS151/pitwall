# Pitwall — deployment

## What runs where

| Piece | Host | Address |
| --- | --- | --- |
| Open WebUI v0.14.3 (since 2026-12-19) | pitwall (Oracle A1) `/srv/pitwall` | <https://pitwall.tailbd2723.ts.net> (tailnet only, Tailscale Serve → 127.0.0.1:8080) |
| Local inference | WORKSTATION, Strata (since 2026-12-18; Unsloth Studio still installed, not running) | <http://workstation.tailbd2723.ts.net:8888/v1> (Tailscale Serve TCP → 127.0.0.1:8888), key `pitwall` (prefix c4d457cf; Strata accepts it and Pi's `pi-remote` key) |
| Cloud inference | OpenRouter, workspace `pitwall` | <https://openrouter.ai/api/v1> (Slipstream, Scramble, image generation, the health agent's fallback) |
| Workspace (documents, graphics, OCR) | pitwall, compose `open-terminal` (locally built image, own 40 GB volume, egress firewall) | attached to Fettle and Clutch as the `workspace` machine |
| Search router | pitwall, compose `search-router` | `http://search-router:8091` for Open WebUI; Exa until $9.90 a month, then Keenable |
| Image router | pitwall, compose `image-router` | `http://image-router:8092` for Open WebUI (Muse Image 2 via OpenRouter) |
| Dashboard | pitwall, systemd `pitwall-dash` | <https://pitwall.tailbd2723.ts.net:8443> (Tailscale Serve → 127.0.0.1:8090) |
| The laptop's drive (prepared 2026-12-22) | pitwall, systemd `smbd` | `\\pitwall.tailbd2723.ts.net\pitwall`, port 445, DAAN_CANVAS only (`docs/samba.md`) |
| Health agent | pitwall, `pitwall-health-agent.timer` (09:00 SAST) | `docs/health-agent.md` |
| Shakedown | MEDIASERVER | <https://mediaserver.tailbd2723.ts.net:8765/mcp> (`docs/shakedown.md`) |

## pitwall host

- Built by `infra/oracle/launch-pitwall.sh` + `infra/oracle/cloud-init.yaml` (Docker, Tailscale). Own subnet `pitwall-subnet`, security list `pitwall-seclist` = `infra/oracle/seclist-*.json` (inbound only Tailscale UDP 41641 + ICMP 3/4).
- Joined tailnet as `pitwall` (100.85.104.125). Tagged `tag:pitwall` since 2026-12-19: no key expiry, and it may reach only MEDIASERVER 8765 + ping and WORKSTATION 8888 (`infra/tailscale/policy.hujson`).
- `/srv/pitwall/compose.yaml` = `deploy/pitwall/compose.yaml`. `/srv/pitwall/.env` (600) holds `WEBUI_SECRET_KEY` and `UNSLOTH_API_KEY` — never copied anywhere else.
- Data: `/srv/pitwall/data/open-webui` (SQLite DB, uploads, embedded Chroma, embedding model cache) and the Workspace homes on their own **40 GB volume** `/srv/pitwall/workspace.img` → `/srv/pitwall/data/open-terminal` (`infra/pitwall/workspace-volume.sh`; a runaway job can't fill the disk). Backed up nightly, encrypted, and fetched off the server: `docs/backups.md`.
- **As code:** `infra/pitwall/bootstrap.sh` installs/repairs every file, account, service and setting from this repo; `--check` reports drift (2026-12-18: no drift). Full rebuild from nothing: `docs/rebuild.md`.
- **Phone alerts:** `pitwall-health`, every minute, is the one sender: it checks pitwall and whether MEDIASERVER answers, takes in the messages of MEDIASERVER's scripts, and sends one alert and one all-clear per problem. `sudo pitwall-health --status` / `--test` / `quiet mediaserver`. Everything about it, and how to install it: `docs/alerts.md`.
- Tailscale Serve (persists across reboots): 443 → 127.0.0.1:8080 (Open WebUI), 8443 → 127.0.0.1:8090 (dashboard).

## Redeploy / update

`infra/pitwall/bootstrap.sh` puts every changed file in place, then restarts or rebuilds only what that file belongs to (since 2026-12-22). If nothing relevant changed, it touches no container. Run these on DAAN_CANVAS, in Git Bash (not PowerShell), in the repo's folder:

1. Copy the repo to pitwall. It prints nothing. If it shows an error, repeat it before going on:
   ```bash
   tar -czf - infra deploy/pitwall dashboard | ssh pitwall 'mkdir -p ~/pitwall && tar -xzf - -C ~/pitwall && sed -i "s/\r$//" ~/pitwall/infra/*/*.sh ~/pitwall/deploy/pitwall/*/*.sh'
   ```
2. See what it would do. This changes nothing:
   ```bash
   ssh pitwall 'sudo bash ~/pitwall/infra/pitwall/bootstrap.sh --check'
   ```
   `DRIFT` = something that differs. `a normal run would then do: …` = every restart and rebuild that follows.
   The first time, with the work of 22 December 2026, expect about 27 `DRIFT` lines (the backup script, the alerts, the dashboard, eight new agent icons, the Workspace's guidance, `mediaserver-watch` no longer used) and three restarts: `systemctl daemon-reload`, `pitwall-dash` (the dashboard), and `docker compose restart open-terminal` (the Workspace, for a few seconds; only a chat that is working on a file notices). If you installed the alerts first (`docs/alerts.md`; only that way can they be undone with `--undo`), 11 lines are left and only the Workspace restarts.
3. If that mentions `docker compose`, check that nobody is chatting (0 = nobody in the last 5 minutes). A restart of `open-webui` cuts off an answer that is being written, and the chat is away for a minute or so:
   ```bash
   ssh pitwall 'sudo docker logs open-webui --since 5m 2>&1 | grep -c "POST /api/chat/completions"'
   ```
4. Do it, then check again:
   ```bash
   ssh pitwall 'sudo bash ~/pitwall/infra/pitwall/bootstrap.sh; sudo bash ~/pitwall/infra/pitwall/bootstrap.sh --check'
   ```
   It worked if you see `0 problem(s) left` and, at the end, `NO DRIFT`.
5. If the backup script was one of the changes, make a backup now instead of finding out tomorrow. It takes a few minutes and must answer `backup ok`, with a time in the name from just now (in UTC):
   ```bash
   ssh pitwall 'sudo systemctl start pitwall-backup; sudo journalctl -u pitwall-backup -n 20 --no-pager -o cat | grep "^backup" | tail -1'
   ```

- **Cut off, or a build that failed:** run it again. It finishes what was left; until then `--check` lists it as `not done yet`.
- **`BUSY`:** an earlier run is still working, for example after the connection dropped during a build. Wait a few minutes, then run it again.
- **Undo:** put the old version of only those files back in the repo and repeat the steps. **Never run `bootstrap.sh` from a repo older than 22 December 2026:** that one doesn't refuse, and it would put Open WebUI 0.14.1 on a 0.14.3 database, which keeps the chat down. For Open WebUI's version, see below.
- **`REFUSED`:** this copy of the repo has an older Open WebUI than the server runs, and an older one can't open the newer database. Nothing was changed. Get the newest repo and start again.
- **Going back to an older Open WebUI on purpose** needs the snapshot from before the upgrade. Chats made since then stay behind in `data/open-webui.newer`. Run this on pitwall, then set the same version in the repo:
  ```bash
  cd /srv/pitwall && docker compose stop open-webui
  sudo mv data/open-webui data/open-webui.newer && sudo cp -a data/<snapshot> data/open-webui
  sed -i 's|open-webui/open-webui:v.*|open-webui/open-webui:v<old version>|' compose.yaml && docker compose up -d open-webui
  ```
- **Retiring a unit or file:** deleting it from the repo leaves it on the server. Add it to `RETIRED` in `bootstrap.sh`, and delete it from `~/pitwall` on the server too, because step 1 never deletes.

Before changing the Open WebUI image tag: back up `/srv/pitwall/data` and read the release notes (v0.14.0 needed DB migrations and `async def` tools; how 0.14.3 went: `docs/decisions.md`, 2026-12-19).

## Settings that only apply on first boot

`OPENAI_API_BASE_URLS`, `OPENAI_API_KEYS`, `OPENAI_API_CONFIGS`, `ENABLE_SIGNUP` and most `ENABLE_*` settings are "persistent config": read from the environment on the first start, then owned by the database and edited in the Admin Panel. Changing them in compose later has no effect unless `ENABLE_PERSISTENT_CONFIG=false`.

## WORKSTATION side

**Strata (production since 2026-12-18):** setup, settings, scripts, tests and the way back to Unsloth Studio are in `docs/workstation-engine.md`. In short: same model, name, keys and port; loads on the first request (~20 s), unloads after 45 idle minutes, 192K context, starts at login (task `pitwall-redline-strata`).

Unsloth Studio (still installed, not running: login autostart disabled; `engine-switch.ps1 -Use unsloth` switches Redline to it by hand):

- Studio's OpenAI API auto-loads a model on the first request that names it (`openai_auto_switch` = on); measured cold load + first answer ~25 s.
- **Idle auto-unload: 45 min** (`openai_api_auto_unload_idle_seconds` = 2700, set 2026-12-17; was never). Keeps slot KV on disk for faster reload. Applies to every loaded chat model (api_only = off). Change via `utils.openai_auto_switch_settings.set_openai_auto_switch(None, <seconds>)` or Studio Settings > API.
- Saved load settings for `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF:IQ3_XXS`: 131K ctx, q8_0 KV, MTP speculative (draft 3), n_cpu_moe 15, 42 GPU layers, reasoning on. Requests by the bare repo id get the same settings.
- Public Cloudflare "Remote access" auto-start switched **off** 2026-12-17 (was on). Pi on DAAN_CANVAS uses the Tailscale address, not the tunnel.
- Revoke Pitwall's access to Redline: remove the `pitwall` key from `C:\Users\daanj\pitwall-engine-backups\redline-keys.txt` on WORKSTATION and restart Strata (`strata-redline.ps1 -Stop`, then `-Start`; `docs/workstation-engine.md`).

## Open WebUI connections and models (as code)

`scripts/owui_config.py` applies both connections and the whole model catalogue through the admin API (`--dry-run` to preview). Secrets: `.secrets/openwebui-api-key.txt`, `.secrets/openrouter-api-key.txt` (git-ignored, never printed). Test a model end to end with `scripts/owui_chat_test.py <model_id> [effort]`.

| Connection | Provider setting | Models offered |
| --- | --- | --- |
| 0 WORKSTATION (Strata) | `llama.cpp` (reasoning replayed as `reasoning_content`), Local | all (under two names: the everyday agent uses one, the builder the other, `qwen4-35b-a3b-gsq-rco-iq3_xxs`) |
| 1 OpenRouter (workspace `pitwall`: $2.50 weekly budget, resets Monday 00:00 UTC, shared by Slipstream, Scramble, images and the health agent; $50 key limit; prepaid credit) | `openrouter` (reasoning replayed as `reasoning`), External | `meta/muse-ember-1.1`, `google/gemini-4-neon` |

The model picker lists agents, not engines (since 2026-12-22): who does what, their tools and how to change one is in [`agents.md`](agents.md). New chats open on the everyday agent, on Redline when it's listed, otherwise on Slipstream, never on Scramble: the admin default model is Redline's entry, and nobody has a personal default, which would win (`apply_default_models`). The engines under the agents:

| Engine | What it does | Effort control (default **High**; the picture agent medium, the quick one minimal) |
| --- | --- | --- |
| Redline · Qwen4 35B | local ISTA Qwen4-35B-A3B IQ3_XXS on WORKSTATION | Off / Low / High / X-High → `reasoning_effort` none/low/high/xhigh |
| Slipstream · Muse Ember 1.1 | always Ember first; on provider failure OpenRouter falls back to `deepseek/deepseek-v4.1-flash-1214`, then `qwen/qwen4-35b-a3b` (custom body field `models`) | Minimal / Low / Medium / High / X-High / Max → `reasoning.effort` |
| Scramble · Gemini 4 Neon | break glass only: `google/gemini-4-neon` (pinned; $3/M input, $0.15/M cached, $15/M output, about 43× Ember), no fallback, so a failure shows; compacts at 200K; both users | Low / Medium / High / X-High / Max → `reasoning.effort`, default **Medium** (all five tested; higher levels think longer) |

- An agent on top of an engine inherits nothing from it: `owui_config.py` writes effort, fallbacks, compaction, filters and tools out for each. It also needs its own access grant, next to the engine's.
- Every agent on Slipstream carries the filter function `slipstream_status` (`functions/slipstream_status.py`, our code, no network): a status line above each answer names the model that served it, and says "Fallback" when it wasn't Ember.
- OpenRouter adapts an effort level a fallback model lacks (tested: DeepSeek/Qwen accept medium, xhigh, max, minimal). Ember can't turn reasoning off (`none` → 400).
- Fallback triggers on provider errors (outage, rate limit, overload), not on invalid requests (tested: a 400 is returned, not retried).
- **OpenRouter guardrail** (server-side, 2026-12-17): model-availability policy "Pitwall approved models" (`9fb94fdc-e750-48e4-9758-9aa0632429ff`), default for workspace `pitwall` (`33feae66-8cf6-46ed-91d2-07a794ed3664`), so every key in the workspace inherits it. `allowed_models` = Muse Ember 1.1, DeepSeek V4.1 Flash, Qwen4 35B, Muse Image 2, Gemini 4 Neon (stored as canonical dated slugs; the last two added 2026-12-18/19). No ZDR / retention restrictions (user's choice); paid endpoints that train on data stay excluded. Verified: the key's `/models` lists only the allowed models; `mistralai/mistral-nemo` and even `qwen/qwen4-35b-a3b:tee` are refused ("Model blocked by guardrail").
- Changing the guardrail needs an OpenRouter **management key** (account-level: openrouter.ai/settings/management-keys; pass `workspace_id`). `PUT /api/v1/guardrails/policies/model-availability/{id}` replaces name + full config.
- Effort is a per-model "model control" (slider in the chat bar); choices travel as `params.model_controls`, defaults apply otherwise.
- Unsloth rejected `reasoning_effort: "off"`, so Pitwall sends `none`; Strata maps none/off to thinking off, `medium` → high, `max` → xhigh.
- Unsloth's duplicate `…:IQ3_XXS` and the `…:ngram/…` table are hidden + disabled. Strata's raw id is the builder's entry at home. A new model on the WORKSTATION connection shows under its raw id until named in the script.

## Behaviour

- **System prompt**, set as `params.system` on every agent by `owui_config.py`: the house style (`prompts/house-style.md`), then the agent's character and tools (`docs/agents.md`). The house style is the same for everyone and assumes nothing about who is chatting. `<<WHO>>` is the agent, `<<RUNTIME>>` its engine (Redline: local on the workstation; Slipstream and Scramble: cloud model via OpenRouter). Variables supported in v0.14: `{{USER_NAME}}`, `{{CURRENT_DATE}}`, `{{CURRENT_TIME}}`, `{{CURRENT_WEEKDAY}}`, `{{CURRENT_DATETIME}}`, `{{CURRENT_TIMEZONE}}` (the browser fills this one in; chats sent through the API keep the raw text).
- **Personal notes** (where someone lives, tone, preferences): each user's own system prompt, under Settings > Profile > Advanced > System Prompt. Open WebUI adds it after the agent's prompt, and it wins on style. The browser sends it, so chats sent through the API go without it. The notes are in the nightly backup's database, not in this repo.
- **Built-in tools** (`meta.builtinTools`): each agent has only its own (`docs/agents.md`). Off for all of them: tools (create_tool), models (manage_model), users, notes, automations, code_interpreter, canvas, artifacts, sub-agents, knowledge (until there are KBs), calendar. All tools together are ≈ 1k tokens per message (+~0.8k with memory), was 6.9k; most agents have fewer.
- **Web search and image generation on by default**: `meta.defaultFeatureIds` on every agent that has them (the chat toggles start on). Search and page reader go through the search router (`http://search-router:8091`): Exa until $9.90 a month, then Keenable (100k free requests); 5 results, 2k chars per result, 15k chars per fetched page. Exa free tier: $10/month (resets on the 1st, no carry-over) + one-off $10 onboarding bonus. Verified cost: $0.007 per basic search; page text may add $0.001/page.
- **Follow-up suggestion chips**: off (`system_model.follow_up.enable`).
- **Title and tags prompts** trim each message to 3,000 / 1,500 characters (Open WebUI's default text plus `|middletruncate:N`): a pasted long document no longer costs the chat's model two extra full reads (on Redline 20–30 s each, which also held up the next message).
- **Context compaction** (Admin > Settings > Chats, set by `owui_config.py`): on. Before each message and between tool steps Open WebUI sizes the chat from the last reply's reported tokens; above the engine's threshold it summarises the oldest ~60% of messages with the chat's own model (Redline chats stay on the workstation) and keeps the summary on the chat. Thresholds (model param `compact_token_threshold`): Redline 140,000 of 196,608; Slipstream 950,000 of Ember's 1,048,576; Scramble 200,000 (cost: a cache miss at 950K would cost more than the weekly budget); anything else 140,000 (cap 950,000).
- **Test the real web-chat path** (saved chat → built-in tools attached): `python -I scripts/owui_webchat_test.py <model_id> "<prompt>" ["<follow-up>"…] [--effort X] [--search] [--image] [--machine workspace] [--tools ID,ID] [--keep]`.
- An already-open Pitwall tab/PWA only refreshes the model list on reload: after WORKSTATION goes off/on, reload to see Redline disappear/appear.

## Branding (options 1–3, live 2026-12-17)

- Sources: `assets/brand/` (user's wordmarks + PW monogram icons) and `assets/brand/derived/` (avatars, chat watermark, derived from them).
- Build: `deploy/pitwall/branding/build-assets.sh <assets/brand> <out>` on pitwall (needs `librsvg2-bin`, `imagemagick`). Output lives in `/srv/pitwall/branding/`; a copy is kept in `deploy/pitwall/branding/build/`.
- Served files: `compose.yaml` mounts each built file read-only over Open WebUI's source copy in `/app/build/static/` (favicons, `.ico`, `.svg`, iOS icon, maskable 192/512 app icons, logo, light/dark splash) and `/app/build/favicon.png`. Open WebUI recopies `/app/build/static` into its served dir at every start, so overriding the source is what persists. Check after upgrades that file names haven't changed.
- App name: `EXTERNAL_PWA_MANIFEST_URL=http://127.0.0.1:8080/static/pitwall.webmanifest` → the installed phone app is "Pitwall" with our icons and Ink colours. The browser tab says plain "Pitwall": compose's start command removes the " (Open WebUI)" suffix from `env.py` at every start (an upgrade that changes that line brings it back).
- Agent icons: `meta.profile_image_url` = embedded PNG data URIs, one drawing for each agent, green when it runs at home and orange for the expensive one, set by `owui_config.py`. Sources: `assets/brand/derived/avatar-*.svg`, rendered by `deploy/pitwall/branding/build-assets.sh`.
- Chat background: per model, `meta.background_image_url` = uploaded Open WebUI file `pitwall-chat-watermark.png` (katakana from the wordmark at 5% white; Open WebUI's 65–90% dark overlay brings it to ~1%). `owui_config.py` uploads it once and reuses it. The file is owned by the admin account; whether it loads for other users hasn't been checked from Isanne's account yet.
- Browser favicons + `logo.png` use the circle-safe monogram (`assets/brand/derived/icon-round.svg`, no frame): Open WebUI crops them round in the sidebar, login page and default avatars. Phone/iOS icons and splash keep the framed monogram.
- `custom.css` (`deploy/pitwall/branding/custom.css`, mounted over the empty placeholder; restart the container after editing so Open WebUI recopies it): (1) palette via Open WebUI's own theme hooks — dark mode `--app-bg: #131211`, `--app-fg: #F0DFC2` (the whole grey scale is mixed from these), accent `--color-blue-400/500/600` → greens; light mode untouched; (2) two header rules — the wordmark replaces "Pitwall (Open WebUI)" in the sidebar header (`#sidebar-webui-name`), and the redundant round icon beside it is hidden (expanded sidebar). If an upgrade renames those hooks, the stock header returns; check after upgrades.
- Model descriptions are one short line each (shown under the model name on the new-chat screen).
- New-chat screen: greeting + message box only. The built-in Activity widget is hidden via the user setting `ui.homeWidgets` (`{"id":"activity","hidden":true}`), applied by `owui_config.py` for the admin user. `owui_config.py` only saves a model when something changed (each save adds a version + an activity entry).
- Not done: custom fonts (Saira for headings) — stock font stack kept. Mockups: https://claude.ai/artifact/U7pmriiyDcJEKCNC8fhx8v

