"""Tests for bootstrap.sh: what it installs, and exactly which commands follow a change.

    sudo python3 infra/pitwall/tests/test_bootstrap.py        (Linux, Python 3.12 or newer; half a minute)

The real script runs, as root, on throwaway servers: this machine's own files with a RAM disk over them that takes every
change, no network, and standin.sh in the place of docker, systemctl, tailscale, apt and so on. Nothing reaches the real
disk. Without root, on Windows or on pitwall itself, only the checks that just read the files run; the rest is skipped.
"""
import concurrent.futures
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
STACK = REPO / "deploy/pitwall"
SCRIPT = (REPO / "infra/pitwall/bootstrap.sh").read_text(encoding="utf-8")
CAN_RUN = (sys.platform == "linux" and hasattr(os, "unshare") and os.geteuid() == 0
           and not os.path.exists("/srv/pitwall"))

# The script's own lists, so that adding a package, a unit or a key there needs no change here.
PACKAGES, UNITS = (re.search(rf"^for {v} in (.*); do$", SCRIPT, re.M)[1].split() for v in "pu")
STACK_KEYS, AGENT_KEYS, DASH_KEYS, *_ = (m.split() for m in re.findall(r"^for s in (.*); do", SCRIPT, re.M))
RESTARTS = sorted(set(re.findall(r"^ *put.* restart:([\w.-]+)", SCRIPT, re.M)))

UP, BUILD = "docker compose up -d", "docker compose up -d --build open-terminal"
RESTART_ALL = [f"docker compose restart {r}" for r in RESTARTS if "." not in r]
RELOAD, DASH = "systemctl daemon-reload", "systemctl restart pitwall-dash.service"
FIREWALL = "systemctl restart pitwall-workspace-firewall.service"
ONLY_READS = ("docker inspect ", "dpkg -s ", "systemctl is-enabled ", "tailscale serve status", "mountpoint -q ")

# A changed file of every kind, and exactly what must be run for it.
KINDS = [
    (["deploy/pitwall/compose.yaml"], [UP]),
    (["deploy/pitwall/image-router/router.py"], ["docker compose restart image-router"]),
    (["deploy/pitwall/search-router/router.py"], ["docker compose restart search-router"]),
    (["deploy/pitwall/open-terminal/config.toml"], ["docker compose restart open-terminal"]),
    (["deploy/pitwall/branding/build/static/custom.css"], ["docker compose restart open-webui"]),
    (["deploy/pitwall/open-terminal/Dockerfile"], [BUILD]),
    (["deploy/pitwall/open-terminal/skills/documents/SKILL.md"], [BUILD]),
    (["deploy/pitwall/workspace-firewall/pitwall-workspace-firewall.sh"], [FIREWALL]),
    (["deploy/pitwall/health/pitwall-health.timer"], [RELOAD]),
    (["dashboard/server.py"], [DASH]),
    (["dashboard/alerts.py"], [DASH]),
    (["dashboard/deploy/pitwall-dash.service"], [RELOAD, DASH]),
    (["dashboard/requirements-oracle.txt"],
     ["python3 -m venv /opt/pitwall-dash/venv", "pip -q install -r /repo/dashboard/requirements-oracle.txt"]),
    (["deploy/pitwall/branding/build/chat-watermark.png", "deploy/pitwall/branding/build/models/avatar-redline.png",
      "deploy/pitwall/backup/pitwall-backup.sh", "deploy/pitwall/health/pitwall-health.py",
      "deploy/pitwall/health/incidents.py", "deploy/pitwall/health/health-agent-rules.md", "dashboard/oracle_job.py", "dashboard/static/dash.js",
      "infra/pitwall/apt/52pitwall-auto-reboot", "infra/pitwall/backup-recipient.txt"], []),
]

