#!/usr/bin/env bash
# Create (if missing) the dashboard's read-only Oracle identity and the any-spend budget alert; point the identity at
# the current pitwall VM. Idempotent; safe to re-run. Run on DAAN_CANVAS after `oci session authenticate --profile pitwall`.
#
#   bash infra/oracle/identity-and-budget.sh <pitwall-instance-ocid> [budget-alert-email]
#
# After a VM rebuild the instance OCID changes: re-run this with the new one, or the dashboard loses its Oracle data.
# The budget lives at tenancy level and survives a VM loss; it is only created if it's gone (needs the e-mail then).
set -euo pipefail
. "$(dirname "$0")/pitwall.env"
INSTANCE=${1:?usage: $0 <pitwall-instance-ocid> [budget-alert-email]}
EMAIL=${2:-}
RULE="instance.id = '$INSTANCE'"
q() { $OCI "$@" $OCI_AUTH; }

dg=$(q iam dynamic-group list --compartment-id "$TENANCY" --name "$DYNAMIC_GROUP" --query 'data[0]' 2>/dev/null || true)
if [ -z "$dg" ] || [ "$dg" = "null" ]; then
  q iam dynamic-group create --name "$DYNAMIC_GROUP" --description "Pitwall VM (dashboard read-only)" --matching-rule "$RULE" >/dev/null
  echo "dynamic group created"
else
  id=$(echo "$dg" | python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
  cur=$(echo "$dg" | python -c 'import json,sys; print(json.load(sys.stdin)["matching-rule"])')
  if [ "$cur" != "$RULE" ]; then q iam dynamic-group update --dynamic-group-id "$id" --matching-rule "$RULE" --force >/dev/null; echo "dynamic group re-pointed to $INSTANCE"
  else echo "dynamic group ok"; fi
fi

pol=$(q iam policy list --compartment-id "$TENANCY" --name "$POLICY" --query 'data[0].id' --raw-output 2>/dev/null || true)
if [ -z "$pol" ] || [ "$pol" = "null" ]; then
  q iam policy create --compartment-id "$TENANCY" --name "$POLICY" --description "Pitwall dashboard: read-only" \
    --statements "$POLICY_STATEMENTS" >/dev/null
  echo "policy created"
else echo "policy ok"; fi

bud=$(q budgets budget list --compartment-id "$TENANCY" --display-name "$BUDGET_NAME" --query 'data[0].id' --raw-output 2>/dev/null || true)
if [ -z "$bud" ] || [ "$bud" = "null" ]; then
  [ -n "$EMAIL" ] || { echo "budget missing: re-run with the alert e-mail as the 2nd argument"; exit 1; }
  bud=$(q budgets budget create --compartment-id "$TENANCY" --display-name "$BUDGET_NAME" --amount "$BUDGET_AMOUNT" \
        --reset-period MONTHLY --target-type COMPARTMENT --targets "[\"$TENANCY\"]" --query 'data.id' --raw-output)
  q budgets alert-rule create --budget-id "$bud" --type ACTUAL --threshold 1 --threshold-type PERCENTAGE \
    --recipients "$EMAIL" --display-name any-spend >/dev/null
  echo "budget + alert created"
else echo "budget ok"; fi
