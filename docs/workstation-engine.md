# WORKSTATION inference engine (Redline)

RX 6800 XT 16 GB (RDNA2, gfx1030), Ryzen 7 5700G (8 cores, PCIe 3.0), 32 GB DDR4, Windows 11, NVMe (C:, ~375 GB free).
**One engine at a time**: the card holds one model, never two.

## Production: Strata (since 2026-12-18)

Strata 0.2.34 (engine 0.1.84, HIP RDNA2 build), installed in `%LOCALAPPDATA%\Strata`, serving the same model files
Unsloth Studio used: `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` IQ3_XXS (HF cache snapshot `5ad37d06…`) with ISTA's
vision projector. The whole setup is one script, [`deploy/workstation/strata-redline.ps1`](../deploy/workstation/strata-redline.ps1):

| Setting | Value | Why |
| --- | --- | --- |
| Context | 196,608 tokens (192K) | longest that is stable with the draft layer on (256K + MTP crashes at load) |
| Draft layer (MTP) | on (3 tokens) | ~107 tok/s decode |
| Vision | on, Strata's CPU reader (8 threads) | pictures in ~3–5 s, no graphics memory used |
| RDNA2 perf preset | off (`STRATA_RDNA2_PERF=0`) | 0.1.84's RDNA2 preset is slower on this card: 109 vs 66 tok/s |
| Conversation cache | 1.5 GB RAM, chats ≥ 2,048 tokens, floor 5 GB | keeps a chat aside while a title/tags request or another chat runs |
| Model name | alias `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` | Pitwall's Redline entry and Pi keep their model id |
| Loading | on the first request; unloads after 45 idle minutes | as Studio did (the card is free for games) |
| Access | `127.0.0.1:8888`, tailnet via Tailscale Serve TCP 8888 | same address as before |
| Keys | Pitwall's (`pitwall`, prefix c4d457cf) and Pi's (`pi-remote`, 823bbdbc) | the keys clients already had; file `C:\Users\daanj\pitwall-engine-backups\redline-keys.txt` (WORKSTATION only) |
| Start | logon task `pitwall-redline-strata` (normal priority, 20 s after login, hidden console) | replaces Studio's Run key, which is now disabled the way Task Manager does it |
| Sampling | the model file's defaults (temperature 1.0, top-p 0.95, top-k 20) | same values llama.cpp used |

Thinking levels from Pitwall (`reasoning_effort` none/low/high/xhigh) map 1:1 to Qwen4's template levels (Strata maps
`medium` → high, `max` → xhigh).

The parking floor: Strata's launcher keeps a fifth of the RAM free for the system (7 GB here) and used the same number
as the conversation cache's floor. With the model loaded only ~7 GB is available, so no chat could be parked and every
title/tags request made the next message re-read the whole chat (43 s for a 30K chat). 5 GB (Strata's own lower bound
for that rule) lets the 1.5 GB budget work; at least ~6 GB stays free.

### Scripts (`deploy/workstation/`, copies in `C:\Users\daanj\llm-bench\`)

