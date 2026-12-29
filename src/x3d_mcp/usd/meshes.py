"""Triangles: X3D geometry to meshes, clean-up, exact mass properties, convex hulls and compound colliders. numpy only."""
from __future__ import annotations

import hashlib
import math

import numpy as np

from x3d_mcp.usd.model import Mesh

SEGMENTS = 32          # around a Sphere, Cylinder or Cone: 0.5 % of the radius from the true surface


# ------------------------------------------------------------------------------------------------ normals
def face_vectors(p, t):
    """Unnormalised face normals: twice the area, pointing out of a counter-clockwise face."""
    return np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]])


def unit(v, fallback=(0.0, 0.0, 1.0)):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.where(n > 1e-30, v / np.where(n > 1e-30, n, 1.0), np.asarray(fallback))


def corner_normals(p, t, crease=0.0):
    """One normal per corner. Faces that share a point and meet at less than `crease` radians are smoothed together,
    weighted by the angle of each face at that point (X3D creaseAngle)."""
    m = len(t)
    f = unit(face_vectors(p, t))
    flat = np.repeat(f[:, None, :], 3, 1)
    if crease <= 0 or not m:
        return flat
    e = p[t]
    a, b = unit(np.roll(e, -1, 1) - e), unit(np.roll(e, 1, 1) - e)
    w = np.arccos(np.clip((a * b).sum(-1), -1, 1)).ravel()
    v, face = t.ravel(), np.repeat(np.arange(m), 3)
    if crease >= math.pi - 1e-6:
        s = np.stack([np.bincount(v, w * f[face, k], len(p)) for k in range(3)], 1)[v]
    else:
        order = np.argsort(v, kind="stable")
        count = np.bincount(v, minlength=len(p))
        start = np.concatenate([[0], np.cumsum(count)])[:-1]
        s = np.zeros((3 * m, 3))
        limit = math.cos(crease) - 1e-9
        chunk = 1 << 18                                             # corners at a time: bounded memory at hub points
        for lo in range(0, 3 * m, chunk):
            c = np.arange(lo, min(3 * m, lo + chunk))
            k = count[v[c]]
            me = np.repeat(c, k)
            nth = np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k)
            other = order[start[v[me]] + nth]
            keep = (f[face[me]] * f[face[other]]).sum(1) >= limit
            me, other = me[keep], other[keep]
            for d in range(3):
                s[:, d] += np.bincount(me, w[other] * f[face[other], d], 3 * m)
    n = s.reshape(m, 3, 3)
    ln = np.linalg.norm(n, axis=2, keepdims=True)
    return np.where(ln > 1e-12, n / np.where(ln > 1e-12, ln, 1), flat)


# ------------------------------------------------------------------------------------------------ clean-up
def clean(mesh: Mesh):
    """Weld equal points, then drop triangles with no area, repeated triangles and unused points.
    Returns (mesh, {what: count}); the surface that is left is the surface that was there."""
    p, t = np.asarray(mesh.points, float), np.asarray(mesh.tris, np.int64).reshape(-1, 3)
    n0 = len(t)
    if not n0:
        return Mesh(np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3, 3))), {}
    span = max(float(np.ptp(p, 0).max()), 1e-12)
    q = np.round(p / (span * 1e-7)).astype(np.int64)                 # one part in ten million of the size: float32's step
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    p, t = p[first], inv.reshape(-1)[t]
    keep = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    e = p[t]
    longest = np.maximum.reduce([np.linalg.norm(e[:, i] - e[:, j], axis=1) for i, j in ((0, 1), (1, 2), (2, 0))])
    area2 = np.linalg.norm(face_vectors(p, t), axis=1)
    keep &= area2 > 1e-7 * longest * longest                         # a sliver thinner than 1e-7 of its length
    keep &= area2 > 1e-13 * span * span
    slim = int(n0 - keep.sum())
    idx = np.flatnonzero(keep)
    _, one = np.unique(np.sort(t[idx], 1), axis=0, return_index=True)
    twice = len(idx) - len(one)
    idx = idx[np.sort(one)]
    t = t[idx]
    used, new = np.unique(t, return_inverse=True)
    n = np.asarray(mesh.normals, float).reshape(-1, 3, 3)[idx]
    flat = unit(face_vectors(p, t))[:, None, :]
    ln = np.linalg.norm(n, axis=2, keepdims=True)
    n = np.where(np.isfinite(ln) & (ln > 1e-6), n / np.where(ln > 1e-6, ln, 1), flat)
    rep = {k: v for k, v in (("points welded", len(q) - len(first)), ("triangles without area", slim),
                             ("repeated triangles", twice)) if v}
    return Mesh(p[used], new.reshape(-1, 3), n, None if mesh.uvs is None else np.asarray(mesh.uvs, float).reshape(-1, 3, 2)[idx],
                None if mesh.colors is None else np.asarray(mesh.colors, float).reshape(-1, 3, 3)[idx], mesh.solid), rep


