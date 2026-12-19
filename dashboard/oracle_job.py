"""Oracle Cloud part of the dashboard: a one-shot, read-only job. The service starts it when its cache is stale.

    python oracle_job.py --out /var/lib/pitwall-dash/oracle.json                       # pitwall: instance principal
    python oracle_job.py --auth security_token --profile pitwall --out oracle.json     # dev, after `oci session authenticate`
    python oracle_job.py --parts all ...                                                # ignore the cache ages

Needs the OCI Python SDK (`pip install oci`). It runs as its own process, so the SDK's memory is released when it exits.
Each part (inventory, metrics, usage, budgets) is fetched on its own: a missing permission blanks one card, not all.
Nothing here can change or create anything: only list/get/summarize calls.
"""
import argparse
import base64
import datetime
import json
import os
import sys
import time
import urllib.request

FREE = {"a1_ocpu": 2, "a1_mem_gb": 12, "e2_micro": 2, "block_gb": 200, "backups": 5, "egress_bytes": 10 * 10**12}
MAX_AGE = {"inventory": 6 * 3600, "usage": 6 * 3600, "budgets": 6 * 3600, "metrics": 3600}
HELP_IAM = "no permission yet: the dynamic group + read-only policy from docs/dashboard-plan.md are needed"


class Fatal(Exception):
    pass


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def imds_reachable():
    try:
        req = urllib.request.Request("http://169.254.169.254/opc/v2/instance/id", headers={"Authorization": "Bearer Oracle"})
        urllib.request.urlopen(req, timeout=2).read()
        return True
    except OSError:
        return False


def connect(args):
    try:
        import oci  # noqa: F401
    except ImportError:
        raise Fatal("OCI Python SDK not installed (pip install oci in the dashboard's venv)") from None
    import oci
    if args.auth == "instance_principal":
        if not imds_reachable():
            raise Fatal("not on an Oracle instance (metadata service unreachable): instance principal only works on pitwall")
        try:
            signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        except Exception as e:  # noqa: BLE001
            raise Fatal(f"instance principal sign-in failed: {type(e).__name__}: {str(e)[:150]}") from None
        return {"region": signer.region}, signer, signer.tenancy_id
    cfg = oci.config.from_file(profile_name=args.profile)
    token = open(os.path.expanduser(cfg["security_token_file"]), encoding="utf-8").read().strip()
    try:   # the session token is a JWT: check its expiry locally instead of failing on every call
        payload = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"]
        if exp < time.time():
            raise Fatal(f"OCI CLI session expired: oci session authenticate --profile-name {args.profile} "
                        "--region af-johannesburg-1 --tenancy-name daanjohanvanschalkwyk")
    except (IndexError, KeyError, ValueError):
        pass
    key = oci.signer.load_private_key_from_file(cfg["key_file"])
    return cfg, oci.auth.signers.SecurityTokenSigner(token, key), cfg["tenancy"]


def explain(e):
    status = getattr(e, "status", None)
    if status in (401, 403, 404):
        return f"{HELP_IAM} ({status} {getattr(e, 'code', '')})"
    return f"{type(e).__name__}: {str(getattr(e, 'message', e))[:200]}"


def all_results(fn, *a, **kw):
    import oci
    return oci.pagination.list_call_get_all_results(fn, *a, **kw).data


# --- parts ------------------------------------------------------------------------------------------------------------