| Script | What it does |
| --- | --- |
| `strata-redline.ps1 -Install` | Set up or repair (also the restore): vision file links, Strata's run-config keys, the logon task, Studio's autostart off, then `-Backup`. |
| `strata-redline.ps1 -Start / -Stop / -Status / -Backup / -Uninstall` | Start via the task; stop; show task, keys, port; save the setup to `pitwall-engine-backups\strata-redline-<time>\` (scripts, run config, preset, task XML, versions, README with restore steps); `-Uninstall` = back to Studio at login. |
| `strata-redline-config.py [--check]` | Writes the run-config keys (alias, idle unload 2700 s, lazy load) into `%LOCALAPPDATA%\Strata\install\strata-qwen4-35b-a3b-gsq-rco-iq3_xxs.json`; runs before every start. |
| `engine-switch.ps1 -Use strata\|unsloth\|strata-test\|none`, `-Status` | The only way to switch: stops the other engine completely, starts the chosen one, checks exactly one runs. `strata` = Redline; `unsloth` = Unsloth Studio, switched to by hand, until the next login; `strata-test` = a test server on :8899. |
| `strata-run.ps1` | The test server (:8899, no key). Refuses while any engine runs. |
| `backup-studio.py` / `restore-studio.ps1` | Unsloth Studio's settings (DB, keys, command line, Run key). Last: `pre-strata-20261218-1402`. |
| `run_eval.py`, `fair_bench.py`, `ctx_test.py`, `realuse_test.py` | The benchmarks below. |

Logs: launch `llm-bench\strata-redline.log`, server `%LOCALAPPDATA%\Strata\runtime\launch-redline.server.log`, engine
`%LOCALAPPDATA%\Strata\launch\redline.engine.log`. Saved setup: `pitwall-engine-backups\strata-redline-20261218-1442\`.

**Back to Unsloth Studio** (everything for it is kept): `engine-switch.ps1 -Use unsloth` (until the next login), or
for good `strata-redline.ps1 -Uninstall` then `engine-switch.ps1 -Use unsloth`. Both engines serve the same name and
keys on the same port, so Pitwall and Pi need no change either way.

### Tested through Pitwall on 2026-12-18 (`strata_e2e.py`, `compaction_test.py`)

Thinking levels none/low/high/xhigh (all right); long chat with title + tags then follow-ups (3.4 s each round trip
after the fixes above); Word document built in the Workspace with tools (31 s); image tool (19 s); picture question
(5 s, read "R9,450" and the red circle); web search tool (16 s); unload → graphics memory 14.4 → 0.4 GB, Redline still
listed, next request loads it (21 s), then 1.6 s; Pi (`pi -p`) with thinking off and xhigh; both keys from the
tailnet name and IP; wrong or no key → 401.

### Context compaction tested (Open WebUI, `compaction_test.py`, 2026-12-18)

A saved chat grew by ~22K-token reports per turn, with a fact planted in the first message:

| Engine (threshold) | Compacted before | Largest prompt sent | Compaction turn | After | Fact recalled |
| --- | --- | --- | --- | --- | --- |
| Redline (140K of 196,608) | turn 7 (estimate 160K) | 141,990 | 116 s (summary 41 s + re-read 75K 69 s) | 75,407 tokens; next turns 22 s | yes |
| Slipstream (200K of 1M, the test threshold; 950K since 2026-12-18) | turn 11 (estimate 212K) | 193,164 | 10 s | 100,629 tokens | yes |

Before the summary prompt was trimmed the Redline compaction turn took 204 s. Open WebUI estimates new text as
characters / 4, which undercounts number-heavy text by ~20% (one turn went to 141,990 with a 140K threshold): the 56K
margin covers that. A first message that says "don't save this" makes the summary leave it out (the model obeys).

## Measurements 2026-12-18

Fair comparison, same files, vision on everywhere (`fair_bench.py`; maths, code, tools and needle passed in all):

| Setup | Decode | Prefill | Follow-up after a title | Same chat | Switch chats | Picture |
| --- | --- | --- | --- | --- | --- | --- |
| Unsloth / llama.cpp, production flags | 45.4 tok/s | 1,035 tok/s | 0.33 s | 0.19 s | 0.36 s | 1.4 s |
| Strata, vision on, conversation cache | 66.0 | 1,358 | 0.26 | 0.17 | 0.22–0.40 | 3.3 s |
| **Strata + RDNA2 preset off (production)** | **109.5** | **1,353** | **0.20** | **0.11** | **0.20** | 3.2 s |

Longer context with the production setup (`ctx_test.py`): **192K** came up in 37 s, 1.3 GB graphics memory left,
107 tok/s, needle at 154,270 tokens found (116 s), stable. 256K without MTP: 78 tok/s, needle at 205,781 found.
256K with MTP: the engine stops while loading (`iq_embed_rows: unspecified launch failure`), twice.

A llama.cpp test setup (`--no-mmproj-offload --n-cpu-moe 13`) powered the PC off during a 33K prefill on 2026-12-18;
it is not used anywhere.

## What the research says (2026-12-18)

- **Engram table:** 16 random row reads per token, read from the SSD on demand; Strata probes 84K rows/s here (fine).
- **Strata on RDNA2/Windows:** "experimental" in its docs; logon tasks need normal priority (Task Scheduler's default
  below-normal makes model reads crawl). Elevation only adds the large-pages privilege, which this account lacks, and
  can lock files (`strata repair-access`), so the task runs with a normal token.
- **Unsloth Studio leftovers:** its API keys `cli` ×3 (unused since September) and the expired `gaming-pc` key are
  still in Studio's database (todo).
