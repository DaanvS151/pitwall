# Pitwall — environment inventory

Discovered 2026-12-17 from DAAN_CANVAS (laptop) over Tailscale SSH. Refresh with `scripts/oci-inventory.ps1` (Oracle) and `scripts/windows-inventory.ps1` (Windows hosts). What was added on 2026-12-22 (the minute-by-minute `pitwall-health`, the drive, the agents) is here as it will be; `docs/todo.md` says what is installed.

## Access (Pitwall agent)

| Target | How |
| --- | --- |
| pitwall | `ssh pitwall` (ubuntu, over Tailscale only) |
| workstation | `ssh workstation` (user `daanj`, PowerShell shell, key-only, firewall = Tailscale only) |
| mediaserver | `ssh mediaserver` (user `mediaserver`, same) |
| plex-relay | not needed; managed from MEDIASERVER (`docker\relay`), SSH over Tailscale only |
| Oracle | OCI CLI `~/.venvs/oci-cli`, profile `pitwall`, `oci session authenticate` / `oci session refresh` (≤24 h) |

Key: `~/.ssh/pitwall_ed25519` on DAAN_CANVAS. Revoke per Windows host by deleting the `pitwall-agent` line in `C:\ProgramData\ssh\administrators_authorized_keys`.

## Tailnet