# In place of workspace-volume.sh, which formats and mounts a disk image.
VOLUME = """cd /srv/pitwall && mkdir -p data/open-terminal /etc/systemd/system/docker.service.d
grep -q workspace.img /etc/fstab 2>/dev/null ||
  echo "$PWD/workspace.img $PWD/data/open-terminal ext4 loop 0 2" >> /etc/fstab
drop=/etc/systemd/system/docker.service.d/pitwall-workspace.conf; [ -e $drop ] || touch $drop
"""

# In place of the drive's own installer (deploy/pitwall/samba), which needs Ubuntu's Samba and a tailnet.
DRIVE = 'echo "root / the-drive $*" >> /t/calls; echo "about the drive"; [ ! -e /t/drive-broken ]\n'

# A decrypted backup, laid out as pitwall-backup makes it.
BACKUP = f"""mkdir -p /root/restore && cd /root/restore
mkdir -p secrets etc/pitwall etc/pitwall-dash data/open-webui data/open-terminal/1000 state/pitwall-dash
cp /repo/deploy/pitwall/compose.yaml . ; echo WEBUI_SECRET_KEY=x > .env; echo topic > etc/pitwall/alerts-topic
for s in {' '.join(STACK_KEYS + AGENT_KEYS)}; do echo x > secrets/$s; done
for s in {' '.join(DASH_KEYS)}; do echo x > etc/pitwall-dash/$s; done
echo "the chats" > data/open-webui/webui.db; echo "a letter" > data/open-terminal/1000/letter
echo "the history" > state/pitwall-dash/engine-days.json
"""


def mount(*args):
    subprocess.run(["mount", *map(str, args)], check=True)


def files_in(folder):
    return {str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file()}


def at_once(function, items):
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return zip(items, list(pool.map(lambda item: function(*item), items)))


