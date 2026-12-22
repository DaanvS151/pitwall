#!/usr/bin/env python3
"""Sonarr on MEDIASERVER: refuse season packs that are too big.

On 2026-12-19 Sonarr took an 81.2 GB pack of Yu Yu Hakusho season 1 (25 episodes). Its own size limit counts per
minute, so a season that long may be 88 GB. This adds a custom format, "Season pack too big", that matches season packs
and batches of episodes over a ceiling, and scores it below the minimum of every quality profile in use, so Sonarr
refuses them. Single episodes, downloads already in the queue and everything on disk stay as they are.

    season_pack_limit.py            look only: what is there now, and exactly what --apply would change
    season_pack_limit.py --apply    save what is there, then make the change (safe to repeat)
    season_pack_limit.py --undo     put it back

    --ceiling 40    the biggest season pack allowed, in GB as Sonarr counts them (1 GB = 1024 MB)
    --caps          also lower Sonarr's limit per minute for 1080p (CAPS below). That one counts for single episodes
                    too, so it is a separate choice, off unless you ask for it.

Written for Sonarr 4.0 and tested on 4.0.20.3014, the version on MEDIASERVER. It refuses anything but 4.0: Sonarr 5
keeps its size limits somewhere else. The API key is read from Sonarr's own config.xml, and never printed or saved.
What was there before goes into season_pack_limit.saved.json, next to this file.

Lives at C:\\Users\\MEDIASERVER\\pitwall-backup\\season_pack_limit.py (source: Pitwall repo, deploy/mediaserver/). The
commands and how to choose the ceiling: docs/inventory.md, MEDIASERVER. Standard library only.
"""
import argparse
import collections
import datetime
import http.client
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

NAME = "Season pack too big"
CEILING = 40        # GB, when --ceiling isn't given and the rule isn't there yet
SCORE = -10000      # like this server's other "reject" formats; the profiles' minimum is -1000
NO_LIMIT = 100000   # GB: Sonarr's size condition wants an upper end as well
CAPS = {"Bluray-1080p": 80, "HDTV-1080p": 100, "WEBDL-1080p": 110, "WEBRip-1080p": 110}   # MB per minute, for --caps
SEASONS = ((25, 24), (10, 60), (22, 45))   # episodes x minutes, to show what a ceiling means
GB = 1024 ** 3
CONFIG = pathlib.Path(os.environ.get("SONARR_CONFIG", r"C:\ProgramData\Sonarr\config.xml"))   # the variable: for tests
SAVED = pathlib.Path(__file__).resolve().with_name("season_pack_limit.saved.json")
TOUCHED = ("customformat", "qualityprofile", "qualitydefinition")   # the only settings this script changes


class Problem(Exception):
    """Why it stopped, in words."""


class Sonarr:
    """Sonarr's API on this machine. The key stays in here."""

    def __init__(self):
        try:
            cfg = ET.parse(CONFIG).getroot()
        except (OSError, ET.ParseError) as e:
            raise Problem(f"can't read Sonarr's settings file {CONFIG} ({e}).") from None
        port, base, self._key = ((cfg.findtext(k) or "").strip() for k in ("Port", "UrlBase", "ApiKey"))
        if not (port.isdigit() and self._key.isalnum()):
            raise Problem(f"{CONFIG} has no port or no API key that looks like Sonarr's.")
        self.url = "/".join(x for x in (f"http://127.0.0.1:{port}", base.strip("/"), "api/v3") if x)
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open   # no proxy ever sees the key

    def __call__(self, method, path, body=None):
        req = urllib.request.Request(f"{self.url}/{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Api-Key": self._key, "Content-Type": "application/json"})
        try:
            with self._open(req, timeout=60) as r:
                text = r.read()
            return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            said = " ".join(e.read().decode(errors="replace").split())[:300]
            raise Problem(f"Sonarr said no to {method} {path}: HTTP {e.code} {said}") from None
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise Problem(f"no proper answer from {self.url}/{path} ({e}). Is Sonarr running?") from None


