"""X3D geometry nodes to triangle meshes. Each reader takes a node of x3d_in's document and returns a Mesh in the
node's own coordinates, or None with the reason written to `lose`."""
from __future__ import annotations

import math

import numpy as np

from x3d_mcp.usd import meshes, nurbs
from x3d_mcp.usd.frames import axis_angle
from x3d_mcp.usd.model import Mesh

NOT_SURFACES = {"IndexedLineSet": "lines", "LineSet": "lines", "PointSet": "points", "Polyline2D": "lines", "Arc2D": "lines",
                "Circle2D": "lines", "Polypoint2D": "points", "Text": "text",
                "NurbsSweptSurface": "a swept NURBS surface", "NurbsSwungSurface": "a swung NURBS surface"}


def _index(el, name):
    return el.nums(name).astype(np.int64)


def _faces(idx):
    """X3D's -1 separated list to [(corner count, first position in idx, how many such faces)] as arrays:
    {n: (k, n) positions into idx}."""
    if not len(idx):
        return {}
    if idx[-1] != -1:
        idx = np.append(idx, -1)
    end = np.flatnonzero(idx < 0)
    start = np.concatenate([[0], end[:-1] + 1])
    n = end - start
    return {int(k): start[n == k][:, None] + np.arange(k) for k in np.unique(n) if k > 0}


def _fan(p, loops):
    """Loops (k, n) of point numbers to corner triples (face, a, b, c): fans for convex faces, ear clipping else."""
    k, n = loops.shape
    if n == 3:
        return np.arange(k), np.tile([0, 1, 2], (k, 1))
    e = p[loops]
    side = np.roll(e, -1, 1) - e
    turn = np.cross(side, np.roll(side, -1, 1))
    normal = np.cross(e, np.roll(e, -1, 1)).sum(1)                       # Newell
    bad = ((turn * normal[:, None]).sum(2) < -1e-9 * np.maximum((normal ** 2).sum(1), 1e-300)[:, None]).any(1)
    if n > 4:                                                            # a star turns the same way at every corner too
        away = np.cross(e[:, 1:-1] - e[:, :1], e[:, 2:] - e[:, :1])
        bad |= ((away * normal[:, None]).sum(2) < -1e-9 * np.maximum((normal ** 2).sum(1), 1e-300)[:, None]).any(1)
    fan = np.stack([np.zeros(n - 2, int), np.arange(1, n - 1), np.arange(2, n)], 1)
    good = np.flatnonzero(~bad)
    face, tri = [np.repeat(good, n - 2)], [np.tile(fan, (len(good), 1))]
    for f in np.flatnonzero(bad):
        t = np.asarray(meshes.triangulate(p, loops[f]), int).reshape(-1, 3)
        face.append(np.full(len(t), f))
        tri.append(t)
    return np.concatenate(face), np.concatenate(tri)


def _take(values, idx):
    """values[idx], with corners that point nowhere given the first value."""
    return values[np.where((idx >= 0) & (idx < len(values)), idx, 0)]


