"""A drop test on MuJoCo, built from an Asset that was read back from the USD: an engine that shares no code with the
writer has to accept the masses, inertias, colliders and joints, and the thing has to come to rest on a floor.

    drop(asset, seconds=3) -> {"ok", "settled", "mass_kg", "deepest_overlap_m", ...}"""
from __future__ import annotations

import math
from xml.sax.saxutils import escape

import numpy as np

from x3d_mcp.usd import meshes
from x3d_mcp.usd.frames import inv_rigid, mat_quat, principal
from x3d_mcp.usd.model import Asset


def _v(xs) -> str:
    return " ".join(f"{float(x):.10g}" for x in xs)


def _place(m) -> str:
    return f'pos="{_v(m[:3, 3])}" quat="{_v(mat_quat(m[:3, :3]))}"'


def to_mjcf(asset: Asset, *, floor=True, gravity=(0, 0, -9.81), timestep=0.002, lift=0.0):
    """(MJCF text, notes). Joints make a tree; a joint that would close a loop becomes a constraint."""
    assets, notes, tail, contact = [], [], [], []
    children, used = {}, set()
    by = {b.name: b for b in asset.bodies}
    place = {b.name: b.pose for b in asset.bodies}
    moving = [b.name for b in asset.bodies if b.kind == "dynamic"]
    parent = {}
    todo = [n for n in by if n not in moving]                              # whatever cannot move holds the rest
    seen = set(todo)
    held = {}
    for j in asset.joints:
        for x, y in ((j.a, j.b), (j.b, j.a)):
            if x not in moving and y in moving:
                held.setdefault(x, []).append((j, y))
    links = {}
    for j in asset.joints:
        if j.a in moving and j.b in moving:
            links.setdefault(j.a, []).append((j, j.b))
            links.setdefault(j.b, []).append((j, j.a))
    queue = [(None, j, y) for ends in held.values() for j, y in ends]
    starts = [n for n in moving]
    while queue or starts:
        if not queue:
            n = starts.pop(0)
            if n in seen:
                continue
            seen.add(n)
            parent[n] = (None, None)
            children.setdefault(None, []).append(n)
            queue += [(n, j, y) for j, y in links.get(n, [])]
            continue
        p, j, n = queue.pop(0)
        if n in seen:
            continue
        seen.add(n)
        used.add(id(j))
        parent[n] = (p, j)
        children.setdefault(p, []).append(n)
        queue += [(n, k, y) for k, y in links.get(n, [])]
    count = [0]

    def geom(c, base):
        m = base @ c.pose
        f = c.surface
        rub = f'friction="{max(f.static_friction, 1e-3):.6g} 0.005 0.0001"' if f else ""
        flags = "" if c.enabled else ' contype="0" conaffinity="0"'
        s = c.size
        if c.kind == "cone":
            h = meshes.moved(meshes.lathe(s[0], 0, s[1]), np.array([[1.0, 0, 0], [0, 0, -1], [0, 1, 0]]))
            solids = [(h.points, h.tris)]
        elif c.kind == "hull":
            solids = [(c.points, c.tris)]
        elif c.kind == "mesh":
            w, _ = meshes.clean(meshes.Mesh(c.points, c.tris, np.zeros((len(c.tris), 3, 3))))
            solids = meshes.compound(w.points, w.tris, .03, 16)
            notes.append("exact triangle colliders stand in as convex pieces: MuJoCo closes every mesh to its hull")
        else:
            size = {"box": lambda: np.asarray(s) / 2, "sphere": lambda: s[:1], "capsule": lambda: (s[0], s[1] / 2), "cylinder": lambda: (s[0], s[1] / 2)}[c.kind]()
            return [f'<geom type="{c.kind}" size="{_v(size)}" {_place(m)} {rub}{flags}/>']
        out = []
        for p, _ in solids:
            if len(p) < 4 or meshes.hull(p) is None:
                continue
            count[0] += 1
            assets.append(f'<mesh name="m{count[0]}" vertex="{_v(np.asarray(p).ravel())}"/>')
            out.append(f'<geom type="mesh" mesh="m{count[0]}" {_place(m)} {rub}{flags}/>')
        return out

    index = {n: f"b{i}" for i, n in enumerate(by)}

    def body(n) -> list:
        b, (p, j) = by[n], parent[n]
        up = place[p] if p else np.eye(4)
        m = inv_rigid(up) @ place[n]
        if p is None and j is None:
            m = m.copy()
            m[2, 3] += lift
        out = [f'<body name="{index[n]}" {_place(m)}>']
        if j is None:
            out.append("<freejoint/>")
        else:
            f = inv_rigid(place[n]) @ j.frame
            sign = 1.0 if j.b == n else -1.0                               # the angle is the second body's against the first
            damp = f'damping="{(j.drive or {}).get("damping", 0):.6g}" stiffness="{(j.drive or {}).get("stiffness", 0):.6g}"'
            lim = "" if j.lower is None else f' limited="true" range="{_v((j.lower, j.upper))}"'
            if j.kind == "hinge":
                out.append(f'<joint type="hinge" pos="{_v(f[:3, 3])}" axis="{_v(f[:3, 0] * sign)}" {damp}{lim}/>')
            elif j.kind == "slider":
                out.append(f'<joint type="slide" axis="{_v(f[:3, 0] * sign)}" {damp}{lim}/>')
            elif j.kind == "ball":
                out.append(f'<joint type="ball" pos="{_v(f[:3, 3])}"/>')
            elif j.kind == "universal":
                out.append(f'<joint type="hinge" pos="{_v(f[:3, 3])}" axis="{_v(f[:3, 0])}"{lim}/>')
                out.append(f'<joint type="hinge" pos="{_v(f[:3, 3])}" axis="{_v(f[:3, 1])}"/>')
        d, q = principal(b.inertia)
        out.append(f'<inertial mass="{b.mass:.12g}" pos="{_v(b.com)}" quat="{_v(q)}" diaginertia="{_v(d)}"/>')
        for c in b.colliders:
            out += geom(c, np.eye(4))
        for k in children.get(n, []):
            out += body(k)
        return out + ["</body>"]

    world = []
    for b in asset.bodies:
        if b.kind != "dynamic":
            for c in b.colliders:
                world += geom(c, b.pose)
    for n in children.get(None, []):
        world += body(n)
    for j in asset.joints:
        ends = [x for x in (j.a, j.b) if x in moving]
        if len(ends) == 2:
            contact.append(f'<exclude body1="{index[ends[0]]}" body2="{index[ends[1]]}"/>')
        if id(j) in used or not ends:
            continue
        a = ends[0]
        other = index[ends[1]] if len(ends) == 2 else "world"
        at = (inv_rigid(place[a]) @ np.array([*j.frame[:3, 3], 1.0]))[:3]
        if j.kind == "fixed":
            tail.append(f'<weld body1="{index[a]}" body2="{other}"/>')
        elif j.kind == "slider":
            notes.append(f"slider {j.name} closes a loop and is not in the trial")
        else:
            tail.append(f'<connect body1="{index[a]}" body2="{other}" anchor="{_v(at)}"/>')
            if j.kind == "hinge":
                far = (inv_rigid(place[a]) @ np.array([*(j.frame[:3, 3] + .1 * j.frame[:3, 0]), 1.0]))[:3]
                tail.append(f'<connect body1="{index[a]}" body2="{other}" anchor="{_v(far)}"/>')
    lo, hi = asset.bounds()
    size = float((hi - lo).max())
    ground = f'<geom name="floor" type="plane" size="{_v((20 * size + 1, 20 * size + 1, 1))}" pos="{_v(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]))}"/>' if floor else ""
    text = (f'<mujoco model="{escape(asset.name, {chr(34): ""})}"><compiler angle="radian" boundmass="0" boundinertia="0" balanceinertia="false"/>'
            f'<option timestep="{timestep}" gravity="{_v(gravity)}" integrator="implicitfast"/><size memory="256M"/>'
            f'<statistic extent="{max(size, 1e-3):.6g}"/><asset>{"".join(assets)}</asset><worldbody>{ground}{"".join(world)}</worldbody>'
            f'<contact>{"".join(contact)}</contact><equality>{"".join(tail)}</equality></mujoco>')
    return text, sorted(set(notes))


