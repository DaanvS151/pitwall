"""Stability test for a longer context on the Strata S2 setup (RDNA2 preset off, conversation cache, vision on).
    python ctx_test.py --context 256k --needle 200000 [--restore]
Starts Strata, prints its memory report, runs the speed check, the real-use test and a long recall test near the
limit, checks the engine is still alive, stops it (and with --restore puts Redline back on Unsloth)."""
import argparse, glob, os, subprocess, sys, time, urllib.request

B = r"C:\Users\daanj\llm-bench"
PY = r"C:\Program Files\Python312\python.exe"
URL, MODEL = "http://127.0.0.1:8899/v1", "qwen4-35b-a3b-gsq-rco-iq3_xxs"
CONV = "--set conversation-cache-mib=1536 --set conversation-cache-min-tokens=2048"
a = argparse.ArgumentParser(); a.add_argument("--context", required=True); a.add_argument("--needle", type=int, required=True)
a.add_argument("--restore", action="store_true"); a.add_argument("--extra", default=""); args = a.parse_args()


def ps(script, *xs):
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(B, script), *xs],
                       capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


def mem():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "$o=Get-CimInstance Win32_OperatingSystem; '{0:N1} GB RAM free; commit {1:N1} of {2:N1} GB' -f "
                          "($o.FreePhysicalMemory/1MB), (($o.TotalVirtualMemorySize-$o.FreeVirtualMemory)/1MB), ($o.TotalVirtualMemorySize/1MB)"],
                         capture_output=True, text=True).stdout.strip()
    return out


def alive():
    try:
        urllib.request.urlopen(URL + "/models", timeout=10)
        return True
    except Exception:
        return False


print(f"===== Strata S2 at context {args.context}", flush=True)
print(ps("engine-switch.ps1", "-Use", "none").splitlines()[-4:], flush=True)
print(ps("strata-run.ps1", "-Start", "-Vision", "on", "-Context", args.context, "-Extra", (CONV + " " + args.extra).strip(), "-Env", "STRATA_RDNA2_PERF=0"), flush=True)
t0 = time.time()
while time.time() - t0 < 1200 and not alive():
    time.sleep(5)
    try:   # the launcher prints this when the engine dies while loading: no point waiting
        if "stopped while it was loading" in open(os.path.join(B, "strata-launch.log"), encoding="utf-8", errors="replace").read():
            break
    except OSError:
        pass
if not alive():
    print("  did not come up; launch log tail:", flush=True)
    print(open(os.path.join(B, "strata-launch.log"), encoding="utf-8", errors="replace").read()[-1500:], flush=True)
    sys.exit(1)
print(f"  up after {round(time.time() - t0)}s; {mem()}", flush=True)
logs = sorted(glob.glob(os.path.join(os.environ["LOCALAPPDATA"], "Strata", "launch", "*.engine.log")), key=os.path.getmtime)
lines = open(logs[-1], encoding="utf-8", errors="replace").read().splitlines()
start = max(i for i, l in enumerate(lines) if "engine started" in l)
for l in lines[start:]:
    if any(k in l for k in ("KV streaming", "memory guard", "Windows commit", "conversation cache sized", "VRAM free",
                            "expert cache", "RDNA2", "rror", "fault", "fail", "refus", "context")):
        print("  log: " + l.strip()[:210], flush=True)
label = f"ctx-{args.context}{'-mtpoff' if 'mtp off' in args.extra else ''}-20261218"
subprocess.call([PY, os.path.join(B, "run_eval.py"), "--label", label, "--url", URL, "--model", MODEL, "--think-off", "effort",
                 "--key-file", "none", "--only", "speed"])
subprocess.call([PY, os.path.join(B, "realuse_test.py"), "--label", label, "--url", URL, "--model", MODEL, "--think-off", "effort"])
print(f"  before the long recall test: {mem()}", flush=True)
subprocess.call([PY, "-I", "-u", os.path.join(B, "eval.py"), "--url", URL, "--model", MODEL, "--label", label + "-needle",
                 "--think-off", "effort", "--only", "needle", "--needle", str(args.needle)], cwd=B)
print(f"  after the long recall test: {mem()}; engine answering: {alive()}", flush=True)
print(ps("strata-run.ps1", "-Stop"), flush=True)
if args.restore:
    print(ps("engine-switch.ps1", "-Use", "unsloth").splitlines()[-4:], flush=True)
print("CTX TEST DONE", flush=True)
