#!/usr/bin/env bash
# Drift check for pitwall's Oracle side: compares the live tenancy with pitwall.env + the security-list JSON files.
# Read-only. Run on DAAN_CANVAS after `oci session authenticate --profile pitwall` (the session lasts about an hour).
#
#   bash infra/oracle/verify-oracle.sh
set -uo pipefail
. "$(dirname "$0")/pitwall.env"
HERE=$(cd "$(dirname "$0")" && pwd)
bad=0
ok()   { echo "  ok     $*"; }
diff_() { echo "  DRIFT  $*"; bad=$((bad + 1)); }
q() { $OCI "$@" $OCI_AUTH 2>/dev/null; }
py() { python -c "$1"; }

$OCI session validate $OCI_AUTH >/dev/null 2>&1 || { echo "Oracle session expired: run  $OCI session authenticate --profile pitwall"; exit 2; }

inst=$(q compute instance list --compartment-id "$TENANCY" --display-name "$NAME" --lifecycle-state RUNNING --query 'data[0]')
[ -n "$inst" ] && [ "$inst" != null ] || { diff_ "no running instance named $NAME"; echo "$bad difference(s)"; exit 1; }
id=$(echo "$inst" | py 'import json,sys; print(json.load(sys.stdin)["id"])')
echo "$inst" | py "
import json, sys
d = json.load(sys.stdin); want = dict(shape='$SHAPE', ocpus=float('$OCPUS'), mem=float('$MEMORY_GB'), ad='$AD', image='$IMAGE')
got = dict(shape=d['shape'], ocpus=d['shape-config']['ocpus'], mem=d['shape-config']['memory-in-gbs'],
           ad=d['availability-domain'], image=d['source-details']['image-id'])
for k in want: print(('  ok     ' if want[k] == got[k] else '  DRIFT  ') + f'instance {k}: {got[k]}' + ('' if want[k] == got[k] else f' (want {want[k]})'))
" | tee /dev/stderr | grep -q DRIFT && bad=$((bad + 1))

vnic=$(q compute vnic-attachment list --compartment-id "$TENANCY" --instance-id "$id" --query 'data[0]."subnet-id"' --raw-output)
[ "$vnic" = "$SUBNET" ] && ok "subnet pitwall-subnet" || diff_ "instance is in subnet $vnic (want $SUBNET)"

boot=$(q compute boot-volume-attachment list --compartment-id "$TENANCY" --availability-domain "$AD" --instance-id "$id" --query 'data[0]."boot-volume-id"' --raw-output)
size=$(q bv boot-volume get --boot-volume-id "$boot" --query 'data."size-in-gbs"' --raw-output)
[ "$size" = "$BOOT_GB" ] && ok "boot volume ${size} GB" || diff_ "boot volume ${size} GB (want $BOOT_GB)"

sl=$(q network subnet get --subnet-id "$SUBNET" --query 'data."security-list-ids"[0]' --raw-output)
q network security-list get --security-list-id "$sl" --query 'data' > /tmp/pitwall-seclist.json
python - "$HERE" /tmp/pitwall-seclist.json <<'PY' || bad=$((bad + 1))
import json, sys
here, live = sys.argv[1], json.load(open(sys.argv[2]))
def norm(rules, key):
    return sorted(json.dumps({k: r.get(k) for k in (key, "protocol", "tcp-options", "udp-options", "icmp-options")}, sort_keys=True)
                  for r in rules)
def norm_file(path, key):
    out = []
    for r in json.load(open(path)):
        r = {k.replace("Options", "-options").lower() if k.endswith("Options") else k: v for k, v in r.items()}
        rr = {key: r.get(key), "protocol": r.get("protocol")}
        for o in ("tcp-options", "udp-options", "icmp-options"):
            v = r.get(o)
            if v and "destinationPortRange" in v: v = {"destination-port-range": v["destinationPortRange"]}
            rr[o] = v
        out.append(json.dumps(rr, sort_keys=True))
    return sorted(out)
bad = 0
for key, rules, f in (("source", live["ingress-security-rules"], "seclist-ingress.json"),
                      ("destination", live["egress-security-rules"], "seclist-egress.json")):
    if norm(rules, key) == norm_file(f"{here}/{f}", key): print(f"  ok     security list {f}")
    else: print(f"  DRIFT  security list differs from {f}"); bad = 1
sys.exit(bad)
PY

dg=$(q iam dynamic-group list --compartment-id "$TENANCY" --name "$DYNAMIC_GROUP" --query 'data[0]."matching-rule"' --raw-output)
[ "$dg" = "instance.id = '$id'" ] && ok "dynamic group points at this VM" || diff_ "dynamic group rule: $dg (run identity-and-budget.sh $id)"
n=$(q iam policy list --compartment-id "$TENANCY" --name "$POLICY" --query 'length(data[0].statements)' --raw-output)
want=$(echo "$POLICY_STATEMENTS" | py 'import json,sys; print(len(json.load(sys.stdin)))')
[ "$n" = "$want" ] && ok "policy $POLICY ($n statements)" || diff_ "policy $POLICY has ${n:-no} statements (want $want)"
b=$(q budgets budget list --compartment-id "$TENANCY" --display-name "$BUDGET_NAME" --query 'data[0].amount' --raw-output)
[ "$b" = "$BUDGET_AMOUNT" ] || [ "$b" = "$BUDGET_AMOUNT.0" ] && ok "budget $BUDGET_NAME (\$$b)" || diff_ "budget $BUDGET_NAME: ${b:-missing}"

echo; [ "$bad" = 0 ] && echo "NO DRIFT: Oracle matches infra/oracle." || echo "$bad difference(s)."
[ "$bad" = 0 ]
