# Pitwall dash: plan and status

Updated 2026-12-17. The code is in [`dashboard/`](../dashboard/README.md), ready to deploy (not deployed). "Live" means it was called today; "docs" means it was read in the provider's documentation.

## What it is

A small read-only page on **pitwall** behind Tailscale Serve (`https://pitwall.tailbd2723.ts.net:8443`), tailnet only.

- **Money gates (top):** every way money could be spent, against its free allowance, with a warning before it's crossed.
- **Usage (below):** traffic, requests, tokens, utilisation.
- **`/wake`:** one button for the phone home screen. It goes through Shakedown on MEDIASERVER (same path as the media dashboard's button: MEDIASERVER sends the Wake-on-LAN packet).

Owner decisions:

- Oracle must stay at 0.00, so the dashboard shows how close each allowance is.
- The OpenRouter cap is the workspace's **$2.50 per week**. Slipstream is occasional use, about $10 a month at most.

**Footprint:**

- **Server:** about 28 MB RAM (stdlib Python, systemd service, starts at boot, restarts on failure).
- **Oracle job:** separate process, peaks at about 84 MB for about 10 s, at most hourly.
- **Disk:** about 575 MB for the OCI SDK venv.
- **Polling:** none. A page load refreshes only stale sources.

## Money gates

**Rules:**

- **Flow gates** (things used up over a period): amber at ≥70% used or projected ≥90% by period end; red at ≥90% used or projected over 100%. Projections start after 20% of the period, because earlier ones are noise.
- **Stock gates** (allocations): green while within the free limit. At 100% they show "full, still free". Red only when over.
- **Grey:** no data, or data too old.

| # | Gate | Source | Free limit | Now (live, 17 Dec) |
| --- | --- | --- | --- | --- |
| 1 | Outbound data (all VNICs) | Monitoring `oci_vcn` `VnicToNetworkBytes[1d].sum()` from the 1st, mapped to VMs via VNIC attachments; Usage API "Outbound Data Transfer" as a billing cross-check | 10 TB/month | 11.6 GB (relay 11.5 GB); billing 12.85 GB |
| 2 | A1 compute | instance list, A1.Flex OCPU/GB; Usage API OCPU-hours | 1,500 OCPU-h + 9,000 GB-h a month (= 2 OCPU / 12 GB) | 2/2 OCPU, 12/12 GB: full, still free |
| 3 | E2.1.Micro | instance list | 2 instances | 1 |
| 4 | Block storage | boot volumes (per AD) + block volumes | 200 GB combined | 147 GB |
| 5 | Volume performance | `vpus_per_gb` per volume | Balanced (10); see note | both 10 |
| 6 | Backups | boot-volume + volume backups | 5 | 0 |
| 7 | Object Storage | `oci_objectstorage` `StoredBytes` (latest per bucket) | 10 GB per tier on a paid account | 0 (no buckets) |
| 7b | Object Storage requests | `AllRequests[1d].sum()` from the 1st | 50,000/month | 0 |
| 8 | Monitoring | Usage API SKU "Monitoring Service - Retrieval" (and Ingestion, if present) | 1 billion retrieved, 500 million ingested | 0.14 M retrieved |
| 9 | Billed this month | Usage API COST, plus the `any-spend-alert` budget (actual, forecast) | must be 0.00 | 0 EUR; budget 0.0 of 1.0 |
| 10 | Slipstream this week | OpenRouter `GET /api/v1/key` → `budgets[scope=workspace]` | $2.50/week (resets Monday 00:00 UTC) | $0.02 |
| 11 | Slipstream this month | `/key` `usage_monthly` | $10 target | $0.02 |
| 12 | Exa this month | **estimate:** Open WebUI `search_web` × $0.007 + `fetch_url` × $0.001 | $10 credit/month | ~$0.12 |

**Limit sources** (Oracle's Always Free page, read today: docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm):

- **A1:** "1,500 OCPU hours and 9,000 GB hours per month", "equivalent to 2 OCPUs and 12 GB".
- **Block Volume:** "200 GB … and five volume backups … boot volumes and block volumes combined".
- **Outbound:** "10 TB per month of outbound data".
- **Object Storage (paid accounts):** 10 GB each of Standard, Infrequent Access and Archive, plus 50,000 requests a month.
- **Monitoring:** "500 million … ingestion data points, and 1 billion retrieval data points". The page doesn't say "per month".

**Differences from the coordinator's numbers:**

- **Object Storage:** this account is Pay As You Go, so the limit is 10 GB per tier, not 20 GB combined. The gate counts all tiers against 10 GB, to stay on the safe side.
- **A1:** the limit is counted in hours. Two OCPUs running a full 31-day month is 1,488 of 1,500 OCPU-hours.
- **Volume performance:** the Always Free page doesn't mention VPUs. Evidence that Balanced is free here: the Usage API shows only "Block Volume - Free" and no performance-unit line. Anything above 10 VPU/GB is flagged red.

**Egress caveats:**

- VNIC bytes include tailnet and VCN traffic, so they slightly overstate internet egress (the safe side).
- At its 50 Mbps cap, the relay could send about 16 TB in a full month. That's the only realistic way past 10 TB, so the projection is the useful signal.
- `NetworksBytesIn/Out` (agent metrics) are counters since boot. They're used only for `.rate()` throughput, never summed.

## Usage panel (all live)

- **Slipstream:** today, week and month spend, prepaid credit left ($9.98 of $10), and spend per model.
  - Per model comes from `GET /api/v1/activity?workspace_id=<pitwall>` with the read-only activity key, covering completed UTC days only.
  - The `workspace_id` filter is required: this key is read-only but not limited to one workspace. Without the filter it returns every workspace's activity.
  - Until today's day completes, the per-model figures come from Open WebUI, which undercounts (title and tag generation and direct API tests aren't stored).
- **Pitwall chats (Open WebUI DB, read-only):** messages, chats and active users per day for 14 days; replies, tokens and cost per model this month; web searches and pages read.
- **Redline / WORKSTATION (Unsloth Studio, read only while the PC is on):**
  - `/v1/models`: the loaded model.
  - `/api/inference/monitor`: active and queued requests, last request time (numbers only; prompt previews are dropped).
  - `/api/profile/stats`: tokens and requests per day, average speed.
  - `/metrics` (llama.cpp): tokens per second since the model was loaded.
  - These GETs use Pitwall's Unsloth key, which has full access.
- **Oracle per VM (both):** CPU and memory (`[1h].mean()`, 24 h), network and disk (`[1h].rate()`), bytes sent and received this month with a per-day chart, and billed quantities this month.
- **pitwall host (`/proc`):** CPU, load, memory, disk, network rates, container memory, uptime.

## Oracle access (instance principal, created by the coordinator)

- **Dynamic group:** `'Default'/'pitwall-dashboard'`, rule `instance.id = '<pitwall OCID>'`.
- **What the code calls:**
  - `ListAvailabilityDomains`, `ListInstances`, `ListVnicAttachments`, `ListBootVolumes` (needs the AD) and `ListVolumes`;
  - `ListBootVolumeBackups` and `ListVolumeBackups`;
  - `SummarizeMetricsData` on `oci_computeagent`, `oci_vcn` and `oci_objectstorage`;
  - Usage API `RequestSummarizedUsages` (COST by service, USAGE by SKU), and `ListBudgets(target_type=ALL)`.
- **Smallest statements** (Core/Monitoring policy reference; `read` is fine where `inspect` is listed):

```text
Allow dynamic-group 'Default'/'pitwall-dashboard' to read instances in tenancy
Allow dynamic-group 'Default'/'pitwall-dashboard' to inspect vnic-attachments in tenancy
Allow dynamic-group 'Default'/'pitwall-dashboard' to inspect volumes in tenancy
Allow dynamic-group 'Default'/'pitwall-dashboard' to inspect volume-backups in tenancy
Allow dynamic-group 'Default'/'pitwall-dashboard' to inspect boot-volume-backups in tenancy
Allow dynamic-group 'Default'/'pitwall-dashboard' to read metrics in tenancy where target.metrics.namespace='oci_computeagent'
Allow dynamic-group 'Default'/'pitwall-dashboard' to read metrics in tenancy where target.metrics.namespace='oci_vcn'
Allow dynamic-group 'Default'/'pitwall-dashboard' to read metrics in tenancy where target.metrics.namespace='oci_objectstorage'
Allow dynamic-group 'Default'/'pitwall-dashboard' to read usage-report in tenancy
Allow dynamic-group 'Default'/'pitwall-dashboard' to read usage-budgets in tenancy
```

- **The existing policy is enough.** It is `pitwall-dashboard-read`: read metrics, instances, vnic-attachments, volumes, volume-backups, boot-volume-backups, usage-report and usage-budgets. It's slightly broader than the list above, and still read-only. `GetVnic` isn't used, so `inspect vnics` isn't needed.
- **Free:**
  - The Free identity domain includes dynamic groups and "don't use meters" (docs.oracle.com …/Identity/sku/overview.htm).
  - Monitoring: this dashboard retrieves about 400 datapoints per refresh, at most hourly. That's under 0.3 M a month, or 0.03% of the free 1 billion.
  - Usage API: 2 queries every 6 h. Oracle lists no charge (docs: none found).
- **Tested:**
  - Every call ran live from the laptop with the owner's session.
  - The coordinator verified the instance principal and policy from pitwall.
  - `oracle_job.py` itself has not yet run under the instance principal on pitwall. It does on first deploy, and any missing permission shows on its own gate as "no permission yet".

## Wake

- The browser calls `POST /api/wake` on pitwall.
- The server calls Shakedown `POST https://mediaserver.tailbd2723.ts.net:8765/wake/workstation` with its wake-only token. Shakedown hands it to host-metrics, which sends the Wake-on-LAN packet.
- State comes from `GET …/workstation`.
- **Guards:** custom header, Origin allowlist, `Sec-Fetch-Site`, at most one press a minute on pitwall (Shakedown limits it again). Every press is logged with its Tailscale login.
- **Tested:**
  - Live: GET state; 401 with no token or a wrong token; 405 for a GET on the wake route.
  - Against a local mock of Shakedown: success, both 429 paths, MEDIASERVER down, wrong token.
  - A live wake press was not sent. Do one after deploy, with the PC off.
- dash-actions (:3001, no authentication) is not used.

## Still open

- **Deploy:** follow `dashboard/README.md` (systemd + `tailscale serve --https=8443`), then press Wake once with WORKSTATION off.
- **Wife:** `/wake` is ready for her home screen. Still to decide: should she see the dashboard too? Anyone who can reach `:8443` sees both pages.
- **Exa:** remains an estimate unless Exa enables its Team Management API (`GET admin-api.exa.ai/team-management/api-keys/{id}/usage`, service key) or the search router logs `costDollars`.
