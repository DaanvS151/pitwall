"""Run llm-bench's eval.py against an engine, reading the API key from a local file (never typed on a command line).

    python run_eval.py --label NAME --url http://127.0.0.1:8888/v1 --model ID [--key-file .bench-key] [--think-off kwargs]
                       [--only speed,math,code,tools,needle]
"""
import argparse, os, subprocess, sys

BENCH = r"C:\Users\daanj\llm-bench"
p = argparse.ArgumentParser()
p.add_argument("--label", required=True)
p.add_argument("--url", required=True)
p.add_argument("--model")
p.add_argument("--key-file", default=os.path.join(BENCH, ".bench-key"))
p.add_argument("--think-off", default="kwargs")
p.add_argument("--only", default="speed,math,code,tools,needle")
a = p.parse_args()
cmd = [r"C:\Program Files\Python312\python.exe", "-I", "-u", os.path.join(BENCH, "eval.py"), "--url", a.url,
       "--label", a.label, "--think-off", a.think_off, "--only", a.only]
if a.model:
    cmd += ["--model", a.model]
if a.key_file and os.path.exists(a.key_file):
    cmd += ["--key", open(a.key_file).read().strip()]
sys.exit(subprocess.call(cmd, cwd=BENCH))
