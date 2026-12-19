"""Speed-test Strata start-up variants one after another (each: stop, start with env, wait, eval --only speed).
    python bench_strata_variants.py LABEL=ENV[;ENV2] ...      e.g. sh1=STRATA_SH_STREAM=1
Ends by starting Strata again with its defaults."""
import subprocess, sys, time, urllib.request

RUN = r"C:\Users\daanj\llm-bench\strata-run.ps1"
PY = r"C:\Program Files\Python312\python.exe"

def ps(*args):
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", RUN, *args],
                          capture_output=True, text=True)

def wait_up(limit=900):
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            urllib.request.urlopen("http://127.0.0.1:8899/v1/models", timeout=5)
            return True
        except Exception:
            time.sleep(5)
    return False

for spec in sys.argv[1:]:
    label, env = spec.split("=", 1)
    ps("-Stop"); time.sleep(8)
    ps("-Start", "-Env", env)
    if not wait_up():
        print(f"[{label}] did not come up"); continue
    subprocess.call([PY, r"C:\Users\daanj\llm-bench\run_eval.py", "--label", f"c-strata-{label}-20261218",
                     "--url", "http://127.0.0.1:8899/v1", "--model", "qwen4-35b-a3b-gsq-rco-iq3_xxs",
                     "--think-off", "effort", "--key-file", "none", "--only", "speed"])
ps("-Stop"); time.sleep(8); ps("-Start")
print("defaults restored:", wait_up())
