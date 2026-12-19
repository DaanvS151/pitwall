# Pitwall — deployment

## What runs where

| Piece | Host | Address |
| --- | --- | --- |
| Open WebUI v0.14.1 | pitwall (Oracle A1) `/srv/pitwall` | <https://pitwall.tailbd2723.ts.net> (tailnet only, Tailscale Serve → 127.0.0.1:8080) |
| Local inference | WORKSTATION, Strata (since 2026-12-18; Unsloth Studio still installed, not running) | <http://workstation.tailbd2723.ts.net:8888/v1> (Tailscale Serve TCP → 127.0.0.1:8888), key `pitwall` (prefix c4d457cf; Strata accepts it and Pi's `pi-remote` key) |
| Cloud inference | OpenRouter | <https://openrouter.ai/api/v1> (added in Admin > Connections) |

## pitwall host

- Built by `infra/oracle/launch-pitwall.sh` + `infra/oracle/cloud-init.yaml` (Docker, Tailscale). Own subnet `pitwall-subnet`, security list `pitwall-seclist` = `infra/oracle/seclist-*.json` (inbound only Tailscale UDP 41641 + ICMP 3/4).
- Joined tailnet as `pitwall` (100.85.104.125). Key expiry disabled (admin console, 2026-12-18).
- `/srv/pitwall/compose.yaml` = `deploy/pitwall/compose.yaml`. `/srv/pitwall/.env` (600) holds `WEBUI_SECRET_KEY` and `UNSLOTH_API_KEY` — never copied anywhere else.
- Data: `/srv/pitwall/data/open-webui` (SQLite DB, uploads, embedded Chroma, embedding model cache) and the Workspace homes on their own **40 GB volume** `/srv/pitwall/workspace.img` → `/srv/pitwall/data/open-terminal` (`infra/pitwall/workspace-volume.sh`; a runaway job can't fill the disk). Backed up nightly, encrypted, to Google Drive: `docs/backups.md`.
- **As code:** `infra/pitwall/bootstrap.sh` installs/repairs every file, account, service and setting from this repo; `--check` reports drift (2026-12-18: no drift). Full rebuild from nothing: `docs/rebuild.md`.
- **Phone alerts (ntfy, the media stack's topic):** `pitwall-health` every 5 min (disk and Workspace volume ≥ 80%, volume not mounted, containers, Open WebUI, dashboard, Tailscale, Workspace firewall rule, backup age, memory): one alert when something breaks, a reminder every 12 h, one "resolved". From outside: MEDIASERVER task "Pitwall - watch" every 10 min alerts if pitwall stops answering. `sudo pitwall-health --status` / `--test`.
- Tailscale Serve: `sudo tailscale serve --bg 8080` (persists across reboots).

## Redeploy / update

```bash
scp deploy/pitwall/compose.yaml pitwall:/srv/pitwall/
ssh pitwall 'cd /srv/pitwall && docker compose pull && docker compose up -d'
```

Before changing the image tag: back up `/srv/pitwall/data`, read the release notes (v0.14.0 needed DB migrations and `async def` tools).

## Settings that only apply on first boot

`OPENAI_API_BASE_URLS`, `OPENAI_API_KEYS`, `OPENAI_API_CONFIGS`, `ENABLE_SIGNUP` and most `ENABLE_*` settings are "persistent config": read from the environment on the first start, then owned by the database and edited in the Admin Panel. Changing them in compose later has no effect unless `ENABLE_PERSISTENT_CONFIG=false`.

## WORKSTATION side

**Strata (production since 2026-12-18):** setup, settings, scripts, tests and the way back to Unsloth Studio are in `docs/workstation-engine.md`. In short: same model, name, keys and port; loads on the first request (~20 s), unloads after 45 idle minutes, 192K context, starts at login (task `pitwall-redline-strata`).

Unsloth Studio (still installed, not running: login autostart disabled; `engine-switch.ps1 -Use unsloth` switches Redline to it by hand):

- Studio's OpenAI API auto-loads a model on the first request that names it (`openai_auto_switch` = on); measured cold load + first answer ~25 s.
- **Idle auto-unload: 45 min** (`openai_api_auto_unload_idle_seconds` = 2700, set 2026-12-17; was never). Keeps slot KV on disk for faster reload. Applies to every loaded chat model (api_only = off). Change via `utils.openai_auto_switch_settings.set_openai_auto_switch(None, <seconds>)` or Studio Settings > API.
- Saved load settings for `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF:IQ3_XXS`: 131K ctx, q8_0 KV, MTP speculative (draft 3), n_cpu_moe 15, 42 GPU layers, reasoning on. Requests by the bare repo id get the same settings.
- Public Cloudflare "Remote access" auto-start switched **off** 2026-12-17 (was on). Pi on DAAN_CANVAS uses the Tailscale address, not the tunnel.
- Revoke Pitwall's access: revoke the `pitwall` key in Studio (Settings > API keys) or via `auth.storage.revoke_api_key`.

## Open WebUI connections and models (as code)

`scripts/owui_config.py` applies both connections and the whole model catalogue through the admin API (`--dry-run` to preview). Secrets: `.secrets/openwebui-api-key.txt`, `.secrets/openrouter-api-key.txt` (git-ignored, never printed). Test a model end to end with `scripts/owui_chat_test.py <model_id> [effort]`.

| Connection | Provider setting | Models offered |
| --- | --- | --- |
| 0 WORKSTATION (Strata) | `llama.cpp` (reasoning replayed as `reasoning_content`), Local | all (Strata's raw id `qwen4-35b-a3b-gsq-rco-iq3_xxs` is hidden) |
| 1 OpenRouter (workspace `pitwall`, $50 key limit) | `openrouter` (reasoning replayed as `reasoning`), External | `meta/muse-ember-1.1` only |

The model picker has three entries (Scramble since 2026-12-19), in this order. New chats open on Redline when it's listed, otherwise on Slipstream, never on Scramble: the admin default model is Redline, and nobody has a personal default, which would win (`apply_default_models`):

| Picker name | What it does | Effort control (default **High**) |
| --- | --- | --- |
| Redline · Qwen4 35B | local ISTA Qwen4-35B-A3B IQ3_XXS on WORKSTATION | Off / Low / High / X-High → `reasoning_effort` none/low/high/xhigh |
| Slipstream · Muse Ember 1.1 | always Ember first; on provider failure OpenRouter falls back to `deepseek/deepseek-v4.1-flash-1214`, then `qwen/qwen4-35b-a3b` (custom body field `models`) | Minimal / Low / Medium / High / X-High / Max → `reasoning.effort` |
| Scramble · Gemini 4 Neon | break glass only: `google/gemini-4-neon` (pinned; $3/M input, $0.15/M cached, $15/M output, about 43× Ember), no fallback, so a failure shows; compacts at 200K; both users | Low / Medium / High / X-High / Max → `reasoning.effort`, default **Medium** (all five tested; higher levels think longer) |

- Slipstream carries the filter function `slipstream_status` (`functions/slipstream_status.py`, our code, no network): a status line above each answer names the model that served it, and says "Fallback" when it wasn't Ember.
- OpenRouter adapts an effort level a fallback model lacks (tested: DeepSeek/Qwen accept medium, xhigh, max, minimal). Ember can't turn reasoning off (`none` → 400).
- Fallback triggers on provider errors (outage, rate limit, overload), not on invalid requests (tested: a 400 is returned, not retried).
- **OpenRouter guardrail** (server-side, 2026-12-17): model-availability policy "Pitwall approved models" (`9fb94fdc-e750-48e4-9758-9aa0632429ff`), default for workspace `pitwall` (`33feae66-8cf6-46ed-91d2-07a794ed3664`), so every key in the workspace inherits it. `allowed_models` = Ember, DeepSeek V4.1 Flash, Qwen4 35B (stored as canonical dated slugs). No ZDR / retention restrictions (user's choice). Verified: the key's `/models` lists only those three; `mistralai/mistral-nemo` and even `qwen/qwen4-35b-a3b:tee` are refused ("Model blocked by guardrail").
- Changing the guardrail needs an OpenRouter **management key** (account-level: openrouter.ai/settings/management-keys; pass `workspace_id`). `PUT /api/v1/guardrails/policies/model-availability/{id}` replaces name + full config.
- Effort is a per-model "model control" (slider in the chat bar); choices travel as `params.model_controls`, defaults apply otherwise.
- Unsloth rejected `reasoning_effort: "off"`, so Pitwall sends `none`; Strata maps none/off to thinking off, `medium` → high, `max` → xhigh.
- Unsloth's duplicate `…:IQ3_XXS` and the `…:ngram/…` table are hidden + disabled. New Unsloth models appear under their raw id until named in the script.

## Behaviour

- **House style** system prompt: `prompts/house-style.md` (user's text, condensed), set as `params.system` on Redline, Slipstream and Scramble by `owui_config.py`. `<<RUNTIME>>` is replaced per model (Redline: local on the workstation; Slipstream and Scramble: cloud model via OpenRouter). Variables supported in v0.14: `{{USER_NAME}}`, `{{CURRENT_DATE}}`, `{{CURRENT_TIME}}`, `{{CURRENT_WEEKDAY}}`, `{{CURRENT_DATETIME}}` (no timezone variable).
- **Built-in tools** (`meta.builtinTools`): off = tools (create_tool), models (manage_model), users, notes, automations, knowledge (until there are KBs), todos, calendar. On = time, ask_user, files, past chats, memory, skills (create_skill), web search. Tool definitions ≈ 1k tokens per message (+~0.8k with memory), was 6.9k.
- **Web search on by default**: `meta.defaultFeatureIds = ["web_search"]` on both models (the chat toggle starts on). Engine + page reader: Exa (`WEB_SEARCH` block in `owui_config.py`), 5 results, 2k chars per result, 15k chars per fetched page. Exa free tier: $10/month (resets on the 1st, no carry-over) + one-off $10 onboarding bonus. Verified cost: $0.007 per basic search; page text may add $0.001/page.
- **Follow-up suggestion chips**: off (`system_model.follow_up.enable`).
- **Title and tags prompts** trim each message to 3,000 / 1,500 characters (Open WebUI's default text plus `|middletruncate:N`): a pasted long document no longer costs the chat's model two extra full reads (on Redline 20–30 s each, which also held up the next message).
- **Context compaction** (Admin > Settings > Chats, set by `owui_config.py`): on. Before each message and between tool steps Open WebUI sizes the chat from the last reply's reported tokens; above the engine's threshold it summarises the oldest ~60% of messages with the chat's own model (Redline chats stay on the workstation) and keeps the summary on the chat. Thresholds (model param `compact_token_threshold`): Redline 140,000 of 196,608; Slipstream 950,000 of Ember's 1,048,576; others 140,000 (cap 950,000).
- **Test the real web-chat path** (saved chat → built-in tools attached): `python -I scripts/owui_webchat_test.py <model_id> "<prompt>" ["<follow-up>"…] [--effort X] [--keep]`.
- An already-open Pitwall tab/PWA only refreshes the model list on reload: after WORKSTATION goes off/on, reload to see Redline disappear/appear.

## Branding (options 1–3, live 2026-12-17)

- Sources: `assets/brand/` (user's wordmarks + PW monogram icons) and `assets/brand/derived/` (avatars, chat watermark, derived from them).
- Build: `deploy/pitwall/branding/build-assets.sh <assets/brand> <out>` on pitwall (needs `librsvg2-bin`, `imagemagick`). Output lives in `/srv/pitwall/branding/`; a copy is kept in `deploy/pitwall/branding/build/`.
- Served files: `compose.yaml` mounts each built file read-only over Open WebUI's source copy in `/app/build/static/` (favicons, `.ico`, `.svg`, iOS icon, maskable 192/512 app icons, logo, light/dark splash) and `/app/build/favicon.png`. Open WebUI recopies `/app/build/static` into its served dir at every start, so overriding the source is what persists. Check after upgrades that file names haven't changed.
- App name: `EXTERNAL_PWA_MANIFEST_URL=http://127.0.0.1:8080/static/pitwall.webmanifest` → the installed phone app is "Pitwall" with our icons and Ink colours. The browser tab still says "Pitwall (Open WebUI)" (hard-coded suffix; removing it needs a code patch).
- Model avatars: `meta.profile_image_url` = embedded PNG data URIs (Redline: green tachometer; Slipstream: cream airflow; Scramble: orange lightning bolt), set by `owui_config.py`. Sources: `assets/brand/derived/avatar-*.svg`, rendered by `deploy/pitwall/branding/build-assets.sh`.
- Chat background: per model, `meta.background_image_url` = uploaded Open WebUI file `pitwall-chat-watermark.png` (katakana from the wordmark at 5% white; Open WebUI's 65–90% dark overlay brings it to ~1%). `owui_config.py` uploads it once and reuses it. Note: the file is owned by the admin account — check other users can load it when the second account is added.
- Browser favicons + `logo.png` use the circle-safe monogram (`assets/brand/derived/icon-round.svg`, no frame): Open WebUI crops them round in the sidebar, login page and default avatars. Phone/iOS icons and splash keep the framed monogram.
- `custom.css` (`deploy/pitwall/branding/custom.css`, mounted over the empty placeholder; restart the container after editing so Open WebUI recopies it): (1) palette via Open WebUI's own theme hooks — dark mode `--app-bg: #131211`, `--app-fg: #F0DFC2` (the whole grey scale is mixed from these), accent `--color-blue-400/500/600` → greens; light mode untouched; (2) two header rules — the wordmark replaces "Pitwall (Open WebUI)" in the sidebar header (`#sidebar-webui-name`), and the redundant round icon beside it is hidden (expanded sidebar). If an upgrade renames those hooks, the stock header returns; check after upgrades.
- Model descriptions are one short line each (shown under the model name on the new-chat screen).
- New-chat screen: greeting + message box only. The built-in Activity widget is hidden via the user setting `ui.homeWidgets` (`{"id":"activity","hidden":true}`), applied by `owui_config.py` for the admin user. `owui_config.py` only saves a model when something changed (each save adds a version + an activity entry).
- Not done: custom fonts (Saira for headings) — stock font stack kept. Mockups: https://claude.ai/artifact/U7pmriiyDcJEKCNC8fhx8v

