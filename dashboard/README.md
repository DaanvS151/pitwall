# Pitwall dash

A small, read-only dashboard on pitwall. The top panel is **money gates**: every way Oracle, OpenRouter, Exa or Keenable could start costing money (free allowances, OpenRouter's $2.50 weekly budget and prepaid credit), with a warning before it's crossed. Below that is a **usage** panel. Two pages:

- `https://pitwall.tailbd2723.ts.net:8443/`: the dashboard.
- `https://pitwall.tailbd2723.ts.net:8443/wake`: one button that wakes WORKSTATION (via Shakedown on MEDIASERVER). Add it to a phone's home screen.

Plan, limits and sources: [`../docs/dashboard-plan.md`](../docs/dashboard-plan.md).

## Design (2026-12-17 redesign)

The page answers, in order: **is anything wrong / about to cost money / running out early?**
1. **Verdict**: one line ("All clear" or what needs attention, with dates) + the next resets.
2. **Alerts** (2026-12-22): what is down on MEDIASERVER and Pitwall, buttons to keep a machine quiet while you work on it,
   and what reached the phone (`docs/alerts.md`). A button only leaves a request file; `pitwall-health` checks it and
   carries it out.
3. **Running out**: web search (Exa, then Keenable) and OpenRouter ("Slipstream + Scramble": this week against the
   $2.50 budget, with month-target and credit sub-meters) as fuel tanks: what's left, a meter with a hatched
   projection to the period end, and "lasts the month" or "runs out around <date>" from the recent pace
   (last 7 days of actual use, not the calendar fraction).
4. **Free-tier guardrails**: Oracle limits as a quiet meter list; rows that are fine are dimmed, problems sort to the top.
5. **Systems**: chips that only turn amber/red when something is off.
6. **Usage**: one headline + 14-day sparkline per vendor; full detail behind "more". The OpenRouter card leads with
   this week's spend against the budget and a per-model table for the week (OpenRouter's figures for finished UTC
   days, plus today so far), with today / month / all-time / credit badges.
`/wake` is an engine-start panel: hold START, rev to the redline, it fires the wake; the needle sweeps when
Redline comes online. Logos: Simple Icons (Oracle, OpenRouter, CC0), the vendors' own icons (Exa, Open WebUI),
the Pitwall Redline badge. All served locally (strict CSP).

## Redline engine section (2026-12-18)

Live status (loaded / unloaded / off, idle time, context, graphics memory, temperature, engine version), a period
switch (7 / 30 / 90 days) that scopes everything below it, six figures (tokens, writing speed, reading speed, share
read from the cache, replies with tool calls and average reply time, failures), tokens per day (new vs from the cache),
writing and reading speed per day (two charts: different scales), tool calls by tool (ranked), failures (tool calls
that errored or were interrupted, reply errors by kind, cut-off and unfinished replies; Open WebUI's own failure
rules), compactions and model loads, and a table view with every number. Engine figures count every client (Pitwall,
Pi); replies, tools and failures count Pitwall chats. Chart colours were checked with the dataviz palette validator on
the dark surface (new `#5AB26B`, from the cache `#857C69` as a context grey).

## Files

| File | What |
| --- | --- |
| `server.py` | stdlib HTTP server on `127.0.0.1:8090`: pages, `/api/summary`, `/api/workstation`, `/api/alerts`, `POST /api/wake` |
| `alerts.py` | the Alerts panel: reads what `pitwall-health` wrote, leaves it a request; `tests/test_alerts.py` |
| `sources.py` | cached sources, money-gate logic, OpenRouter, Shakedown, Oracle cache handling |
| `local_sources.py` | pitwall-side sources: Open WebUI DB (read-only), host `/proc`, Redline engine (Strata `/v1/status` + `/metrics`, tallied per day in `$DASH_STATE/engine-days.json` because Strata counts only since its last start; 90 days shown, in the nightly backup) and Redline's Pitwall replies (tool calls by tool, failures, compactions) |
| `oracle_job.py` | one-shot Oracle collector (OCI SDK, instance principal), started by the server when its cache is stale |
| `collect.py` | command-line view of the gates (`--json` for everything) |
| `static/` | `index.html`, `wake.html`, CSS/JS, icons, manifests (no build step, no external assets) |
| `deploy/pitwall-dash.service` | systemd unit (dynamic user, systemd credentials, hardened, restarts, starts at boot) |
| `requirements-oracle.txt` | `oci` pinned, for the Oracle job's venv only |

## Footprint

- **Server:** about 28 MB RAM (stdlib Python), idle unless a page is open.
- **Oracle job:** peaks at about 84 MB for about 10 s, at most once an hour, then exits.
- **Disk:** about 575 MB for the OCI SDK venv, which ships every Oracle service.
- **Network:** one background read of Redline's engine per minute while WORKSTATION is on (two small requests over the tailnet), so its daily totals are complete. Otherwise a page load refreshes only the sources older than their limit: OpenRouter 10 min, Open WebUI 5 min, host 30 s, engine 2 min (only while WORKSTATION is on), WORKSTATION state 10 s, Oracle metrics 1 h, Oracle inventory, cost and budgets 6 h.

## Deploy on pitwall

`infra/pitwall/bootstrap.sh` installs it: the files in `/opt/pitwall-dash`, the Oracle SDK venv, the unit, and
Tailscale Serve 8443 → 127.0.0.1:8090. First-time secrets go into `/etc/pitwall-dash` by hand (see bootstrap.sh).

**Update:** run `bootstrap.sh` as in [`../docs/deployment.md`](../docs/deployment.md) (Redeploy / update). It installs the changed files and restarts the dashboard only when `server.py`, `sources.py`, `local_sources.py` or the unit changed; the pages in `static/` are live at once.
**Remove:** `sudo tailscale serve --https=8443 off`, `sudo systemctl disable --now pitwall-dash`, then `sudo rm -rf /opt/pitwall-dash /etc/pitwall-dash /etc/systemd/system/pitwall-dash.service`.

## Run on the laptop (dev)

```bash
cd dashboard
python collect.py --dev --wait-oracle      # pitwall sources over `ssh pitwall`, Oracle via `oci session authenticate`
DASH_DEV_SSH=pitwall DASH_OCI_AUTH=security_token DASH_OCI_PYTHON=<venv with oci>/python python server.py   # http://127.0.0.1:8090
```

Dev mode reads secrets from `../.secrets/<name>.txt`. The dev server uses the real wake token, so the Wake button there really wakes the PC.

## Safety

- **Read-only:** list, get and summarize calls only. The only action is Wake, which goes through Shakedown's wake-only token and on to host-metrics on MEDIASERVER.
- **Secrets:** systemd credentials, never in the environment or the browser. Errors are scrubbed, and the summary JSON holds no keys, prompts, titles, emails or OCIDs.
- **Wake guards:** POST only, a custom header (so a cross-site request needs a preflight that is never answered), an Origin allowlist, `Sec-Fetch-Site`, and at most one press a minute (Shakedown limits it again).
- **Page:** strict CSP, no external assets, DOM built with `textContent` only.
