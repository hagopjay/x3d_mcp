"""What a simulator needs and the file may not say: one rigid body at least, masses, centres, inertias, colliders, friction.

    complete(asset, ...) -> asset, changed in place

Facts in the file always win. Everything filled in here is written to asset.assumed with the rule that was used, so a
reader can tell a measured mass from a guessed one, and the USD carries the same list."""
from __future__ import annotations

import re

import numpy as np

from x3d_mcp.usd import meshes
from x3d_mcp.usd.frames import combine, inertia_ok, inv_rigid, rot4
from x3d_mcp.usd.model import Asset, Body, Collider, Node, Surface

MAX_PIECES, BIG, PROP = 16, 20_000, 10.0
_FOLLOWS = "colliders made from the visible shape: one convex piece, or up to %d that follow it"
SKIN = 0.002                                                             # metres: thickness given to open surfaces
# kg/m3. First match wins, so the particular comes before the general.
DENSITY = (("honeycomb", 80), ("foam|polystyrene|styrofoam", 40), ("carbon|cfrp|epoxy", 1600), ("fibreglass|fiberglass|gfrp|glass.?fib", 1850),
           ("21700|18650|battery|cell", 2700), ("electronics|pcb", 1900), ("titan|ti-?6al", 4430), ("magnes", 1770),
           ("alumin|alsi|\\b[2-7]\\d{3}-?t\\d|^al\\b", 2700), ("copper|\\bcu\\b", 8960), ("brass", 8500), ("bronze", 8800), ("lead\\b", 11340),
           ("gold", 19300), ("silver", 10490), ("cast.?iron|\\biron\\b", 7200), ("steel|42crmo|22mnb|s235|s355|chrome", 7850),
           ("rubber|tyre|tire|elastomer", 1150), ("ptfe|teflon", 2200), ("abs|nylon|pla|petg|plastic|polym|pvc|acryl|plexi|polycarb", 1150),
           ("glass", 2500), ("concrete|cement", 2400), ("brick", 1900), ("granite|marble|stone|rock", 2700), ("ceramic|porcelain", 2400),
           ("oak|beech|hardwood", 720), ("wood|timber|pine|plywood", 550), ("cork", 200), ("cardboard|paper", 700), ("leather", 900),
           ("fabric|textile|cotton|wool", 300), ("water|coolant|skin|flesh|fruit|food", 1000), ("ice\\b", 917), ("sand|gravel|soil|dirt", 1600))
MASS_NAMES = {"mass": 1.0, "masskg": 1.0, "mass_kg": 1.0, "weightkg": 1.0, "weight_kg": 1.0, "massg": 1e-3, "mass_g": 1e-3}
DENSITY_NAMES = {"density", "densitykgm3", "density_kg_m3", "massdensity"}


def _meta(rows, names):
    """The first positive number under one of these names, sets included: (value, name)."""
    for r in rows:
        v = r.get("value")
        if r.get("type") == "Set":
            hit = _meta(v, names)
            if hit:
                return hit
        elif r.get("name", "").strip().lower() in names and v:
            try:
                x = float(v[0])
            except (TypeError, ValueError):
                continue
            if np.isfinite(x) and x > 0:
                return x, r["name"].strip().lower()
    return None


def _words(rows) -> str:
    out = []
    for r in rows:
        if r.get("type") == "Set":
            out.append(_words(r["value"]))
        elif "material" in r.get("name", "").lower() and r.get("type") == "String":
            out += [str(x) for x in r["value"]]
    return " ".join(x for x in out if x)


def density_of(text):
    for pattern, rho in DENSITY:
        if text and re.search(pattern, text, re.I):
            return float(rho)
    return None


def _shape_of(mesh):
    """(volume, centre, inertia at density 1) of a mesh: exact when closed, a thin skin when not."""
    if meshes.closed(mesh.tris):
        v, c, i = meshes.solid_properties(mesh.points, mesh.tris)
        if v > 0:
            return v, c, i, True
    a, c, i = meshes.surface_properties(mesh.points, mesh.tris)
    return a * SKIN, c, i * SKIN, False


