# Pitwall — deferred actions

Things we will do, but not right now. Each item has the context needed to pick it up cold. Active work lives in `todo.md`.

## 1. Cost & management dashboard

**Built and deployed 2026-12-17:** `https://pitwall.tailbd2723.ts.net:8443/` (money gates against every free allowance + usage) and `/wake`. Code `dashboard/`, plan `docs/dashboard-plan.md`. Open: whether the second user sees it (anyone who can reach pitwall:8443 sees both pages); Exa stays an estimate.

**Why:** Pitwall now has several parts that can cost money or run out of a free allocation, and checking each console by hand doesn't scale. One lightweight page should show the state of all of them at a glance.

**Should show:**

- **Exa** — remaining balance (free $10/month resets on the 1st + one-off $10 bonus), spend this month, cost per search (verified $0.007 basic).
- **OpenRouter** — workspace `pitwall`: usage today / week / month, key limit ($50) and remaining, cost per model, which model actually served (Ember vs fallbacks). API: `GET /api/v1/key` with the pitwall key gives per-key usage + limit; `/api/v1/activity` needs a management key.
- **Oracle Cloud** — Always Free consumption vs limits (A1 2 OCPU / 12 GB, 2× E2.1.Micro, block storage 147/200 GB, 5 volume backups, outbound data vs 10 TB), month-to-date cost (must stay $0.00), the `any-spend-alert` budget, instance states (pitwall, plex-relay). Source: OCI CLI / Usage API (`scripts/oci-inventory.ps1` has the calls).
- **Local engine** — WORKSTATION online?, Unsloth Studio up?, model loaded / idle-unload countdown.
- **Backups** — newest Pitwall backup age (pitwall + Google Drive copy).
- **Wake WORKSTATION button** — via MEDIASERVER's existing host-metrics API (`POST http://127.0.0.1:9182/wake/workstation`, same route as the media dashboard's Workstation tile), never directly from the cloud.

**Ideas for the shape:** an Open WebUI saved artifact or a small page served on pitwall (tailnet-only); data collected by a tiny read-only service on pitwall plus a relay on MEDIASERVER for WoL. Alternatively extend MEDIASERVER's existing Homepage dashboard with Pitwall tiles. Decide when we start; keep it read-only except the wake button.

## 2. Branding & visuals (options 1–3 done 2026-12-17; stylesheet open)

**Why:** make Pitwall look and feel like the user's own, not stock Open WebUI. Priority: soon.

