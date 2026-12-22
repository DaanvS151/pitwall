# Pitwall — backups

**On 22 December 2026:** pitwall makes its backup every night, but since 20 December no copy leaves the server, because
MEDIASERVER, which fetched them, is down. The laptop can now fetch them as well, once you have done the four steps under
"Set up the laptop" below.

## What, where, when

| Step | Where | When | Keeps |
| --- | --- | --- | --- |
| Encrypted snapshot of everything needed to rebuild (see below) | pitwall `/srv/pitwall-backups/pitwall-<UTC>.tar.gz.age` | 00:30 SAST (`pitwall-backup.timer`) | 7 |
| Copy, fetched by the laptop | DAAN_CANVAS: Google Drive `My Drive\Pitwall Backup\laptop\`, or `Documents\Pitwall Backup\` if it has no Google Drive | every hour that it is awake (task "Pitwall - backup to laptop") | 14 |
| Copy, fetched by MEDIASERVER | `D:\My Drive\Pitwall Backup\` (Google Drive for desktop) | 02:30 SAST (task "Pitwall - pull backup"). **Nothing since 20 December 2026** | 14 |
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
- MEDIASERVER's access: key `C:\Users\MEDIASERVER\.ssh\pitwall-backup` → `pitbackup@pitwall`, forced to `sftp-server -R -d /srv/pitwall-backups` (read-only, that folder only, no shell). A compromised pitwall cannot delete the Google Drive copies; a compromised MEDIASERVER can only read encrypted files.
- The laptop's access: your own `ssh pitwall`, no new key or account. Pitwall can't reach the laptop's copies either.
- Alerts: MEDIASERVER's pull script calls the media stack's `notify.ps1` (ntfy) on failure or when the newest backup is older than 30 h. Log: `C:\Users\MEDIASERVER\pitwall-backup\pull.log`; pitwall side: `journalctl -u pitwall-backup`.
  That alarm runs on MEDIASERVER itself, so it stayed silent when the machine went down. Therefore `pitwall-health` on
  the server looks as well (built 2026-12-22): no copy by either route for three days, and your phone hears about it.
  This works once the phone alerts are installed (`docs/alerts.md`); until then only the log on the laptop tells you.
- A damaged chat database stops the backup, so that it can't push out the older, good copies (since 2026-12-22; before
  that the check ran, but nobody read its answer). `journalctl -u pitwall-backup` then says `the chat database is
  damaged`, and the phone hears after 30 hours that there is no new backup.
- Restore tests: 2026-12-17 (database); **2026-12-18 full archive**: decrypted into a temp folder on pitwall (key piped,
  never stored), all 1,190 Workspace files restored, 65 documents/brand files byte-identical, owners kept,
  `PRAGMA integrity_check` = ok, secrets and config present.

## Copies off the server

A backup that is only on pitwall is gone when pitwall is. Two machines can fetch it, and both may do so: each has its
own folder and leaves the other's alone. If MEDIASERVER comes back as it was, its task simply goes on.

### Set up the laptop

Once, on DAAN_CANVAS, with Tailscale on and Google Drive running if you use it. In PowerShell, not Git Bash: the
schedule uses Windows' own `ssh`, and this way you try out the same one.

1. Does the connection work? This must answer at once, without a question:
   ```powershell
   ssh pitwall hostname
   ```
   If it doesn't know `ssh`: *Settings > System > Optional features*, add *OpenSSH Client*.
2. Fetch the backups. The first time that is up to seven files of about 200 MB, later one a night.
   ```powershell
   cd $HOME\pitwall
   python -I deploy/laptop/pull_backup.py
   ```
   The first line says which folder it chose, and the last line must start with `ok:`. For another folder add
   `--to "D:\Some folder"`; it remembers that.
3. Let it run by itself, every hour that the laptop is awake and you are signed in:
   ```powershell
   python -I deploy/laptop/pull_backup.py --schedule
   ```
4. A minute later, check that it also works without a window. The last line must be from just now and say `ok:`.
   ```powershell
   Get-Content $HOME\pitwall-backup\pull.log -Tail 2
   ```

To undo it: `python -I deploy/laptop/pull_backup.py --unschedule`. The copies stay where they are.

### Did a copy leave the server?

- **On the phone:** Google Drive app, with the account that the laptop's Drive uses: *My Drive > Pitwall Backup >
  laptop*. The names say when each backup was made, in UTC: `pitwall-20261221T2232Z` is 21 December 22:32, so
  22 December 00:32 here.
- **On the laptop:** the last line of the log (step 4). `FAILED:` says what is wrong. It tries again every hour, so
  often you only have to switch on Tailscale or Google Drive.
- **On the server:** what the laptop fetched last, and when. It leaves this note only when size and SHA-256 are right.
  ```bash
  ssh pitwall "sudo date -r /var/lib/pitwall-health/backup-copied.json; sudo cat /var/lib/pitwall-health/backup-copied.json"
  ```

The note and the log say that the laptop has the file, not that Google has finished uploading it: the phone shows that.

### Good to know

- **Space:** 14 copies are about 3 GB. Google Drive also keeps deleted files in its Bin for 30 days and counts them, so
  one route ends up at about 9 GB there. Too much? Use a folder outside Google Drive (`--to`).
- After more than a week asleep, the laptop fetches the seven backups that pitwall still has.
- Old copies are removed only after a run in which nothing was wrong.
- A name ending in `.part` is an unfinished download; the next run goes on with it. One ending in `.old` is a copy that
  was no longer the same as pitwall's. Delete it when the new one is fine.

## Source files

- `deploy/pitwall/backup/pitwall-backup.sh` → `/usr/local/sbin/pitwall-backup`; `.service` + `.timer` → `/etc/systemd/system/` (installed by `infra/pitwall/bootstrap.sh`)
- `deploy/mediaserver/pull-pitwall-backup.ps1` → `C:\Users\MEDIASERVER\pitwall-backup\`
- `deploy/laptop/pull_backup.py` → `C:\Users\daanj\pitwall-backup\`, where the log is too. `--schedule` copies it
  there, so do that again after changing the script, and also after installing another Python version. Tests:
  `python3 deploy/laptop/tests/test_pull_backup.py`

## Restore

- Whole VM lost: `docs/rebuild.md` (`bootstrap.sh --restore` puts back data and secrets).
- One file or folder on a working pitwall (e.g. a deleted Workspace document). In Git Bash, in the repo's folder, one
  command at a time. `ssh pitwall 'sudo ls -t /srv/pitwall-backups'` lists the backups, newest first.
  ```bash
  cat .secrets/pitwall-backup-age.key | ssh pitwall 'sudo bash -c "rm -rf /root/r && mkdir -m 700 /root/r && \
    age -d -i <(cat) /srv/pitwall-backups/<newest>.tar.gz.age | tar --numeric-owner -xzf - -C /root/r data/open-terminal/<home>/Documents/<folder>"'
  ssh pitwall 'sudo cp -a --update=none /root/r/data/open-terminal/<home>/Documents/<folder> /srv/pitwall/data/open-terminal/<home>/Documents/'
  ssh pitwall 'sudo rm -rf /root/r'
  ```
  Files that still exist are left alone. To get the old version of one of those, copy it from `/root/r` under another
  name before the last command.