def _coords(el, lose):
    c = el.kid("coord")
    if c is None:
        return None
    if c.tag == "GeoCoordinate":
        lose("GeoCoordinate geometry (georeferenced coordinates are not flattened to metres)")
        return None
    p = c.nums("point")
    if c.tag not in ("Coordinate", "CoordinateDouble") or len(p) < 3:
        return None
    p = p[:len(p) // 3 * 3].reshape(-1, 3)
    if not np.isfinite(p).all():
        lose(f"{el.label()}: coordinates that are not numbers")
        return None
    return p


def _aux(el, role, lose):
    """The rows of a color, normal or texCoord child: (n, 3) or (n, 2); None without one."""
    c = el.kid(role)
    if c is not None and c.tag == "MultiTextureCoordinate":
        sets = [k for k in c.kids if k.tag == "TextureCoordinate"]
        if len(sets) > 1:
            lose(f"{el.label()}: texture coordinate sets after the first")
        c = sets[0] if sets else None
    if c is None:
        return None
    if c.tag == "TextureCoordinateGenerator":
        lose(f"{el.label()}: TextureCoordinateGenerator (coordinates made by the browser)")
        return None
    w, name = {"Color": (3, "color"), "ColorRGBA": (4, "color"), "Normal": (3, "vector"), "TextureCoordinate": (2, "point"),
               "TextureCoordinate3D": (3, "point"), "TextureCoordinate4D": (4, "point")}.get(c.tag, (0, ""))
    if not w:
        return None
    v = c.nums(name)
    v = v[:len(v) // w * w].reshape(-1, w)
    if c.tag == "ColorRGBA" and len(v) and (v[:, 3] < 1).any():
        lose(f"{el.label()}: transparency given per vertex")
    return v[:, :2 if role == "texCoord" else 3] if len(v) else None


def _default_uv(p, t):
    """X3D 11.4.8: S along the longest side of the bounding box, T along the next, both by the longest side."""
    lo, size = p.min(0), np.ptp(p, 0)
    s, k = np.argsort(-size, kind="stable")[:2]
    return ((p - lo) / (size[s] or 1.0))[:, [s, k]][t]


def _finish(el, p, t, normals, uvs, colors, crease):
    if not el.flag("ccw", True):
        t = t[:, ::-1]
        normals, uvs, colors = ((None if x is None else x[:, ::-1]) for x in (normals, uvs, colors))
    flat = meshes.corner_normals(p, t, crease) if normals is None else np.asarray(normals, float)
    return Mesh(p, t, flat, uvs if uvs is not None else _default_uv(p, t), colors, el.flag("solid", True))


def _in_range(el, p, t, lose, *more):
    ok = ((t >= 0) & (t < len(p))).all(1)
    if not ok.all():
        lose(f"{el.label()}: {int((~ok).sum())} triangle(s) that name points which do not exist")
        t, more = t[ok], [None if m is None else m[ok] for m in more]
    return (t, *more)


def face_set(el, lose):                                                  # IndexedFaceSet
    p = _coords(el, lose)
    if p is None:
        return None
    idx = _index(el, "coordIndex")
    faces = _faces(idx)
    corner, face_no = [], []
    first = np.concatenate([[0], np.flatnonzero(idx < 0) + 1])           # position -> number of its face, for per-face values
    skipped = 0
    for n, pos in faces.items():
        if n < 3:
            skipped += len(pos)
            continue
        loops = idx[pos]
        good = (loops < len(p)).all(1)
        skipped += int((~good).sum())
        pos, loops = pos[good], loops[good]
        if len(pos):
            f, tri = _fan(p, loops)
            corner.append(pos[f[:, None], tri])
            face_no.append(np.searchsorted(first, pos[f, 0], side="right") - 1)
    if skipped:
        lose(f"{el.label()}: {skipped} face(s) with fewer than three corners or with points that do not exist")
    if not corner:
        return None
    corner, face_no = np.concatenate(corner), np.concatenate(face_no)
    order = np.argsort(corner[:, 0], kind="stable")
    corner, face_no = corner[order], face_no[order]
    t = idx[corner]

    def per(role, index_name, per_vertex):
        v = _aux(el, role, lose)
        if v is None:
            return None
        i = _index(el, index_name)
        if per_vertex:
            return _take(v, i[corner] if len(i) > corner.max() else t)
        i = i[i >= 0] if len(i) else i
        which = _take(i, face_no) if len(i) else face_no
        return np.repeat(_take(v, which)[:, None, :], 3, 1)

    return _finish(el, p, t, per("normal", "normalIndex", el.flag("normalPerVertex", True)), per("texCoord", "texCoordIndex", True),
                   per("color", "colorIndex", el.flag("colorPerVertex", True)), el.num("creaseAngle", 0.0))


def _runs(counts, total):
    """Start of each run and its length, clipped to what is there."""
    counts = counts[counts > 0]
    start = np.concatenate([[0], np.cumsum(counts)])[:-1] if len(counts) else counts
    ok = start + counts <= total
    return [(int(s), int(n)) for s, n in zip(start[ok], counts[ok])]


def triangle_set(el, lose):                                              # every triangle and quad node of X3D
    p = _coords(el, lose)
    if p is None:
        return None
    kind, idx = el.tag, _index(el, "index") if el.tag.startswith("Indexed") else np.arange(len(p))
    face = None
    if kind.endswith("QuadSet"):
        idx = idx[idx >= 0]
        q = idx[:len(idx) // 4 * 4].reshape(-1, 4)
        t = q[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        face = np.repeat(np.arange(len(q)), 2)
    elif "Strip" in kind or "Fan" in kind:
        if kind.startswith("Indexed"):
            groups = [idx[r] for n, pos in _faces(idx).items() for r in pos]
        else:
            groups = [idx[s:s + n] for s, n in _runs(_index(el, "stripCount" if "Strip" in kind else "fanCount"), len(idx))]
        out = []
        for g in groups:
            if len(g) < 3:
                continue
            if "Fan" in kind:
                out.append(np.stack([np.full(len(g) - 2, g[0]), g[1:-1], g[2:]], 1))
            else:
                s = np.stack([g[:-2], g[1:-1], g[2:]], 1)
                s[1::2] = s[1::2][:, [1, 0, 2]]
                out.append(s)
        t = np.concatenate(out) if out else np.zeros((0, 3), np.int64)
    else:
        idx = idx[idx >= 0]
        t = idx[:len(idx) // 3 * 3].reshape(-1, 3)
    if face is None:
        face = np.arange(len(t))
    t, face = _in_range(el, p, t, lose, face)
    if not len(t):
        return None
    nrm, uv, col = (_aux(el, r, lose) for r in ("normal", "texCoord", "color"))
    smooth = el.flag("normalPerVertex", True)
    if nrm is not None:
        nrm = _take(nrm, t) if smooth else np.repeat(_take(nrm, face)[:, None], 3, 1)
    return _finish(el, p, t, nrm, None if uv is None else _take(uv, t),
                   None if col is None else (_take(col, t) if el.flag("colorPerVertex", True) else np.repeat(_take(col, face)[:, None], 3, 1)),
                   math.pi if smooth else 0.0)


def elevation_grid(el, lose):
    nx, nz = int(el.num("xDimension", 0)), int(el.num("zDimension", 0))
    h = el.nums("height")
    if nx < 2 or nz < 2 or len(h) < nx * nz:
        lose(f"{el.label()}: ElevationGrid with fewer heights than its dimensions ask for")
        return None
    j, i = np.meshgrid(np.arange(nz), np.arange(nx), indexing="ij")
    p = np.stack([i * el.num("xSpacing", 1.0), h[:nx * nz].reshape(nz, nx), j * el.num("zSpacing", 1.0)], 2).reshape(-1, 3).astype(float)
    a = (j[:-1, :-1] * nx + i[:-1, :-1]).ravel()
    q = np.stack([a, a + nx, a + nx + 1, a + 1], 1)
    t = q[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    face = np.repeat(np.arange(len(q)), 2)
    uv = np.stack([i / (nx - 1), j / (nz - 1)], 2).reshape(-1, 2)
    given, nrm, col = (_aux(el, r, lose) for r in ("texCoord", "normal", "color"))
    pick = lambda v, per_vertex: None if v is None else (_take(v, t) if per_vertex else np.repeat(_take(v, face)[:, None], 3, 1))  # noqa: E731
    return _finish(el, p, t, pick(nrm, el.flag("normalPerVertex", True)), _take(uv if given is None else given, t),
                   pick(col, el.flag("colorPerVertex", True)), el.num("creaseAngle", 0.0))


def extrusion(el, lose):
    sec, spine = el.nums("crossSection", "1 1 1 -1 -1 -1 -1 1 1 1"), el.nums("spine", "0 0 0 0 1 0")
    sec, spine = sec[:len(sec) // 2 * 2].reshape(-1, 2), spine[:len(spine) // 3 * 3].reshape(-1, 3)
    n, k = len(spine), len(sec)
    if n < 2 or k < 2:
        lose(f"{el.label()}: Extrusion with fewer than two spine or section points")
        return None
    scale, turn = el.nums("scale", "1 1"), el.nums("orientation", "0 0 1 0")
    scale, turn = scale[:len(scale) // 2 * 2].reshape(-1, 2), turn[:len(turn) // 4 * 4].reshape(-1, 4)
    ring = np.allclose(spine[0], spine[-1], atol=1e-9)
    d = np.diff(spine, axis=0)
    # Y of each cross-section plane: along the spine (X3D 13.3.5)
    y = np.empty((n, 3))
    y[1:-1] = spine[2:] - spine[:-2]
    y[0], y[-1] = (spine[1] - spine[-2],) * 2 if ring and n > 2 else (d[0], d[-1])
    y = meshes.unit(y, (0, 0, 0))
    for i in list(range(1, n)) + list(range(n - 2, -1, -1)):              # repeated points take the neighbour's direction
        if not y[i].any():
            y[i] = y[i - 1] if i and y[i - 1].any() else y[min(i + 1, n - 1)]
    if not y.any():
        y[:] = (0, 1, 0)
    z = np.zeros((n, 3))
    if n > 2:
        z[1:-1] = np.cross(d[1:], -d[:-1])
        if ring:
            z[0] = z[-1] = np.cross(d[0], -d[-1])
        z = np.where(np.linalg.norm(z, axis=1, keepdims=True) > 1e-9 * max(1e-30, (d ** 2).sum(1).max()), meshes.unit(z, (0, 0, 0)), 0)
    if not z.any():                                                      # a straight spine: turn Y to it the short way
        v = np.cross([0, 1.0, 0], y[0])
        z[:] = axis_angle(v if np.linalg.norm(v) > 1e-12 else (1, 0, 0), math.atan2(np.linalg.norm(v), y[0][1]))[:, 2]
    else:
        have = np.flatnonzero(z.any(1))
        z[:have[0]] = z[have[0]]
        for i in range(have[0] + 1, n):
            z[i] = z[i - 1] if not z[i].any() else (-z[i] if z[i] @ z[i - 1] < 0 else z[i])
    x = meshes.unit(np.cross(y, z), (1, 0, 0))
    z = np.cross(x, y)
    at = lambda a, i: a[min(i, len(a) - 1)]  # noqa: E731
    pts = np.empty((n, k, 3))
    for i in range(n):
        s = sec * (at(scale, i) if len(scale) else 1.0)
        q = np.stack([s[:, 0], np.zeros(k), s[:, 1]], 1)
        if len(turn):
            q = q @ axis_angle(at(turn, i)[:3], at(turn, i)[3]).T
        pts[i] = spine[i] + q @ np.stack([x[i], y[i], z[i]])
    p = pts.reshape(-1, 3)
    i, j = np.meshgrid(np.arange(n - 1), np.arange(k - 1), indexing="ij")
    a = (i * k + j).ravel()
    t = np.stack([a, a + k, a + k + 1, a + 1], 1)[:, [2, 1, 0, 3, 2, 0]].reshape(-1, 3)
    run = np.concatenate([[0], np.cumsum(np.linalg.norm(d, axis=1))])
    uv = np.stack(np.broadcast_arrays((np.arange(k) / (k - 1))[None, :], (run / (run[-1] or 1))[:, None]), 2).reshape(-1, 2)[t]
    weld = np.arange(n * k)                                               # a closed section and a closed spine join up
    if np.allclose(sec[0], sec[-1], atol=1e-9):
        weld = weld.reshape(n, k)
        weld[:, -1] = weld[:, 0]
        weld = weld.ravel()
    parts = [Mesh(p, weld[t], meshes.corner_normals(p, weld[t], el.num("creaseAngle", 0.0)), uv, None, True)]
    loop = np.arange(k - 1 if np.allclose(sec[0], sec[-1], atol=1e-9) else k)
    if len(loop) > 2:
        c = np.asarray(meshes.triangulate(np.stack([sec[loop, 0], sec[loop, 1], 0 * loop], 1), loop), int).reshape(-1, 3)
        around = sum(sec[a, 0] * sec[b, 1] - sec[b, 0] * sec[a, 1] for a, b in zip(loop, np.roll(loop, -1)))
        cuv = (sec - sec.min(0)) / (np.ptp(sec, 0).max() or 1)
        for name, at_ring, flip in (("beginCap", 0, around < 0), ("endCap", n - 1, around > 0)):
            if el.flag(name, True):
                t2 = loop[c][:, ::-1] if flip else loop[c]
                parts.append(Mesh(p, t2 + at_ring * k, meshes.corner_normals(p, t2 + at_ring * k), cuv[t2], None, True))
    out = Mesh(p, np.concatenate([m.tris for m in parts]), np.concatenate([m.normals for m in parts]),
               np.concatenate([m.uvs for m in parts]), None, el.flag("solid", True))
    return out if el.flag("ccw", True) else Mesh(p, out.tris[:, ::-1], -out.normals[:, ::-1], out.uvs[:, ::-1], None, out.solid)


def flat_triangles(el, lose):                                            # TriangleSet2D
    v = el.nums("vertices")
    v = v[:len(v) // 6 * 6].reshape(-1, 2)
    if not len(v):
        return None
    p = np.concatenate([v, np.zeros((len(v), 1))], 1)
    t = np.arange(len(v)).reshape(-1, 3)
    turn = meshes.face_vectors(p, t)[:, 2] < 0
    t[turn] = t[turn][:, ::-1]
    return Mesh(p, t, meshes.corner_normals(p, t), _default_uv(p, t), None, el.flag("solid", False))


def rectangle(el, lose):
    w, h = (el.nums("size", "2 2") / 2)[:2]
    p = np.array([[-w, -h, 0], [w, -h, 0], [w, h, 0], [-w, h, 0]])
    t = np.array([[0, 1, 2], [0, 2, 3]])
    return Mesh(p, t, meshes.corner_normals(p, t), np.array([[0, 0], [1, 0], [1, 1], [0, 1.0]])[t], None, el.flag("solid", False))


def _solid(el, m):
    m.solid = el.flag("solid", True)
    return m


READERS = {
    "Box": lambda el, lose: _solid(el, meshes.box(el.nums("size", "2 2 2")[:3])),
    "Sphere": lambda el, lose: _solid(el, meshes.sphere(el.num("radius", 1.0))),
    "Cylinder": lambda el, lose: _solid(el, meshes.lathe(el.num("radius", 1.0), el.num("radius", 1.0), el.num("height", 2.0),
                                                         el.flag("side", True), el.flag("bottom", True), el.flag("top", True))),
    "Cone": lambda el, lose: _solid(el, meshes.lathe(el.num("bottomRadius", 1.0), el.num("topRadius", 0.0), el.num("height", 2.0),
                                                     el.flag("side", True), el.flag("bottom", True), True)),
    "Disk2D": lambda el, lose: _solid(el, meshes.disk(el.num("outerRadius", 1.0), el.num("innerRadius", 0.0))),
    "Rectangle2D": rectangle, "TriangleSet2D": flat_triangles, "IndexedFaceSet": face_set, "ElevationGrid": elevation_grid,
    "Extrusion": extrusion, "NurbsPatchSurface": nurbs.surface, "NurbsTrimmedSurface": nurbs.surface,
    **{k: triangle_set for k in ("IndexedTriangleSet", "IndexedTriangleStripSet", "IndexedTriangleFanSet", "IndexedQuadSet",
                                 "TriangleSet", "TriangleStripSet", "TriangleFanSet", "QuadSet")},
}


def read(el, lose):
    """The mesh of one geometry node, or None."""
    f = READERS.get(el.tag)
    if f is None:
        lose(f"{NOT_SURFACES.get(el.tag, el.tag)} (no surface to give a USD mesh)")
        return None
    try:
        return f(el, lose)
    except (ValueError, IndexError, ZeroDivisionError, FloatingPointError) as exc:
        lose(f"{el.label()}: could not be read ({exc})")
        return None