def _turn(m, part):
    v, c, i = part
    return v, m[:3, :3] @ c + m[:3, 3], m[:3, :3] @ i @ m[:3, :3].T


def weigh(asset, body, density=None, total=None):
    """Fill body.mass, com and inertia from what the parts say."""
    rows = []                                                            # (volume, centre, inertia, stated mass share, density, was it named)
    stated_nodes, open_parts, guessed = 0, 0, 0

    def go(node, pose, words, rho, owner):
        nonlocal stated_nodes, open_parts, guessed
        words = " ".join(x for x in (_words(node.metadata), *node.labels.get("material", []), words) if x)
        r = _meta(node.metadata, DENSITY_NAMES)
        rho = r[0] if r else rho
        m = _meta(node.metadata, MASS_NAMES) if owner is None else None
        if m:
            owner = (id(node), m[0] * MASS_NAMES[m[1]])
            stated_nodes += 1
        for p in node.parts:
            said = " ".join(x for x in (*p.labels.get("material", []), *(p.material.labels.get("material", []) if p.material else []), _words(p.metadata), words,
                                        re.sub(r"[_\-.]+", " ", p.material.name) if p.material else "") if x)
            q = _meta(p.metadata, DENSITY_NAMES)
            d = density or (q[0] if q else rho) or density_of(said)
            mine = _meta(p.metadata, MASS_NAMES) if owner is None else None
            own = (id(p), mine[0] * MASS_NAMES[mine[1]]) if mine else owner
            stated_nodes += bool(mine)
            v, c, i, solid = _shape_of(p.mesh)
            open_parts += not solid
            guessed += d is None and own is None
            rows.append((*_turn(pose, (v, c, i)), own, d or 1000.0, d is not None))
        for ch in node.children:
            go(ch, pose @ ch.pose, words, rho, owner)

    go(body.root, body.root.pose, " ".join(body.labels.get("material", [])), None, None)
    rows = [r for r in rows if r[0] > 0]
    who = body.name
    if not rows:
        if body.mass is None:
            body.mass, body.mass_source = total or 1.0, "assumed" if not total else "given"
            if not total:
                asset.assume("a mass of 1 kg for bodies with nothing to weigh", who)
        if body.inertia is None:
            body.inertia = np.eye(3) * 0.01 * body.mass
            asset.assume("a small round inertia for bodies with no shape and none stated", who)
        body.com = np.zeros(3) if body.com is None else body.com
        return
    owners = {}
    for v, c, i, own, d, known in rows:
        if own:
            owners.setdefault(own[0], [own[1], 0.0])[1] += v * d
    parts, unstated = [], 0
    for v, c, i, own, d, known in rows:
        if own:
            k = own[1] and owners[own[0]][0] * d / owners[own[0]][1]      # a stated mass spread over its parts by volume and density
        elif owners:
            unstated += 1
            continue
        else:
            k = d
        parts.append((v * k, c, i * k))
    m, c, inertia = combine(parts)
    if body.mass is None and total is None:
        body.mass = m
        if owners:
            body.mass_source = f"sum of {stated_nodes} stated part masses"
            if unstated:
                asset.assume("parts that state no mass count for nothing beside parts that do", f"{unstated} in {who}")
        else:
            body.mass_source = "volume times density"
            if density:
                asset.assume(f"density {density:g} kg/m3, as given, to weigh bodies")
            elif guessed:
                asset.assume(f"density 1000 kg/m3 for parts whose material is not known, to weigh bodies ({guessed} of {len(rows)} parts); "
                             "say <MetadataDouble name=\"massKg\"/> or give a mass", who)
            else:
                asset.assume("mass from volume and the usual density of the named material", who)
            if open_parts:
                asset.assume(f"open surfaces weighed as a skin {SKIN * 1000:g} mm thick", who)
    elif body.mass is None:
        body.mass, body.mass_source = total, "given"
    inertia = inertia * (body.mass / m)
    if body.com is None:
        body.com = c
        if body.mass_source == "RigidBody.mass" and np.linalg.norm(c) > 1e-6:
            asset.assume("centre of mass from the shape (RigidBody states none)", who)
    if body.inertia is None:
        body.inertia = inertia
        if body.mass_source == "RigidBody.mass":
            asset.assume("inertia from the shape, scaled to the stated mass", who)
    w = np.linalg.eigvalsh(body.inertia)
    if not inertia_ok(body.inertia, 1e-9) or w[0] < 1e-6 * w[-1]:          # a flat sheet or a needle: engines divide by this
        floor = np.eye(3) * max(w[-1] * 1e-3, body.mass * 1e-10)
        body.inertia = body.inertia + floor


