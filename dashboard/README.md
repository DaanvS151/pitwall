# Pitwall dash

A small, read-only dashboard on pitwall. The top panel is **money gates**: every way Oracle, OpenRouter or Exa could start costing money, against its free allowance, with a warning before it's crossed. Below that is a **usage** panel. Two pages:

- `https://pitwall.tailbd2723.ts.net:8443/`: the dashboard.
- `https://pitwall.tailbd2723.ts.net:8443/wake`: one button that wakes WORKSTATION (via Shakedown on MEDIASERVER). Add it to a phone's home screen.

Plan, limits and sources: [`../docs/dashboard-plan.md`](../docs/dashboard-plan.md).

## Design (2026-12-17 redesign)

The page answers, in order: **is anything wrong / about to cost money / running out early?**
1. **Verdict**: one line ("All clear" or what needs attention, with dates) + the next resets.
2. **Running out**: Exa and Slipstream (OpenRouter) as fuel tanks: what's left, a meter with a hatched
   projection to the period end, and "lasts the month" or "runs out around <date>" from the recent pace
   (last 7 days of actual use, not the calendar fraction).
3. **Free-tier guardrails**: Oracle limits as a quiet meter list; rows that are fine are dimmed, problems sort to the top.
4. **Systems**: chips that only turn amber/red when something is off.
5. **Usage**: one headline + 14-day sparkline per vendor; full detail behind "more".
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
| `server.py` | stdlib HTTP server on `127.0.0.1:8090`: pages, `/api/summary`, `/api/workstation`, `POST /api/wake` |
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

From the laptop, in the repo root:

```bash
scp -r dashboard pitwall:/tmp/pitwall-dash
# secrets: piped straight into root-only files, never printed
ssh pitwall 'sudo install -d -m 700 /etc/pitwall-dash'
ssh pitwall 'sudo tee /etc/pitwall-dash/openrouter-api-key >/dev/null'      < .secrets/openrouter-api-key.txt
ssh pitwall 'sudo tee /etc/pitwall-dash/openrouter-activity-key >/dev/null' < .secrets/openrouter-activity-key.txt
ssh pitwall 'sudo tee /etc/pitwall-dash/shakedown-wake-token >/dev/null'    < .secrets/shakedown-wake-token.txt
```

On pitwall:

```bash
sudo sh -c "sed -n 's/^UNSLOTH_API_KEY=//p' /srv/pitwall/.env > /etc/pitwall-dash/unsloth-api-key"
sudo chmod 600 /etc/pitwall-dash/*

sudo apt-get install -y python3-venv                  # once; Ubuntu 24.04 lacks it
sudo install -d /opt/pitwall-dash
sudo cp -r /tmp/pitwall-dash/{server.py,sources.py,local_sources.py,oracle_job.py,collect.py,requirements-oracle.txt,static,README.md} /opt/pitwall-dash/
sudo python3 -m venv /opt/pitwall-dash/venv
sudo /opt/pitwall-dash/venv/bin/pip install -q -r /opt/pitwall-dash/requirements-oracle.txt

sudo cp /tmp/pitwall-dash/deploy/pitwall-dash.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now pitwall-dash
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8090   # tailnet only; survives reboots
rm -rf /tmp/pitwall-dash
```

Check:

```bash
systemctl status pitwall-dash --no-pager
curl -s 127.0.0.1:8090/healthz
curl -s 127.0.0.1:8090/api/summary | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(g["state"], g["title"]) for g in d["gates"]]; print(d["sources"])'
journalctl -u pitwall-dash -n 20 --no-pager           # wake presses are logged with the Tailscale login
```

The first Oracle data arrives about 10 s after the first page load (the job runs in the background). If a gate shows UNKNOWN with "no permission", see the IAM section of the plan.

**Update:** copy the changed files into `/opt/pitwall-dash/`, then `sudo systemctl restart pitwall-dash`.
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