def check(sonarr):
    """(version, number for a season pack, number for a batch), or a refusal when this isn't a Sonarr it knows. The
    numbers come from Sonarr itself: 4.0 has had the "Release Type" condition since 4.0.2.1262."""
    version, types = sonarr("GET", "system/status")["version"], {}
    if version.startswith("4.0."):
        types = {o["name"]: o["value"] for s in sonarr("GET", "customformat/schema")
                 if s["implementation"] == "ReleaseTypeSpecification" for f in s["fields"] for o in f["selectOptions"]}
    if not {"Season Pack", "Multi-Episode"} <= set(types):
        raise Problem(f"this is Sonarr {version}, and the script was written for Sonarr 4.0 (4.0.2.1262 or later), so "
                      f'it changes nothing. To take the rule out by hand: Settings > Custom Formats, delete "{NAME}".')
    return version, types["Season Pack"], types["Multi-Episode"]


def read(sonarr):
    return {what: sonarr("GET", what) for what in TOUCHED}


def rule(ceiling, pack, batch):
    """The custom format. Sonarr groups conditions by kind: either release type will do, the size is always needed."""
    def condition(name, kind, required, **values):
        return {"name": name, "implementation": kind, "negate": False, "required": required,
                "fields": [{"name": k, "value": v} for k, v in values.items()]}
    return {"name": NAME, "includeCustomFormatWhenRenaming": False, "specifications": [
        condition("Season pack", "ReleaseTypeSpecification", False, value=pack),
        condition("Batch of episodes", "ReleaseTypeSpecification", False, value=batch),
        condition("Over the ceiling", "SizeSpecification", True, min=ceiling, max=NO_LIMIT)]}


def conditions(fmt):
    return [(s["implementation"], s["negate"], s["required"], {f["name"]: f.get("value") for f in s["fields"]})
            for s in fmt["specifications"]]


def ceiling_of(fmt):
    return next((values["min"] for kind, _, _, values in conditions(fmt) if kind == "SizeSpecification"), None)


def mine(now):
    return next((f for f in now["customformat"] if f["name"] == NAME), None)


def low_enough(profile, live):
    """A score nothing good about a release can lift back over the profile's minimum."""
    good = sum(i["score"] for i in profile["formatItems"] if i["score"] > 0 and i["format"] != live["id"])
    return min(SCORE, profile["minFormatScore"] - good - 1)


def capped(size):
    """One quality's size limits with its cap from CAPS, or unchanged if it has none or is tighter already."""
    cap = CAPS.get(size["quality"]["name"])
    if not cap or 0 < (size.get("maxSize") or 0) <= cap:
        return size
    lower = {"preferredSize": cap} if (size.get("preferredSize") or 0) > cap else {}   # it may not be over the largest
    return {**size, "maxSize": cap, **lower}


def steps(now, used, wanted, caps):
    """All that still has to change: [(in words, method, path, body)]. Looking prints the words, --apply also sends the
    rest. A profile's body is None until the format exists: only then does Sonarr list it in the profiles."""
    out, live = [], mine(now)
    matches = f"release type Season Pack or Multi-Episode, and size over {ceiling_of(wanted):g} GB"
    if not live:
        out.append((f'new custom format "{NAME}": {matches} (at score 0, so without effect, in profiles not in use)',
                    "POST", "customformat", wanted))
    elif conditions(live) != conditions(wanted):
        out.append((f'custom format "{NAME}" becomes: {matches} (now {ceiling_of(live)})',
                    "PUT", f"customformat/{live['id']}", {**wanted, "id": live["id"]}))
    for p in now["qualityprofile"]:
        if p["id"] not in used:
            continue
        score, body = low_enough(p, live or {"id": None}), None
        if live:
            if score in (i["score"] for i in p["formatItems"] if i["format"] == live["id"]):
                continue
            body = {**p, "formatItems": [dict(i, score=score) if i["format"] == live["id"] else i
                                         for i in p["formatItems"]]}
        out.append((f'profile "{p["name"]}": score {score} for it, below the minimum there ({p["minFormatScore"]})',
                    "PUT", f"qualityprofile/{p['id']}", body))
    for size in now["qualitydefinition"] if caps else []:
        new = capped(size)
        words = [f"{word} {size.get(k) or 'unlimited'} becomes {new[k]} MB per minute"
                 for word, k in (("largest", "maxSize"), ("preferred", "preferredSize")) if new.get(k) != size.get(k)]
        if words:
            out.append((f"{size['title']}: {', '.join(words)}", "PUT", f"qualitydefinition/{size['id']}", new))
    return out