**Direction (user's reference badge, 2026-12-17 — replaces the brief's amber):** cream (#F0DFC2, from the logo) on near-black (#111110), one muted racing-green accent (#76CF86, from the logo; #4FD66E rejected as too harsh), heavy extended italic wordmark (Saira 900, 125% width), katakana ピットウォール as a second voice, three slanted stripes, notched rounded frame; labels in condensed tracked caps, telemetry numbers in mono. Scope agreed: options 1–3 (built-in settings, model identity, brand assets) now; custom stylesheet only if it can be kept safe. Mockups: https://claude.ai/artifact/U7pmriiyDcJEKCNC8fhx8v (brand sheet, desktop stock vs styled, phone). Final assets supplied 2026-12-17: `assets/brand/` (wordmarks dark/light, PW monogram icons dark/light, retro app-icon artwork). Background katakana watermark must stay near-invisible (opacity ~0.012).

**Options to explore:**

- `WEBUI_NAME` (already "Pitwall", shows "Pitwall (Open WebUI)"), custom favicon / PWA manifest (`EXTERNAL_PWA_MANIFEST_URL`) and app icon for the phone.
- Custom CSS injected via `/static/custom.css` (baked into a pinned derived image, or via Skin-Smith) — selectors can break between releases, so keep it small and test on upgrades.
- Theme Designer Pro (event-function version ≥ 0.13.4): powerful but registers routes; keep its canvas-API valve off. Avoid the legacy tool version.
- Model avatars / profile images for Redline and Slipstream (motorsport-style badges).
- Licence: rebranding allowed at ≤ 50 users; keep the Open WebUI licence notice and the OpenRouter attribution headers.

## 3. Second user (wife): own account, frictionless access

**Why:** a separate Pitwall account for the user's wife, with her chats kept apart from his. She is non-technical, so access has to be near-zero friction, and Tailscale should not have to run 24/7 on her devices.

**Pitwall side:**

- Create a normal user account (Admin Panel > Users > Add user; public sign-ups stay closed). Chats, memory, notes and settings are per user by default.
- Check she can load the chat background (an admin-owned uploaded file) and model avatars.
- Share the models she should see (models created via the admin API may be private to the admin; set read access for her or a "family" group). Decide whether she gets Slipstream (OpenRouter costs land on the shared pitwall key, $50 limit) as well as Redline, and which assistants (at least General).
- Consider a simpler default for her: one assistant, web search on, no effort slider exposed.
- Hide the home-screen Activity widget for her: set the default in Admin Panel > Settings > Interface (needs a human admin session: Open WebUI blocks API keys from the admin config because it holds MFA settings), or from the widget's own menu in her account.

**Tailscale options (decide when we start):**

- **Node sharing (preferred to investigate):** share only the `pitwall` machine with her own free Tailscale account. She sees nothing else in the tailnet, and our ACLs barely change.
- Invite her to the tailnet as a user, with grants limiting her to `pitwall:443`.
- Not 24/7: the Tailscale app can connect on demand. One-tap launcher idea: a home-screen shortcut that switches Tailscale on and then opens https://pitwall.tailbd2723.ts.net (iOS Shortcuts has Tailscale actions; on Android, a quick-settings tile plus a launcher shortcut, or an automation app). Check her phone's OS first. The PWA itself can be installed once so it looks like a normal app.
- Rejected for now: exposing Pitwall publicly (Funnel or another proxy) to avoid Tailscale on her phone, because it puts the login page on the internet.
**Moving her over from ChatGPT (user, 2026-12-18): it should feel like a platform switch, with Pitwall already knowing her.** Pitwall's memory works (tested 2026-12-18: Redline saved and recalled a memory). Do this in her own account, with her:

1. **Memories.** In ChatGPT (Settings > Personalization > Manage memories shows the saved list), ask: *"List every memory you have saved about me, word for word, one per line. Then list anything else you've learned about me from our chats that would help another assistant: work, family, preferences, how I like answers written, recurring tasks. No commentary."* In Pitwall she pastes the result into an `/import-memory` prompt (to build: Prompts form with one big text box). The model saves it in one `update_memory` batch (the tool takes a list of operations), merges duplicates, skips one-off or stale items, and shows her what it kept. She reviews it in Settings > Personalization > Memory.
2. **Her custom instructions** (ChatGPT's "What should ChatGPT know about you" / "How should ChatGPT respond") → her Pitwall Settings > General > System prompt.
3. **Old chats (optional):** ChatGPT Settings > Data controls > Export data (zip by email) → `conversations.json` → Pitwall Settings > Data Controls > Import Chats. Open WebUI reads ChatGPT's export format (checked in the v0.14.1 code: `convertOpenAIChats`); text comes across, generated images and files don't. The engines can then find old conversations with the past-chats tool.

- **She also needs Wake-on-LAN** for when WORKSTATION is off. Options: (a) a "Wake WORKSTATION" button inside Pitwall (action/tool on pitwall → MEDIASERVER host-metrics `POST /wake/workstation` through a small relay), so she only ever needs access to `pitwall`; (b) also share/grant MEDIASERVER's dashboard to her. The user is fine with her having MEDIASERVER access; prefer whichever is fewer taps. Same building block as the WoL button in the cost dashboard (item 1).

## 4. Voice: dictation, read-aloud and live voice mode (deferred by the user 2026-12-18)

**Why later:** useful on the phone, but not needed for the first weeks of real use.

**Where it stands:** Open WebUI's audio settings are on their defaults: speech-to-text = the built-in Whisper running on pitwall's CPU (its model is already cached in `data/open-webui/cache/whisper`), text-to-speech = the browser's own voice. Untested; likely slow (ARM CPU) and robotic.

**Options to evaluate when we pick it up:** Whisper on WORKSTATION's GPU (fast, private, only when it's on); a free-tier cloud STT/TTS (check data use first); Open WebUI's call mode (hands-free back-and-forth) on Isanne's Android phone over Tailscale. Measure latency per sentence before choosing.

## 5. Deep research mode (deferred by the user 2026-12-18)

**Why:** ChatGPT and Claude have a "go and research this, then write a report" mode; Pitwall's web search returns 5 results per query and answers in one pass.

**Shape:** a multi-step loop (plan → many searches and page reads → notes → cited report, optionally as a Word/PDF file from the Workspace), on Slipstream by default. Budget it: Exa's free credit and Keenable's free requests are shared with normal search (search router), so cap searches per run and show the count. Open WebUI's sub-agents are switched off today; check whether they fit, or build it as a Workspace skill.

## 6. Not now (user, 2026-12-18)

Projects / knowledge bases (a folder of documents to chat over), calendar / email / Drive connections, reminders and scheduled tasks: fine to leave out for now. Revisit after the household has used Pitwall for a while.
