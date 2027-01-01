"""What a crossing kept: two Assets, read by different code, measured against each other.

    compare(before, after) -> {"same": bool, "checks": [{what, before, after, off, limit, ok}], "changed": [...]}

Lengths are judged against the size of the thing (float32 points hold about one part in ten million)."""
from __future__ import annotations

import hashlib
import math
import re

import numpy as np

from x3d_mcp.usd import meshes
from x3d_mcp.usd.model import Asset


def _key(name) -> str:
    return re.sub(r"_body$", "", re.sub(r"\W", "_", name or "").strip("_").lower())


def _base(name) -> str:
    """A look's name without the number a writer adds when two looks share a name."""
    return re.sub(r"_\d+$", "", _key(name))


def _pairs(a, b):
    """Items of the same name together, whatever is left by its place in the list."""
    left, out, rest = {}, [], []
    for x in b:
        left.setdefault(_key(x.name), []).append(x)
    for x in a:
        hit = left.get(_key(x.name))
        if hit:
            out.append((x, hit.pop(0)))
        else:
            rest.append(x)
    more = [x for v in left.values() for x in v]
    return out + list(zip(rest, more)), rest[len(more):], more[len(rest):]


def _surface(asset):
    """Area, centroid and second moments of all that is seen, each per material too: what the eye would weigh."""
    total, by = [], {}
    for _, _, p, m in asset.parts():
        q = p.mesh.points @ m[:3, :3].T + m[:3, 3]
        s = meshes.surface_properties(q, p.mesh.tris)
        total.append(s)
        k = _base(p.material.name) if p.material else ""
        by[k] = by.get(k, 0.0) + s[0]
    from x3d_mcp.usd.frames import combine
    return combine(total), by


def _count(d):
    return sum(len(p.mesh.tris) for _, _, p, _ in d.parts())


def _angle(r) -> float:
    return math.acos(min(1.0, max(-1.0, (np.trace(r) - 1) / 2)))


def _meta(asset):
    out = []
    for b, root, _ in asset.trees():
        out += list(b.metadata) if b else []
        for n, _ in root.walk():
            out += n.metadata
            for p in n.parts:
                out += p.metadata
    return sorted(repr(x) for x in out)


def _labels(asset):
    out = [(t, v) for t, vs in asset.labels.items() for v in vs]
    for b, root, _ in asset.trees():
        for d in ([b.labels] if b else []) + [x for n, _ in root.walk() for x in (n.labels, *(p.labels for p in n.parts))]:
            out += [(re.sub(r"\W", "_", t), v) for t, vs in d.items() for v in vs]
    return sorted(set(out))


