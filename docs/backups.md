# Pitwall — backups

## What, where, when

| Step | Where | When | Keeps |
| --- | --- | --- | --- |
| Encrypted snapshot of everything needed to rebuild (see below) | pitwall `/srv/pitwall-backups/pitwall-<UTC>.tar.gz.age` | 00:30 SAST (`pitwall-backup.timer`) | 7 |
| Pull into Google Drive | MEDIASERVER `D:\My Drive\Pitwall Backup\` (Google Drive for desktop) | 02:30 SAST (task "Pitwall - pull backup") | 14 |
| Manual pre-upgrade snapshot (unencrypted tar) | pitwall `/srv/pitwall-snapshots/`, laptop `C:\Users\daanj\pitwall-snapshots\` | before upgrades | by hand |

**In the archive** (since 2026-12-18; about 206 MB then):

| Path in the archive | What |
| --- | --- |
| `data/open-webui/` | Open WebUI: SQLite DBs via the online backup API (chats, users, settings, memories), uploads, vector index |
| `data/open-terminal/` | the Workspace: everyone's home folder (Documents, Brands, installed brand fonts), streamed from its 40 GB volume; owners kept as numbers |
| `data/image-router/`, `data/search-router/` | this month's counters (budget tracking) |
| `compose.yaml`, `.env`, `secrets/` | the stack and its secrets |
| `etc/pitwall/`, `etc/pitwall-dash/` | backup public key, ntfy topic, dashboard credentials |
| `state/pitwall-dash/engine-days.json` | the dashboard's Redline history: per-day engine totals (Strata only counts since its last start, so this can't be rebuilt) |

- Left out: model caches (`data/open-webui/cache`, ~1 GB, rebuilt automatically) and caches/installed packages in
  Workspace homes (`.cache`, `__pycache__`, `node_modules`, `.local/lib`).
- **Space guard:** before writing, the backup checks the archive fits with 15% of the disk still free; if not it
  deletes the oldest local copies (never the newest) and otherwise stops with an error instead of filling the disk.
  `pitwall-health` alerts when the newest backup is over 30 h old.
- Encryption: [age](https://age-encryption.org). pitwall holds only the **public** key (`/etc/pitwall/backup-recipient.txt`, also `infra/pitwall/backup-recipient.txt`). The **private** key is in `.secrets/pitwall-backup-age.key` on DAAN_CANVAS and is also in the user's password manager (2026-12-18): without it the backups cannot be opened. Never delete the `.secrets` copy (user).
- Pull access: MEDIASERVER key `C:\Users\MEDIASERVER\.ssh\pitwall-backup` → `pitbackup@pitwall`, forced to `sftp-server -R -d /srv/pitwall-backups` (read-only, that folder only, no shell). A compromised pitwall cannot delete the Google Drive copies; a compromised MEDIASERVER can only read encrypted files.
- Alerts: the pull script calls the media stack's `notify.ps1` (ntfy) on failure or when the newest backup is older than 30 h. Log: `C:\Users\MEDIASERVER\pitwall-backup\pull.log`; pitwall side: `journalctl -u pitwall-backup`.
- Restore tests: 2026-12-17 (database); **2026-12-18 full archive**: decrypted into a temp folder on pitwall (key piped,
  never stored), all 1,190 Workspace files restored, 65 documents/brand files byte-identical, owners kept,
  `PRAGMA integrity_check` = ok, secrets and config present.

## Source files

- `deploy/pitwall/backup/pitwall-backup.sh` → `/usr/local/sbin/pitwall-backup`; `.service` + `.timer` → `/etc/systemd/system/` (installed by `infra/pitwall/bootstrap.sh`)
- `deploy/mediaserver/pull-pitwall-backup.ps1` → `C:\Users\MEDIASERVER\pitwall-backup\`

## Restore

- Whole VM lost: `docs/rebuild.md` (`bootstrap.sh --restore` puts back data and secrets).
- One file or folder on a working pitwall (e.g. a deleted Workspace document):
  ```bash
  cat .secrets/pitwall-backup-age.key | ssh pitwall 'sudo bash -c "mkdir -m 700 /root/r && \
    age -d -i <(cat) /srv/pitwall-backups/<newest>.tar.gz.age | tar --numeric-owner -xzf - -C /root/r data/open-terminal/<home>/Documents/<folder>"'
  ssh pitwall 'sudo cp -a /root/r/data/open-terminal/<home>/Documents/<folder> /srv/pitwall/data/open-terminal/<home>/Documents/ && sudo rm -rf /root/r'
  ```
