#!/usr/bin/env bash
# Give the Workspace (Open Terminal homes) its own size-capped filesystem, so a runaway job in the sandbox can never
# fill pitwall's disk (Open WebUI's database lives on the same disk).
#
#   sudo bash workspace-volume.sh [size]      default 40G; idempotent (does nothing if already set up)
#
# How: a sparse file /srv/pitwall/workspace.img holding an ext4 filesystem, loop-mounted on
# /srv/pitwall/data/open-terminal (what the open-terminal container mounts as /home). Sparse + `discard`: it only takes
# the space actually used, and deleted files give space back. 1% is reserved for root so the Workspace server itself
# can still write when users fill it.
# Safety: the bare mount point is made immutable, so if the image ever fails to mount, nothing can be written into
# the wrong place (the Workspace fails loudly instead of starting empty); `nofail` keeps a failed mount from blocking
# boot (a stuck boot would make the VM unreachable), and pitwall-health alerts when it isn't mounted.
# Rebuild: run this before restoring a backup's data/open-terminal into it.
set -euo pipefail
SIZE=${1:-40G}
SRV=/srv/pitwall
IMG=$SRV/workspace.img
MNT=$SRV/data/open-terminal
UNIT=$(systemd-escape --path --suffix=mount "$MNT")

if mountpoint -q "$MNT"; then
  echo "already set up: $(df -h --output=size,used,pcent "$MNT" | tail -1)"; exit 0
fi
[ -e "$IMG" ] && { echo "$IMG exists but isn't mounted: check it (fsck) before doing anything"; exit 1; }

cd "$SRV"
running=$(docker compose ps --status running --services 2>/dev/null | grep -cx open-terminal || true)
[ "$running" = 1 ] && docker compose stop open-terminal

truncate -s "$SIZE" "$IMG"
chmod 600 "$IMG"
mkfs.ext4 -q -m 1 -L pitwall-ws "$IMG"

NEW=$(mktemp -d /mnt/pitwall-ws.XXXX)
mount -o loop,discard "$IMG" "$NEW"
if [ -d "$MNT" ] && [ -n "$(ls -A "$MNT" 2>/dev/null)" ]; then
  rsync -aHAX --numeric-ids "$MNT"/ "$NEW"/
  a=$(cd "$MNT" && find . | wc -l); b=$(cd "$NEW" && find . -path ./lost+found -prune -o -print | wc -l)
  [ "$a" = "$b" ] || { umount "$NEW"; echo "copy check failed ($a vs $b entries); nothing changed"; exit 1; }
  echo "copied $a entries"
  umount "$NEW"
  mv "$MNT" "$MNT.pre-volume-$(date +%Y%m%d)"     # kept until the new volume has been verified
else
  umount "$NEW"
fi
rmdir "$NEW"
mkdir -p "$MNT"
chattr +i "$MNT"

grep -q "^$IMG " /etc/fstab || echo "$IMG $MNT ext4 loop,discard,nofail,x-systemd.device-timeout=30s 0 2" >> /etc/fstab
mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\n# Start containers only after the Workspace volume is mounted (see infra/pitwall/workspace-volume.sh)\nAfter=%s\n' \
  "$UNIT" > /etc/systemd/system/docker.service.d/pitwall-workspace.conf
systemctl daemon-reload
mount "$MNT"
mountpoint -q "$MNT"

[ "$running" = 1 ] && docker compose start open-terminal
echo "Workspace volume: $(df -h --output=size,used,pcent "$MNT" | tail -1)"