# ------------------------------------------------------------------------------------------------ colliders
def primitive(p):
    """The box, ball or upright cylinder that a cloud of hull points is, or None: (kind, size, pose)."""
    lo, hi = p.min(0), p.max(0)
    c, half = (lo + hi) / 2, (hi - lo) / 2
    size = float(half.max())
    if half.min() < 1e-3 * size or size <= 0:
        return None
    q = p - c
    on = np.abs(np.abs(q) - half) < 1e-4 * size
    if on.all() and len(np.unique(np.sign(q), axis=0)) == 8:
        return "box", tuple(2 * half), rot4(np.eye(3), c)
    r = np.linalg.norm(q, axis=1)
    if len(p) >= 24 and np.ptp(half) < 0.01 * size and np.ptp(r) < 0.01 * size:
        return "sphere", (float(r.max()),), rot4(np.eye(3), c)
    for ax in range(3):
        a, b = (ax + 1) % 3, (ax + 2) % 3
        rr = np.hypot(q[:, a], q[:, b])
        if len(p) >= 16 and abs(half[a] - half[b]) < 0.01 * size and np.ptp(rr) < 0.01 * float(rr.max()) and on[:, ax].all():
            turn = np.eye(3)[:, [a, b, ax]]                               # +Z along the axis
            return "cylinder", (float(rr.max()), float(2 * half[ax])), rot4(turn, c)
    return None


def _soup(body):
    """The body's surface in its own frame, light enough to cut up: connected pieces, big ones thinned."""
    solid, points, tris, at = [], [], [], 0
    for node, pose in body.root.walk():
        for p in node.parts:
            if p.collide and len(p.mesh.tris):
                solid.append((p.mesh.points @ pose[:3, :3].T + pose[:3, 3], p.mesh.tris))
    total = sum(len(t) for _, t in solid)
    for q, t in solid:
        if total > BIG:
            t, q = _thin(q, t, max(400, int(BIG * len(t) / total)))
        points.append(q)
        tris.append(t + at)
        at += len(q)
    return (np.concatenate(points), np.concatenate(tris)) if points else (np.zeros((0, 3)), np.zeros((0, 3), np.int64))


def _thin(p, t, want):
    """Snap points to a grid coarse enough to leave about `want` triangles; extreme points stay where they are."""
    lo, size, n = p.min(0), float(np.ptp(p, 0).max()) or 1.0, 256
    far = np.unique(np.concatenate([p.argmin(0), p.argmax(0)]))
    for _ in range(6):
        cell = np.round((p - lo) / size * n).astype(np.int64)
        _, first, inv = np.unique((cell[:, 0] << 40) | (cell[:, 1] << 20) | cell[:, 2], return_index=True, return_inverse=True)
        u = np.sort(inv.reshape(-1)[t], 1)
        whole = np.flatnonzero((u[:, 0] != u[:, 1]) & (u[:, 1] != u[:, 2]))
        _, one = np.unique((u[whole, 0] * len(first) + u[whole, 1]) * len(first) + u[whole, 2], return_index=True)
        if len(one) <= 1.3 * want or n <= 8:
            break
        n = max(8, int(n * min(0.8, (want / len(one)) ** 0.5)))
    q = p[first].copy()
    q[inv.reshape(-1)[far]] = p[far]
    return inv.reshape(-1)[t[whole[one]]], q