def compare(a: Asset, b: Asset, tolerance=1e-4) -> dict:
    rows = []

    def row(what, before, after, off=0.0, limit=0.0):
        f = lambda v: [round(float(x), 9) for x in v] if isinstance(v, (tuple, list, np.ndarray)) and len(v) and not isinstance(v[0], (str, tuple)) else v  # noqa: E731
        off = float(off)
        rows.append({"what": what, "before": f(before), "after": f(after), "off": float(f"{off:.3g}"), "limit": float(f"{limit:.3g}"), "ok": bool(off <= limit)})

    def same(what, before, after):
        row(what, before, after, 0 if before == after else 1)

    (alo, ahi), (blo, bhi) = a.bounds(), b.bounds()
    size = max(float((ahi - alo).max()), 1e-9)
    near = tolerance * size
    row("size of the whole, metres", ahi - alo, bhi - blo, np.abs((ahi - alo) - (bhi - blo)).max(), near)
    row("place of the whole, metres", (alo + ahi) / 2, (blo + bhi) / 2, np.abs(alo + ahi - blo - bhi).max() / 2, near)
    (sa, ca, ia), pa = _surface(a)
    (sb, cb, ib), pb = _surface(b)
    row("surface area, m2", [sa], [sb], abs(sa - sb), tolerance * max(sa, 1e-300))
    row("centre of the surface, metres", ca, cb, np.abs(ca - cb).max(), near)
    row("spread of the surface (second moments), relative", [1.0], [float(np.trace(ib) / max(np.trace(ia), 1e-300))],
        np.abs(ia - ib).max() / max(np.abs(ia).max(), 1e-300), 4 * tolerance)
    row("triangles", _count(a), _count(b), abs(_count(a) - _count(b)), 1e-3 * _count(a))
    same("rigid bodies", len(a.bodies), len(b.bodies))
    both, gone, new = _pairs(a.bodies, b.bodies)
    for x, y in both:
        n = f"body {x.name}: "
        same(n + "kind", x.kind, y.kind)
        row(n + "place, metres", x.pose[:3, 3], y.pose[:3, 3], np.abs(x.pose[:3, 3] - y.pose[:3, 3]).max(), near)
        t = _angle(x.pose[:3, :3].T @ y.pose[:3, :3])
        row(n + "orientation, radians", 0.0, t, t, 1e-3)
        if x.kind != "static" and x.mass is not None:
            row(n + "mass, kg", [x.mass], [y.mass or 0.0], abs(x.mass - (y.mass or 0)), tolerance * x.mass)
            if x.com is not None and y.com is not None:
                row(n + "centre of mass, metres", x.com, y.com, np.abs(x.com - y.com).max(), near)
            if x.inertia is not None and y.inertia is not None:
                row(n + "inertia, kg m2", np.diag(x.inertia), np.diag(y.inertia), np.abs(x.inertia - y.inertia).max(), 10 * tolerance * np.abs(x.inertia).max())
        if x.colliders or y.colliders:
            same(n + "collision shapes", _kinds(x), _kinds(y))
            va, vb = _room(x), _room(y)
            row(n + "room the collision shapes take, m3", [va], [vb], abs(va - vb), max(10 * tolerance * va, 1e-12))
            fa, fb = ([(c.surface.static_friction, c.surface.dynamic_friction, c.surface.restitution) for c in z.colliders if c.surface] for z in (x, y))
            if fa:
                m = np.mean(fa, 0), (np.mean(fb, 0) if fb else np.zeros(3))
                row(n + "friction (still, sliding) and bounce", *m, np.abs(m[0] - m[1]).max(), 1e-4)
    for x in gone:
        row(f"body {x.name}", "there", "missing", 1)
    for x in new:
        row(f"body {x.name}", "not there", "new", 1)
    same("joints", len(a.joints), len(b.joints))
    both, gone, new = _pairs(a.joints, b.joints)
    for x, y in both:
        n = f"joint {x.name}: "
        same(n + "kind", x.kind, y.kind)
        same(n + "bodies", [_key(x.a), _key(x.b)], [_key(y.a), _key(y.b)])
        row(n + "anchor, metres", x.frame[:3, 3], y.frame[:3, 3], np.abs(x.frame[:3, 3] - y.frame[:3, 3]).max(), near)
        if x.kind in ("hinge", "slider", "universal"):
            row(n + "axis", x.frame[:3, 0], y.frame[:3, 0], np.abs(x.frame[:3, 0] - y.frame[:3, 0]).max(), 1e-4)
            lim = [(0.0 if v is None else v) for v in (x.lower, x.upper, y.lower, y.upper)]
            row(n + "limits", ["none"] if x.lower is None else lim[:2], ["none"] if y.lower is None else lim[2:],
                1 if (x.lower is None) != (y.lower is None) else max(abs(lim[0] - lim[2]), abs(lim[1] - lim[3])), 1e-4 * max(1, abs(lim[0]), abs(lim[1])))
        if x.drive or y.drive:
            d = {k: ((x.drive or {}).get(k, 0.0), (y.drive or {}).get(k, 0.0)) for k in {*(x.drive or {}), *(y.drive or {})}}
            row(n + "drive", sorted((x.drive or {}).items()), sorted((y.drive or {}).items()), max(abs(p - q) / max(abs(p), abs(q), 1e-9) for p, q in d.values()), 1e-4)
    for x in gone + new:
        row(f"joint {x.name}", "there" if x in gone else "not there", "missing" if x in gone else "new", 1)
    ma, mb = a.materials(), b.materials()
    same("materials", len(ma), len(mb))
    both, _, _ = _pairs(ma, mb)
    for x, y in both:
        n = f"material {x.name}: "
        va, vb = ([*m.color, m.roughness, m.metallic, m.opacity, *m.emissive] for m in (x, y))
        d = np.abs(np.array(va) - np.array(vb)).max()
        row(n + "colour, roughness, metalness, opacity, glow", va, vb, d, 2e-3)
        same(n + "pictures", _pictures(x), _pictures(y))
        if x.nonvisual:
            same(n + "what sensors see", list(x.nonvisual), list(y.nonvisual or ()))
    for k in dict.fromkeys(_base(x.name) for x, _ in both):
        row(f"looks named {k}: area they cover, m2", [pa.get(k, 0)], [pb.get(k, 0)], abs(pa.get(k, 0) - pb.get(k, 0)), tolerance * sa)
    la, lb = _labels(a), _labels(b)
    row("labels", len(la), len(lb), len([x for x in la if x not in lb]))
    xa, xb = _meta(a), _meta(b)
    row("metadata entries", len(xa), len(xb), len(set(xa) - set(xb)))
    row("provenance", sorted(set(a.facts) - {"features"}), sorted(set(b.facts) - {"features"}), len([k for k in a.facts if k != "features" and k != "contributor" and a.facts[k] != b.facts.get(k)]))
    if a.forward and b.forward:
        row("facing", a.forward, b.forward, np.abs(np.subtract(a.forward, b.forward)).max(), 1e-5)
    if a.bodies:
        row("gravity, m/s2", a.gravity, b.gravity, np.abs(np.subtract(a.gravity, b.gravity)).max(), 1e-3)
    same("views", len(a.views), len(b.views))
    am, bm = (sum(1 for _, r, _ in s.trees() for n, _ in r.walk() if n.anim) for s in (a, b))
    same("moving nodes", am, bm)
    if am and am == bm:
        ta, tb = ([n.anim for _, r, _ in s.trees() for n, _ in r.walk() if n.anim] for s in (a, b))
        worst = max((np.abs(np.interp(x[0], y[0], y[1][:, k]) - x[1][:, k]).max() for x, y in zip(ta, tb) for k in range(3)), default=0)
        row("paths of moving nodes, metres", 0.0, worst, worst, near)
    bad = [r for r in rows if not r["ok"]]
    return {"same": not bad, "checks": rows, "changed": bad, "passed": len(rows) - len(bad), "of": len(rows)}