class Server:
    """A throwaway server. It starts as this machine plus what was done on the servers in `below` (the newest first)."""
    ram = None

    def __init__(self, *below):
        self.upper, work, self.root = (pathlib.Path(tempfile.mkdtemp(dir=self.ram)) for _ in range(3))
        self.upper.chmod(0o755)
        lower = ":".join([*(str(s.upper) for s in below), "/"])
        mount("-t", "overlay", "overlay", "-o", f"lowerdir={lower},upperdir={self.upper},workdir={work}", self.root)
        mount("--bind", "/dev", self.root / "dev")
        mount("-t", "proc", "proc", self.root / "proc")

    def close(self):   # its changes stay, for servers that start from it
        subprocess.run(["umount", "-R", self.root], check=True)

    def sh(self, script):
        subprocess.run(["chroot", self.root, "/bin/bash", "-euc", script], check=True, stdout=subprocess.DEVNULL)

    def change(self, path):
        """Change a file of the repo copy (requirements: another version; else one more line) -> its new content."""
        f = self.root / "repo" / path
        old = f.read_bytes()
        f.write_bytes(re.sub(rb"==.*", b"==99.0", old) if "requirements" in path else old + b"\n# changed\n")
        return f.read_bytes()

    def set_version(self, path, version):
        f = self.root / path
        f.write_text(re.sub(r"(open-webui/open-webui:)\S+", rf"\g<1>{version}", f.read_text()))

    def run(self, *args, script="infra/pitwall/bootstrap.sh"):
        """Run bootstrap.sh -> (exit code, what it printed, the calls it made apart from those that only read)."""
        log = self.root / "t/calls"
        log.write_text("")
        p = subprocess.run(["chroot", self.root, "/bin/bash", f"/repo/{script}", *args], text=True,
                           env={"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                                "LANG": "C.UTF-8"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, start_new_session=True, timeout=60)
        calls = []
        for line in log.read_text().splitlines():
            who, where, call = line.split(" ", 2)
            if call.startswith("docker compose ") and call != "docker compose down":
                assert (who, where) == ("ubuntu", "/srv/pitwall"), line
            if not call.startswith(ONLY_READS):
                calls.append(call)
        return p.returncode, p.stdout, calls

    def touched(self, files_only=False):
        """All that was changed here since the start, except the repo copy, the stand-ins' notes (/t), /tmp and /run."""
        found = [p for p in self.upper.rglob("*") if p.relative_to(self.upper).parts[0] not in ("repo", "t", "tmp", "run")]
        return sorted("/" + str(p.relative_to(self.upper)) for p in found if not (files_only and p.is_dir()))


class Files(unittest.TestCase):
    """What can be read off the files alone."""

    def follows(self, path):
        """What bootstrap.sh does after a change to /srv/pitwall/<path>; None if it doesn't install that file."""
        for dest, what in re.findall(r'^put(?:_dir)? "\$REPO/\S+" \$SRV/(\S+) .*?(\S+)$', SCRIPT, re.M):
            if path == dest or path.startswith(dest + "/"):
                return what

    def test_every_file_the_workspace_dockerfile_copies_is_installed(self):
        dockerfile = (STACK / "open-terminal/Dockerfile").read_text(encoding="utf-8")
        copies = " ".join(re.findall(r"^COPY (?:--\S+ )*(.+) \S+$", dockerfile, re.M)).split()
        self.assertIn("get_tessdata.py", copies)
        for name in copies:
            self.assertEqual(self.follows("open-terminal/" + name), "build:open-terminal",
                             f"the Workspace's Dockerfile copies {name}: bootstrap.sh must install it, then rebuild")

    def test_every_file_a_container_mounts_is_installed(self):
        service, mounts = None, 0
        for line in (STACK / "compose.yaml").read_text(encoding="utf-8").splitlines():
            if m := re.match(r"  ([\w-]+):$", line):
                service = m[1]
            elif m := re.match(r"      - \./(?!data/)([^:]+):/", line):
                mounts += 1
                self.assertEqual(self.follows(m[1]), f"restart:{service}",
                                 f"{service} mounts {m[1]}: bootstrap.sh must install it, then restart {service}")
        self.assertGreater(mounts, 10)


@unittest.skipUnless(CAN_RUN, "needs root on Linux with Python 3.12 or newer, and not on pitwall itself")
class Runs(unittest.TestCase):
    """The real script on throwaway servers."""

    @classmethod
    def setUpClass(cls):
        Server.ram = tempfile.mkdtemp(prefix="bootstrap-test-")
        os.unshare(os.CLONE_NEWNS | os.CLONE_NEWNET)   # mounts of our own, gone when this process ends, and no network
        mount("--make-rprivate", "/")
        mount("-t", "tmpfs", "tmpfs", Server.ram)
        cls.addClassCleanup(os.rmdir, Server.ram)
        cls.addClassCleanup(subprocess.run, ["umount", "-R", "-l", Server.ram], check=True)

        cls.vm = Server()   # a new VM: this machine, a copy of the repo, the stand-ins and a backup to restore
        for folder in ("infra/pitwall", "deploy/pitwall", "dashboard"):
            shutil.copytree(REPO / folder, cls.vm.root / "repo" / folder, ignore=shutil.ignore_patterns("__pycache__"))
        (cls.vm.root / "repo/infra/pitwall/workspace-volume.sh").write_text(VOLUME)
        (cls.vm.root / "repo/deploy/pitwall/samba/install.sh").write_text(DRIVE)
        for name in "docker systemctl tailscale apt-get dpkg mountpoint python3 rsync sudo".split():
            shutil.copy(HERE / "standin.sh", cls.vm.root / "usr/local/sbin" / name)
            (cls.vm.root / "usr/local/sbin" / name).chmod(0o755)
        cls.vm.sh("mkdir -p /t/{packages,enabled,containers}; touch /t/calls; chmod -R 777 /t")
        cls.vm.sh("id ubuntu >/dev/null 2>&1 || useradd ubuntu")
        (cls.vm.root / "t/python").write_text(sys.executable)
        cls.vm.sh(BACKUP)
        cls.vm.close()

        cls.ready = Server(cls.vm)   # a server in order: installed, given its keys by hand, installed again
        cls.first = cls.ready.run()
        cls.ready.sh("cd /root/restore && cp -a .env secrets /srv/pitwall/ && cp -a etc/. /etc/")
        cls.second = cls.ready.run()
        repo, stack = cls.ready.root / "repo/deploy/pitwall", cls.ready.root / "srv/pitwall"
        cls.forgotten = (files_in(repo / "open-terminal") - files_in(stack / "open-terminal")
                         | files_in(repo / "branding/build") - files_in(stack / "branding"))
        cls.alerts = cls.ready.run("--check", script="deploy/pitwall/health/install.sh")
        # From here on one file of each big folder is enough. That halves the time of every run.
        for folder, keep in (("deploy/pitwall/open-terminal/officekit", "ocr.py"), ("dashboard/static", "dash.js"),
                             ("deploy/pitwall/branding/build/static", "custom.css")):
            for f in (cls.ready.root / "repo" / folder).iterdir():
                if f.name != keep:
                    f.unlink()
        cls.ready.close()

    def server(self):
        return Server(self.ready, self.vm)

    def test_fresh_install(self):
        code, out, calls = self.first
        self.assertEqual(calls, [
            *(f"apt-get install -y -q {p}" for p in PACKAGES),
            "python3 -m venv /opt/pitwall-health-agent/venv",
            "pip -q install -r /repo/deploy/pitwall/health/health-agent-requirements.txt",
            "python3 -m venv /opt/pitwall-dash/venv", "pip -q install -r /repo/dashboard/requirements-oracle.txt",
            RELOAD, *(f"systemctl restart {r}" for r in RESTARTS if "." in r),
            *(f"systemctl enable --now {u}" for u in UNITS),
            "tailscale serve --bg --https=443 http://127.0.0.1:8080",
            "tailscale serve --bg --https=8443 http://127.0.0.1:8090", *RESTART_ALL, BUILD, UP], out)
        self.assertEqual(code, 1, "there are no keys yet, so the containers can't start")
        self.assertIn("not done yet: up (the next normal run tries again)", out)
        code, out, calls = self.second
        self.assertEqual((code, calls), (0, [*RESTART_ALL, BUILD, UP]), out)
        self.assertEqual(self.forgotten, set(), "files of the Workspace or the branding that weren't installed")
        self.assertEqual(self.alerts[::2], (0, []), "the alerts' own installer must find nothing left to do:\n" + self.alerts[1])

    def test_nothing_changed(self):
        server = self.server()
        code, out, calls = server.run("--check")
        self.assertEqual((code, calls, server.touched()), (0, [], []), out)
        self.assertIn("NO DRIFT", out)
        code, out, calls = server.run()
        self.assertEqual((code, calls, server.touched(files_only=True)), (0, [], []), out)
        self.assertIn("done: 0 change(s); 0 problem(s) left.", out)

    def test_a_changed_file_runs_only_what_it_needs(self):
        def one(files, _):
            server = self.server()
            new = [server.change(f) for f in files]
            result = server.run()
            there = [server.root / f[1:] for f in server.touched(files_only=True) if "/venv/" not in f]
            return result, new, [f.read_bytes() for f in there]

        for (files, expected), ((code, out, calls), new, there) in at_once(one, KINDS):
            with self.subTest(files):
                self.assertEqual((code, calls), (0, expected), out)
                self.assertCountEqual(there, new, "the changed file must be the only one replaced")

    def test_several_changes_at_once(self):
        server = self.server()
        for path in ("deploy/pitwall/compose.yaml", "deploy/pitwall/search-router/router.py", "dashboard/server.py",
                     "deploy/pitwall/open-terminal/officekit/ocr.py", "deploy/pitwall/open-terminal/patch_upload.py"):
            server.change(path)
        needed = [DASH, "docker compose restart search-router", BUILD, UP]
        code, out, calls = server.run("--check")   # only says what a normal run would do
        self.assertEqual((code, calls, server.touched()), (1, [], []), out)
        self.assertEqual(re.findall(r"a normal run would then do: (?:sudo -u ubuntu )?(.*)", out), needed)
        self.assertEqual(server.run()[::2], (0, needed))
        self.assertEqual(server.run()[::2], (0, []))

    def test_a_failed_or_cut_off_run_is_finished_by_the_next(self):
        def one(trouble, at, _):
            server = self.server()
            server.change("deploy/pitwall/open-terminal/Dockerfile")
            (server.root / "t" / trouble).write_text(at + "\n")
            first = server.run()
            (server.root / "t" / trouble).unlink()
            return first, server.run("--check"), server.run(), server.run()

        cases = [("fail", BUILD, (1, [BUILD])),                       # the build itself fails
                 ("cut", "tailscale serve status", (-9, []))]         # killed after the files were placed
        for (trouble, _, expected), (first, check, second, third) in at_once(one, cases):
            with self.subTest(trouble):
                self.assertEqual(first[::2], expected, first[1])
                self.assertEqual(check[::2], (1, []), check[1])
                self.assertIn("not done yet: build:open-terminal", check[1])
                self.assertEqual(second[::2], (0, [BUILD]), second[1])
                self.assertEqual(third[::2], (0, []), third[1])

    def test_a_step_that_fails_is_reported(self):
        server = self.server()
        server.sh(f"rm /t/packages/{PACKAGES[0]} /t/enabled/{UNITS[0]} /t/serve")
        serve = "tailscale serve --bg --https=443 http://127.0.0.1:8080"
        fail = [f"apt-get install -y -q {PACKAGES[0]}", f"systemctl enable --now {UNITS[0]}", serve]
        (server.root / "t/fail").write_text("\n".join(fail) + "\n")
        code, out, calls = server.run()
        self.assertEqual((code, calls[:3]), (1, fail), out)
        self.assertIn("3 problem(s) left", out)

    def test_a_file_that_is_missing_from_the_repo_copy(self):
        server = self.server()   # as after a copy that was cut off
        server.sh("cd /repo && rm -r dashboard/server.py deploy/pitwall/branding/build/favicon.png dashboard/static")
        before = server.touched()
        for args in (["--check"], []):
            code, out, calls = server.run(*args)
            self.assertEqual((code, calls), (1, []), out)
            self.assertEqual(server.touched(files_only=True), [f for f in before if (server.root / f[1:]).is_file()])
            for name in ("/opt/pitwall-dash/server.py", "/srv/pitwall/branding/favicon.png", "/opt/pitwall-dash/static"):
                self.assertIn(f"DRIFT  {name} left as it was", out)

    def test_two_runs_at_once(self):
        import fcntl   # not on Windows
        server = self.server()
        server.change("deploy/pitwall/open-terminal/Dockerfile")
        lock = server.root / "run/pitwall-bootstrap.lock"
        with open(lock, "w") as busy:
            fcntl.flock(busy, fcntl.LOCK_EX)
            before = server.touched()
            code, out, calls = server.run()
            self.assertEqual((code, calls, server.touched()), (2, [], before), out)
            self.assertIn("BUSY, nothing was changed", out)
            self.assertEqual(server.run("--check")[::2], (1, []))   # that only reads, so it needn't wait
        self.assertEqual(server.run()[::2], (0, [BUILD]))

    def test_an_older_open_webui_is_refused(self):
        repo, running = "repo/deploy/pitwall/compose.yaml", "t/containers/open-webui"

        def one(ours, theirs, where, _):
            server = self.server()
            server.set_version(repo, ours)
            server.set_version(where, theirs)
            if where != running:   # there is no container
                (server.root / running).unlink()
            before = server.touched()
            return server.run(), server.run("--check"), server.touched() == before

        cases = [("v0.14.1", "v0.14.3", running, True), ("v0.14.9", "v0.14.10", running, True),
                 ("v0.14.3", "main", running, True), ("v0.14.1", "v0.14.3", "srv/pitwall/compose.yaml", True),
                 ("v0.14.10", "v0.14.9", running, False)]
        for (ours, theirs, where, refused), ((code, out, calls), check, untouched) in at_once(one, cases):
            with self.subTest(repo=ours, server=theirs, where=where):
                if refused:
                    self.assertEqual((code, calls, untouched), (2, [], True), out)
                    self.assertIn(f"REFUSED, nothing was changed: this copy of the repo has Open WebUI {ours[1:]}", out)
                    self.assertEqual(check[::2], (1, []), check[1])
                    self.assertIn("a normal run refuses", check[1])
                else:
                    self.assertEqual((code, calls), (0, [UP]), out)

    def test_restore(self):
        server = Server(self.vm)
        data = ["docker compose down",
                "rsync -a --numeric-ids /root/restore/data/open-webui/ /srv/pitwall/data/open-webui/",
                "rsync -aHAX --numeric-ids /root/restore/data/open-terminal/ /srv/pitwall/data/open-terminal/"]
        code, out, calls = server.run("--restore", "/root/restore")
        self.assertEqual(code, 0, out)
        self.assertEqual([c for c in calls if c.startswith(("docker", "rsync"))], [*data, *RESTART_ALL, BUILD, UP], out)
        for path, text in (("srv/pitwall/data/open-webui/webui.db", "the chats"), ("etc/pitwall/alerts-topic", "topic"),
                           ("srv/pitwall/data/open-terminal/1000/letter", "a letter"),
                           ("srv/pitwall/.env", "WEBUI_SECRET_KEY=x"),
                           ("var/lib/private/pitwall-dash/engine-days.json", "the history")):
            self.assertEqual((server.root / path).read_text(), text + "\n")
        self.assertEqual(server.run("--check")[::2], (0, []))
        # Again, now that every file is right already: what the restore took down must still be started. A journal that
        # Open WebUI left behind must go, or SQLite would put its newer data into the restored database. And if
        # `docker compose down` fails, the containers must be gone all the same before the data is put back.
        journal = server.root / "srv/pitwall/data/open-webui/webui.db-wal"
        journal.write_text("newer data")
        (server.root / "t/fail").write_text(data[0] + "\n")
        remove = "docker rm -f open-webui open-terminal search-router image-router"
        self.assertEqual(server.run("--restore", "/root/restore")[::2], (0, [data[0], remove, *data[1:], DASH, UP]))
        self.assertFalse(journal.exists())

    def test_a_restore_that_fails_starts_nothing(self):
        def one(trouble, _):
            server = Server(self.vm)
            server.sh(trouble)
            return server.run("--restore", "/root/restore")

        copy = "rsync -a --numeric-ids /root/restore/data/open-webui/ /srv/pitwall/data/open-webui/"
        for (trouble, _), (code, out, calls) in at_once(one, [
                (f"echo '{copy}' > /t/fail", None), ("rm /root/restore/.env", None),
                ("echo 'echo no room; exit 1' > /repo/infra/pitwall/workspace-volume.sh", None)]):
            with self.subTest(trouble):
                self.assertEqual(code, 1, out)
                self.assertIn("STOPPED: ", out)
                self.assertEqual([c for c in calls if c.startswith("docker compose") and " down" not in c], [], out)

    def test_restore_and_versions(self):
        repo, backup = "repo/deploy/pitwall/compose.yaml", "root/restore/compose.yaml"
        server = self.server()
        code, out, calls = server.run("--restore", "/root/wrong")
        self.assertEqual((code, calls, server.touched()), (2, [], []), out)
        server.set_version(repo, "v0.14.1")
        server.set_version(backup, "v0.14.3")
        before = server.touched()
        code, out, calls = server.run("--restore", "/root/restore")
        self.assertEqual((code, calls, server.touched()), (2, [], before), out)
        self.assertIn("but the backup in /root/restore has 0.14.3", out)
        # The backup's database replaces the server's, so only the backup's version counts: this is the way back.
        server.set_version(backup, "v0.14.1")
        server.set_version("t/containers/open-webui", "v0.14.3")
        code, out, calls = server.run("--restore", "/root/restore")
        self.assertEqual((code, [c for c in calls if not c.startswith("rsync")]),
                         (0, ["docker compose down", DASH, UP]), out)

    def test_the_drive_is_kept_only_where_it_was_set_up(self):
        server = self.server()
        code, out, calls = server.run()
        self.assertEqual((code, calls), (0, []), out)
        self.assertIn("not set up on this server", out)
        server.sh("echo never-print-me > /etc/pitwall/samba-password")
        self.assertEqual(server.run("--check")[::2], (0, ["the-drive --check"]))
        self.assertEqual(server.run()[::2], (0, ["the-drive "]))
        (server.root / "t/drive-broken").touch()
        code, out, calls = server.run()
        self.assertEqual((code, calls), (1, ["the-drive "]), out)
        self.assertIn("about the drive", out)
        self.assertNotIn("never-print-me", out)

    def test_the_topic_for_other_machines_is_made_once(self):
        server = self.server()
        topic = server.root / "etc/pitwall/events-topic"
        first = topic.read_text()
        self.assertRegex(first, r"^pitwall-events-[0-9a-f]{32}\n$")
        self.assertEqual((topic.stat().st_mode & 0o777, topic.owner()), (0o600, "root"))
        self.assertNotIn(first.strip(), self.first[1] + self.second[1], "it is a secret: never printed")
        server.run()
        self.assertEqual(topic.read_text(), first)
        topic.unlink()
        self.assertEqual(server.run("--check")[0], 1)
        self.assertFalse(topic.exists())
        self.assertEqual(server.run()[::2], (0, []))
        self.assertNotEqual(topic.read_text(), first)

    def test_retired_units_and_files_are_removed(self):
        def one(names, _):
            timer, service, script = names
            server = self.server()
            old = [f"/etc/systemd/system/{timer}", f"/etc/systemd/system/{service}", script]
            server.sh(f"echo old | tee {' '.join(old)}; touch /t/enabled/{timer}")
            # The service had failed to restart: once it's gone, that must not be tried for ever.
            server.sh(f"touch /var/lib/pitwall-bootstrap/restart:{service}")
            listed, n = re.subn(r"(?m)^RETIRED=\(.*\)$", f"RETIRED=({' '.join(names)})", SCRIPT)
            self.assertEqual(n, 1)
            (server.root / "repo/infra/pitwall/bootstrap.sh").write_text(listed)
            before = server.touched()
            check, same = server.run("--check"), server.touched() == before
            run = server.run()
            return old, check, same, run, [p for p in old if (server.root / p[1:]).exists()], server.run()

        ours = re.search(r"(?m)^RETIRED=\((.*)\)$", SCRIPT)[1].split()   # the watcher that pitwall-health took over from
        for (names, _), (old, check, same, run, left, again) in at_once(one, [
                (["old.timer", "old.service", "/usr/local/sbin/old"], None), (ours, None)]):
            with self.subTest(names):
                self.assertEqual((check[::2], same), ((1, []), True), check[1])
                for path in old:
                    self.assertIn(f"DRIFT  {path} no longer used", check[1])
                self.assertEqual(run[::2], (0, [f"systemctl disable --now {names[0]}",
                                                f"systemctl disable --now {names[1]}", RELOAD]), run[1])
                self.assertEqual(left, [])
                self.assertEqual(again[::2], (0, []))


if __name__ == "__main__":
    unittest.main()