def show(version, now, series, lists, ceiling):
    """What is there now, and what the ceiling means. In use = some series or import list has the profile."""
    print(f"Sonarr {version}\n\nProfiles in use:")
    count, listed = collections.Counter(s["qualityProfileId"] for s in series), {x["qualityProfileId"] for x in lists}
    spare, qualities = [], set()
    for p in now["qualityprofile"]:
        if not count[p["id"]] and p["id"] not in listed:
            spare.append(p["name"])
            continue
        print(f"  {p['name']} (id {p['id']}): {count[p['id']]} series{', an import list' if p['id'] in listed else ''}")
        qualities |= {q["quality"]["name"] for i in p["items"] if i["allowed"] for q in i["items"] or [i]}
    print(f"  not in use, left alone: {', '.join(spare) or 'none'}")

    print("\nSize limits now, in MB per minute (smallest / preferred / largest):")
    same = collections.defaultdict(list)
    for d in now["qualitydefinition"]:
        if d["quality"]["name"] in qualities:
            same[tuple(d.get(k) for k in ("minSize", "preferredSize", "maxSize"))].append(d["title"])
    for limits, names in same.items():
        print(f"  {' / '.join('none' if x is None else f'{x:g}' for x in limits)}: {', '.join(names)}")

    big = sorted(((s["statistics"]["sizeOnDisk"] / GB, show["title"], s["seasonNumber"],
                   s["statistics"]["episodeFileCount"])
                  for show in series for s in show["seasons"] if s.get("statistics")), reverse=True)
    big = [row for row in big if row[0] > ceiling]
    print(f"\nSeasons on disk over {ceiling:g} GB: {len(big) or 'none'}{'. They stay.' if big else ''}")
    for gb, title, number, files in big[:15]:
        print(f"  {gb:.1f} GB  {title}, season {number} ({files} files, {gb / max(files, 1):.1f} GB each)")
    if len(big) > 15:
        print(f"  and {len(big) - 15} smaller ones")

    print(f"\n{ceiling:g} GB for a whole season is, per episode:")
    for episodes, minutes in SEASONS:
        rate = ceiling * GB * 8 / (episodes * minutes * 60) / 1e6
        print(f"  {episodes} x {minutes} min: {ceiling / episodes:.1f} GB ({rate:.1f} Mbit/s)")


def save(record):
    tmp = SAVED.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SAVED)


