# Phone alerts

**On 22 December 2026: ready, not installed.** None of this works until you have done "Installing it" below.

One problem sends one alert, and one all-clear when it is over. `pitwall-health` on pitwall decides this; nothing else
should write to your phone.

Why: on 20 December 2026, switching MEDIASERVER off for BIOS work sent 13 notifications. The same morning through these
rules sends two if you do nothing, and none if you say beforehand that you're working on it
(`python3 deploy/pitwall/health/tests/replay_2026_12_20.py`).

## What you get

| When | What reaches the phone |
| --- | --- |
| MEDIASERVER doesn't answer for 12 minutes | "MEDIASERVER is down": loud, once, with everything that went down with it |
| It has answered again for 15 minutes | "MEDIASERVER is back", with how long it was off |
| It is off for less than 12 minutes | Nothing. It is mentioned the next morning |
| 4 short outages within 3 hours | "MEDIASERVER keeps dropping out", once |
| The same thing goes down for the third time within 3 hours | The third alert is the last one. "It's back" follows when it has been fine for an hour |
| Plex, the relay or Shakedown fails while MEDIASERVER is fine | One normal alert after 20 minutes (Plex: after the next hourly check) |
| Something on Pitwall fails (chat, Workspace, disk, firewall, backup, budget) | One alert after about 6 minutes (budget and backup: at once) |
| Small things: a search feed failing, a short outage, a graphics driver error | One silent message at 09:20, only if there is something |

If something else on the same machine is still wrong when the first thing works again, one message says so: "MEDIASERVER is
back, but Plex isn't".

Never more than 8 messages an hour, except loud ones, such as MEDIASERVER or chat going down. A long outage isn't
repeated; it is listed on Mondays.

## Working on a machine

Best is to say so first. Open the dashboard (<https://pitwall.tailbd2723.ts.net:8443>), and under **Alerts** press
**I'm working on it**. That machine is silent until it has been back for an hour, so you can't forget to switch it back
on. If it never went down, the silence ends after a day at most. **Quiet for 3 hours** is a fixed time. From a terminal:

```bash
sudo pitwall-health quiet mediaserver            # until it has been back for an hour
sudo pitwall-health quiet mediaserver 3h BIOS    # for 3 hours
sudo pitwall-health resume mediaserver           # watch it again now
```

If you forget: switching Windows off normally sends no alert, once step 3 below is done. A restart gets 30 minutes.

## Installing it

On the laptop, in Git Bash, in the repo folder, one line at a time. It touches only the alert files and the dashboard: not chat, not the containers.

```bash
tar -czf - deploy/pitwall/health dashboard | ssh pitwall 'rm -rf ~/pitwall-alerts && mkdir ~/pitwall-alerts && tar -xzf - -C ~/pitwall-alerts'
ssh pitwall 'sudo bash ~/pitwall-alerts/deploy/pitwall/health/install.sh --check'    # what differs, changes nothing
ssh pitwall 'sudo bash ~/pitwall-alerts/deploy/pitwall/health/install.sh'
ssh pitwall 'sudo pitwall-health --status; sudo pitwall-health --test'
```

The last line ends with a test message on your phone. What the old scripts had already told you is taken over as known,
so installing it doesn't send the old outage again. To go back: the same `install.sh` with `--undo`.
`--undo` works only if this `install.sh` put the new files there; after `infra/pitwall/bootstrap.sh` did, it says `nothing
to put back`. So run this one first. After an `--undo`, the next `bootstrap.sh` run installs the new alerts again and
retires the old `mediaserver-watch` again.

### Three things only you can do

1. **Someone outside has to watch Pitwall itself** (2 minutes, free). At <https://healthchecks.io>: *Add Check*, name
   `Pitwall`, period 5 minutes, grace 15 minutes, with the ntfy integration you already have. Copy its ping URL, then
   `ssh pitwall`, `sudo nano /etc/pitwall/deadman-url`, paste it, save. If Pitwall or this script ever stops,
   healthchecks.io tells you. Until then the dashboard says that nothing outside is watching.
2. **When MEDIASERVER is back: send its alerts to Pitwall instead of your phone.** On the laptop, in PowerShell:
   ```powershell
   ssh mediaserver "copy docker\alerts-topic.txt pitwall-backup\alerts-topic.phone.txt"
   cmd /c "ssh pitwall sudo cat /etc/pitwall/events-topic > %TEMP%\t.txt"
   scp $env:TEMP\t.txt mediaserver:docker/alerts-topic.txt; del $env:TEMP\t.txt
   ```
   Then at healthchecks.io, remove the ntfy integration from the old `Mediaserver` check (Pitwall measures that itself).
   The old one goes to `pitwall-backup`, because everything in `docker` is saved to GitHub every night, and this address
   is a secret. Undo: `ssh mediaserver "copy /Y pitwall-backup\alerts-topic.phone.txt docker\alerts-topic.txt"`.
3. **Then the shutdown note**, so that switching MEDIASERVER off isn't an outage. In the repo folder:
   ```powershell
   scp deploy/mediaserver/shutdown-note.ps1 deploy/mediaserver/register-shutdown-note.ps1 mediaserver:pitwall-backup/
   ssh mediaserver "powershell -ExecutionPolicy Bypass -File pitwall-backup\register-shutdown-note.ps1 -RemoveOldWatch"
   ```
   `-RemoveOldWatch` removes MEDIASERVER's own watch on Pitwall. Leave it off if you skipped step 1.

Optional: put Plex's address through the relay (`https://<plexHost>/identity`, from MEDIASERVER's `oracle-relay.json`) in
`/etc/pitwall/remote-url`. Pitwall then checks streaming away from home itself, even while MEDIASERVER's scripts are off.