def inventory(cfg, signer, tenancy):
    import oci
    identity = oci.identity.IdentityClient(cfg, signer=signer)
    compute = oci.core.ComputeClient(cfg, signer=signer)
    bs = oci.core.BlockstorageClient(cfg, signer=signer)
    # Both VMs live in the root compartment (= tenancy). The policy has no `inspect compartments`, so no subtree walk.
    c = tenancy
    ads = [a.name for a in identity.list_availability_domains(tenancy).data]
    attach = {}
    for v in all_results(compute.list_vnic_attachments, compartment_id=c):   # one call for all VMs
        if v.lifecycle_state == "ATTACHED":
            attach.setdefault(v.instance_id, []).append(v.vnic_id)
    instances, block_gb, backups = [], 0, None
    for i in all_results(compute.list_instances, compartment_id=c):
        if i.lifecycle_state in ("TERMINATED", "TERMINATING"):
            continue
        sc = i.shape_config
        instances.append({"name": i.display_name, "id": i.id, "state": i.lifecycle_state, "shape": i.shape,
                          "ocpus": sc.ocpus if sc else None, "mem_gb": sc.memory_in_gbs if sc else None,
                          "vnics": attach.get(i.id, [])})
    vols = []
    live = lambda v: v.lifecycle_state not in ("TERMINATED", "TERMINATING")  # noqa: E731
    for ad in ads:   # ListBootVolumes needs the AD (404 without it)
        vols += [("boot", v) for v in all_results(bs.list_boot_volumes, availability_domain=ad, compartment_id=c) if live(v)]
    vols += [("block", v) for v in all_results(bs.list_volumes, compartment_id=c) if live(v)]
    volumes = [{"name": v.display_name, "kind": k, "gb": v.size_in_gbs, "vpus_per_gb": v.vpus_per_gb} for k, v in vols]
    block_gb = sum(v["gb"] or 0 for v in volumes)
    try:   # optional: the read-only policy may not cover backups; the free limit is 5
        backups = (len(all_results(bs.list_boot_volume_backups, compartment_id=c))
                   + len(all_results(bs.list_volume_backups, compartment_id=c)))
    except Exception:  # noqa: BLE001
        backups = None
    a1 = [i for i in instances if i["shape"] == "VM.Standard.A1.Flex" and i["state"] == "RUNNING"]
    return {
        "instances": [{k: v for k, v in i.items() if k != "id"} for i in instances],
        "_ids": {i["id"]: i["name"] for i in instances},
        "_vnics": {v: i["name"] for i in instances for v in i["vnics"]},
        "a1": {"ocpus": sum(i["ocpus"] or 0 for i in a1), "mem_gb": sum(i["mem_gb"] or 0 for i in a1),
               "free_ocpus": FREE["a1_ocpu"], "free_mem_gb": FREE["a1_mem_gb"]},
        "e2_micro": {"count": sum(1 for i in instances if i["shape"] == "VM.Standard.E2.1.Micro"), "free": FREE["e2_micro"]},
        "block": {"gb": block_gb, "free_gb": FREE["block_gb"]},
        "volumes": volumes,
        "backups": {"count": backups, "free": FREE["backups"]},
    }


def _query(mon, tenancy, namespace, query, start, end, resolution):
    import oci
    details = oci.monitoring.models.SummarizeMetricsDataDetails(
        namespace=namespace, query=query, start_time=start, end_time=end, resolution=resolution)
    return mon.summarize_metrics_data(tenancy, details, compartment_id_in_subtree=True).data


def metrics(cfg, signer, tenancy, inv):
    """Per VM, last 24 h hourly: CPU and memory % (mean), network and disk bytes/s (rate of the agent's counters).
    Month to date, daily: bytes each VNIC sent to / received from the network (oci_vcn, no agent needed)."""
    import oci
    mon = oci.monitoring.MonitoringClient(cfg, signer=signer)
    now = utcnow().replace(minute=0, second=0, microsecond=0)
    day_ago = now - datetime.timedelta(hours=24)
    names = (inv or {}).get("_ids", {})
    vm = {}
    errors = {}
    agent = {"cpu_pct": "CpuUtilization[1h].mean()", "mem_pct": "MemoryUtilization[1h].mean()",
             "net_in_bps": "NetworksBytesIn[1h].rate()", "net_out_bps": "NetworksBytesOut[1h].rate()",
             "disk_read_bps": "DiskBytesRead[1h].rate()", "disk_write_bps": "DiskBytesWritten[1h].rate()"}
    for key, q in agent.items():
        try:
            for s in _query(mon, tenancy, "oci_computeagent", q, day_ago, now, "1h"):
                rid = s.dimensions.get("resourceId")
                name = names.get(rid) or s.dimensions.get("resourceDisplayName") or (rid or "?")[-6:]
                pts = [(p.timestamp.isoformat(), round(p.value, 2)) for p in s.aggregated_datapoints]
                vm.setdefault(name, {})[key] = pts
        except Exception as e:  # noqa: BLE001
            errors[key] = explain(e)
    month0 = now.replace(day=1, hour=0)
    vnics = (inv or {}).get("_vnics", {})
    egress = {}
    for key, metric in (("out", "VnicToNetworkBytes"), ("in", "VnicFromNetworkBytes")):
        try:
            for s in _query(mon, tenancy, "oci_vcn", f"{metric}[1d].sum()", month0, now + datetime.timedelta(hours=1), "1d"):
                rid = s.dimensions.get("resourceId")
                name = vnics.get(rid) or f"vnic …{(rid or '?')[-6:]}"
                e = egress.setdefault(name, {})
                e[f"{key}_daily"] = [(p.timestamp.date().isoformat(), int(p.value)) for p in s.aggregated_datapoints]
                e[f"{key}_month"] = sum(v for _, v in e[f"{key}_daily"])
        except Exception as e:  # noqa: BLE001
            errors[f"vnic_{key}"] = explain(e)
    total_out = sum(v.get("out_month", 0) for v in egress.values())
    objects = {"stored_bytes": 0, "requests_month": 0, "buckets": 0}
    try:   # StoredBytes is hourly per bucket: take each bucket's latest value
        for s in _query(mon, tenancy, "oci_objectstorage", "StoredBytes[1h].max()", now - datetime.timedelta(hours=6), now, "1h"):
            if s.aggregated_datapoints:
                objects["stored_bytes"] += int(s.aggregated_datapoints[-1].value)
                objects["buckets"] += 1
        for s in _query(mon, tenancy, "oci_objectstorage", "AllRequests[1d].sum()", month0, now + datetime.timedelta(hours=1), "1d"):
            objects["requests_month"] += int(sum(p.value for p in s.aggregated_datapoints))
    except Exception as e:  # noqa: BLE001
        errors["objects"] = explain(e)
        objects = None
    return {"vm": vm, "vnic": egress, "egress_month": total_out, "egress_free": FREE["egress_bytes"],
            "objects": objects, "errors": errors,
            "note": "VNIC bytes include tailnet/VCN traffic, so they over-state internet egress (safe side)"}


