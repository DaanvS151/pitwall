#!/usr/bin/env bash
# Launch the Pitwall A1 instance (Always Free: 2 OCPU / 12 GB, 100 GB boot). Retries on "Out of host capacity".
# Usage: bash infra/oracle/launch-pitwall.sh [subnet-ocid] [max-attempts]     (defaults: pitwall.env)
# Everything it uses is defined in pitwall.env; the full rebuild order is docs/rebuild.md.
set -u
HERE=$(cd "$(dirname "$0")" && pwd -W 2>/dev/null || pwd)
. "$(dirname "$0")/pitwall.env"
A=$OCI_AUTH
T=$TENANCY
IMG=$IMAGE
SUB=${1:-$SUBNET}; MAX=${2:-60}

for i in $(seq 1 "$MAX"); do
  out=$($OCI compute instance launch --availability-domain "$AD" --compartment-id "$T" \
    --shape "$SHAPE" --shape-config "{\"ocpus\": $OCPUS, \"memoryInGBs\": $MEMORY_GB}" \
    --image-id "$IMG" --subnet-id "$SUB" --assign-public-ip true --display-name "$NAME" \
    --boot-volume-size-in-gbs "$BOOT_GB" \
    --ssh-authorized-keys-file "$SSH_PUBKEY" \
    --user-data-file "$HERE/cloud-init.yaml" \
    --freeform-tags "$TAGS" \
    $A 2>&1)
  if echo "$out" | grep -q '"lifecycle-state"'; then
    echo "[$(date +%T)] attempt $i: LAUNCHED"; echo "$out" | grep -E '"id": "ocid1.instance|lifecycle-state' | head -2; exit 0
  fi
  if echo "$out" | grep -qi 'capacity'; then
    echo "[$(date +%T)] attempt $i: out of host capacity, retrying in 60s"; sleep 60; continue
  fi
  echo "[$(date +%T)] attempt $i: FAILED (not a capacity error):"; echo "$out" | tail -20; exit 1
done
echo "Gave up after $MAX attempts"; exit 2
