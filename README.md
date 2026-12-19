# Pitwall

Personal, self-hosted AI platform on Open WebUI: UI and data on an always-free Oracle ARM VM, local inference on WORKSTATION (Strata; Unsloth Studio as fallback), OpenRouter as the cloud option, everything private over Tailscale. **Shakedown** is the operations assistant for the MEDIASERVER media stack ([docs/shakedown.md](docs/shakedown.md)).

Open: https://pitwall.tailbd2723.ts.net (Tailscale required)

| Doc | What |
| --- | --- |
| [docs/inventory.md](docs/inventory.md) | Every machine, service and port, and how the agent reaches them |
| [docs/deployment.md](docs/deployment.md) | How Pitwall is deployed and updated |
| [docs/backups.md](docs/backups.md) | Backups, encryption keys, restore steps |
| [docs/shakedown.md](docs/shakedown.md) | Shakedown: the media-server operator (tools, safety, operating it) |
| [docs/dashboard-plan.md](docs/dashboard-plan.md) | Cost & management dashboard: data sources, hosting plan (draft) |
| [docs/decisions.md](docs/decisions.md) | Architecture decisions and why |
| [docs/todo.md](docs/todo.md) | Open tasks by phase |
| [docs/deferred.md](docs/deferred.md) | Deferred actions (cost dashboard, branding) |
| [docs/research-notes.md](docs/research-notes.md) | Open WebUI / infra research (Dec 2026) |
| [docs/web-search-options.md](docs/web-search-options.md) | Web search provider comparison |

| Folder | What |
| --- | --- |
| `deploy/pitwall/` | Docker Compose, backup script/timer, branding build for the pitwall VM |
| `assets/brand/` | Brand source files (wordmarks, icons) and derived avatars/watermark |
| `deploy/mediaserver/` | MEDIASERVER side of Pitwall (backup pull script) |
| `infra/oracle/` | Instance launch script, cloud-init, security list rules |
| `bootstrap/` | One-time scripts that gave the agent SSH access |
| `scripts/` | Inventory scripts (Oracle, Windows hosts), Open WebUI config-as-code (`owui_config.py`), test helpers |
| `functions/` | Our own Open WebUI functions (installed by `owui_config.py`) |
| `shakedown/` | Shakedown MCP server (runs on MEDIASERVER), tests, deploy scripts |
| `dashboard/` | Cost dashboard collector prototype (not deployed) |