def usage(cfg, signer, tenancy):
    import oci
    ua = oci.usage_api.UsageapiClient(cfg, signer=signer)
    start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = utcnow().replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1)

    def ask(query_type, group_by):
        d = oci.usage_api.models.RequestSummarizedUsagesDetails(
            tenant_id=tenancy, time_usage_started=start, time_usage_ended=end,
            granularity="DAILY", query_type=query_type, group_by=group_by)
        return ua.request_summarized_usages(d).data.items or []

    cost_items = ask("COST", ["service"])
    by_service = {}
    for i in cost_items:
        by_service[i.service or "?"] = round(by_service.get(i.service or "?", 0) + (i.computed_amount or 0), 4)
    qty = {}
    for i in ask("USAGE", ["skuName", "unit"]):
        k = (i.sku_name or "?", i.unit or "")
        qty[k] = qty.get(k, 0) + (i.computed_quantity or 0)
    return {
        "cost_month": round(sum(by_service.values()), 4),
        "currency": next((i.currency for i in cost_items if i.currency), None),
        "cost_by_service": {k: v for k, v in by_service.items() if v},
        "quantities": sorted([{"sku": k[0], "unit": k[1], "qty": round(v, 2)} for k, v in qty.items() if v],
                             key=lambda x: -x["qty"])[:15],
        "note": "Oracle's usage data lags up to 48 h",
    }


def budgets(cfg, signer, tenancy):
    import oci
    b = oci.budget.BudgetClient(cfg, signer=signer)
    return {"budgets": [{"name": x.display_name, "amount": x.amount, "actual": x.actual_spend,
                         "forecast": x.forecasted_spend, "alert_rules": x.alert_rule_count,
                         "computed_at": x.time_spend_computed.isoformat() if x.time_spend_computed else None}
                        for x in all_results(b.list_budgets, compartment_id=tenancy, target_type="ALL")]}


# --- main -------------------------------------------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Read-only Oracle collector for the Pitwall dashboard")
    p.add_argument("--out", required=True)
    p.add_argument("--auth", default="instance_principal", choices=["instance_principal", "security_token"])
    p.add_argument("--profile", default="pitwall")
    p.add_argument("--parts", default="auto", help="auto (only stale parts) | all | comma list")
    args = p.parse_args()

    try:
        prev = json.load(open(args.out, encoding="utf-8"))
    except (OSError, ValueError):
        prev = {}
    data = {k: prev.get(k) for k in MAX_AGE}
    errors = dict(prev.get("errors") or {})
    now = time.time()
    if args.parts == "auto":
        due = [k for k in MAX_AGE if not data.get(k) or now - data[k].get("at", 0) > MAX_AGE[k] - 300]
    elif args.parts == "all":
        due = list(MAX_AGE)
    else:
        due = [x.strip() for x in args.parts.split(",")]

    try:
        cfg, signer, tenancy = connect(args)
        fatal = None
    except Fatal as e:
        fatal = str(e)
    if fatal:
        errors = {"_": fatal}
    else:
        errors.pop("_", None)
        for part in ["inventory", "metrics", "usage", "budgets"]:   # metrics needs inventory's names and VNIC ids
            if part not in due:
                continue
            try:
                if part == "inventory":
                    r = inventory(cfg, signer, tenancy)
                elif part == "metrics":
                    r = metrics(cfg, signer, tenancy, data.get("inventory"))
                elif part == "usage":
                    r = usage(cfg, signer, tenancy)
                else:
                    r = budgets(cfg, signer, tenancy)
                r["at"] = time.time()
                data[part] = r
                errors.pop(part, None)
            except Exception as e:  # noqa: BLE001
                errors[part] = explain(e)

    out = {"generated_at": utcnow().isoformat(timespec="seconds"), "ok": not errors, "errors": errors, **data}
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f)
    os.replace(tmp, args.out)
    print(json.dumps({"ok": out["ok"], "errors": errors, "refreshed": [] if fatal else due}))
    return 0 if not fatal else 2


if __name__ == "__main__":
    sys.exit(main())