## Changing a number

All of them are at the top of `deploy/pitwall/health/incidents.py`: minutes before an alert (`after`), minutes before the
all-clear (`clear`), and how loud it is. The one worth thinking about is MEDIASERVER's `after=12`. On 18 December you
wanted to know the second it goes down; on 20 December outages of 4 and 9 minutes had to stay silent. 12 minutes follows
the second. For the first, make it 2. Run the tests, then install again.

## How it works

- `pitwall-health` runs every minute: it measures, hands the results to `incidents.py`, and sends what that decides.
- A check knows what it runs on. While MEDIASERVER is down, Plex, the relay and Shakedown are part of that one alert.
- MEDIASERVER's scripts and healthchecks.io publish to a second, private ntfy topic (`/etc/pitwall/events-topic`). Pitwall
  reads it, folds known messages into the incident and passes the rest on ("Download needs you"). ntfy keeps them for
  12 hours, so nothing is lost while pitwall restarts.
- If ntfy can't be reached, an alert waits and is tried again every minute (every 10 minutes if ntfy took it but was slow
  to say so: then you may get it twice). If the problem is over by then, it goes into
  the morning message instead.
- The daily check (`docs/health-agent.md`) sends its message through here, with the small things added to it.
- State: `/var/lib/pitwall-health/alerts.json`. What the dashboard shows: `/run/pitwall-health/view.json`. Log:
  `journalctl -u pitwall-health`.

| File | What |
| --- | --- |
| `deploy/pitwall/health/incidents.py` | The rules: no clock, files or network, so every one is tested |
| `deploy/pitwall/health/pitwall-health.py` | Measuring, sending, the commands above |
| `deploy/pitwall/health/install.sh` | Installs only this (`--check`, `--undo`). `infra/pitwall/bootstrap.sh` includes the same files |
| `dashboard/alerts.py`, `dashboard/static/alerts.js` | The Alerts panel |
| `deploy/mediaserver/shutdown-note.ps1` | Tells Pitwall that MEDIASERVER is being switched off on purpose |
| `deploy/pitwall/health/tests/` | `test_incidents.py` (the rules), `test_end_to_end.py` (the real script against a stand-in server), `test_health_agent.py`, `replay_2026_12_20.py` |
