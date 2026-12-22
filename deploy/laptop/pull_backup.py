#!/usr/bin/env python3
"""Copy Pitwall's encrypted backups from the server to this Windows laptop, over `ssh pitwall`.

Why: MEDIASERVER's nightly pull (deploy/mediaserver/pull-pitwall-backup.ps1) was the only thing that took backups off
the server, and that machine has been down since 2026-12-20. The two can run side by side: each keeps its own folder.

    python -I deploy/laptop/pull_backup.py                copy what is missing, now
    python -I deploy/laptop/pull_backup.py --to FOLDER    the same, to another folder (remembered from then on)
    python -I deploy/laptop/pull_backup.py --schedule     do it every hour the laptop is awake, without a window
    python -I deploy/laptop/pull_backup.py --unschedule   stop doing that; the copies stay

A download is a .part file until its size and SHA-256 are the server's; one that was cut off goes on where it stopped.
The newest 14 stay, and older ones go only after a run in which nothing was wrong. As soon as the newest is here, the
server gets a stamp saying what was copied and when. Its health check reads that, so the phone hears about it when the
copying stops. Nothing is ever decrypted, and the key isn't needed.

Nothing is installed on the server: ssh hands it this same file, and the part marked "on pitwall" runs there as root.
The log and the chosen folder are kept in C:\\Users\\<you>\\pitwall-backup. Python 3.11 or newer, standard library only.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import logging
import logging.handlers
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

HOST = "pitwall"
BACKUPS = "/srv/pitwall-backups"
STAMP = "/var/lib/pitwall-health/backup-copied.json"
NAME = re.compile(r"pitwall-[0-9]{8}T[0-9]{4}Z\.tar\.gz\.age")   # holds the time (UTC), so sorting by name sorts by age
AGE_HEADER = b"age-encryption.org/v1\n"                          # how every age file starts
KEEP = 14                                                        # copies, the same as MEDIASERVER
SPARE = 2 * 10**9                                                # bytes that must stay free on the disk
CHUNK = 1 << 20
RETRY_AFTER = (30, 120)       # seconds, after a lost connection. A laptop that just woke up has no network for a moment
STATE = pathlib.Path.home() / "pitwall-backup"
TASK = "Pitwall - backup to laptop"

log = logging.getLogger("pull")


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# --- on pitwall, as root ----------------------------------------------------------------------------------------------

def list_backups(*have):
    """Print what is there, newest first. Hashing takes time, so there is a SHA-256 only for what the laptop doesn't
    have (it sends name:size of what it has) and for what is newer than the stamp. "is_age" is False for a file that a
    crash of the server left empty: that has a valid SHA-256 too, but it must not push a good copy out."""
    try:
        with open(STAMP, encoding="utf-8") as f:
            stamped = str(json.load(f)["file"])
    except (OSError, ValueError, LookupError, TypeError):
        stamped = ""                                             # none yet, or damaged: it gets a new one
    files = []
    for name in sorted(filter(NAME.fullmatch, os.listdir(BACKUPS)), reverse=True):
        path = f"{BACKUPS}/{name}"
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            files.append({"name": name, "size": size, "is_age": f.read(len(AGE_HEADER)) == AGE_HEADER})
        if f"{name}:{size}" not in have or name > stamped:
            files[-1]["sha256"] = sha256(path)
    print(json.dumps({"stamped": stamped, "files": files}))


def send(name, start):
    """Write a backup to stdout, from byte `start` on."""
    with open(f"{BACKUPS}/{name}", "rb") as f:
        f.seek(int(start))
        shutil.copyfileobj(f, sys.stdout.buffer, CHUNK)


def stamp(name, digest):
    """Say which copy left the server, and when. pitwall-health reads this file: keep its shape."""
    os.makedirs(os.path.dirname(STAMP), exist_ok=True)
    with open(STAMP + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"at": int(time.time()), "file": name, "sha256": digest, "by": "laptop"}, f)
    os.chmod(STAMP + ".tmp", 0o644)
    os.replace(STAMP + ".tmp", STAMP)


# --- on the laptop ----------------------------------------------------------------------------------------------------

class Problem(Exception):
    """Ends this run, and says why. The next run goes on from there."""


class Dropped(Problem):
    """No connection, or it broke: worth another try in a moment."""


@contextlib.contextmanager
def on_pitwall(*args):
    """Run one of the functions above on pitwall and hand over its output, to be read to the end."""
    ssh = shutil.which("ssh")
    if not ssh:
        raise Problem("there is no ssh command. In Windows: Settings > System > Optional features > OpenSSH Client")
    cmd = [ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15",
           "-o", "ServerAliveCountMax=4", HOST, "sudo", "-n", "python3", "-I", "-", "--on-pitwall", *args]
    with open(__file__, "rb") as me, tempfile.TemporaryFile() as err:
        with subprocess.Popen(cmd, stdin=me, stdout=subprocess.PIPE, stderr=err,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as p:
            try:
                yield p.stdout
            except BaseException:
                p.kill()
                raise
        if p.returncode:
            err.seek(0)
            said = err.read().decode(errors="replace").strip().splitlines() or [f"exit code {p.returncode}"]
            if p.returncode == 255:                              # ssh's own failures; anything else came from pitwall
                raise Dropped(f"the connection to pitwall failed ({said[-1]}). Is Tailscale on?")
            raise Problem(f"pitwall answered: {said[-1]}")


def ask(*args):
    with on_pitwall(*args) as out:
        answer = out.read()
    return answer


def mb(n):
    return f"{n / 1e6:,.0f} MB"


def copies(folder):
    """The backups in the folder, newest first."""
    return sorted((p for p in folder.iterdir() if NAME.fullmatch(p.name)), reverse=True)


def open_folder(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise Problem(f"can't open {folder} ({e.strerror}). If it is in Google Drive: is Drive running?") from e


def fetch(file, path):
    """Download one backup. It gets its real name only when it is exactly what pitwall has."""
    part = path.with_name(path.name + ".part")
    start = part.stat().st_size if part.exists() else 0
    if start > file["size"]:
        part.unlink()
        start = 0
    todo, free = file["size"] - start, shutil.disk_usage(path.parent).free
    if free < todo + SPARE:
        raise Problem(f"not enough room in {path.parent}: {mb(free)} is free, and {path.name} needs {mb(todo)} on top "
                      f"of the {mb(SPARE)} that must stay free")
    log.info("copying %s: %s%s", path.name, mb(todo), " more" if start else "")
    try:
        with on_pitwall("send", path.name, str(start)) as data, open(part, "ab") as out:
            while chunk := data.read1(CHUNK):                    # as it comes in, so that a cut costs nothing
                out.write(chunk)
                if out.tell() > file["size"]:
                    raise Problem(f"pitwall sent more of {path.name} than there is")
            out.flush()
            os.fsync(out.fileno())            # really on the disk before it gets its name, whatever the battery does
    except OSError as e:
        with contextlib.suppress(OSError):
            part.unlink()                     # don't leave the laptop with a full disk
        raise Problem(f"can't write {path.name} to {path.parent}: {e.strerror}") from e
    if part.stat().st_size != file["size"] or sha256(part) != file["sha256"]:
        part.unlink()
        if start:                             # the older half may have been the bad one: once more, all of it
            return fetch(file, path)
        raise Problem(f"{path.name} arrived damaged and was thrown away")
    if path.exists():                         # not the same as pitwall's, and either of the two may be the good one
        path.rename(path.with_name(path.name + ".old"))
        log.info("the %s that was here is not the same; it is kept, with .old behind its name", path.name)
    os.replace(part, path)


def copy_missing(folder):
    """One attempt, newest first: what matters most is safe first if the connection doesn't last."""
    open_folder(folder)
    have = {p.name: p.stat().st_size for p in copies(folder)}
    answer = json.loads(ask("list", *(f"{name}:{size}" for name, size in have.items())))
    files = [f for f in answer["files"] if NAME.fullmatch(f["name"])]        # these become file names here
    for part in folder.glob("pitwall-*.age.part"):
        if part.name.removesuffix(".part") not in {f["name"] for f in files}:
            part.unlink()                                        # the start of one that pitwall no longer has
    good = [f for f in files if f["is_age"]]
    stay = sorted({*have, *(f["name"] for f in good)}, reverse=True)[:KEEP]
    good = [f for f in good if f["name"] in stay]                # no use fetching what is thrown away again below
    copied = 0
    for f in good:
        path = folder / f["name"]
        if have.get(path.name) != f["size"] or ("sha256" in f and sha256(path) != f["sha256"]):
            fetch(f, path)
            copied += 1
        if f is good[0] and path.name > answer["stamped"]:
            ask("stamp", path.name, f["sha256"])
    if damaged := [f"{f['name']} ({f['size']} bytes)" for f in files if not f["is_age"]]:
        raise Problem(f"damaged on pitwall itself, not copied: {', '.join(damaged)}")
    if not good:
        raise Problem(f"pitwall has no backups, or only older ones than the {KEEP} here")
    for old in copies(folder)[KEEP:]:
        old.unlink()
        log.info("removed %s", old.name)
    newest = good[0]["name"]
    made = datetime.datetime.strptime(newest[8:21] + "+0000", "%Y%m%dT%H%M%z")
    log.info("ok: %s, newest %s (%.0f h old), %d in %s", f"{copied} copied" if copied else "nothing new", newest,
             (datetime.datetime.now(datetime.timezone.utc) - made).total_seconds() / 3600, len(copies(folder)), folder)


