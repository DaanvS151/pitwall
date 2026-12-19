# Pitwall: deferred work (kept open)

Deferred by the owner, not dropped. Each item says why it waits, where it stands and how to start. What used to be
here and is now done (the dashboard, branding, the second user) is in [decisions.md](decisions.md).

## 1. Oracle checks (deferred by the owner, 2026-12-19)

**What:**
- log in to Oracle at the laptop (`oci session authenticate --profile pitwall`);
- run `bash infra/oracle/verify-oracle.sh` (the Oracle-side drift check; never run yet);
- remove TCP 22 from plex-relay's security list. This is a second layer: the VM's own firewall has refused public
  SSH since 2026-12-19.

**Needs:** the owner's Oracle password and MFA, at the laptop. About 10 minutes.

## 2. Documents for Isanne's real work

**Why:** document generation is "okay-ish" (owner). It has never been tested with Isanne's own templates and document
types, and that is where most of her day-to-day value is.

**Where it stands:** officekit in the Workspace covers Word, Excel, PowerPoint and PDF, with brand kits and OCR. There
is a hard OCR test set in `tests/ocr` (all data invented).

**Start:**
1. Collect a few of her real document types and templates, with her OK (her documents are private).
2. Add them to a test set and measure.
3. Fix the worst gaps first.

## 3. Deep research mode (deferred by the user 2026-12-18)

**Why:** ChatGPT and Claude have a "go and research this, then write a report" mode; Pitwall's web search returns 5 results per query and answers in one pass.

**Shape:** a multi-step loop (plan → many searches and page reads → notes → cited report, optionally as a Word/PDF file from the Workspace), on Slipstream by default. Budget it: Exa's free credit and Keenable's free requests are shared with normal search (search router), so cap searches per run and show the count. Open WebUI's sub-agents are switched off today; check whether they fit, or build it as a Workspace skill.

## 4. Voice: dictation, read-aloud and live voice mode (deferred by the user 2026-12-18)

**Why later:** useful on the phone, but not needed for the first weeks of real use.

**Where it stands:** Open WebUI's audio settings are on their defaults: speech-to-text = the built-in Whisper running on pitwall's CPU (its model is already cached in `data/open-webui/cache/whisper`), text-to-speech = the browser's own voice. Untested; likely slow (ARM CPU) and robotic.

**Options to evaluate when we pick it up:** Whisper on WORKSTATION's GPU (fast, private, only when it's on); a free-tier cloud STT/TTS (check data use first); Open WebUI's call mode (hands-free back-and-forth) on Isanne's Android phone over Tailscale. Measure latency per sentence before choosing.

## 5. Knowledge base and RAG

**Owner, 2026-12-19:** experiment with RAG here and build a proper knowledge base.

**Where it stands:** no knowledge bases yet; the knowledge tools are off in the engines' built-in tools. Open WebUI
0.14 has knowledge bases with search as a native tool (faster in 0.14.2).

**Start:**
1. Pick a first document set. Mind privacy if it's Isanne's practice material.
2. Choose the embedding model (and whether to rerank), and where it runs: WORKSTATION or pitwall's CPU.
3. Test retrieval quality on Redline and Slipstream.
4. Then switch the knowledge tools on.

## Smaller optional items

- Import Isanne's old ChatGPT chats: ChatGPT's data export, then Pitwall Settings > Data Controls > Import Chats.
  Text comes across; generated images and files don't.
- Calendar, email and Drive connections, reminders, scheduled tasks: not now (owner, 2026-12-18).
