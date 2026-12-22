"""Stands in for `ssh` in test_pull_backup.py. It runs the server's half of pull_backup.py right here, on a folder that
plays pitwall ($FAKE_PITWALL), and can fail like a real connection does. What goes wrong is in plan.json in that folder:
{"send": ["cut"]} breaks the first download, {"list": ["down", "down"]} makes pitwall unreachable twice.
"""
import json
import os
import pathlib
import subprocess
import sys
import time

pitwall = pathlib.Path(os.environ["FAKE_PITWALL"])
args = sys.argv[1:]
while args[0] == "-o":
    args = args[2:]
# Real ssh glues the words together and a shell on the other side takes them apart again, so nothing may need quoting.
host, *words = " ".join(args).split()
assert [host, *words[:6]] == ["pitwall", "sudo", "-n", "python3", "-I", "-", "--on-pitwall"], args
assert not set(" ".join(words)) & set("'\"\\$`&|;<>(){}*?~#"), args
what = words[6]

plan = json.loads((pitwall / "plan.json").read_text())
fault = plan[what].pop(0) if plan.get(what) else ""
(pitwall / "plan.json").write_text(json.dumps(plan))
with open(pitwall / "calls.txt", "a") as f:
    f.write(" ".join(words[6:]) + "\n")

if fault == "down":
    print("ssh: connect to host pitwall port 22: Connection timed out", file=sys.stderr)
    sys.exit(255)

program = sys.stdin.buffer.read()
for there, here in (("/srv/pitwall-backups", "backups"), ("/var/lib/pitwall-health", "health")):
    program = program.replace(there.encode(), (pitwall / here).as_posix().encode())
r = subprocess.run([sys.executable, *words[3:]], input=program, capture_output=True)
out = r.stdout
if fault in ("cut", "stall"):
    out = out[:len(out) // 2]
if fault == "damage":
    out = out[:1000] + bytes([out[1000] ^ 1]) + out[1001:]
if fault == "lie":
    files = [{"name": "../../evil", "size": 1, "is_age": True, "sha256": "0"}]
    out = json.dumps({"stamped": "", "files": files}).encode()
sys.stdout.buffer.write(out)
sys.stdout.flush()
if fault == "stall":                                             # until the test kills it
    (pitwall / "stalled").write_text(str(os.getpid()))
    time.sleep(20)
if fault in ("cut", "stall"):
    print("client_loop: send disconnect: Connection reset", file=sys.stderr)
    sys.exit(255)
sys.stderr.buffer.write(r.stderr)
sys.exit(r.returncode)
