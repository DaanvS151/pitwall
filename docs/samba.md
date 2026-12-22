# The Workspace as a drive on the laptop

The folder `Documents/pitwall` of your Workspace becomes drive **Z:** in File Explorer, to open, save and copy files
in both directions. Samba on pitwall provides it, only over Tailscale and only to DAAN_CANVAS: your phones and the
internet can't reach it.

Built and tested on a stand-in for pitwall on 22 December 2026, with Samba's own client in the laptop's place.
**Nothing here has been tried on Windows yet**; the lines where that matters say so.

## What you need first

- DAAN_CANVAS with Tailscale on, and the newest repo in `C:\Users\daanj\pitwall`.
- An ordinary PowerShell window, **not "Run as administrator"**: you use the same window for the drive later.
- This must answer `pitwall`, at once and without a question:
  ```powershell
  ssh pitwall hostname
  ```

## Install

It touches neither the chat nor any container. If something fails halfway, run the same command again.

1. Go to the repo and copy the four files to pitwall:
   ```powershell
   cd $HOME\pitwall
   ssh pitwall mkdir -p pitwall/deploy/pitwall
   scp -r deploy/pitwall/samba pitwall:pitwall/deploy/pitwall/
   ```
   If you have just copied the whole repo (`docs/deployment.md`, "Redeploy / update", step 1), skip this. That command
   is for Git Bash; in PowerShell it can damage the files on the way.
2. See what it would do. This changes nothing:
   ```powershell
   ssh pitwall sudo bash pitwall/deploy/pitwall/samba/install.sh --check
   ```
   The first time it must say `folder, owner, addresses: as expected`, then `DRIFT` lines about what isn't there yet,
   and at the end `8 difference(s).` A `DRIFT` directly under "what the drive relies on" is a real problem: it says
   what is wrong, and the next step stops there without changing anything.
3. Install:
   ```powershell
   ssh pitwall sudo bash pitwall/deploy/pitwall/samba/install.sh
   ```
   It worked if the end says `done: 6 change(s). The drive works`.
4. Check again. Now it must end with `NO DRIFT: the drive is installed and works.`
   ```powershell
   ssh pitwall sudo bash pitwall/deploy/pitwall/samba/install.sh --check
   ```
5. Show the user name (`pitshare`) and the password, which you need once, below:
   ```powershell
   ssh pitwall sudo bash pitwall/deploy/pitwall/samba/install.sh --show-password
   ```

## The drive on the laptop

One of these two, not both. The steps come from what others write about Windows; they were not tried here.

**File Explorer**

1. *This PC* > the three dots > *Map network drive*.
2. Drive `Z:`, folder `\\pitwall.tailbd2723.ts.net\pitwall`.
3. Tick *Reconnect at sign-in* and *Connect using different credentials*, then *Finish*.
4. User name `pitshare`, the password from step 5, tick *Remember my credentials*.

**PowerShell**, one line. It asks for the password, stores it and maps the drive:

```powershell
cmdkey /add:pitwall.tailbd2723.ts.net /user:pitshare /pass; net use Z: \\pitwall.tailbd2723.ts.net\pitwall /persistent:yes
```

Not from an administrator window: Windows keeps the drives of the two kinds of window apart, so File Explorer would
not show it.

**Quick Access:** right-click `Z:` under *This PC* > *Pin to Quick access*. If Windows doesn't offer that for a whole
drive, pin a folder in it.

## Does it all work?

- [ ] `pitwall_todo.md` is on `Z:` and opens.
- [ ] Make a text file on `Z:` and save it. Ask Pitwall in the chat to read `Documents/pitwall/<name>` and add a line.
      Open it again on the laptop: the line is there.