def run(folder):
    for wait in (*RETRY_AFTER, None):
        try:
            return copy_missing(folder)
        except Dropped as e:
            if wait is None:
                raise
            log.info("%s Trying again in %d s.", e, wait)
            time.sleep(wait)


def documents():
    """The Documents folder as Windows knows it: with OneDrive it is often not the one in the profile."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return pathlib.Path(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
    except (ImportError, OSError):
        return pathlib.Path.home() / "Documents"


def default_folder():
    """In Google Drive if Drive for desktop is here (as a drive, or as a folder in the profile), else in Documents."""
    for drive in [*(f"{letter}:/My Drive" for letter in "DEFGHIJKLMNOPQRSTUVWXYZ"), pathlib.Path.home() / "My Drive"]:
        if os.path.isdir(drive):
            return pathlib.Path(drive) / "Pitwall Backup" / "laptop"     # MEDIASERVER's are in Pitwall Backup itself
    return documents() / "Pitwall Backup"


def choose_folder(to):
    """--to, else the folder from last time, else the default. Remembered, so that a run while Google Drive is closed
    fails and says so, instead of starting all over in Documents."""
    memory = STATE / "folder.txt"
    known = memory.read_text(encoding="utf-8").strip() if memory.exists() else ""
    if known and not to:
        return pathlib.Path(known)
    folder = pathlib.Path(to).absolute() if to else default_folder()
    open_folder(folder)
    memory.write_text(str(folder), encoding="utf-8")
    log.info("the copies go to %s", folder)
    return folder


def lock():
    """A lock that goes when the process goes, or None if another run has it: two would spoil each other's .part."""
    f = open(STATE / "lock", "a")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


