"""Write Redline's serving keys into Strata's run config for the model (strata-<model>.json), keeping everything else.

    python strata-redline-config.py [--check]

Keys (Strata documents them in serve/runconfig.py; `strata launch` keeps a run config's own keys when it rewrites it):
  aliases        the model name Pitwall and Pi already use, listed in /v1/models and answered to
  idle_unload_s  unload after 45 idle minutes (frees the graphics card; the next request loads it again), as Studio did
  lazy_load      start without loading the model; the first request loads it, as Studio did

--check only reports whether the file already holds these values (exit 1 if not). The previous file is kept as
strata-<model>.json.bak, the way Strata's own Settings page does it."""
import json
import os
import pathlib
import shutil
import sys
import tempfile

RUNCFG = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Strata" / "install" / "strata-qwen4-35b-a3b-gsq-rco-iq3_xxs.json"
WANT = {
    "aliases": ["ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF"],
    "idle_unload_s": 2700,
    "lazy_load": True,
}


def main():
    cfg = json.loads(RUNCFG.read_text(encoding="utf-8-sig"))
    missing = {k: v for k, v in WANT.items() if cfg.get(k) != v}
    if not missing:
        print(f"run config OK: {RUNCFG.name} has {', '.join(WANT)}")
        return 0
    if "--check" in sys.argv:
        print(f"run config differs: {', '.join(f'{k}={cfg.get(k)!r}' for k in missing)}")
        return 1
    shutil.copy2(RUNCFG, RUNCFG.with_name(RUNCFG.name + ".bak"))
    cfg.update(WANT)
    fd, tmp = tempfile.mkstemp(prefix=".redline-", suffix=".tmp", dir=RUNCFG.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, RUNCFG)
    print(f"run config written: {', '.join(f'{k}={v!r}' for k, v in missing.items())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
