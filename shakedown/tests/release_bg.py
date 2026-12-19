"""Check release_options' background search against the live apps: with a 1-second wait the first call must answer
"still searching", and a later call with the same arguments must return the result.

  python tests/release_bg.py "Title (Year)" [season episode]      (run from the app folder, with Shakedown's venv)
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the app folder, where the shakedown package is

from shakedown.tools import downloads  # noqa: E402


async def main() -> None:
    title = sys.argv[1]
    season = int(sys.argv[2]) if len(sys.argv) > 2 else None
    episode = int(sys.argv[3]) if len(sys.argv) > 3 else None
    downloads._WAIT = 1.0
    t0 = time.monotonic()
    first = await downloads.release_options(title, season, episode)
    print(f"[first call answered in {time.monotonic() - t0:.1f} s]\n{first}\n")
    for _ in range(60):
        await asyncio.sleep(5)
        again = await downloads.release_options(title, season, episode)
        if not again.startswith("Still searching"):
            print(f"[result {time.monotonic() - t0:.0f} s after the first call]\n{again[:1200]}")
            return
    print("still searching after 5 minutes")


asyncio.run(main())
