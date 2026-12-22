"""Tests for pull_backup.py, with a stand-in for ssh (fake_ssh.py). No network, no server, under half a minute.

    python3 deploy/laptop/tests/test_pull_backup.py

They run on Windows too (`python` there). Nothing outside a temporary folder is touched, Task Scheduler included.
"""
import contextlib
import errno
import hashlib
import importlib.util
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TESTS = pathlib.Path(__file__).resolve().parent
SCRIPT = TESTS.parent / "pull_backup.py"
AGE = b"age-encryption.org/v1\n"


def name(day):
    return f"pitwall-202612{day:02}T2230Z.tar.gz.age"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def command(folder, called, script):
    """Put a command on the PATH that runs a Python script."""
    if os.name == "nt":
        (folder / f"{called}.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        (folder / called).write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        (folder / called).chmod(0o755)


class PullBackup(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pitwall, self.folder, self.home = self.tmp / "pitwall", self.tmp / "copies", self.tmp / "home"
        for d in (self.pitwall / "backups", self.pitwall / "health", self.folder, self.home, self.tmp / "bin"):
            d.mkdir(parents=True)
        self.plan()
        command(self.tmp / "bin", "ssh", TESTS / "fake_ssh.py")
        p = mock.patch.dict(os.environ, {
            "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_PITWALL": str(self.pitwall),
            "HOME": str(self.home), "USERPROFILE": str(self.home), "USERDOMAIN": "LAPTOP", "USERNAME": "some & one"})
        p.start()
        self.addCleanup(p.stop)
        self.assertEqual(pathlib.Path(shutil.which("ssh")).parent, self.tmp / "bin")         # never the real one
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.tmp)
        spec = importlib.util.spec_from_file_location("pull_backup", SCRIPT)
        self.pull = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.pull)
        self.pull.RETRY_AFTER, self.pull.SPARE = (0, 0), 0
        self.addCleanup(lambda: self.pull.logging.basicConfig(handlers=[], force=True))      # close the log

    # -- helpers

    def plan(self, **faults):
        (self.pitwall / "plan.json").write_text(json.dumps(faults))

    def backup(self, day, size=300_000, start=AGE, where=None):
        data = (start + random.Random(day).randbytes(size))[:size]
        ((where or self.pitwall / "backups") / name(day)).write_bytes(data)
        return data

    def run_it(self, *args):
        """Run main() and return its exit code. What it said is in self.said, the calls to pitwall in self.calls."""
        calls, log = self.pitwall / "calls.txt", self.home / "pitwall-backup" / "pull.log"
        calls.write_text("")
        before = log.stat().st_size if log.exists() else 0
        with mock.patch.object(sys, "argv", ["pull_backup.py", *map(str, args)]), open(os.devnull, "w") as null, \
                contextlib.redirect_stdout(null):
            code = self.pull.main()
        self.said = log.read_bytes()[before:].decode()
        self.calls = [c.split()[0] for c in calls.read_text().splitlines()]
        return code

    def pull_now(self):
        return self.run_it("--to", self.folder)

    def there(self):
        return sorted(p.name for p in self.folder.iterdir())

    def digests(self):
        """What is in the folder. Hashes, because unittest takes minutes to show how two large files differ."""
        return {p.name: digest(p.read_bytes()) for p in self.folder.iterdir()}

    def google_drive(self, drive=None):
        """Let the script find `drive`, or none at all: never a real Google Drive that this machine may have."""
        real = os.path.isdir
        return mock.patch.object(os.path, "isdir", lambda p: real(p) and (
            os.path.basename(p) != "My Drive" or pathlib.Path(p) == drive))

    def stamp(self):
        try:
            return json.loads((self.pitwall / "health" / "backup-copied.json").read_text())
        except FileNotFoundError:
            return None

    # -- what should happen

    def test_first_run_copies_everything_and_leaves_the_stamp(self):
        made = {name(d): digest(self.backup(d)) for d in range(14, 21)}
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.digests(), made)
        stamp = self.stamp()
        self.assertEqual(list(stamp), ["at", "file", "sha256", "by"])
        self.assertEqual((stamp["file"], stamp["sha256"], stamp["by"]), (name(20), made[name(20)], "laptop"))
        self.assertIs(type(stamp["at"]), int)
        self.assertLess(abs(time.time() - stamp["at"]), 60)
        self.assertEqual(self.calls[:3], ["list", "send", "stamp"])         # the newest first, and known to be safe
        self.assertEqual([p.name for p in (self.pitwall / "health").iterdir()], ["backup-copied.json"])

    def test_nothing_new(self):
        self.backup(19), self.backup(20)
        self.pull_now()
        old = self.stamp() | {"at": 1}                                      # so that a new stamp would show
        (self.pitwall / "health" / "backup-copied.json").write_text(json.dumps(old))
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.calls, ["list"])
        self.assertEqual(self.stamp(), old)
        self.assertIn("nothing new", self.said)

    def test_days_asleep(self):
        self.backup(14, where=self.folder), self.backup(15, where=self.folder)
        for d in range(15, 21):
            self.backup(d)
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.there(), [name(d) for d in range(14, 21)])
        self.assertEqual(self.calls.count("send"), 5)

    def test_only_the_newest_14_stay(self):
        for d in range(1, 21):
            self.backup(d, where=self.folder)
        (self.folder / "holiday.jpg").write_bytes(b"not ours")
        self.backup(20), self.backup(21)
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.there(), ["holiday.jpg"] + [name(d) for d in range(8, 22)])

    def test_more_on_pitwall_than_stay_here(self):
        for d in range(1, 21):
            self.backup(d, size=3000)
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.there(), [name(d) for d in range(7, 21)])
        self.assertEqual(self.calls.count("send"), 14)                      # not 20, to throw 6 away again
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.calls, ["list"])

    # -- what can go wrong

    def test_cut_off_halfway_goes_on_from_there(self):
        data = self.backup(20)
        self.plan(send=["cut"])
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.digests()[name(20)], digest(data))
        self.assertEqual(self.calls, ["list", "send", "list", "send", "stamp"])
        self.assertIn("0 MB more", self.said)

    def test_cut_off_every_time_keeps_what_there_is(self):
        for d in range(1, 21):
            self.backup(d, where=self.folder)
        self.backup(20), self.backup(21)
        self.plan(send=["cut"] * 9)
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.there(), [name(d) for d in range(1, 21)] + [name(21) + ".part"])
        self.assertIsNone(self.stamp())
        self.assertIn("FAILED: the connection to pitwall failed (client_loop", self.said)
        self.plan()                                                         # and an hour later:
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.there(), [name(d) for d in range(8, 22)])
        self.assertEqual(self.stamp()["file"], name(21))

    def test_wrong_hash_is_thrown_away(self):
        for d in range(1, 21):
            self.backup(d, where=self.folder)
        self.backup(20), self.backup(21)
        self.plan(send=["damage"])
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.there(), [name(d) for d in range(1, 21)])     # nothing lost, nothing half
        self.assertIsNone(self.stamp())
        self.assertEqual(self.calls, ["list", "send"])                      # and not downloaded over and over
        self.assertIn("arrived damaged", self.said)

    def test_unreachable(self):
        self.backup(19, where=self.folder), self.backup(20)
        self.plan(list=["down"] * 9)
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.calls, ["list"] * 3)
        self.assertEqual(self.there(), [name(19)])
        self.assertIn("Is Tailscale on?", self.said)

    def test_no_room(self):
        self.backup(19, where=self.folder), self.backup(20)
        with mock.patch.object(self.pull.shutil, "disk_usage", return_value=mock.Mock(free=10**9)):
            self.pull.SPARE = 2 * 10**9
            self.assertEqual(self.pull_now(), 1)
        self.assertEqual((self.calls, self.there()), (["list"], [name(19)]))
        self.assertIn("not enough room", self.said)

    def test_disk_fills_up_on_the_way(self):
        for d in range(1, 21):
            self.backup(d, where=self.folder)
        self.backup(20), self.backup(21)

        class Disk:
            """A file on a disk with room for 200,000 bytes."""
            def __init__(self, path, mode):
                self.f = open(path, mode)

            def __getattr__(self, what):
                return getattr(self.f, what)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.f.close()

            def write(self, data):
                if self.f.tell() + len(data) > 200_000:
                    raise OSError(errno.ENOSPC, "No space left on device")
                self.f.write(data)

        def opened(path, mode="r", **kw):
            return Disk(path, mode) if str(path).endswith(".part") and mode == "ab" else open(path, mode, **kw)

        self.pull.CHUNK = 65536
        with mock.patch.object(self.pull, "open", opened, create=True):
            self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.there(), [name(d) for d in range(1, 21)])     # the half file is gone, the copies are not
        self.assertIsNone(self.stamp())
        self.assertIn("No space left on device", self.said)

    def test_killed_halfway_then_run_again(self):
        data = self.backup(20)
        self.plan(send=["stall"])
        p = subprocess.Popen([sys.executable, "-I", str(SCRIPT), "--to", str(self.folder)], stdout=subprocess.DEVNULL)
        try:
            part, give_up = self.folder / (name(20) + ".part"), time.time() + 15
            while not (part.exists() and part.stat().st_size and (self.pitwall / "stalled").exists()):
                self.assertLess(time.time(), give_up)
                time.sleep(0.05)
            self.assertEqual((self.run_it("--to", self.folder), self.calls), (0, []))       # leaves it to that one
            self.assertIn("another run is still busy", self.said)
        finally:
            p.kill()
            p.wait()
            with contextlib.suppress(OSError):
                os.kill(int((self.pitwall / "stalled").read_text()), 9)
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.digests()[name(20)], digest(data))
        self.assertEqual(self.stamp()["file"], name(20))

    def test_a_damaged_half_from_an_earlier_run(self):
        data = self.backup(20)
        (self.folder / (name(20) + ".part")).write_bytes(bytes(1000))       # zeroes: a power cut
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.digests()[name(20)], digest(data))
        self.assertEqual(self.calls, ["list", "send", "send", "stamp"])

    def test_half_files_that_are_no_longer_needed_go(self):
        self.backup(20)
        (self.folder / (name(3) + ".part")).write_bytes(b"pitwall no longer has this one")
        (self.folder / (name(20) + ".part")).write_bytes(bytes(400_000))    # longer than the real thing
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.there(), [name(20)])

    def test_stamp_that_was_missed_last_time(self):
        self.backup(20), self.backup(20, where=self.folder)
        self.plan(stamp=["down"] * 9)
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.there(), [name(20)])
        self.plan()
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.calls, ["list", "stamp"])
        self.assertEqual(self.stamp()["file"], name(20))

    def test_a_copy_that_is_not_the_same_as_pitwalls_is_kept_beside_it(self):
        """Either of the two may be the good one: a laptop can lose power, a server can crash."""
        theirs = {name(d): digest(self.backup(d)) for d in (18, 19, 20)}
        (self.folder / name(18)).write_bytes(b"another size")
        (self.folder / name(20)).write_bytes(bytes(300_000))
        ours = {f"{n}.old": d for n, d in self.digests().items()}
        self.assertEqual(self.pull_now(), 0)
        self.assertEqual(self.digests(), theirs | ours)
        self.assertIn("3 in", self.said)                                    # copies, that is

    def test_an_empty_backup_on_pitwall_pushes_nothing_out(self):
        for d in range(1, 21):
            self.backup(d, where=self.folder)
        self.backup(20), self.backup(21, size=0)
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.there(), [name(d) for d in range(1, 21)])
        self.assertEqual(self.stamp()["file"], name(20))                    # the newest good one
        self.assertIn(f"damaged on pitwall itself, not copied: {name(21)} (0 bytes)", self.said)

    def test_no_backups_on_pitwall(self):
        self.backup(20, where=self.folder)
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual(self.there(), [name(20)])

    def test_names_that_are_not_backups_are_ignored(self):
        self.plan(list=["lie"])
        self.assertEqual(self.pull_now(), 1)
        self.assertEqual((self.calls, self.there()), (["list"], []))

    # -- where the copies go

    def test_google_drive_beside_mediaservers_copies(self):
        """The laptop has a folder of its own there: it leaves MEDIASERVER's copies, one folder up, alone."""
        drive = self.home / "My Drive" if os.name == "nt" else pathlib.Path("G:/My Drive")      # G: is just a name here
        theirs = drive / "Pitwall Backup"
        theirs.mkdir(parents=True)
        for d in range(1, 21):
            self.backup(d, where=theirs)
        self.backup(21)
        with self.google_drive(drive):
            self.assertEqual(self.run_it(), 0)
        self.assertEqual(sorted(p.name for p in theirs.iterdir()), ["laptop"] + [name(d) for d in range(1, 21)])
        self.assertEqual([p.name for p in (theirs / "laptop").iterdir()], [name(21)])

    def test_documents_without_google_drive_and_the_folder_is_remembered(self):
        self.backup(20)
        with mock.patch.object(self.pull, "documents", return_value=self.home / "Documents"), self.google_drive():
            self.assertEqual(self.run_it(), 0)
        self.assertTrue((self.home / "Documents" / "Pitwall Backup" / name(20)).exists())
        self.assertEqual(self.pull_now(), 0)
        self.backup(21)
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.there(), [name(20), name(21)])

    def test_google_drive_closed(self):
        """Its drive letter is gone. The run fails and says so; it doesn't start all over somewhere else."""
        self.backup(20)
        self.pull_now()
        shutil.rmtree(self.folder)
        self.folder.write_text("a file, so that no folder can be made here")
        self.assertEqual(self.run_it(), 1)
        self.assertEqual(self.calls, [])
        self.assertIn("is Drive running?", self.said)

    # -- Task Scheduler: only what is asked of it. Whether Windows does it can only be seen on the laptop.

    def test_schedule_and_unschedule(self):
        asked = []
        with mock.patch.object(self.pull, "powershell", asked.append):
            self.assertEqual(self.run_it("--schedule", "--to", self.folder), 0)
            self.assertEqual(self.run_it("--unschedule"), 0)
        ours = self.home / "pitwall-backup"
        self.assertEqual((ours / "pull_backup.py").read_bytes(), SCRIPT.read_bytes())
        self.assertEqual((ours / "folder.txt").read_text(), str(self.folder))
        self.assertIn(f"-Argument '-I pull_backup.py' -WorkingDirectory '{ours}'", asked[0])
        self.assertIn(r"-UserId ($env:USERDOMAIN + '\' + $env:USERNAME)", asked[0])     # with its backslash
        self.assertIn("Register-ScheduledTask -TaskName 'Pitwall - backup to laptop'", asked[0])
        self.assertIn("Unregister-ScheduledTask -TaskName 'Pitwall - backup to laptop'", asked[1])

    def test_task_scheduler_says_no(self):
        (self.tmp / "no.py").write_text("import sys\nprint('Access is denied.')\nsys.exit(1)\n")
        command(self.tmp / "bin", "powershell", self.tmp / "no.py")
        self.assertEqual(self.run_it("--unschedule"), 1)
        self.assertIn("FAILED: Task Scheduler answered: Access is denied.", self.said)

    def test_the_scheduled_copy_can_be_scheduled_again(self):
        with mock.patch.object(self.pull, "powershell"):
            self.run_it("--schedule", "--to", self.folder)
        (self.tmp / "yes.py").write_text("")
        command(self.tmp / "bin", "powershell", self.tmp / "yes.py")
        copy = self.home / "pitwall-backup" / "pull_backup.py"
        r = subprocess.run([sys.executable, "-I", str(copy), "--schedule"], capture_output=True, text=True)
        self.assertEqual((r.returncode, copy.read_bytes()), (0, SCRIPT.read_bytes()), r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
