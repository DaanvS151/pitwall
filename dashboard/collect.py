"""Command-line view of the dashboard: the money gates plus source status, as text or JSON. Read-only.

    python3 collect.py                 # on pitwall (same env as the service)
    python3 collect.py --json
    python collect.py --dev            # laptop: pitwall-side sources over `ssh pitwall`, Oracle via the CLI session
    python collect.py --dev --wait-oracle   # also wait for the Oracle job instead of showing the cached file
"""
import argparse
import json
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--json", action="store_true")
    p.add_argument("--dev", action="store_true", help="laptop mode (ssh pitwall, OCI session token)")
    p.add_argument("--wait-oracle", action="store_true")
    a = p.parse_args()
    if a.dev:
        os.environ.setdefault("DASH_DEV_SSH", "pitwall")
        os.environ.setdefault("DASH_OCI_AUTH", "security_token")
    sys.path.insert(0, str(HERE))
    import sources

    if a.wait_oracle:
        sources.oracle(force=True)
        proc = sources._oracle_job["proc"]
        if proc:
            proc.wait(timeout=300)
    s = sources.summary()
    if a.json:
        print(json.dumps(s, indent=1))
        return
    icon = {"green": "OK    ", "amber": "WATCH ", "red": "DANGER", "grey": "?     "}
    print(f"Pitwall money gates  {time.strftime('%Y-%m-%d %H:%M')}")
    for g in s["gates"]:
        used = "no data" if g["used"] is None else (
            f"{g['used'] / 1e9:.2f} GB of {g['limit'] / 1e12:.0f} TB" if g["unit"] == "bytes" and g["limit"] >= 1e12 else
            f"{g['used'] / 1e9:.2f} of {g['limit'] / 1e9:.0f} GB" if g["unit"] == "bytes" else
            f"${g['used']:.3f} of ${g['limit']:.2f}" if g["unit"] == "USD" else
            f"{g['used']:g} {g['unit']}" if g["id"] == "oci_cost" else f"{g['used']:g} of {g['limit']:g} {g['unit']}")
        extra = [f"{g['pct']:.1f}%" if g["pct"] is not None and g["id"] not in ("oci_cost", "oci_vpu") else "",
                 f"-> {g['projected_pct']:.0f}% projected" if g["projected_pct"] is not None else "",
                 "full, still free" if g["full"] else "", "estimate" if g["estimate"] else ""]
        print(f"  {icon[g['state']]} {g['group']:<10} {g['title']:<26} {used:<28} {' '.join(x for x in extra if x)}")
    print("Sources:")
    for n, v in s["sources"].items():
        age = f"{(time.time() - v['at']) / 60:.0f} min old" if v.get("at") else "no data"
        print(f"  {n:<12} {age}{'  ERROR ' + v['error'] if v.get('error') else ''}{'  (refreshing)' if v.get('refreshing') else ''}")


if __name__ == "__main__":
    main()