def load():
    """What was saved, or None: no file, or a damaged one."""
    try:
        return json.loads(SAVED.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def apply(sonarr, version, now, todo, caps):
    record = load() or {"saved": f"{datetime.datetime.now():%Y-%m-%d %H:%M}", "sonarr": version, "before": now,
                        "caps": {}}
    for size in now["qualitydefinition"] if caps else []:
        if capped(size) != size:
            record["caps"][str(size["id"])] = {"was": size, "set": capped(size)}
    save(record)
    try:
        for _ in range(2):   # the format first (Sonarr then lists it in every profile), its scores second
            for _, method, path, body in todo(read(sonarr)):
                if body:
                    sonarr(method, path, body)
        left = todo(read(sonarr))
    except Problem as e:
        raise Problem(f"{e}\nPart of the change may be in: --apply again finishes it, --undo takes it out.") from None
    if left:
        raise Problem(f"Sonarr didn't keep this: {'; '.join(words for words, *_ in left)}. --undo takes the rest out.")


def undo(sonarr, now):
    record = load()
    if not record:
        raise Problem(f"there is no readable {SAVED.name} next to this script, so there is nothing to put back. If the "
                      f'rule is on, delete "{NAME}" in Sonarr (Settings > Custom Formats). What --caps lowered is '
                      "under Settings > Quality.")
    live = mine(now)
    if live:
        # Sonarr takes it out of every profile itself, but a profile with no other format then loses its minimum score
        # as well. Those go into the file first: if this stops halfway, the next --undo still knows them.
        record["alone"] = [{**p, "formatItems": []} for p in now["qualityprofile"] if len(p["formatItems"]) == 1]
        save(record)
        sonarr("DELETE", f"customformat/{live['id']}")
        print(f'Removed: custom format "{NAME}" and its scores.')
    for was in record.get("alone", []):
        if sonarr("GET", f"qualityprofile/{was['id']}") != was:
            sonarr("PUT", f"qualityprofile/{was['id']}", was)
    for size in now["qualitydefinition"]:
        cap = record["caps"].get(str(size["id"]))
        if cap and size == cap["set"]:   # not if someone has changed it since
            sonarr("PUT", f"qualitydefinition/{size['id']}", cap["was"])
            print(f"Put back: {size['title']}, largest {cap['was'].get('maxSize') or 'unlimited'} MB per minute.")
    after, differ = read(sonarr), []
    for kind in TOUCHED:
        was, here = ({x["id"]: x for x in state[kind]} for state in (record["before"], after))
        differ += [here.get(i) or was[i] for i in {**was, **here} if was.get(i) != here.get(i)]
    SAVED.replace(SAVED.with_name("season_pack_limit.undone.json"))
    if differ:
        print(f"Changed since {record['saved']} by something else, and left as they are now: "
              f"{', '.join(x.get('name') or x['title'] for x in differ)}.")
    else:
        print(f"Custom formats, profiles and size limits are exactly as they were on {record['saved']}.")


def main():
    ap = argparse.ArgumentParser(description="Sonarr: refuse season packs over a ceiling. On its own it only looks.")
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--apply", action="store_true", help="save what is there, then make the change")
    how.add_argument("--undo", action="store_true", help="put it back")
    ap.add_argument("--ceiling", type=float, metavar="GB",
                    help=f"biggest season pack allowed (default: what is on now, or {CEILING})")
    ap.add_argument("--caps", action="store_true",
                    help="also lower the limit per minute for 1080p (single episodes too)")
    args = ap.parse_args()
    if args.undo and (args.caps or args.ceiling is not None):
        ap.error("--undo puts everything back, the rule and the caps, so it goes without --caps or --ceiling")
    if args.ceiling is not None and not 1 <= args.ceiling <= 1000:
        ap.error("--ceiling is in GB, from 1 to 1000")
    sys.stdout.reconfigure(errors="replace")   # the console's code page can't show every title

    sonarr = Sonarr()
    version, pack, batch = check(sonarr)
    now = read(sonarr)
    if args.undo:
        return undo(sonarr, now)
    ceiling = args.ceiling or (mine(now) and ceiling_of(mine(now))) or CEILING
    series, lists = sonarr("GET", "series"), sonarr("GET", "importlist")
    show(version, now, series, lists, ceiling)

    used, wanted = {x["qualityProfileId"] for x in series + lists}, rule(ceiling, pack, batch)

    def todo(state):
        return steps(state, used, wanted, args.caps)

    changes = todo(now)
    if not changes:
        print(f"\nNothing to change: the rule is on, at {ceiling:g} GB.")
        return
    if mine(now) and not load():
        raise Problem(f'there is a custom format "{NAME}" already, but no readable {SAVED.name} next to this script '
                      "to say what was there before it. Delete the format in Sonarr (Settings > Custom Formats) and "
                      "--apply again.")
    if args.apply:
        apply(sonarr, version, now, todo, args.caps)
    print("\nChanged:" if args.apply else "\n--apply would change this, and nothing else:")
    for words, *_ in changes:
        print(f"  - {words}")
    if args.apply:
        print(f"Checked: Sonarr has it all. --undo puts it back; what was there is in {SAVED}.")


if __name__ == "__main__":
    try:
        main()
    except (Problem, OSError) as e:   # OSError: the saved file can't be written
        sys.exit(f"Stopped: {e}")
