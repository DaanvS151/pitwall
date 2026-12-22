"""The Alerts panel: what pitwall-health knows, and asking it to be quiet.

pitwall-health (root, every minute) decides what reaches the phone. This server runs without rights, so it only reads the
summary that job writes, and leaves a request in its own state folder; the job checks it and carries it out within a minute.
"""
import json
import os
import pathlib
import time
import uuid

VIEW = pathlib.Path(os.environ.get("DASH_ALERTS_VIEW", "/run/pitwall-health/view.json"))
REQUEST = pathlib.Path(os.environ.get("DASH_STATE", "/var/lib/pitwall-dash")) / "alerts-request.json"
AREAS = ("mediaserver", "pitwall")
STALE_S = 600


def view():
    """Never raises: without the file (pitwall-health not installed yet, or never ran) the panel says so."""
    try:
        v = json.loads(VIEW.read_text(encoding="utf-8"))
        return {**v, "stale": time.time() - v["at"] > STALE_S}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def ask(raw):
    """Turn the page's request into the file pitwall-health reads. Returns (status, answer)."""
    try:
        q = json.loads(raw)
        action, area, minutes = q["action"], q["area"], q.get("minutes")
    except (ValueError, KeyError, TypeError):
        return 400, {"ok": False, "message": "That request didn't make sense."}
    if action not in ("quiet", "resume") or area not in AREAS \
            or not (minutes is None or (type(minutes) is int and 5 <= minutes <= 7 * 1440)):
        return 400, {"ok": False, "message": "That request didn't make sense."}
    req = {"id": uuid.uuid4().hex, "action": action, "area": area, "minutes": minutes, "at": time.time()}
    REQUEST.parent.mkdir(parents=True, exist_ok=True)
    tmp = REQUEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(req), encoding="utf-8")
    os.replace(tmp, REQUEST)
    return 200, {"ok": True, "id": req["id"]}