- [ ] Ask Pitwall to make a file in `Documents/pitwall`. It appears on `Z:` (F5 if it doesn't by itself).
- [ ] Copy something of a few hundred MB to `Z:` and back. Speed depends on your line; 700 MB arrived undamaged both
      ways on the stand-in.
- [ ] Word or Excel: open a document from `Z:`, change it, save it.
- [ ] Switch Tailscale off and on; let the laptop sleep and wake; restart it. After each, `Z:` opens again.
- [ ] Without a password there is nothing to see. This says `Anonymous login successful`, which is harmless, and then
      it must say `NT_STATUS_ACCESS_DENIED`:
  ```powershell
  ssh pitwall smbclient -N -L 127.0.0.1
  ```
- [ ] Samba listens only inside. This must show `127.0.0.1:445` and `100.85.104.125:445`, perhaps `[::1]:445`, and no
      other address:
  ```powershell
  ssh pitwall sudo ss -Hltn sport = :445
  ```
- [ ] Port 445 is closed from outside. This asks pitwall for its public address and knocks there, so not through
      Tailscale. It must say `TcpTestSucceeded : False`:
  ```powershell
  Test-NetConnection (ssh pitwall curl -s https://checkip.amazonaws.com) -Port 445
  ```
  Many internet providers block 445 themselves, so this `False` alone proves little. Together with the line above it
  does: Samba isn't on the address where the internet comes in, and Oracle's firewall doesn't let 445 through either.

## When something is off

What Windows shows in these cases was not tried here. The server's side was.

| When | What happens |
| --- | --- |
| Tailscale is off on the laptop | `Z:` stays in the list but doesn't open, and File Explorer may hang on it for a while. Switch Tailscale on and open `Z:` again |
| After sleep | the same, until Tailscale is connected again |
| After restarting the laptop | Windows may say it could not reconnect all network drives, because Tailscale came later. Open `Z:` once |
| pitwall restarts | the drive comes back by itself. If Tailscale isn't up there yet, it tries again every 30 seconds. If the Workspace's volume didn't mount, it stays off: once the Workspace works again, do step 3 of "Install" |
| It still doesn't open | step 4 of "Install" says what is wrong. The log: `ssh pitwall sudo journalctl -u smbd -n 30` |

## Good to know

- **Not all of Pitwall's files are on it.** You asked to start with `Documents/pitwall` only, but Pitwall saves most
  files in `Documents/<topic>/`. See "Share all of Documents" below.
- **Deleting on `Z:` is final.** It skips the Recycle Bin. A file that was there last night is still in the nightly
  backup (`docs/backups.md`, "Restore"); a newer one is gone.
- **The chat can overwrite a file that you have open in Word**, and Word can overwrite what the chat wrote: the last
  one to save wins. Close a document before you let Pitwall work on it.
- **If the laptop falls asleep with a file open**, the chat waits 35 seconds the first time it reads or changes that
  file.
- **If the laptop gets another Tailscale address** (after adding it to Tailscale again), the drive stays shut. The
  address, now 100.97.171.119, is in two files in `deploy/pitwall/samba/`: `smb.conf` (`hosts allow`) and
  `smbd.service.conf` (`IPAddressAllow`). Change both and repeat steps 1 to 4 of "Install".
- **If Word opens everything in Protected View**, or Windows warns at every file, it takes the dots in the name for the
  internet. *Internet Options* > *Security* > *Local intranet* > *Sites* > *Advanced*: add
  `file://pitwall.tailbd2723.ts.net`. Not tried here.

## Share all of Documents

1. In the repo, in `deploy/pitwall/samba/smb.conf`, take `/pitwall` off the end of the `path` line, near the bottom:
   ```
   path = /srv/pitwall/data/open-terminal/u6bf3a108/Documents
   ```
   Change it in the repo and not on pitwall, or the next update puts the old folder back.
2. Repeat steps 1 to 4 of "Install". The check before it now says `1 difference(s).`, installing says
   `done: 2 change(s).` and the check after it `NO DRIFT`.

The drive, the password and the address stay the same. What was directly on `Z:` is now in `Z:\pitwall`, so shortcuts
to those files must be made again. To go back, put `/pitwall` back and do the same.

## The tailnet policy (optional)

`infra/tailscale/policy.hujson` has three new tests: the laptop may reach port 445 on pitwall, MEDIASERVER and the
relay may not. The rules themselves are the same, so the drive works without it. To use them, paste the file into the
Tailscale admin console under *Access controls* and save; Tailscale runs the tests then.

## Undo

The files stay in the Workspace; only the drive goes.

```powershell
net use Z: /delete
cmdkey /delete:pitwall.tailbd2723.ts.net
ssh pitwall sudo bash pitwall/deploy/pitwall/samba/install.sh --remove
```

The last one must end with `Samba is off the server.` Installing again later makes a new password.

## Source files

`deploy/pitwall/samba/`: `install.sh`, `smb.conf` (which folder, which laptop), `smbd.service.conf` (what Samba can
reach on the server: only your own home in the Workspace) and `passwd` (its login). Once the drive is installed,
`infra/pitwall/bootstrap.sh` checks and repairs it too. The password is in `/etc/pitwall/samba-password` on pitwall
and in the nightly backup, so a rebuilt server keeps it.
