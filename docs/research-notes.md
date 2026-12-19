# Pitwall — research notes

Researched 2026-12-17. Confidence: **H** = official docs/repo checked, **M** = secondary source or ambiguous, **L** = anecdotal/inferred. Re-verify anything older than a few weeks before acting on it — Open WebUI ships every few weeks.

## Open WebUI (current: v0.14.0, 2026-12-07)

- **Direction:** has turned from chat UI into an agent platform ("give each model a computer"). Most of the Pitwall wishlist is now built in. H
- **v0.14.0 breaking:** DB migrations (back up first), Python tools must be `async def`, `RAG_` env prefixes dropped (old names still work), `TASK_MODEL` → `SYSTEM_MODEL`, tool connections renamed "Connectors", includes undisclosed security fixes. **Pin versions; back up before every upgrade.** H — https://github.com/open-webui/open-webui/releases/tag/v0.14.0
- **ARM64:** `main`, `slim`, `vX.Y.Z` tags are multi-arch. H
- **Image choice:** use `:main`, not `:slim`. Slim drops the local embedder, DDGS, Playwright, PDF/Office extraction and *requires pgvector/Postgres* for any knowledge search. `:main` RAM with embedder loaded ≈ 1–1.5 GB (estimate, no official figure). H/L
- **Tool calling:** Native mode is the default since v0.10.0; old mode is "Legacy" (no fixes). Web search, knowledge, memory, notes, code exec, visualizations, sub-agents, skills etc. are all *built-in tools the model must choose to call*. → **Everything hinges on the model's tool-calling reliability.** H — https://docs.openwebui.com/features/tools/built-in-tools
- **Knowledge in Native mode is not auto-injected** — the model must search it. Weak tool-callers won't. H
- **MCP:** native support is **Streamable HTTP only**, admin-added; stdio/SSE need `mcpo` (still maintained). Per-connection function-name filter (`!` to block). H — https://docs.openwebui.com/features/tools/mcp
- **OpenAPI tool servers:** supported, admin-added. H
- **Skills:** exist (SKILL.md + scripts/references), bindable to models; Open WebUI never runs skill scripts itself (Open Terminal does). H — https://docs.openwebui.com/features/skills/
- **Open Terminal:** official, MIT, ARM64 image `ghcr.io/open-webui/open-terminal` (v0.19.3). Gives model shell, file read/write, Python, git. Add under Settings → Integrations → Machines with bearer key. Run in Docker with limits (docs example `--memory 2g --cpus 2`), internal network, egress allowlist `OPEN_TERMINAL_ALLOWED_DOMAINS`. Per-user containers ("Terminals") need Enterprise — irrelevant for one user. **Avoid "Local machine" option.** H — https://docs.openwebui.com/features/open-terminal/advanced/security
- **Code interpreter:** Pyodide (browser, default), Jupyter (legacy), or Open Terminal. H
- **RAG defaults:** embedded Chroma, SentenceTransformers `all-MiniLM-L6-v2`, hybrid BM25 off by default, reranker optional, chunk 1024/100, files <50k chars sent whole. Ingestion API + folder sync exists. H
- **Workspace models** (= our assistants): base model + prompt, params, knowledge, tools, skills, capability toggles, per-group access. H
- **Memory:** on by default, model-managed via tools in Native mode. H
- **Router models** (v0.13.5): regex / LLM-scored routing with a default fallback list. **No automatic failover on provider error.** H
- **Connection timeouts:** `AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST` default 10 s (suggest 3 s); **`AIOHTTP_CLIENT_TIMEOUT` defaults to none** → set it so a sleeping workstation can't hang requests. Consider `ENABLE_BASE_MODELS_CACHE`. H
- **Usage:** admin analytics shows tokens per model/user; no cost calc. OpenRouter reports cost per response itself. H
- **Tool approvals:** `ENABLE_TOOL_PERMISSIONS` (experimental) → Full / Ask / Auto per call. Keep Programmatic Tool Calling off for Shakedown (approving the program approves all its calls). MCP elicitation supported. Python `__event_call__` confirmation: check `is True` (errors return a truthy dict). H
- **Plugin security:** Tools/Functions run arbitrary Python in-process with full server privileges. `ENABLE_TOOL_SANDBOX` (0.14) isolates workspace Tools only, off by default. Set `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS=False`. H
- **Mobile:** PWA (needs HTTPS → Tailscale Serve). No official app; **Conduit** (cogwheel0/conduit, GPL-3, very active, v4.3.4 Dec 2026) is the main native client. H
- **Licence:** BSD-3 + branding clause. Rebranding allowed at ≤50 users/30 days → "Pitwall" is fine. `WEBUI_NAME` appends "(Open WebUI)"; full removal needs asset overrides. Theming = inject `/static/custom.css` (breaks between releases). H — https://github.com/open-webui/open-webui/blob/main/LICENSE

## Infrastructure

- **Oracle Always Free A1 cut to 2 OCPU / 12 GB** (from 4/24), enforced ~2026-06-15, no announcement. 200 GB block, 20 GB object storage, 5 volume backups total. H — https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm
  - Reports say PAYG accounts still run 4/24 free — unofficial. L/M — https://fullmetalbrackets.com/blog/oci-free-tier-breakdown
  - **Idle reclamation:** over 7 days, 95th-pct CPU <20% AND network <20% AND (A1 only) memory <20%. On 12 GB the memory line is ~2.4 GB. H
  - Accounts idle 30+ days may be deemed abandoned. H
  - PAYG exemption from reclamation: not officially documented; community reports only. L