def drop(asset: Asset, seconds=3.0, height=None) -> dict:
    """Let the asset fall a little onto a floor and see that it lands, does not sink and comes to rest."""
    try:
        import mujoco
    except ImportError:
        return {"available": False, "ok": None, "why": "MuJoCo is not installed: pip install mujoco"}
    moving = [b for b in asset.bodies if b.kind == "dynamic"]
    if not moving:
        return {"available": True, "ok": None, "why": "nothing in this asset moves"}
    lo, hi = asset.bounds()
    size = float((hi - lo).max())
    height = min(0.05, .05 * size) if height is None else height
    has_static = any(b.kind != "dynamic" for b in asset.bodies)
    step = min(0.002, max(1e-4, 0.02 * math.sqrt(size / 9.81)))
    text, notes = to_mjcf(asset, floor=not has_static or bool(lo[2] > -1e9), timestep=step, lift=0.0 if asset.joints and has_static else height)
    try:
        m = mujoco.MjModel.from_xml_string(text)
    except ValueError as exc:
        return {"available": True, "ok": False, "why": f"MuJoCo refuses the model: {exc}"[:600]}
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    start = float(-min((c.dist for c in d.contact[:d.ncon]), default=0.0))
    deepest, bad = 0.0, False
    n = min(int(seconds / step), 60_000)
    speeds = []
    for i in range(n):
        mujoco.mj_step(m, d)
        if i % 20 == 0:
            if not np.isfinite(d.qpos).all() or d.warning[mujoco.mjtWarning.mjWARN_BADQACC].number:
                bad = True
                break
            deepest = max([deepest] + [-c.dist for c in d.contact[:d.ncon]])
            if i > n * 2 // 3:
                speeds.append(float(np.abs(d.cvel[1:, 3:]).max()))
    mass = float(m.body_mass[1:].sum())
    stated = float(sum(b.mass for b in moving))
    free = {mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, f"b{i}"): b for i, b in enumerate(asset.bodies)
            if b.kind == "dynamic" and b.colliders and not any(c.enabled for c in b.colliders)}
    notes += [f"{b.name} falls freely: the file switches its collision off" for b in free.values()]
    low = float(min((d.xipos[k][2] for k in range(1, m.nbody) if k not in free), default=0.0))
    fell = low < lo[2] - .5 * size
    rest = float(np.median(speeds)) if speeds else float("nan")
    ok = not bad and not fell and abs(mass - stated) <= 1e-5 * stated
    return {"available": True, "ok": ok, "engine": f"MuJoCo {mujoco.__version__}", "seconds": round(n * step, 3), "bodies": m.nbody - 1, "colliders": m.ngeom,
            "degrees_of_freedom": m.nv, "mass_kg": mass, "mass_in_usd_kg": stated, "blew_up": bad, "fell_through": bool(fell),
            "overlap_at_start_m": round(max(0.0, start), 6), "deepest_overlap_m": round(float(deepest), 6), "speed_at_end_m_s": round(rest, 6),
            "settled": bool(rest < .05 * math.sqrt(9.81 * size)), "notes": notes}


__all__ = ["to_mjcf", "drop"]
