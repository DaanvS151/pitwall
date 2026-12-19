"""Start Shakedown: `pythonw -m shakedown` (no window) from the app folder.

One instance only, enforced twice: a named mutex (a second start exits at once, so the scheduled task
can safely re-trigger every 5 minutes), and an exclusive port bind. uvicorn's own bind sets
SO_REUSEADDR, which on Windows lets a second process listen on the same port; we bind the socket
ourselves with SO_EXCLUSIVEADDRUSE instead.
"""

from __future__ import annotations

import ctypes
import logging
import logging.handlers
import socket
import sys

from shakedown import config

ERROR_ALREADY_EXISTS = 183
_mutex = None  # kept for the life of the process


def _single_instance() -> bool:
    global _mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    _mutex = kernel32.CreateMutexW(None, False, "Local\\ShakedownToolServer")
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def _socket() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    s.bind(("127.0.0.1", config.PORT))
    s.listen(64)
    s.setblocking(False)
    return s


def _setup_logging() -> None:
    config.LOGS.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:  # pythonw has no console: keep stray prints in a file
        stray = open(config.LOGS / "stdio.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or stray
        sys.stderr = sys.stderr or stray
    handler = logging.handlers.RotatingFileHandler(config.LOGS / "shakedown.log", maxBytes=1_000_000, backupCount=3,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for noisy in ("httpx2", "httpcore2", "uvicorn.access", "mcp", "sse_starlette"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main() -> None:
    if not _single_instance():
        return
    _setup_logging()
    log = logging.getLogger("shakedown")
    try:
        sock = _socket()
    except OSError as e:
        log.error("port %s is taken (%s); exiting", config.PORT, e)
        return
    import uvicorn

    from shakedown.server import build_app

    log.info("starting on 127.0.0.1:%s", config.PORT)
    server = uvicorn.Server(uvicorn.Config(build_app(), log_config=None, access_log=False, lifespan="on",
                                           timeout_keep_alive=30))
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