# --- Windows' Task Scheduler ------------------------------------------------------------------------------------------

# The same recipe as shakedown/deploy/install-task.ps1, which is in use on MEDIASERVER: as the signed-in user, without
# admin rights and without a stored password. Every hour rather than once a day: whenever the laptop is on, the next try
# is never far away, and a run with nothing to copy takes seconds. A start that was missed because the laptop slept
# follows about ten minutes after it wakes (StartWhenAvailable). Tasks don't run on battery unless told to.
REGISTER = r"""
$action = New-ScheduledTaskAction -Execute '{python}' -Argument '-I pull_backup.py' -WorkingDirectory '{state}'
$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(45) -RepetitionInterval (New-TimeSpan -Hours 1)
$me = New-ScheduledTaskPrincipal -UserId ($env:USERDOMAIN + '\' + $env:USERNAME) `
  -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName '{task}' -Action $action -Trigger $hourly -Principal $me -Settings $settings `
  -Description 'Copies the encrypted Pitwall backups to this laptop (pitwall repo: deploy/laptop/)' -Force | Out-Null
Start-ScheduledTask -TaskName '{task}'
"""


def powershell(script):
    exe = shutil.which("powershell")
    if not exe:
        raise Problem("there is no PowerShell here: the schedule is for the Windows laptop")
    script = "$ErrorActionPreference = 'Stop'\ntry {" + script + "} catch { $_.Exception.Message; exit 1 }"
    r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise Problem(f"Task Scheduler answered: {(r.stdout + r.stderr).strip()}")


def schedule(folder):
    """Register the hourly task and start it once, which also shows that it works without a window."""
    script = STATE / "pull_backup.py"          # its own copy: another branch checked out in the repo must not break it
    if pathlib.Path(__file__).resolve() != script.resolve():
        shutil.copyfile(__file__, script)
    python = pathlib.Path(sys.executable).with_name("pythonw.exe")                                        # no window
    words = {"python": python if python.exists() else sys.executable, "state": STATE, "task": TASK}
    powershell(REGISTER.format(**{k: str(v).replace("'", "''") for k, v in words.items()}))
    log.info('scheduled every hour as "%s", to %s. The first run has started; it writes to %s', TASK, folder,
             STATE / "pull.log")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--to", metavar="FOLDER", help="where the copies go; remembered for next time")
    what = p.add_mutually_exclusive_group()
    what.add_argument("--schedule", action="store_true", help="do it every hour the laptop is awake")
    what.add_argument("--unschedule", action="store_true", help="stop doing that; the copies stay")
    a = p.parse_args()

    STATE.mkdir(exist_ok=True)
    file = logging.handlers.RotatingFileHandler(STATE / "pull.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    file.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M"))
    screen = [logging.StreamHandler(sys.stdout)] if sys.stdout else []         # pythonw has none
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[file, *screen], force=True)
    try:
        if a.unschedule:
            powershell(f"\nUnregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false\n")
            log.info("no longer scheduled; the copies stay where they are")
            return 0
        folder = choose_folder(a.to)
        if a.schedule:
            schedule(folder)
            return 0
        held = lock()
        if held:
            with held:
                run(folder)
        else:
            log.info("another run is still busy: leaving it to that one")
        return 0
    except (Problem, OSError) as e:
        log.error("FAILED: %s", e)
    except KeyboardInterrupt:
        log.info("stopped; the next run goes on from here")
    except Exception:  # noqa: BLE001  (there is no window: without this, a bug would leave no trace)
        log.exception("FAILED")
    return 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--on-pitwall"]:
        {"list": list_backups, "send": send, "stamp": stamp}[sys.argv[2]](*sys.argv[3:])
    else:
        sys.exit(main())