def _sides(t):
    """Directed sides and the undirected id of each: (from, to, id, count per id)."""
    a, b = t.ravel(), np.roll(t, -1, 1).ravel()
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    _, sid, cnt = np.unique(lo * (int(t.max()) + 1) + hi, return_inverse=True, return_counts=True)
    return a, b, sid.reshape(-1), cnt


def closed(t) -> bool:
    """Every side shared by exactly two triangles that agree on which way is out."""
    if not len(t):
        return False
    a, b, sid, cnt = _sides(t)
    return bool((cnt == 2).all() and (np.bincount(sid, np.where(a < b, 1, -1)) == 0).all())


def pieces(t) -> np.ndarray:
    """A label per triangle: its connected piece (through shared points)."""
    n = int(t.max()) + 1 if len(t) else 0
    lab = np.arange(n)
    while True:                                                      # label propagation with pointer jumping
        low = lab[t].min(1)
        new = lab.copy()
        for k in range(3):
            np.minimum.at(new, t[:, k], low)
        new = np.minimum(new, new[new])
        if (new == lab).all():
            break
        lab = new
    return np.unique(lab[t[:, 0]], return_inverse=True)[1].reshape(-1)


def fix_winding(mesh: Mesh):
    """Make neighbouring triangles agree, then turn closed pieces outside out. Returns (mesh, triangles turned)."""
    t = mesh.tris
    if not len(t):
        return mesh, 0
    a, b, sid, cnt = _sides(t)
    sign = np.where(a < b, 1, -1)
    turn = np.zeros(len(t), bool)
    if ((cnt == 2) & (np.bincount(sid, sign) != 0)).any():
        order = np.argsort(sid, kind="stable")
        pairs = order[np.repeat(cnt, cnt) == 2].reshape(-1, 2)
        i, j = pairs[:, 0] // 3, pairs[:, 1] // 3
        same = sign[pairs[:, 0]] == sign[pairs[:, 1]]                 # both run the same way: they disagree
        near = [[] for _ in t]
        for x, y, s in zip(i.tolist(), j.tolist(), same.tolist()):
            near[x].append((y, s))
            near[y].append((x, s))
        seen, state = [False] * len(t), [False] * len(t)
        for s0 in range(len(t)):
            if seen[s0]:
                continue
            seen[s0], todo, group = True, [s0], [s0]
            while todo:
                x = todo.pop()
                for y, s in near[x]:
                    if not seen[y]:
                        seen[y] = True
                        state[y] = state[x] ^ s
                        todo.append(y)
                        group.append(y)
            if 2 * sum(state[g] for g in group) > len(group):         # keep what most of the piece already said
                for g in group:
                    state[g] = not state[g]
        turn = np.array(state)
    t2 = np.where(turn[:, None], t[:, ::-1], t)
    lab = pieces(t2)
    pc = mesh.points[t2]
    vol = np.bincount(lab, np.einsum("ij,ij->i", pc[:, 0], np.cross(pc[:, 1], pc[:, 2])))
    a, b, sid, cnt = _sides(t2)
    bad = np.zeros(lab.max() + 1, bool)
    bad[lab[np.flatnonzero((cnt != 2)[sid] | (np.bincount(sid, np.where(a < b, 1, -1)) != 0)[sid]) // 3]] = True
    inner = _nested(mesh.points, t2, lab) if lab.max() else np.zeros(1, bool)
    inside_out = (~bad) & (vol < 0) & ~inner                          # a cavity inside a solid is rightly inside out
    turn ^= inside_out[lab]
    if not turn.any():
        return mesh, 0
    flip = lambda x: None if x is None else np.where(turn[:, None, None], x[:, ::-1], x)  # noqa: E731
    n = flip(mesh.normals)
    n = np.where(turn[:, None, None], -n, n)
    return Mesh(mesh.points, np.where(turn[:, None], t[:, ::-1], t), n, flip(mesh.uvs), flip(mesh.colors), mesh.solid), int(turn.sum())


def _nested(p, t, lab):
    """For each piece: does its box lie strictly inside another piece's box?"""
    k = lab.max() + 1
    if k > 512:
        return np.zeros(k, bool)
    lo = np.stack([np.full(k, np.inf)] * 3, 1)
    hi = -lo
    for c in range(3):
        np.minimum.at(lo, lab, p[t[:, c]])
        np.maximum.at(hi, lab, p[t[:, c]])
    return np.array([bool(((lo < lo[i]).all(1) & (hi > hi[i]).all(1)).any()) for i in range(k)])


# ------------------------------------------------------------------------------------------------ mass properties
def solid_properties(p, t):
    """(volume, centre, inertia about the centre at density 1) of a closed mesh, exactly, by tetrahedra."""
    o = p.mean(0) if len(p) else np.zeros(3)
    a, b, c = (p[t[:, k]] - o for k in range(3))
    v = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
    vol = float(v.sum())
    if abs(vol) < 1e-300:
        return 0.0, o, np.zeros((3, 3))
    s = a + b + c
    com = (v[:, None] * s).sum(0) / 4 / vol
    q = (np.einsum("i,ij,ik->jk", v, s, s) + sum(np.einsum("i,ij,ik->jk", v, x, x) for x in (a, b, c))) / 20
    q -= vol * np.outer(com, com)
    return vol, com + o, np.trace(q) * np.eye(3) - q


def surface_properties(p, t):
    """(area, centre, inertia about the centre at one unit of mass per area) of the triangles as a thin skin."""
    a, b, c = (p[t[:, k]] for k in range(3))
    ar = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
    area = float(ar.sum())
    if area <= 0:
        return 0.0, p.mean(0) if len(p) else np.zeros(3), np.zeros((3, 3))
    com = (ar[:, None] * (a + b + c)).sum(0) / 3 / area
    a, b, c = a - com, b - com, c - com
    s = a + b + c
    q = (np.einsum("i,ij,ik->jk", ar, s, s) + sum(np.einsum("i,ij,ik->jk", ar, x, x) for x in (a, b, c))) / 12
    return area, com, np.trace(q) * np.eye(3) - q


# ------------------------------------------------------------------------------------------------ primitives
def _grid_mesh(p, n, uv, quads, solid=True):
    """Points, normals and uvs indexed alike, quads as (k, 4) counter-clockwise."""
    t = np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
    return Mesh(p, t, n[t], uv[t], None, solid)


def box(size):
    h = np.abs(np.asarray(size, float)) / 2
    faces = []
    # X3D 13.3.2: each face shows the whole image, upright seen from outside; top and bottom continue the front
    for nrm, right, top in (((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (-1, 0, 0), (0, 1, 0)),
                            ((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
                            ((0, 1, 0), (1, 0, 0), (0, 0, -1)), ((0, -1, 0), (1, 0, 0), (0, 0, 1))):
        faces.append((np.array(nrm, float), np.array(right, float), np.array(top, float)))
    p, n, uv, t = [], [], [], []
    for k, (f, r, u) in enumerate(faces):
        for s, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
            p.append((f + (2 * s - 1) * r + (2 * v - 1) * u) * h)
            n.append(f)
            uv.append((s, v))
        t.append([4 * k, 4 * k + 1, 4 * k + 2, 4 * k + 3])
    return _grid_mesh(np.array(p), np.array(n), np.array(uv, float), np.array(t))


def _ring(seg):
    """Angles from the back (-Z), counter-clockwise seen from +Y: where X3D wraps an image round."""
    u = np.arange(seg + 1) / seg
    a = 2 * np.pi * u
    return u, -np.sin(a), -np.cos(a)


def sphere(r, seg=SEGMENTS):
    r, rows = abs(float(r)), seg // 2
    u, x, z = _ring(seg)
    phi = np.pi * np.arange(rows + 1) / rows - np.pi / 2
    n = np.stack([np.outer(np.cos(phi), x), np.repeat(np.sin(phi)[:, None], seg + 1, 1), np.outer(np.cos(phi), z)], 2)
    uv = np.stack(np.broadcast_arrays(u[None, :], (np.arange(rows + 1) / rows)[:, None]), 2)
    i, j = np.meshgrid(np.arange(rows), np.arange(seg), indexing="ij")
    q = np.stack([i * (seg + 1) + j, i * (seg + 1) + j + 1, (i + 1) * (seg + 1) + j + 1, (i + 1) * (seg + 1) + j], 2).reshape(-1, 4)
    n = n.reshape(-1, 3)
    return _grid_mesh(n * r, n, uv.reshape(-1, 2).astype(float), q)


def lathe(r0, r1, h, side=True, bottom=True, top=True, seg=SEGMENTS):
    """Cylinder (r0 == r1) or Cone (r1 == 0) about Y, with X3D's texture layout."""
    r0, r1, h = abs(float(r0)), abs(float(r1)), abs(float(h))
    u, x, z = _ring(seg)
    parts = []
    if side:
        ln = math.hypot(h, r0 - r1) or 1.0
        n = np.stack([x * h / ln, np.full(seg + 1, (r0 - r1) / ln), z * h / ln], 1)
        p = np.concatenate([np.stack([x * r0, np.full(seg + 1, -h / 2), z * r0], 1), np.stack([x * r1, np.full(seg + 1, h / 2), z * r1], 1)])
        uv = np.concatenate([np.stack([u, np.zeros(seg + 1)], 1), np.stack([u, np.ones(seg + 1)], 1)])
        j = np.arange(seg)
        parts.append(_grid_mesh(p, np.concatenate([n, n]), uv, np.stack([j, j + 1, seg + 2 + j, seg + 1 + j], 1)))
    for on, y, r, s in ((bottom, -h / 2, r0, -1.0), (top, h / 2, r1, 1.0)):
        if on and r > 0:
            p = np.concatenate([[[0, y, 0]], np.stack([x * r, np.full(seg + 1, y), z * r], 1)])
            uv = np.stack([.5 + p[:, 0] / (2 * r), .5 - s * p[:, 2] / (2 * r)], 1)
            j = np.arange(1, seg + 1)
            t = np.stack([np.zeros(seg, int), j, j + 1] if s > 0 else [np.zeros(seg, int), j + 1, j], 1)
            parts.append(Mesh(p, t, np.broadcast_to([0, s, 0], (seg, 3, 3)).astype(float), uv[t]))
    out = join(parts)
    out.solid = True
    return out


def disk(outer, inner=0.0, seg=SEGMENTS):
    a = 2 * np.pi * np.arange(seg + 1) / seg
    c = np.stack([np.cos(a), np.sin(a), 0 * a], 1)
    p = np.concatenate([c * inner, c * outer])
    j = np.arange(seg)
    q = np.stack([j, seg + 1 + j, seg + 2 + j, j + 1], 1)
    return _grid_mesh(p, np.broadcast_to([0, 0, 1.0], p.shape), .5 + p[:, :2] / (2 * (outer or 1)), q, False)


def join(ms):
    ms = [m for m in ms if len(m.tris)]
    if not ms:
        return Mesh(np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3, 3)))
    off = np.cumsum([0] + [len(m.points) for m in ms])
    fill = lambda k, w, d: (np.concatenate([getattr(m, k) if getattr(m, k) is not None else np.full((len(m.tris), 3, w), d) for m in ms])  # noqa: E731
                            if any(getattr(m, k) is not None for m in ms) else None)
    return Mesh(np.concatenate([m.points for m in ms]), np.concatenate([m.tris + o for m, o in zip(ms, off)]),
                np.concatenate([m.normals for m in ms]), fill("uvs", 2, 0.0), fill("colors", 3, 1.0), all(m.solid for m in ms))


def moved(mesh: Mesh, m, t=None) -> Mesh:
    """The mesh under a 3x3 map (and shift). A mirroring map turns the triangles, so outside stays outside."""
    m = np.asarray(m, float)
    if np.allclose(m, np.eye(3), atol=1e-12):
        return mesh if t is None else Mesh(mesh.points + t, mesh.tris, mesh.normals, mesh.uvs, mesh.colors, mesh.solid)
    det = np.linalg.det(m)
    cof = np.linalg.inv(m).T if abs(det) > 1e-30 else m
    n = unit(mesh.normals @ cof.T)
    p = mesh.points @ m.T + (0 if t is None else np.asarray(t))
    if det >= 0:
        return Mesh(p, mesh.tris, n, mesh.uvs, mesh.colors, mesh.solid)
    r = lambda x: None if x is None else x[:, ::-1]  # noqa: E731
    return Mesh(p, mesh.tris[:, ::-1], n[:, ::-1], r(mesh.uvs), r(mesh.colors), mesh.solid)


# ------------------------------------------------------------------------------------------------ polygons
def triangulate(p, loop):
    """A polygon given as point numbers to triangles (corner numbers 0..k-1): a fan when convex, else ear clipping."""
    k = len(loop)
    if k == 3:
        return [(0, 1, 2)]
    q = p[loop]
    n = np.cross(q, np.roll(q, -1, 0)).sum(0)
    ln = np.linalg.norm(n)
    if ln < 1e-30:
        return [(0, i, i + 1) for i in range(1, k - 1)]
    ax = int(np.argmax(np.abs(n)))
    keep = [(1, 2), (2, 0), (0, 1)][ax]
    xy = q[:, keep] * (1.0, 1.0 if n[ax] > 0 else -1.0)
    x, y = xy[:, 0].tolist(), xy[:, 1].tolist()
    turn = lambda a, b, c: (x[b] - x[a]) * (y[c] - y[a]) - (y[b] - y[a]) * (x[c] - x[a])  # noqa: E731
    eps = 1e-12 * float(np.ptp(xy, 0).max()) ** 2
    if all(turn(i - 1, i, (i + 1) % k) >= -eps for i in range(k)):
        return [(0, i, i + 1) for i in range(1, k - 1)]
    left, out = list(range(k)), []
    while len(left) > 3:
        best = None
        for i in range(len(left)):
            a, b, c = left[i - 1], left[i], left[(i + 1) % len(left)]
            if turn(a, b, c) <= eps:
                continue
            if any(turn(a, b, d) >= -eps and turn(b, c, d) >= -eps and turn(c, a, d) >= -eps and loop[d] not in (loop[a], loop[b], loop[c])
                   for d in left if d not in (a, b, c)):
                continue
            best = i
            break
        if best is None:                                              # self-crossing: cut the flattest corner and go on
            best = min(range(len(left)), key=lambda i: abs(turn(left[i - 1], left[i], left[(i + 1) % len(left)])))
        out.append((left[best - 1], left[best], left[(best + 1) % len(left)]))
        del left[best]
    return out + [tuple(left)]


# ------------------------------------------------------------------------------------------------ convex hulls
def _directions(k):
    i = np.arange(k) + .5
    z, a = 1 - 2 * i / k, np.pi * (1 + 5 ** .5) * i
    r = np.sqrt(1 - z * z)
    return np.concatenate([np.stack([r * np.cos(a), r * np.sin(a), z], 1), np.eye(3), -np.eye(3)])


_DIRS, _FEW = _directions(122), _directions(58)


def hull(points, limit=64, dirs=_DIRS):
    """(points, outward triangles) of the convex hull. Clouds larger than `limit` are first reduced to their extreme
    points in 128 directions and then to `limit` (64 is what PhysX keeps on a GPU), so the hull can only be smaller than
    the true one: nothing for a shape with few corners, a tenth of the volume for a ball. None for a flat cloud."""
    p = np.asarray(points, float)
    if len(p) < 4:
        return None
    c = p.mean(0)
    p = p - c
    span = float(np.abs(p).max())
    if span <= 0:
        return None
    p = np.round(p / span, 7)
    if len(p) <= 4 * len(dirs):
        p = np.unique(p, axis=0)
    if len(p) > limit:
        far = np.concatenate([np.argmax(dirs @ p[i:i + (1 << 16)].T, 1)[None] + i for i in range(0, len(p), 1 << 16)])
        best = np.argmax(np.stack([(p[f] * dirs).sum(1) for f in far]), 0)
        q = np.unique(p[np.unique(far[best, np.arange(len(dirs))])], axis=0)
        if len(q) > limit:                                                # drop from the closest pair until small enough
            d = ((q[:, None] - q[None]) ** 2).sum(-1) + 9 * np.eye(len(q))
            keep = np.arange(len(q))
            while len(keep) > limit:
                k = int(np.argmin(d[np.ix_(keep, keep)].min(1))) if len(keep) == len(q) else int(np.argmin(near))
                gone = keep[k]
                keep = np.delete(keep, k)
                near = np.delete(near, k) if len(keep) < len(q) - 1 else d[np.ix_(keep, keep)].min(1)
                stale = near >= d[keep, gone] - 1e-15                     # whose nearest was the one just dropped
                if stale.any():
                    near[stale] = d[np.ix_(keep[stale], keep)].min(1)
            q = q[keep]
        p = q
    # start: four points that span a volume
    i0 = int(np.argmin(p[:, 0]))
    i1 = int(np.argmax(((p - p[i0]) ** 2).sum(1)))
    d = p[i1] - p[i0]
    cr = np.cross(p - p[i0], d)
    i2 = int(np.argmax((cr ** 2).sum(1)))
    n = np.cross(d, p[i2] - p[i0])
    ln = np.linalg.norm(n)
    if ln < 1e-7:
        return None
    h = (p - p[i0]) @ (n / ln)
    i3 = int(np.argmax(np.abs(h)))
    if abs(h[i3]) < 1e-5:
        return None
    f = [(i0, i1, i2), (i0, i3, i1), (i1, i3, i2), (i2, i3, i0)]
    if h[i3] > 0:
        f = [x[::-1] for x in f]
    faces = np.array(f)
    nrm = unit(face_vectors(p, faces))
    off = (nrm * p[faces[:, 0]]).sum(1)
    eps = 1e-6
    todo = np.ones(len(p), bool)
    todo[[i0, i1, i2, i3]] = False
    while todo.any():
        idx = np.flatnonzero(todo)
        dist = p[idx] @ nrm.T - off
        worst = dist.max(1)
        todo[idx[worst <= eps]] = False
        if worst.max() <= eps:
            break
        k = int(np.argmax(worst))
        v = int(idx[k])
        todo[v] = False
        see = dist[k] > eps
        # grow the seen region from the most-seen face through neighbours, so the horizon is one loop
        sides = {}
        for fi in np.flatnonzero(see):
            x, y, z = faces[fi]
            for s in ((x, y), (y, z), (z, x)):
                sides[s] = fi
        rim = [s for s in sides if (s[1], s[0]) not in sides]
        new = np.array([(x, y, v) for x, y in rim])
        nn = face_vectors(p, new)
        ln = np.linalg.norm(nn, axis=1)
        if (ln < 1e-14).any():
            continue
        nn /= ln[:, None]
        faces = np.concatenate([faces[~see], new])
        nrm = np.concatenate([nrm[~see], nn])
        off = np.concatenate([off[~see], (nn * p[v]).sum(1)])
    used, t = np.unique(faces, return_inverse=True)
    t = t.reshape(-1, 3)
    if not closed(t):
        return None
    return p[used] * span + c, t


def hull_volume(h) -> float:
    return 0.0 if h is None else abs(solid_properties(*h)[0])


def _cut(p, t, axis, at):
    """The points of a triangle soup below a plane and above it, with the points where sides cross it in both."""
    s = p[:, axis] - at
    a, b = t.ravel(), np.roll(t, -1, 1).ravel()
    x = s[a] * s[b] < 0
    a, b = a[x], b[x]
    w = (s[a] / (s[a] - s[b]))[:, None]
    q = p[a] + w * (p[b] - p[a])
    q[:, axis] = at
    out, st = [], s[t]
    for side in (-1, 1):                                             # a face lying in the plane belongs to neither side
        used = np.zeros(len(p), bool)
        used[t[(st * side > 0).any(1)].ravel()] = True
        out.append(np.concatenate([p[used & (s * side >= 0)], q]))
    return out


def _clip(p, t, axis, at, side):
    """The triangles on one side of a plane, cut to it (side -1 below, +1 above)."""
    s = (p[:, axis] - at) * side
    st = s[t]
    out_p, out_t = [p], [t[(st >= 0).all(1) & (st > 0).any(1)]]
    base = len(p)
    for f, v in zip(t[(st > 0).any(1) & (st < 0).any(1)].tolist(), st[(st > 0).any(1) & (st < 0).any(1)].tolist()):
        poly = []
        for i in range(3):
            j = (i + 1) % 3
            if v[i] >= 0:
                poly.append(f[i])
            if v[i] * v[j] < 0:
                w = v[i] / (v[i] - v[j])
                out_p.append((p[f[i]] + w * (p[f[j]] - p[f[i]]))[None])
                poly.append(base)
                base += 1
        out_t.append(np.array([(poly[0], poly[i], poly[i + 1]) for i in range(1, len(poly) - 1)], np.int64).reshape(-1, 3))
    p, t = np.concatenate(out_p), np.concatenate(out_t)
    used, new = np.unique(t, return_inverse=True)
    return p[used], new.reshape(-1, 3)


_COMPOUNDS = {}                                                          # the last few answers: equal wheels, bolts and gears are cut once


def compound(p, t, tolerance=0.05, most=12):
    """Convex pieces that together follow a concave shape: the piece whose hull wastes most room is cut at the plane
    (three axes; the middle, two off-centre places and the largest flat faces of each) that saves most, until a cut
    saves less than `tolerance` of the whole hull or there are `most` pieces. Cuts pass through the surface, so the
    pieces cover every triangle."""
    p, t = np.asarray(p, float), np.asarray(t, np.int64)
    key = (hashlib.sha256(p.tobytes() + t.tobytes()).digest(), tolerance, most)
    if key not in _COMPOUNDS:
        while len(_COMPOUNDS) >= 32:
            _COMPOUNDS.pop(next(iter(_COMPOUNDS)), None)
        _COMPOUNDS[key] = _compound(p, t, tolerance, most)
    return [None if h is None else (h[0].copy(), h[1].copy()) for h in _COMPOUNDS[key]]


def _compound(p, t, tolerance, most):
    whole = hull(p)
    if whole is None:
        return []
    total = hull_volume(whole)
    v = abs(solid_properties(p, t)[0]) if closed(t) else None
    if v is not None and total - v <= tolerance * total:
        return [whole]
    work = [(p, t, whole)]

    def best_cut(pp, tt):
        """(volume saved, axis, place), measured on both sides of the comparison with the same quick hull."""
        best, vol = None, hull_volume(hull(pp, 64, _FEW))
        lo, hi = pp.min(0), pp.max(0)
        for ax in range(3):
            if hi[ax] - lo[ax] < 1e-6 * float((hi - lo).max()):
                continue
            size = hi[ax] - lo[ax]
            flat = np.ptp(pp[tt][:, :, ax], 1) < 1e-6 * size           # faces square to this axis: steps in the shape
            at_flat = np.round((pp[tt[flat, 0], ax] - lo[ax]) / size, 5)
            steps, i = np.unique(at_flat, return_inverse=True)
            if len(steps):
                area = np.bincount(i.reshape(-1), np.abs(face_vectors(pp, tt[flat])[:, ax]))
                steps = [w for w in steps[np.argsort(-area)] if .02 < w < .98][:3]
            for w in (.5, .3, .7, *steps):
                at = lo[ax] + w * size
                a, b = _cut(pp, tt, ax, at)
                va, vb = (hull_volume(hull(x, 64, _FEW)) if len(x) > 3 else 0.0 for x in (a, b))
                if va > 0 and vb > 0 and (best is None or vol - va - vb > best[0]):
                    best = (vol - va - vb, ax, at)
        return best

    def cut_ahead(pp, tt):
        """best_cut; for a ring, where no single cut saves anything, the middle cut whose halves then cut well."""
        one = best_cut(pp, tt)
        if one is None or one[0] >= tolerance * total or hull_volume(hull(pp, 64, _FEW)) < 4 * tolerance * total:
            return one
        two = None
        for ax in range(3):
            at = float(pp[:, ax].min() + pp[:, ax].max()) / 2
            a, b = (_clip(pp, tt, ax, at, side) for side in (-1, 1))
            if min(len(a[1]), len(b[1])) and min(len(a[0]), len(b[0])) > 3:
                saved = sum(c[0] for c in (best_cut(*a), best_cut(*b)) if c)
                if saved >= 2 * tolerance * total and (two is None or saved > two[0]):
                    two = (saved, ax, at)
        return two or one

    cuts = [cut_ahead(p, t)]
    while work and len(work) < most:
        gain = [c[0] if c else -1 for c in cuts]
        k = int(np.argmax(gain))
        if gain[k] < tolerance * total:
            break
        pp, tt, _ = work.pop(k)
        _, ax, at = cuts.pop(k)
        for side in (-1, 1):
            q, u = _clip(pp, tt, ax, at, side)
            h = hull(q)
            if h is None:                                             # a flat remainder: keep it with its sibling's cover
                continue
            work.append((q, u, h))
            cuts.append(cut_ahead(q, u))
    return [w[2] for w in work] or [whole]
