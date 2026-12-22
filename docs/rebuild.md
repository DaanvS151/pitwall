# Pitwall — rebuild from nothing

What to do if the pitwall VM is lost (reclaimed, broken, deleted). Everything is in this repo plus the nightly
backup; nothing else is needed. Expected time: about an hour, most of it waiting.

**You need:** DAAN_CANVAS with this repo; the backup private key (`.secrets/pitwall-backup-age.key`, also in the
password manager); the newest backup; logins for Oracle Cloud and Tailscale.

**The newest backup** is the file with the latest date in its name, in one of these places:

- Google Drive `My Drive\Pitwall Backup\laptop\`: fetched by the laptop, if you have set that up (`docs/backups.md`).
  Without Google Drive on the laptop: `Documents\Pitwall Backup\` there. `Get-Content $HOME\pitwall-backup\folder.txt`
  in PowerShell on the laptop says which folder it is.
- Google Drive `My Drive\Pitwall Backup\`: fetched by MEDIASERVER. Nothing newer than 20 December 2026 until that
  machine is back.

| Layer | Defined in | Drift check |
| --- | --- | --- |
| Oracle: VM, subnet + security list, dashboard identity, $1 budget alert | `infra/oracle/` (`pitwall.env` holds every ID) | `bash infra/oracle/verify-oracle.sh` (after an Oracle login; never run yet) |
| Host: packages, accounts, services, timers, firewall, Workspace volume, Tailscale Serve, dashboard | `infra/pitwall/bootstrap.sh` + `deploy/pitwall/`, `dashboard/` | `sudo bash infra/pitwall/bootstrap.sh --check` on pitwall |
| Data + secrets: chats, users, settings, Workspace files and brand kits, keys | nightly backup (`docs/backups.md`) | restore-tested 2026-12-18 |
| Open WebUI settings (connections, models, tools, prompts, images) | inside the backup's database; `scripts/owui_config.py` re-applies them | `python -I scripts/owui_config.py --dry-run` |

## Steps

1. **Oracle login** (DAAN_CANVAS): `oci session authenticate --profile pitwall` (browser).
2. **Tailscale:** in the admin console remove the dead `pitwall` machine (so the new one gets the same name and
   address `pitwall.tailbd2723.ts.net`), then create a **one-off auth key** (single use, 1 hour, not ephemeral).
   Add `tailscale up --authkey=<key> --hostname=pitwall` as a last `runcmd` line in a *copy* of
   `infra/oracle/cloud-init.yaml` (don't commit it; the key is single-use and expires anyway).
   Alternative without a key: temporarily allow TCP 22 from your own IP in `pitwall-seclist`, SSH in, run
   `sudo tailscale up --hostname=pitwall`, then remove the rule again.
   Then in the admin console, the new `pitwall`: *Edit machine IPv4…* → 100.85.104.125 (the tailnet policy names it
   by address: MEDIASERVER's watch and backup pull use it) and *Convert to tagged machine…* → `tag:pitwall`.
3. **Launch the VM:** `bash infra/oracle/launch-pitwall.sh` (retries "out of host capacity" every minute, up to an
   hour; A1 capacity in Johannesburg can be scarce). Note the new instance OCID.
4. **Dashboard identity:** `bash infra/oracle/identity-and-budget.sh <new instance OCID>` (re-points the dynamic group;
   recreates the policy/budget only if they're gone).
5. **Tailscale:** nothing more. The tag from step 2 stops key expiry, and Isanne's phone is a tailnet device of its
   own (no machine share).
6. **SSH host key changed:** on DAAN_CANVAS `ssh-keygen -R pitwall` (and the tailnet name); on MEDIASERVER remove the
   old `pitwall.tailbd2723.ts.net` line from `C:\Users\MEDIASERVER\.ssh\known_hosts`, then accept the new key once
   (`sftp -i C:\Users\MEDIASERVER\.ssh\pitwall-backup pitbackup@pitwall.tailbd2723.ts.net`, `bye`).
7. **Repo + backup onto the VM** (in Git Bash, in the repo's folder):
   ```bash
   tar -czf - infra deploy/pitwall dashboard | ssh pitwall 'mkdir -p ~/pitwall && tar -xzf - -C ~/pitwall && sed -i "s/\r$//" ~/pitwall/infra/*/*.sh ~/pitwall/deploy/pitwall/*/*.sh'
   ssh pitwall 'sudo apt-get update -q && sudo apt-get install -y -q age'
   scp "/g/My Drive/Pitwall Backup/laptop/<newest>.tar.gz.age" pitwall:/tmp/
   cat .secrets/pitwall-backup-age.key | ssh pitwall \
     'sudo bash -c "rm -rf /root/restore && mkdir -m 700 /root/restore && age -d -i <(cat) /tmp/<newest>.tar.gz.age | tar --numeric-owner -xzf - -C /root/restore"'
   ```
   (one command at a time; the second installs `age`, which a new VM doesn't have; the private key goes through a pipe
   and is never written to the VM's disk. In Git Bash the drive `G:\` is `/g/`. Is Google Drive another letter there, or
   is the laptop's copy in Documents? Then it is that letter, or `/c/Users/daanj/Documents/Pitwall Backup/`.)
8. **Install + restore:** `ssh pitwall 'sudo bash ~/pitwall/infra/pitwall/bootstrap.sh --restore /root/restore'`.
   It installs packages, the backup account, stack files, secrets, the 40 GB Workspace volume, data, host services
   (backup; phone alerts; the daily health agent and its venv;
   Workspace firewall; dashboard; automatic security updates with the 02:00 UTC reboot window), Tailscale Serve (443 → Open WebUI, 8443 → dashboard),
   the laptop's drive if there was one (`docs/samba.md`; its password is in the backup), then builds and starts the containers.
   - Cut off, or a build that failed: run the same command again. It puts the backup's data back once more, so do this
     before anyone chats.
   - `REFUSED`: this repo has an older Open WebUI than the backup, and an older one can't open the backup's database.
     Nothing was changed. Get the newest repo and repeat the first command of step 7.
   - `STOPPED`: a part of the backup couldn't be put back; the line above it says which. The chat was not started. Put
     that right (if the backup wasn't unpacked completely: step 7 again) and run the same command again.
   - `BUSY`: an earlier run is still working. Wait a few minutes and try again.
9. **Check:**
   - `sudo bash ~/pitwall/infra/pitwall/bootstrap.sh --check` → `NO DRIFT`
   - `sudo pitwall-health --status` → all ok; `sudo pitwall-health --test` → a phone notification
   - `bash infra/oracle/verify-oracle.sh` → `NO DRIFT` (never run yet; needs the Oracle login)
   - `python -I scripts/owui_config.py --dry-run` → nothing to change; open <https://pitwall.tailbd2723.ts.net> and chat
     with each engine (Redline if WORKSTATION is on; one short Scramble question); open a Workspace file from an old chat.
10. **Clean up:** `ssh pitwall 'sudo rm -rf /root/restore /tmp/*.tar.gz.age'`.

## Not covered here

- The shared VCN `vcn-20261207-2016` (also used by plex-relay, owned by the media stack). If the whole network were
  gone, recreate the VCN, internet gateway and route table first, then `pitwall-subnet` with a security list built
  from `infra/oracle/seclist-ingress.json` / `seclist-egress.json`, and update `SUBNET` in `pitwall.env`.
- WORKSTATION and MEDIASERVER (their own repos/docs). WORKSTATION's engine settings: `docs/workstation-engine.md`.
