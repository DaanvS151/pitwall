#!/usr/bin/env bash
# Pitwall nightly backup: everything needed to rebuild Pitwall on a fresh VM, age-encrypted.
# Installed as /usr/local/sbin/pitwall-backup, run as root by pitwall-backup.timer.
# Only the age PUBLIC key lives on this machine (/etc/pitwall/backup-recipient.txt); the private key is kept
# off-box (password manager + DAAN_CANVAS .secrets). MEDIASERVER pulls the files into Google Drive.
#
# Archive layout (restore: docs/backups.md):
#   data/open-webui/      Open WebUI: SQLite DBs (online backup API), uploads, vector index; no model caches
#   data/open-terminal/   the Workspace: everyone's home folder (Documents, Brands, fonts), streamed from its volume;
#                         caches left out. Owners kept as numbers (the container's per-user accounts).
#   data/image-router/, data/search-router/   monthly counters (budget tracking)
#   compose.yaml, .env, secrets/              the stack and its secrets
#   etc/pitwall/, etc/pitwall-dash/           backup public key, dashboard credentials
#   state/pitwall-dash/engine-days.json      the dashboard's Redline history (per-day engine totals; Strata
#                                            only counts since its last start, so it can't be rebuilt)
set -euo pipefail

SRC=/srv/pitwall
OUT=/srv/pitwall-backups
KEEP=7                 # local copies (MEDIASERVER keeps 14 in Google Drive)
MIN_FREE_PCT=15        # a backup never leaves the disk with less free space than this
RECIPIENTS=/etc/pitwall/backup-recipient.txt
TS=$(date -u +%Y%m%dT%H%MZ)
NAME="pitwall-$TS.tar.gz.age"
STAGE=$(mktemp -d /var/tmp/pitwall-backup.XXXXXX)
trap 'rm -rf "$STAGE"; rm -f "$OUT/$NAME.part"' EXIT

WS_EXCLUDES=(--exclude=.cache --exclude=__pycache__ --exclude=node_modules --exclude=lost+found --exclude=.local/lib)

mkdir -p "$STAGE/data/open-webui" "$STAGE/etc"

# 1. SQLite databases via the online backup API: consistent while Open WebUI keeps running. A damaged chat database stops
#    the backup: the older, good copies are worth more than a new broken one, and pitwall-health then says it is too old.
python3 - "$SRC/data/open-webui" "$STAGE/data/open-webui" <<'PY'
import pathlib, sqlite3, sys
src, dst = map(pathlib.Path, sys.argv[1:])
for db in [src / "webui.db", *sorted((src / "vector_db").rglob("*.sqlite3"))]:
    if not db.exists():
        continue
    out = dst / db.relative_to(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    s, d = sqlite3.connect(db), sqlite3.connect(out)
    try:
        s.backup(d)
        said = " ".join(d.execute("PRAGMA integrity_check").fetchone()[0].split())[:200]
    except sqlite3.DatabaseError as e:
        said = str(e)
    d.close(); s.close()
    if said == "ok":
        continue
    if db.name == "webui.db":
        sys.exit(f"backup FAILED: the chat database is damaged: {said}")
    print(f"note: {db.relative_to(src)} is damaged: {said}")       # a search index: it can be made again from the files
PY

# 2. Everything else of Open WebUI (uploads, vector index files), minus caches and the live SQLite files copied above;
#    small state, the stack's config and secrets.
rsync -a --exclude 'cache/' --exclude 'webui.db*' --exclude '*.sqlite3*' \
  "$SRC/data/open-webui/" "$STAGE/data/open-webui/"
for d in image-router search-router; do
  [ -d "$SRC/data/$d" ] && rsync -a "$SRC/data/$d" "$STAGE/data/"
done
cp "$SRC/compose.yaml" "$SRC/.env" "$STAGE/"
cp -a "$SRC/secrets" "$STAGE/secrets"
for d in /etc/pitwall /etc/pitwall-dash; do
  [ -d "$d" ] && cp -a "$d" "$STAGE/etc/"
done
DASH_STATE=/var/lib/private/pitwall-dash
[ -f "$DASH_STATE/engine-days.json" ] && install -D -m 644 "$DASH_STATE/engine-days.json" "$STAGE/state/pitwall-dash/engine-days.json"

# 3. Space check: the archive is at most about the size of what goes in. Make room by dropping the oldest local
#    copies (never the newest); if it still doesn't fit, stop rather than fill the disk (pitwall-health alerts on a
#    stale backup).
mkdir -p "$OUT"
need=$(( $(du -sb "$STAGE" | cut -f1) + $(du -sb "${WS_EXCLUDES[@]}" "$SRC/data/open-terminal" | cut -f1) ))
room() {
  local avail size
  read -r size avail < <(df -B1 --output=size,avail "$OUT" | tail -1)
  echo $(( avail - need - size * MIN_FREE_PCT / 100 ))
}
while [ "$(room)" -lt 0 ] && [ "$(ls -1 "$OUT"/pitwall-*.tar.gz.age 2>/dev/null | wc -l)" -gt 1 ]; do
  oldest=$(ls -1tr "$OUT"/pitwall-*.tar.gz.age | head -1)
  echo "low on space: removing $oldest"
  rm -f "$oldest"
done
if [ "$(room)" -lt 0 ]; then
  echo "backup FAILED: not enough disk space for ~$((need / 1024 / 1024)) MB plus ${MIN_FREE_PCT}% free" >&2
  exit 1
fi

# 4. Pack + encrypt, then publish atomically for the read-only pull account. The Workspace is streamed straight from
#    its volume (no staging copy). tar exit 1 = a file changed while it was read (someone working): fine.
set +e
tar --numeric-owner --warning=no-file-changed --warning=no-file-removed -czf - \
    -C "$STAGE" . \
    -C "$SRC" "${WS_EXCLUDES[@]}" data/open-terminal \
  | age -R "$RECIPIENTS" -o "$OUT/$NAME.part"
rc=("${PIPESTATUS[@]}")
set -e
if [ "${rc[0]}" -gt 1 ] || [ "${rc[1]}" -ne 0 ]; then
  echo "backup FAILED: tar exit ${rc[0]}, age exit ${rc[1]}" >&2
  exit 1
fi
sync "$OUT/$NAME.part"        # really on the disk before it gets its name, so a crash can't leave an empty one
mv "$OUT/$NAME.part" "$OUT/$NAME"
chgrp pitbackup "$OUT/$NAME"
chmod 0640 "$OUT/$NAME"

# 5. Keep the newest $KEEP locally.
ls -1t "$OUT"/pitwall-*.tar.gz.age | tail -n +$((KEEP + 1)) | xargs -r rm -f
echo "backup ok: $NAME ($(du -h "$OUT/$NAME" | cut -f1))"