def _kinds(b) -> dict:
    out = {}
    for c in b.colliders:
        out[c.kind] = out.get(c.kind, 0) + 1
    return dict(sorted(out.items()))


def _room(b) -> float:
    v = 0.0
    for c in b.colliders:
        s = c.size
        v += {"box": lambda: s[0] * s[1] * s[2], "sphere": lambda: 4 / 3 * math.pi * s[0] ** 3, "cylinder": lambda: math.pi * s[0] ** 2 * s[1],
              "capsule": lambda: math.pi * s[0] ** 2 * (s[1] + 4 / 3 * s[0]), "cone": lambda: math.pi * s[0] ** 2 * s[1] / 3,
              "hull": lambda: abs(meshes.solid_properties(c.points, c.tris)[0]), "mesh": lambda: meshes.surface_properties(c.points, c.tris)[0]}[c.kind]()
    return v


def _pictures(m) -> dict:
    return {k: hashlib.sha256(t.read()).hexdigest()[:16] for k, t in sorted(m.textures.items())}


def summary(report) -> str:
    """A few plain lines: how much was kept, then every difference."""
    lines = [f"{report['passed']} of {report['of']} checks agree" + ("." if report["same"] else "; what changed:")]
    lines += [f"- {r['what']}: {r['before']} became {r['after']}" for r in report["changed"][:40]]
    return "\n".join(lines)