- `tailbd2723.ts.net`, MagicDNS on, HTTPS certs on, no Tailscale SSH. **Policy since 2026-12-19** (`infra/tailscale/policy.hujson`, tests run on every save): people's devices reach everything; the three servers are tagged and reach only what they use (pitwall → MEDIASERVER 8765 + ping, WORKSTATION 8888; MEDIASERVER → pitwall 443 + 22, plex-relay 22; plex-relay → MEDIASERVER 32400). Funnel: MEDIASERVER (Seerr, 8443). Edited in the admin console; there is no API token.
- Nodes: daan-canvas (laptop) 100.97.171.119, daans-a57 (phone) 100.87.199.104, galaxy-a24 (Isanne's phone) 100.87.205.59, workstation 100.124.128.31 (personal device, full access), mediaserver 100.87.88.99 `tag:mediaserver`, plex-relay 100.72.136.19 `tag:relay`, pitwall 100.85.104.125 `tag:pitwall`. Tagged machines don't expire.
- The policy names servers by address: after rebuilding one, set its Tailscale IPv4 back (admin console > machine > *Edit machine IPv4…*) and tag it (*Convert to tagged machine…*).

## Oracle Cloud (tenancy `daanjohanvanschalkwyk`, af-johannesburg-1, Pay As You Go)

- **Image router** (on the pitwall VM, 2026-12-18): compose service `image-router` (python:3.12-alpine, read-only, 128 MB), `http://image-router:8092` for Open WebUI, `127.0.0.1:8092/stats` on the host; secrets `image-router-token` (copy `.secrets/image-router-token.txt`) and `openrouter-api-key` (pitwall workspace key); state in `/srv/pitwall/data/image-router` (root-owned). Open WebUI image connection `pitwall-images` -> meta/muse-image-2.
- **Search router** (on the pitwall VM, 2026-12-17): compose service `search-router` (python:3.12-alpine, read-only, 96 MB), `http://search-router:8091` for Open WebUI, `127.0.0.1:8091` on the host for the dashboard; Exa until $9.90 a month, then Keenable; secrets `router_token`, `exa_api_key`, `keenable_api_key`.
- **Host timers** (pitwall): `pitwall-backup` 22:30 UTC, `pitwall-health` every minute (all phone alerts, `docs/alerts.md`), `pitwall-health-agent` 07:00 UTC.
- **Open Terminal / Workspace** (on the pitwall VM, 2026-12-17): compose service `open-terminal`, image `pitwall/open-terminal:0.19.3-kit11` (upstream 0.19.3 + fonts + `officekit` + Tesseract 5.5 OCR with the tessdata_best English/Afrikaans models and the ocr-check guard + skills + upload-name fix, built from `deploy/pitwall/open-terminal/Dockerfile`), no host port (Open WebUI proxies it at `http://open-terminal:8000`), key `/srv/pitwall/secrets/open-terminal-key` (copy `.secrets/open-terminal-key.txt`), files in `/srv/pitwall/data/open-terminal/<user>/` (multi-user: one Linux account + private home per Open WebUI user; the admin is `u6bf3a108`). Config + model guidance: `deploy/pitwall/open-terminal/config.toml` (mounted read-only). 6 GB, both cores, cpu_shares 512. Open WebUI machine id `workspace`, attached to the agents that have the Workspace (`docs/agents.md`), with filter function `workspace_attachments` (attachments copied to `~/Documents/attachments/`). Brand kits per user in `~/Brands/` (officekit brand); Open WebUI prompts `/brand-kit` and `/brands` (scripts/owui_config.py PROMPTS). **Fenced in** (2026-12-18): own network `pitwall_workspace` 172.30.0.0/24 (shared only with open-webui), fixed IP 172.30.0.10, and systemd `pitwall-workspace-firewall` (`deploy/pitwall/workspace-firewall/`: mangle PREROUTING chain `PITWALL-WS` + br_netfilter) lets it reach the internet only: no Oracle metadata service, tailnet, VCN, host or other containers.
- **Pitwall dashboard** (on the pitwall VM, 2026-12-17): systemd `pitwall-dash` (stdlib Python, ~17 MB, dynamic user, secrets in `/etc/pitwall-dash` via systemd credentials), code in `/opt/pitwall-dash` (OCI SDK venv ~560 MB, used only by the hourly Oracle job), listens 127.0.0.1:8090; Tailscale Serve **8443 → dashboard** (tailnet only): `https://pitwall.tailbd2723.ts.net:8443/` and `/wake`. Repo `dashboard/`, plan `docs/dashboard-plan.md`.
- **Health agent** (on the pitwall VM, 2026-12-19): `pitwall-health-agent.timer` daily 07:00 UTC (09:00 SAST), venv `/opt/pitwall-health-agent/venv`, secrets `shakedown-token` and `openwebui-agent-key` in `/srv/pitwall/secrets`, records in `/var/lib/pitwall-health/agent`. `docs/health-agent.md`.
- **The laptop's drive** (on the pitwall VM, prepared 2026-12-22; there only once `docs/samba.md` has been followed): Samba (`smbd`), TCP **445** on 127.0.0.1 and 100.85.104.125 only, for DAAN_CANVAS only; shares `Documents/pitwall` of the admin's Workspace; password in `/etc/pitwall/samba-password`.
- **Automatic security updates** (pitwall, 2026-12-19): unattended-upgrades at 01:30 UTC, restart at 02:00 UTC (04:00 SAST) only when an update needs it (`infra/pitwall/apt/`).

| Resource | Detail |
| --- | --- |
| plex-relay | VM.Standard.E2.1.Micro (x86, 1 GB), Ubuntu 24.04, 47 GB boot, public 129.151.183.46. HAProxy TCP pass-through 443 → Plex over Tailscale. **Owned by the media-stack repo — don't touch.** |
| **pitwall** | VM.Standard.A1.Flex **2 OCPU / 12 GB**, Ubuntu 24.04 aarch64, 100 GB boot, private 10.0.1.97, ephemeral public 84.12.82.58 (egress only). Docker 29.10, Compose v5.8, Tailscale 1.106. Created 2026-12-17 via `infra/oracle/launch-pitwall.sh`. |
| Network | VCN `vcn-20261207-2016` 10.0.0.0/16. plex-relay in `subnet-20261207-2016` 10.0.0.0/24 (default seclist: 22, 443, udp 41641 open to world; 22 is refused on the VM itself since 2026-12-19). **pitwall in `pitwall-subnet` 10.0.1.0/24, `pitwall-seclist`: only udp 41641 + ICMP 3/4 inbound.** |
| Storage | 147 / 200 GB free block storage used. No volume backups. Object Storage namespace `axgybblgccqd`, no buckets. |
| Cost guard | Budget `any-spend-alert` $1, alert at 1% actual spend. Month-to-date $0.00. |
| Limits | PAYG A1 limit 250 OCPU / 1,666 GB — **not** the free allowance. Stay at 2 OCPU / 12 GB total A1. |

- **Read-only identity for the Pitwall dashboard** (2026-12-17): dynamic group `pitwall-dashboard` (Default domain, only the pitwall instance) + policy `pitwall-dashboard-read` (read metrics, instances, vnic-attachments, volumes, usage-report, usage-budgets). Instance principal, no keys. Both VMs emit `oci_computeagent` metrics; monthly egress from `oci_vcn` VnicToNetworkBytes. Boot volumes 100 + 47 = 147 of 200 GB.

## MEDIASERVER (meant to be always on; down since 2026-12-20)

- Windows 10 Pro, **i3-10100F** (not i5-10400), 16 GB, GTX 1660 Super 6 GB + GTX 750 1 GB. Local account `MEDIASERVER`, auto-logon.
- Disks: C: 500 GB NVMe (156 GB free); G: Movies 5.6 TB, I: Series 1 7.5 TB (482 GB free), K: Series 2 7.5 TB, F: Other 4.7 TB.
- LAN **10.0.0.50 fixed** (Intel I219-V `Ethernet 5`, MAC 24-4B-FE-02-A2-D5; moved from .105 on 2026-12-18), gateway/DNS 10.0.0.254 + 1.1.1.1, wired default route metric 1. The router's automatic range appears to start at .100 (every DHCP address seen is .100+); the user has **no admin access to the router**, so no reservations. Wi-Fi (Intel AX201, MAC 04-33-C2-65-9C-8A, "Isandana upstairs", DHCP, ~38% signal, profile "Connect automatically") stays off while the wired connection has internet (Windows default); untested whether it takes over by itself if wired fails. Both network profiles are Public, so the Docker apps (3000/5055/6767) aren't reachable from the LAN; Plex, Sonarr/Radarr/Prowlarr and SMB are. Powered through a BNETA (Tuya) smart plug, MAC A0-92-08-20-AC-FE, switched by hand in its app; the BIOS powers on after power loss (set for years). Home line is Vodacom behind CGNAT.
- **Native apps:** Plex 1.43.6 (user Run key), qBittorrent 5.3 (Run key, web UI 127.0.0.1:8080), Sonarr/Radarr/Prowlarr (Windows services, LocalSystem).
- **Docker Desktop** (`C:\Users\MEDIASERVER\docker\compose.yaml`, project `media`): seerr (5055), homepage dashboard (3000), dash-actions (3001), bazarr (127.0.0.1:6767), trawl + redis (127.0.0.1:8191, FlareSolverr replacement).
- **Ops repo** `C:\Users\MEDIASERVER\docker` = private GitHub `media-stack`, nightly auto-commit 04:00. Key docs: `RESTORE.md` (full rebuild runbook incl. Oracle relay), `TODO.md`. Secrets encrypted (`secrets\secrets.enc`, passphrase not stored). `scan-secrets.ps1` pre-commit hook.
- **Scheduled tasks** ("Media - …", run hidden via `run-hidden.vbs`): heartbeat (healthchecks.io), host-metrics (persistent), keep apps running, post-boot/hourly `check-stack.ps1` (→ `stack-report.txt`, ntfy alerts), daily backup (`backup-media.ps1`, local + git), weekly encrypted Google Drive backup (`backup-cloud.ps1`), SSD staging, clear imported downloads, keep drives awake, weekly container updates. Stall guard disabled.
- **host-metrics API** (`scripts\host-metrics.ps1`, PowerShell HttpListener on **127.0.0.1:9182**): `POST /wake/workstation`, `POST /plex-relay/on|auto`, `GET /workstation`, `/downloads/active`, `/downloads/done`, `/plex/watching`, `/storage`, `/check/tailscale|docker|plex|relay`. Also checks the Oracle relay every 15 s and manages Plex's fallback relay.
- **Shakedown** (Pitwall's media-server operator, added 2026-12-17): `C:\Users\MEDIASERVER\shakedown\`, task "Shakedown - tool server" (logon + every 5 min, as MEDIASERVER, no admin), `pythonw -m shakedown` on 127.0.0.1:8765; Tailscale Serve **8765 → Shakedown (tailnet only)**, bearer token. Details: `docs/shakedown.md`.
- **Wake-on-LAN:** `scripts\lib-wol.ps1` + `wol-targets.json` (WORKSTATION MAC F0-2F-74-19-52-F8, re-learned automatically); dashboard Workstation tile → dash-actions → host-metrics `/wake/workstation`.
- **Tailscale Serve:** 443 → Plex, 6767 → Bazarr, 8080 → qBittorrent, 8191 → trawl (tailnet only), 8765 → Shakedown (tailnet only); **8443 → Seerr with Funnel ON (public, intentional for friends).** Config in `windows\tailscale-serve.json`.
- Also installed: Claude desktop + Claude Code, Pi (`pi-node`), Chrome Remote Desktop, TeamViewer, Google Drive for desktop, Dropbox, OneDrive.
- **ASUS Armoury Crate removed (2026-12-17)** with ASUS's own uninstall tool (v2.4.3.0), plus ASUS Update Helper, the leftover `\ASUS\` scheduled tasks and the BIOS-planted `AsusUpdateCheck` service. Its `ArmourySocketServer` leaked shared memory (45,000 blocks, 6.7 GB of commit after 5 days), which tripped check-stack's "Free memory (commit)" alarm. To stop the motherboard reinstalling it, `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\DisableWpbtExecution = 1` (blocks all BIOS-installed software; delete the value to undo). On a Windows reinstall, also turn off "Download & Install ARMOURY CRATE app" in the BIOS. Fans run on the BIOS curves.
- **host-metrics leak fixed (2026-12-17):** the script piled up Windows login tokens (14,000 after 18 h). The `Get-PhysicalDisk` cmdlet never releases its 2 tokens per call; `Get-Volume` / `Get-Partition` / `Get-NetNeighbor` release theirs only on a full garbage collection. Now: one direct `MSFT_PhysicalDisk` CIM query per minute, free space via .NET `DriveInfo` every **10 min** (owner: it doesn't need to be live), and a `[GC]::Collect()` after each 60 s cycle. Verified flat at 1–3 tokens.
- **Pitwall's tasks here:** "Pitwall - pull backup" (02:30 SAST), "Pitwall - watch" (every 10 min; to be removed, `docs/alerts.md`), "Pitwall - GPU alert", "Pitwall - crash alert"; to be added when MEDIASERVER is back: "Pitwall - shutdown note" (repo `deploy/mediaserver/`).
- **Plex GPU transcoding off** since 2026-12-18 (CPU-only test after GPU driver crashes; review early Jan 2027).
- Latest `check-stack` (2026-12-19 morning): 35 OK, 2 failed (the 24-hour crash and GPU-error history from the 18 Dec crash).

### Season pack limit (prepared 2026-12-22, not applied: this machine was down)

Sonarr is set to limit size per minute only, so on 2026-12-19 it took an 81.2 GB pack of a 25-episode anime season.
`deploy/mediaserver/season_pack_limit.py` adds a ceiling for the pack as a whole: a custom format, "Season pack too big",
in every quality profile in use. Sonarr then refuses bigger season packs and batches of episodes. Single episodes, files
on disk and downloads already in the queue stay as they are.

**One decision for the owner: the ceiling.** It is 40 GB unless you give another. What gets through, per episode:

| Ceiling | 25 x 24 min | 10 x 60 min | 22 x 45 min |
| --- | --- | --- | --- |
| **40 GB** | up to 1.6 GB | up to 4.0 GB | up to 1.8 GB |
| 60 GB | up to 2.4 GB | up to 6.0 GB | up to 2.7 GB |
| *Ordinary 1080p web copy (5-10 Mbit/s)* | *0.8-1.7 GB* | *2.1-4.2 GB* | *1.6-3.1 GB* |

- The 81.2 GB pack was 3.2 GB an episode: refused at 40 and at 60.
- 40 suits seasons of about ten hours. Longer ones (22 x 45 min, or 41 x 24) then only get through in smaller copies;
  60 lets most of those through at full size.
- Without the big pack, Sonarr takes a smaller one, else single episodes, else a 720p copy, and keeps that (upgrades are
  off). If there is nothing else, the season stays missing. You can still pick a big pack by hand.
- Still possible: single episodes that add up to as much, and a pack listed without its size. `--caps` makes the episodes
  smaller too, by lowering the limit per minute (1080p, 150 MB on record: Blu-ray 80, TV 100, web 110). 25 x 24 min is
  then 47 to 65 GB at most, instead of 88. It counts for everything Sonarr takes, so it is off unless you add it.

On the laptop, in the repo folder:

```powershell
scp deploy/mediaserver/season_pack_limit.py mediaserver:pitwall-backup/
ssh mediaserver
```

Then, on MEDIASERVER, look first. This changes nothing, it only shows what is there and what would change:

```powershell
cd C:\Users\MEDIASERVER\pitwall-backup
$py = "C:\Users\MEDIASERVER\shakedown\app\.venv\Scripts\python.exe"
& $py season_pack_limit.py
```

- **Do it:** `& $py season_pack_limit.py --apply`, or for another number
  `& $py season_pack_limit.py --apply --ceiling 60`.
- **It worked** if the last line starts with "Checked: Sonarr has it all". In Sonarr, a season's interactive search then
  marks the big packs with "Season pack too big".
- **Undo:** `& $py season_pack_limit.py --undo` puts everything back, also what `--caps` changed. By hand: Sonarr >
  Settings > Custom Formats, delete "Season pack too big"; the limits per minute are under Settings > Quality.
- Do it again to change the number, or when a series starts using another quality profile: only the profiles listed under
  "Profiles in use" have the rule. Check once which one new anime gets: Seerr > Settings > Services > Sonarr, "Anime
  Quality Profile" (empty means the same as other series).
- It refuses any Sonarr but 4.0.

## WORKSTATION (inference, not always on)

- Windows 11 Pro, Ryzen 7 5700G, 32 GB, **RX 6800 XT 16 GB**, 1 TB SSD (376 GB free). LAN 10.0.0.102 (Intel I211), WoL magic packet enabled, Fast Startup off.
- **No Docker, no WSL.** Python 3.12, uv, git, Pi (`pi-node`).
- **Inference = Strata since 2026-12-18** (`docs/workstation-engine.md`; logon task `pitwall-redline-strata`). Before: **Unsloth Studio (desktop, autostarted hidden; now only still installed: not running, autostart disabled)**, manages its own llama.cpp build (`~\.unsloth\llama.cpp`, ROCm backend). OpenAI-compatible API on **127.0.0.1:8888** with API keys (`sk-unsloth-…`); "auto-switch" loads a model on the first request naming it.
  - Production (Strata 0.2.34, `%LOCALAPPDATA%\Strata`): `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` IQ3_XXS with its vision projector, 192K context, MTP draft on, 127.0.0.1:8888; loads on the first request, unloads after 45 idle minutes. Details: `docs/workstation-engine.md`.
  - Benchmarks/eval harness: `C:\Users\daanj\llm-bench` (`eval.py`: speed, math, code, tools, needle).
  - Pi uses key file `C:\Users\daanj\unsloth-pi-remote-key.txt` (made by `llm-bench\make_remote_key.py`; the `pi-remote` key, accepted by Strata too). Pi on DAAN_CANVAS (`~\.pi\agent\models.json`, provider `desktop-llm`) uses it since 2026-12-18 (it had the `gaming-pc` key, expired 2026-12-10).
- **Tailscale Serve (TCP, tailnet only):** 8888 → localhost:8888 (Redline: Strata's API). The stale 8000 → localhost:54927 entry was removed 2026-12-19.
- Unsloth Studio's public Cloudflare "Remote access" was switched off 2026-12-17; Studio is installed, not running.
- Verified: pitwall → `http://workstation.tailbd2723.ts.net:8888/v1/models` answers 401 (auth required) in 62 ms.
