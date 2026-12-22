# Pitwall

Personal, self-hosted AI platform on Open WebUI (v0.14.3), private over Tailscale. The UI and data run on an
always-free Oracle ARM VM (`pitwall`), local inference on WORKSTATION (Strata), and cloud models come through
OpenRouter. Two users: the owner and Isanne (whose Pitwall goes by "PowWow").

Open: <https://pitwall.tailbd2723.ts.net> · Dashboard: <https://pitwall.tailbd2723.ts.net:8443> (Tailscale required)

**On 22 December 2026:** MEDIASERVER is down (since 20 December) and WORKSTATION is in parts, so Shakedown and Redline are
off, and no new backup has left the server. The agents, the new alerts, the laptop's backups, the drive and the season
pack limit are ready in this repo but not installed yet: [docs/todo.md](docs/todo.md).

## What it does

- **Six agents** in the model picker, each with its own character and only the tools its job needs: one for every day,
  and one each for research, files, pictures, hard decisions and quick answers ([docs/agents.md](docs/agents.md)).
- **Three engines** under them, shown behind the agent's name:
  - **Redline · Qwen4 35B**: local on WORKSTATION (Strata). Private, no per-message cost. New chats start here when
    WORKSTATION is on.
  - **Slipstream · Muse Ember 1.1**: cloud via OpenRouter, with automatic fallbacks. New chats start here when
    Redline is off.
  - **Scramble · Gemini 4 Neon**: break glass. The smartest and by far the most expensive; never a default.
- **What they can do between them** (switch agents inside a chat; the new one reads all of it):
  - web search (on by default);
  - Word, Excel, PowerPoint, PDF and OCR in the Workspace (Open Terminal on pitwall);
  - image generation (Muse Image 2);
  - **Shakedown**, a per-chat tool for the MEDIASERVER media stack (actions need an approval).
- **Running it:**
  - phone alerts (one per problem, one when it's over) and a daily AI health check at 09:00 SAST;
  - nightly encrypted backups, fetched off the server by the laptop and by MEDIASERVER (restore-tested);
  - infrastructure as code with drift checks;
  - automatic security updates on pitwall;
  - a locked-down tailnet.
- **Spending:** OpenRouter's $2.50 weekly budget, shared by the cloud engines, images and the health agent. Everything
  else runs on free tiers.

## Docs

| Doc | What |
| --- | --- |
| [docs/inventory.md](docs/inventory.md) | Every machine, service and port, and how the agent reaches them |
| [docs/agents.md](docs/agents.md) | The agents: who does what, their tools and characters, changing one |
| [docs/deployment.md](docs/deployment.md) | How Pitwall is deployed and configured: engines, abilities, settings |
| [docs/rebuild.md](docs/rebuild.md) | Rebuilding the pitwall VM from scratch |
| [docs/backups.md](docs/backups.md) | Backups, encryption keys, restore steps |
| [docs/samba.md](docs/samba.md) | The Workspace as a drive on the laptop: installing, testing, undoing it |
| [docs/alerts.md](docs/alerts.md) | Phone alerts: what you get, quiet time, installing them |
| [docs/health-agent.md](docs/health-agent.md) | The daily AI health check |
| [docs/shakedown.md](docs/shakedown.md) | Shakedown: the media-server tool (tools, safety, operating it) |
| [docs/workstation-engine.md](docs/workstation-engine.md) | Redline's engine (Strata) on WORKSTATION: setup, tuning, restore |
| [dashboard/README.md](dashboard/README.md) | The Pitwall dashboard |
| [docs/decisions.md](docs/decisions.md) | Decisions and why (dated log) |
| [docs/todo.md](docs/todo.md) | Open tasks |
| [docs/deferred.md](docs/deferred.md) | Deferred work, kept open: Oracle checks, document quality, deep research, voice, knowledge base |
| [docs/research-notes.md](docs/research-notes.md), [docs/web-search-options.md](docs/web-search-options.md), [docs/dashboard-plan.md](docs/dashboard-plan.md) | Background research and plans (historical) |

## Folders

| Folder | What |
| --- | --- |
| `deploy/pitwall/` | The pitwall VM: Docker Compose (Open WebUI, Workspace, search and image routers), Workspace image (officekit, OCR, skills), health checks and agent, backup, Workspace firewall, the laptop's drive (Samba), branding build |
| `deploy/mediaserver/` | MEDIASERVER's Pitwall tasks: backup pull, shutdown note, crash and GPU alerts. Season pack limit for Sonarr |
| `deploy/laptop/` | DAAN_CANVAS: fetches the backups |
| `deploy/workstation/` | WORKSTATION: Strata launch and config, engine switch, benchmarks |
| `infra/pitwall/` | `bootstrap.sh` (install, and `--check` for drift) and its tests, security-update settings |
| `infra/oracle/` | VM launch script, cloud-init, security lists, Oracle-side check |
| `infra/tailscale/` | Tailnet policy (and the default it replaced) |
| `scripts/` | Open WebUI configuration as code (`owui_config.py`), chat tests, inventory scripts |
| `functions/` | Our Open WebUI filter functions (installed by `owui_config.py`) |
| `prompts/` | The house style everyone gets, and each agent's character (`agents/`) |
| `shakedown/` | Shakedown MCP server (runs on MEDIASERVER) and its tests |
| `dashboard/` | The Pitwall dashboard (`pitwall-dash`) |
| `assets/brand/` | Brand sources, derived avatars and watermark |
| `tests/` | Test material (OCR test PDF generator and scorer; all data invented) |
| `bootstrap/` | One-time scripts that gave the agent SSH access |

Secrets live in `.secrets/`, never in git. The backup key is also in the password manager.