- **Tailscale Serve:** simplest = host tailscaled + app published on `127.0.0.1` + `tailscale serve --bg <port>`; WebSockets/streaming fine. Set `WEBUI_URL`. Sidecar is the alternative. Tailscale Services GA (Feb 2026) gives a stable host-independent name (needs tagged host). H
  - **ts.net cert names appear in public Certificate Transparency logs** → choose a non-identifying tailnet name. H
  - Restrict with grants, e.g. `tag:webui → tag:llm tcp:8080`. Grants don't cover the home LAN → also bind/firewall + `--api-key`. H
- **llama.cpp:** `--jinja` default on; `--api-key` / `--api-key-file` supported, `/v1/models` requires key, `/health` doesn't. Built-in router mode (`--models-dir`, `--models-preset`, `--sleep-idle-seconds`). **q4 KV cache hurts tool-call reliability.** Vulkan vs ROCm on RDNA2: benchmark both. H
- **Qwen4-35B-A3B is real** (HF 2026-12-03; 35B/3B active + 20B "Engram" n-gram table + MTP; 1M ctx; llama.cpp support merged 12-03). H — https://huggingface.co/Qwen/Qwen4-35B-A3B
  - Open llama.cpp issues in Dec 2026: output collapse with multiple slots (#34920), degeneration on Vulkan RADV RDNA3 (#34525). Keep `-np 1`, pin a known-good build. H
  - Doesn't fully fit 16 GB even at IQ3_XXS (Engram table read lazily from NVMe; `--moe-cache-mib`). M
  - **Stable fallback: Qwen3.6-35B-A3B** — UD-IQ3_XXS 13.2 GB fits fully in VRAM. H
- **OpenRouter:** `:free` = 20 rpm; 50/day if <$10 ever purchased, **1000/day after a one-off $10**. Separate "allow training" toggles for free vs paid; many free endpoints log/train. Every response includes `usage.cost`. `GET /api/v1/key` for per-key usage; per-key credit limits. Fallback arrays can bill paid models; `openrouter/free` stays free. H — https://openrouter.ai/docs/api/reference/limits
- **LiteLLM: skip.** Supply-chain compromise (PyPI 1.82.7/8, Mar 2026), actively-exploited auth-bypass CVEs (fixed ≥1.84), docs suggest 4 GiB/worker. Not worth it for one user. H/M
- **Web search from an Oracle IP:** SearXNG's big engines are disabled or get CAPTCHAs from datacenter IPs → thin results. Brave free tier gone (now $5/mo credit, card required). **Tavily: 1000 free credits/mo, no card.** DDGS: free but rate-limits. Jina Reader: free page fetching. SearXNG needs `json` in `search.formats`. M/H
- **Wake-on-LAN:** Tailscale can't carry magic packets; use an always-on LAN host (→ MediaServer / Shakedown tool). Disable Windows Fast Startup on the target. H

## Ecosystem

- **Built-in first:** Visualizations (`render_visualization`, off per model by default), Artifacts (sandboxed iframe), MCP Apps, `ask_user`, sub-agents. H
- **Frontier UI** (Jumbomuffin777): generative UI cards (maps, weather, galleries). MIT, tested to 0.12.5, *not verified on 0.14*. Sends queries to Wikipedia/OSM/Open-Meteo/Yahoo. → later. M
- **Theme Designer Pro:** legacy Tool version unmaintained → avoid. New Event Function (≥0.13.4) is active but registers routes, and `enable_canvas_api_access` hands FX scripts your auth token → keep off. Lighter: **Skin-Smith** (CSS only). → later. M
- **Docs export:** Fu-Jie/openwebui-extensions (Export to Word/Excel). M
- **Deep research:** bebbi-deep-research (active). M
- Avoid plugins needing **Allow Same Origin** on an instance with infra write tools.

## Shakedown building blocks

- **Build our own** small FastMCP server for Windows/system/backup checks (existing Windows MCP servers are low quality or allow free-form PowerShell). M
- **\*arr:** `aplaceforallmystuff/mcp-arr` (MIT, `ARR_READ_ONLY` mode, confirm-gated writes) is the best found. Others: yarr (AGPL, elicitation-gated writes), niavasha/plex-mcp-server (HTTP mode unauthenticated → loopback only). **Sonarr/Radarr API keys are full access** → read-only must be enforced in the tool server. M
- **Healthchecks.io:** avoid hosted MCP relays carrying the API key. M
- **Windows service wrapper:** Servy (MIT, very active) > WinSW 2.x > NSSM (unmaintained). Dedicated low-priv account, bind 127.0.0.1, expose via `tailscale serve`, grants so only the Oracle host can reach it, bearer token. Pin FastMCP ≥ 3.4.4 (Host/Origin guard). M/H
- **Approval pattern:** Open WebUI "Ask" permissions + server-side enforcement. If using confirm tokens: bind to args hash, single-use, short TTL, approval via a channel the model can't call. H/M

## Alternatives considered

- **LibreChat** — strongest alternative (MIT, broad MCP incl. stdio) but recent releases all pre-release; had a 9.6 CVE in 2026.
- **LobeHub** — most polished/mobile, heavy stack, non-OSI licence.
- **AnythingLLM** — document chat, weak as an agent hub.
- **Onyx** — enterprise search, overkill.
- **Verdict:** stay on Open WebUI.