def enclose(asset, body, shape="auto", most=MAX_PIECES, tolerance=0.03):
    """Colliders for a body that states none."""
    if shape == "none":
        return
    if shape == "mesh" or (shape == "auto" and body.kind == "static"):
        for node, pose in body.root.walk():
            for p in node.parts:
                if p.collide and len(p.mesh.tris):
                    t = meshes.closed(p.mesh.tris) and primitive(p.mesh.points)
                    if t and abs(_volume(t) - meshes.solid_properties(p.mesh.points, p.mesh.tris)[0]) < 0.03 * _volume(t):
                        body.colliders.append(Collider(t[0], t[1], pose @ t[2], name=p.name))
                    else:
                        body.colliders.append(Collider("mesh", (), pose.copy(), p.mesh.points, p.mesh.tris, name=p.name))
        asset.assume("static bodies collide with their visible surface, triangle for triangle", body.name)
        return
    p, t = _soup(body)
    if not len(t):
        asset.assume("no collider for bodies without a surface", body.name)
        return
    if shape == "box":
        lo, hi = p.min(0), p.max(0)
        body.colliders.append(Collider("box", tuple(np.maximum(hi - lo, 1e-4)), rot4(np.eye(3), (lo + hi) / 2), name="box"))
        asset.assume("one box around the whole body as its collider", body.name)
        return
    p, t = _weld(p, t)
    hulls = [meshes.hull(p)] if shape == "hull" else meshes.compound(p, t, tolerance, most)
    hulls = [h for h in hulls if h is not None]
    if not hulls:                                                        # flat: a sheet gets a thin box
        lo, hi = p.min(0), p.max(0)
        thick = max(1e-3, 1e-3 * float((hi - lo).max()))
        body.colliders.append(Collider("box", tuple(np.maximum(hi - lo, thick)), rot4(np.eye(3), (lo + hi) / 2), name="sheet"))
        asset.assume("a thin box as the collider of flat bodies", body.name)
        return
    for k, (q, u) in enumerate(hulls):
        prim = primitive(q)
        if prim and prim[0] == "box" and abs(_volume(prim) - meshes.hull_volume((q, u))) > 0.01 * _volume(prim):
            prim = None
        body.colliders.append(Collider(*prim, name=f"piece{k}") if prim else Collider("hull", (), np.eye(4), q, u, name=f"piece{k}"))
    asset.assume(_FOLLOWS % most, body.name)


def _weld(p, t):
    m, _ = meshes.clean(meshes.Mesh(p, t, np.zeros((len(t), 3, 3))))
    return m.points, m.tris


def _volume(prim) -> float:
    kind, s, _ = prim
    return s[0] * s[1] * s[2] if kind == "box" else 4 / 3 * np.pi * s[0] ** 3 if kind == "sphere" else np.pi * s[0] ** 2 * s[1]


