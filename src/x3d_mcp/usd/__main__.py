"""python -m x3d_mcp.usd: the same path from a command line, for one file or many.

    python -m x3d_mcp.usd usd  model.x3d [more.x3d ...] -o assets
    python -m x3d_mcp.usd x3d  assets/model/model.usd -o back
    python -m x3d_mcp.usd trip model.x3d
    python -m x3d_mcp.usd note model.x3d --author "..." --license "..." --category "..." --qcode Q1420 -o model.x3d
"""
from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path


def _facts(a) -> dict:
    return {k: getattr(a, k) for k in ("author", "license", "category", "qcode", "asset_type") if getattr(a, k, None)}


def _one(job):
    from x3d_mcp.usd import cross
    mode, path, kw = job
    t, p = time.time(), Path(path)
    try:
        if mode == "usd":
            r = cross.to_usd(p.read_bytes(), base_dir=p.parent, source=p.name, **kw)
        elif mode == "trip":
            r = cross.round_trip(p.read_bytes(), base_dir=p.parent, source=p.name, **kw)
        else:
            r = cross.to_x3d(p, **kw)[2]
        r["seconds"] = round(time.time() - t, 1)
        return path, r
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop a batch
        return path, {"error": f"{type(exc).__name__}: {exc}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m x3d_mcp.usd", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    for mode, help_ in (("usd", "X3D to SimReady USD"), ("x3d", "USD to X3D"), ("trip", "there and back, measured"), ("note", "write facts into an X3D file")):
        p = sub.add_parser(mode, help=help_)
        p.add_argument("files", nargs="+" if mode != "note" else 1)
        p.add_argument("-o", "--out", default="." if mode in ("usd", "x3d") else None)
        p.add_argument("--json", action="store_true", help="print the full report")
        if mode != "x3d":
            for f in ("--author", "--license", "--category", "--qcode", "--asset-type"):
                p.add_argument(f)
            p.add_argument("--forward")
        if mode in ("usd", "trip"):
            p.add_argument("--colors", choices=("auto", "srgb", "linear"), default="auto")
            p.add_argument("--only", default="", help="DEF of one node to take out of the scene")
            p.add_argument("--kind", choices=("auto", "dynamic", "kinematic", "static"), default="auto")
            p.add_argument("--mass", type=float)
            p.add_argument("--density", type=float)
            p.add_argument("--collider", choices=("auto", "hull", "compound", "box", "mesh", "none"), default="auto")
        if mode in ("usd", "x3d"):
            p.add_argument("--overwrite", action="store_true")
            p.add_argument("--jobs", type=int, default=1, help="files at the same time")
        if mode == "usd":
            p.add_argument("--usdz", action="store_true")
            p.add_argument("--no-check", action="store_true", help="skip NVIDIA's validator")
            p.add_argument("--no-trial", action="store_true", help="skip the MuJoCo drop test")
        if mode == "note":
            p.add_argument("--colorspace", choices=("srgb", "linear"), default="")
    a = ap.parse_args(argv)
    from x3d_mcp.usd import INSTALL_HINT, usd_available
    from x3d_mcp.usd.cross import annotate, to_json
    if a.mode == "note":
        p = Path(a.files[0])
        doc, done = annotate(p.read_bytes(), _facts(a), forward=a.forward or "", colorspace=a.colorspace)
        if a.out:
            Path(a.out).write_text(doc, encoding="utf-8")
        else:
            sys.stdout.write(doc)
        print("\n".join(done) or "nothing to change", file=sys.stderr)
        return 0
    if not usd_available():
        print(INSTALL_HINT, file=sys.stderr)
        return 2
    kw = {}
    if a.mode in ("usd", "trip"):
        kw = dict(facts=_facts(a), forward=a.forward, colors=a.colors, only=a.only, kind=a.kind, mass=a.mass, density=a.density, collider=a.collider)
    if a.mode in ("usd", "x3d"):
        kw.update(out_dir=a.out, overwrite=a.overwrite)
    if a.mode == "usd":
        kw.update(usdz=a.usdz, check=not a.no_check, trial=not a.no_trial)
    jobs = [(a.mode, f, kw) for f in a.files]
    n = min(getattr(a, "jobs", 1), len(jobs))
    bad = 0
    with ProcessPoolExecutor(n) if n > 1 else _Here() as pool:
        for path, r in pool.map(_one, jobs):
            bad += "error" in r or r.get("agrees") is False or (r.get("simready") or {}).get("passed") is False or not r.get("read_back", {"agrees": True})["agrees"]
            print(to_json({"file": path, **r}) if a.json else _line(path, r), flush=True)
    return 1 if bad else 0


class _Here:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    map = staticmethod(map)


def _line(path, r) -> str:
    if "error" in r:
        return f"{path}: {r['error']}"
    bits = []
    if "simready" in r:
        s = r["simready"]
        bits.append("not judged (validator not installed)" if not s.get("available") else f"passes {s['profile']} {s['version']}" if s["passed"] else f"does not pass {s['profile']}: {', '.join(s.get('blocking') or [s.get('why', '?')])}")
    if "read_back" in r:
        bits.append(f"read back {r['read_back']['checks']} checks agree")
    if "again" in r:
        bits.append(f"there and back {r['again']['checks']} checks agree")
    if "trial" in r and r["trial"].get("ok") is not None:
        bits.append("lands in MuJoCo" if r["trial"]["ok"] else "fails in MuJoCo")
    if "mass_kg" in r:
        bits.append(f"{r['mass_kg']:.6g} kg")
    if r.get("missing_facts"):
        bits.append("missing " + ", ".join(r["missing_facts"]))
    return f"{path}: " + "; ".join(bits) + f" ({r.get('seconds', 0)} s)\n  -> {r.get('usd') or r.get('x3d') or r.get('summary', '')}"


if __name__ == "__main__":
    raise SystemExit(main())
