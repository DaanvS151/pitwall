"""Back up Unsloth Studio's engine settings on WORKSTATION (run there with any Python 3.12; Studio may keep running).

    python backup-studio.py [label]      -> C:\\Users\\daanj\\pitwall-engine-backups\\<label>-<yyyymmdd-hhmm>\\

What is saved (everything that decides how Redline is served; no model files, no chats exported elsewhere):
  studio.db                      Studio's settings database, copied with SQLite's online backup API (consistent while
                                 Studio runs). Holds the per-model load settings (`openai_api_auto_switch_overrides`),
                                 auto-switch / idle-unload settings, API-key records and Studio's own chat history.
  auth\\                         API key files (secrets: the backup stays on WORKSTATION, never copied off it).
  desktop_capability_cache.json  the desktop app's detected GPU/backend.
  llama-server-cmdline.txt       the exact command line of the running engine (if one is loaded): the reference a
                                 restore is checked against.
  llama-cpp-version.txt          `llama-server --version` of Studio's own llama.cpp build.
  overrides.json                 the per-model load settings, pretty-printed for reading/diffing.
  run-key.txt                    Studio's login autostart (HKCU Run value) and whether Windows has it enabled.

Restore: restore-studio.ps1 -BackupDir <folder> (docs/workstation-engine.md).
"""
import datetime
import json
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import winreg

STUDIO = pathlib.Path(r"C:\Users\daanj\.unsloth\studio")
ROOT = pathlib.Path(r"C:\Users\daanj\pitwall-engine-backups")
LLAMA = pathlib.Path(r"C:\Users\daanj\.unsloth\llama.cpp\build\bin\Release\llama-server.exe")


def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "backup"
    dest = ROOT / f"{label}-{datetime.datetime.now():%Y%m%d-%H%M}"
    dest.mkdir(parents=True, exist_ok=False)

    src = sqlite3.connect(f"file:{STUDIO / 'studio.db'}?mode=ro", uri=True)
    dst = sqlite3.connect(dest / "studio.db")
    src.backup(dst)
    dst.close()
    src.close()
    db = sqlite3.connect(dest / "studio.db")
    check = db.execute("PRAGMA integrity_check").fetchone()[0]
    row = db.execute("select value_json from app_settings where key='openai_api_auto_switch_overrides'").fetchone()
    (dest / "overrides.json").write_text(json.dumps(json.loads(row[0]) if row else {}, indent=1), encoding="utf-8")
    db.close()

    shutil.copytree(STUDIO / "auth", dest / "auth")
    cap = STUDIO / "desktop_capability_cache.json"
    if cap.exists():
        shutil.copy2(cap, dest / cap.name)

    cmd = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
                          "Select-Object -ExpandProperty CommandLine"], capture_output=True, text=True).stdout.strip()
    (dest / "llama-server-cmdline.txt").write_text(cmd or "(no engine loaded at backup time)", encoding="utf-8")
    ver = subprocess.run([str(LLAMA), "--version"], capture_output=True, text=True)
    (dest / "llama-cpp-version.txt").write_text((ver.stdout + ver.stderr).strip(), encoding="utf-8")

    run = r"Software\Microsoft\Windows\CurrentVersion\Run"
    lines = []
    for path, what in ((run, "Run"), (r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run", "StartupApproved")):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                val = winreg.QueryValueEx(k, "Unsloth")[0]
                lines.append(f"{what}: {val.hex() if isinstance(val, bytes) else val}")
        except OSError:
            lines.append(f"{what}: (none)")
    (dest / "run-key.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"backup: {dest}\nintegrity: {check}\nengine loaded: {'yes' if cmd else 'no'}")
    if check != "ok":
        sys.exit("integrity check failed")


if __name__ == "__main__":
    main()