# ------------------------------------------------------------------------------------------------ the whole asset
def complete(asset: Asset, *, kind="auto", mass=None, density=None, collider="auto", max_pieces=MAX_PIECES, friction=None,
             restitution=None) -> Asset:
    """kind: auto, dynamic, static (used only when the file has no rigid body); mass: kilograms for a single body;
    collider: auto, hull, compound, box, mesh or none, for bodies that state no collision shape."""
    if kind not in ("auto", "dynamic", "static", "kinematic"):
        raise ValueError("kind must be auto, dynamic, kinematic or static")
    if collider not in ("auto", "hull", "compound", "box", "mesh", "none"):
        raise ValueError("collider must be auto, hull, compound, box, mesh or none")
    if not any(True for _ in asset.parts()):
        raise ValueError("the scene draws no surface that USD can hold" + ("; not carried: " + "; ".join(asset.lost[:4]) if asset.lost else ""))
    turned = 0
    for m in {id(p.mesh): p for _, _, p, _ in asset.parts()}.values():
        m.mesh, n = meshes.fix_winding(m.mesh)
        turned += n
    if turned:
        asset.assume(f"{turned:,} triangles that faced inwards were turned to face outwards")
    if not asset.bodies:
        size = asset.bounds()
        size = float((size[1] - size[0]).max())
        if kind == "auto":
            weighed = any(_meta(n.metadata, MASS_NAMES) for n, _ in asset.scenery.walk())
            kind = "static" if size > (5 * PROP if weighed else PROP) else "dynamic"
            asset.assume(f"the file has no RigidBody: everything is one {'fixed body (it is %.0f m across; say kind=dynamic if it moves)' % size if kind == 'static' else 'moving body'}")
        root, asset.scenery = asset.scenery, Node("Scenery")
        root.name = asset.name
        body = Body(asset.name, root, kind, labels=dict(asset.labels), colliders=list(asset.contact) if collider == "auto" else [])
        asset.bodies.append(body)
        if len(root.children) == 1 and not root.parts and not root.children[0].anim:     # the scene's one top node is the body itself
            top = root.children[0]
            body.pose, top.pose = top.pose, np.eye(4)
            for c in body.colliders:
                c.pose = inv_rigid(body.pose) @ c.pose
            body.root = top
            body.name = top.name
            body.labels = {**top.labels, **body.labels}
    elif any(n.parts for n, _ in asset.scenery.walk()):
        asset.assume("shapes that belong to no rigid body are scenery: seen, not touched")
    moving = [b for b in asset.bodies if b.kind != "static"]
    if mass is not None:
        if len(moving) != 1:
            raise ValueError(f"mass needs exactly one moving body; this scene has {len(moving)}")
        if not mass > 0:
            raise ValueError("mass must be a positive number of kilograms")
        if moving[0].mass is not None and abs(moving[0].mass - mass) > 1e-9 * mass:
            asset.assume(f"mass {mass:g} kg as given, instead of the {moving[0].mass:g} kg in the file", moving[0].name)
            moving[0].mass = moving[0].inertia = None
    for b in moving or asset.bodies:                                     # scenery is weighed only when there is nothing else: the asset states one mass
        weigh(asset, b, density, mass)
    default = None
    for b in asset.bodies:
        if not b.colliders:
            enclose(asset, b, "compound" if collider == "auto" and b.kind != "static" else collider, max_pieces)
        elif b.kind != "static":
            for c in list(b.colliders):                                  # a moving body cannot be a hollow triangle mesh in any engine
                if c.kind == "mesh":
                    _convex(asset, b, c, max_pieces)
        for c in b.colliders:
            if c.surface is None or friction is not None or restitution is not None:
                if default is None:
                    default = Surface("Contact", 0.5 if friction is None else friction, 0.5 if friction is None else friction, restitution or 0.0)
                    if friction is None:
                        asset.assume("friction 0.5 and no bounce where the file states none")
                c.surface = default
    return asset


def _convex(asset, body, c, most):
    hulls = [h for h in meshes.compound(*_weld(c.points, c.tris), 0.03, most) if h is not None]
    if not hulls:
        return
    k = next(i for i, x in enumerate(body.colliders) if x is c)
    new = []
    for i, (q, u) in enumerate(hulls):
        new.append(Collider("hull", (), c.pose, q, u, c.surface, f"{c.name}_{i}" if len(hulls) > 1 else c.name, c.enabled, c.metadata))
    body.colliders[k:k + 1] = new
    asset.assume("collision meshes of moving bodies as convex pieces (engines need that)", body.name)
