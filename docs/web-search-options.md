# Pitwall — web search options

Researched 2026-12-17 against Open WebUI v0.14.0 source + provider docs. Free tiers in this market change monthly — re-check before relying on any figure.

## How Open WebUI web search works (v0.14.0, Native mode)

- Two built-in tools the model calls itself: `search_web` (one configured engine → `[{title, link, snippet}]`) and `fetch_url` (one configured loader → page text).
- **Only one search engine and one loader at a time.** No built-in failover.
- Default loader `safe_web` = requests + BeautifulSoup plain text. No JavaScript, no boilerplate removal, no markdown. `playwright` = `innerText`, slightly better, can use a remote browser via `PLAYWRIGHT_WS_URL`.
- `external` engine/loader contracts are trivial → a small custom "search router" can sit behind them:
  - search: `POST {query, count}` → `[{link, title, snippet}]`
  - loader: `POST {urls:[...]}` → `[{page_content, metadata}]`
- Native-integration quirks: `exa` hard-codes `type:auto` + full text (~$7/1k + $1/1k per result); `jina` capped at 10 results; `brave_llm_context` sends up to 8k tokens by default.
- Settings for local models: `WEB_FETCH_MAX_CONTENT_LENGTH` ~12–20k chars (default is huge), 5–8 results.
- Keep `ENABLE_FORWARD_USER_INFO_HEADERS=False` (some engines forward identity headers when on).

## Quality evidence

- **Artificial Analysis Search Index** (2026-12-10; fixed model with web_search + web_fetch — closest to our setup): Octen 86, Epochal 85, Parallel advanced 83, Keenable pro 83, Parallel fast / Exa / Keenable realtime 82, Perplexity 80, Brave LLM Context 75, You.com 74, Firecrawl 73, no search 33. — artificialanalysis.ai/agents/search-api
- **cloro.com agent benchmark** (Nov 2026, vendor-run, search-only): Parallel 70.0, Keenable 69.5, Exa 65.9, Perplexity 63.4, Brave 47.5, **Tavily 46.9**, Firecrawl 44.7, You.com 41.3, SerpApi (Google) 37.3.
- **Takeaway:** "AI-native" providers that return relevant page excerpts beat Google-style snippet providers. With a fetch tool the gap narrows; the model's tool skill then matters more than the provider.

## Providers (Dec 2026)

| Provider | Free tier | Card? | $/1k after | Returns | Quality | OWUI native? |
|---|---|---|---|---|---|---|
| Keenable (new, own index) | 100k req/mo with key | unconfirmed | $4 | excerpts; `/v1/fetch` → markdown | AA 82–83 | No (router or MCP) |
| Parallel | keyless MCP free (limits unpublished); API 5k/mo | API: yes | $1 fast / $5 adv | excerpts; Extract → markdown | AA 82–83 | No (MCP `mcp.parallel.ai/mcp` or router) |
| Exa | $10 credit/mo | no | $4 lite, $7 auto (+$1/1k pages) | full text / highlights | AA 82 | **Yes** (search + loader) |
| Perplexity Search | none | prepaid | $5 ($1 fast) | snippets | AA 80 | Yes |
| Brave (incl. LLM Context) | $5 credit/mo | yes | $5 | snippets / extracted chunks | AA 75 | Yes |
| Tavily | 1,000 credits/mo | no | $8+ | snippets | cloro 46.9 | Yes |
| Jina Reader | keyless 20 rpm | no | token-based | full markdown | good extraction | loader via router |
| SearXNG (self-hosted) | free | — | — | snippets | depends on IP | Yes |
| Octen (new) | — | yes | $20/mo flat | ? | AA 86 (launch figures) | No |

## SearXNG

- From datacenter IPs (Oracle) Google/Bing/Brave are disabled or CAPTCHA'd → thin results.
- A residential IP (home server) helps a lot but isn't a guarantee; agentic bursts (3–10 queries/turn) can still trigger CAPTCHAs. Keep limiter off, enable engines individually, watch `/stats/errors`. `google cse` engine gives Google-quality results via a third-party CX — fragile.
- Even working well it's a snippet source → below Keenable/Parallel/Exa. Use as last-resort fallback, not primary.
- Routing an Oracle container through a home exit node is fiddly. Just run SearXNG at home and call it over Tailscale.
- Whoogle archived (Apr 2026). OpenSERP active (headless Chromium, native OWUI value) — residential IP only.

## Page fetching

- Best cheap clean markdown: Keenable fetch (in free allowance), Jina Reader (keyless 20 rpm), Parallel Extract ($1/1k), Exa contents ($1/1k).
- Self-hosted for JS-heavy pages: crawl4ai (ARM64 ok, wants ≥4 GB RAM) or a browserless Chromium as `PLAYWRIGHT_WS_URL` — run at home, not on Oracle.

## Skip

- OpenRouter `:online` / web plugin — only works for OpenRouter models and duplicates `search_web`.
- Kagi, Tavily paid — poor value at this budget.
- Brave as primary — mid-tier quality, card required.

## Candidate setups

- **Zero-code start:** Exa native as engine + loader ($10/mo free credit ≈ 800–1,200 searches with OWUI's hard-coded settings).
- **Recommended:** small "search router" service (Oracle, ~60 MB) behind OWUI's `external` engine + loader:
  - search: Keenable → Exa → Parallel → SearXNG at home
  - fetch: Keenable fetch → Jina Reader → headless browser at home
  - Expected cost $0. Survives any single provider changing terms. Can also expose MCP so Pi can use the same search.
- **Optional extras:** Parallel or Exa MCP connectors for specialised tools (domain/date filters, academic, code context).

## Sources

OWUI v0.14.0 source (`retrieval/web/*.py`, `tools/builtin.py`); docs.openwebui.com/features/web-search/; artificialanalysis.ai/agents/search-api; cloro.com/blog/web-search-api-benchmark/; docs.keenable.ai; parallel.ai/pricing; exa.ai/docs/reference/pricing; docs.tavily.com/documentation/api-credits; api-dashboard.search.brave.com/documentation/pricing; docs.perplexity.ai; jina.ai/api-dashboard/pricing/; github.com/searxng/searxng; docs.crawl4ai.com/core/self-hosting/
