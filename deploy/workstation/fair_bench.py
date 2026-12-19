"""Fair engine comparison on WORKSTATION (one engine at a time, same files, same tests, vision on everywhere).
    python fair_bench.py [config ...]      configs: u0 u2 s1 s2 (default: all); ends with Redline back on Unsloth."""
import json, os, subprocess, sys, time, urllib.request, urllib.error

B = r"C:\Users\daanj\llm-bench"
PY = r"C:\Program Files\Python312\python.exe"
LLAMA = ("http://127.0.0.1:8890/v1", "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF", "kwargs")
STRATA = ("http://127.0.0.1:8899/v1", "qwen4-35b-a3b-gsq-rco-iq3_xxs", "effort")
CONV = "--set conversation-cache-mib=1536 --set conversation-cache-min-tokens=2048"
CONFIGS = {
    "u0": ("llama", ["-Start", "-NCpuMoe", "15"], LLAMA, "llama.cpp, production flags, vision on the GPU"),
    "u2": ("llama", ["-Start", "-NCpuMoe", "13", "-Extra", "--no-mmproj-offload"], LLAMA,
           "llama.cpp, vision in RAM (--no-mmproj-offload), 2 more expert layers on the GPU"),
    "s1": ("strata", ["-Start", "-Vision", "on", "-Extra", CONV], STRATA, "Strata, vision on, conversation cache 1.5 GB"),
    "s2": ("strata", ["-Start", "-Vision", "on", "-Extra", CONV, "-Env", "STRATA_RDNA2_PERF=0"], STRATA,
           "Strata, as s1 + RDNA2 preset off"),
}


def ps(script, *args):
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(B, script), *args],
                       capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


def ready(url, limit=1200):
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            urllib.request.urlopen(url.replace("/v1", "/health") if "8890" in url else url + "/models", timeout=5)
            return round(time.time() - t0)
        except urllib.error.HTTPError as e:
            if e.code not in (503,):
                return round(time.time() - t0)
        except Exception:
            pass
        alive = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(Get-Process llama-server,strata -ErrorAction SilentlyContinue | Measure-Object).Count"],
                               capture_output=True, text=True).stdout.strip()
        if alive == "0" and time.time() - t0 > 30:
            return None
        time.sleep(5)
    return None


def vram():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "((Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage').CounterSamples | Measure-Object CookedValue -Maximum).Maximum/1GB"],
                         capture_output=True, text=True).stdout.strip().replace(",", ".")
    try:
        return round(float(out), 2)
    except ValueError:
        return None


summary = []
for name in (sys.argv[1:] or list(CONFIGS)):
    kind, args, (url, model, think), desc = CONFIGS[name]
    print(f"\n===== {name}: {desc}", flush=True)
    print(ps("engine-switch.ps1", "-Use", "none").splitlines()[-4:], flush=True)
    attempt_args = list(args)
    t_up = None
    for attempt in range(2):
        print(ps("llama-run.ps1" if kind == "llama" else "strata-run.ps1", *attempt_args), flush=True)
        t_up = ready(url)
        if t_up is not None:
            break
        if kind == "llama" and "13" in attempt_args:       # did not fit: one layer less on the GPU
            print("  did not load with n-cpu-moe 13; retrying with 14", flush=True)
            ps("llama-run.ps1", "-Stop")
            attempt_args[attempt_args.index("13")] = "14"
            desc = desc.replace("2 more", "1 more")
            continue
        break
    if t_up is None:
        print(f"  {name}: engine did not come up", flush=True)
        summary.append({"config": name, "error": "did not start"})
        continue
    print(f"  up after {t_up}s; VRAM in use {vram()} GB", flush=True)
    label = f"fair-{name}-20261218"
    subprocess.call([PY, os.path.join(B, "run_eval.py"), "--label", label, "--url", url, "--model", model,
                     "--think-off", think, "--key-file", "none"])
    subprocess.call([PY, os.path.join(B, "realuse_test.py"), "--label", label, "--url", url, "--model", model,
                     "--think-off", think])
    summary.append({"config": name, "desc": desc, "vram_gb": vram(), "args": attempt_args})
    if kind == "strata":
        log = os.path.join(os.environ["LOCALAPPDATA"], "Strata", "launch", "gsq-rco-iq3_xxs-128k.engine.log")
        try:
            lines = open(log, encoding="utf-8", errors="replace").read().splitlines()
            for l in lines:
                if any(k in l for k in ("conversation cache", "RDNA2 perf", "picture", "vision", "park")):
                    print("  log: " + l.strip()[:200], flush=True)
        except OSError:
            pass
print("\n===== restoring Redline (Unsloth Studio)", flush=True)
print(ps("engine-switch.ps1", "-Use", "unsloth").splitlines()[-5:], flush=True)
print(json.dumps(summary, indent=1), flush=True)
print("ALL DONE", flush=True)
