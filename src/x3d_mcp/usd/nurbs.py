"""NURBS surfaces of X3D to triangles: NurbsPatchSurface and NurbsTrimmedSurface, the exact faces a CAD kernel writes.

Control points come already multiplied by their weights. The standard does not say so in words, but X3D browsers read
them that way (https://web3d.org/pipermail/x3d-public_web3d.org/2020-May/012663.html), and so do CAD exporters.

The outline of a trimmed face is sampled as its curves ask (tessellation), finer where that strays. Two faces of a part
each carry their own copy of a shared edge; both get the same points, so the shell closes and can be weighed exactly.
The inside is refined until chords are within tolerance."""
from __future__ import annotations

import hashlib

import numpy as np

from x3d_mcp.usd import meshes, polygon
from x3d_mcp.usd.model import Mesh

CHORD = 1e-3                                                             # of the face's size


def basis(knots, order, count, u):
    """Values of the B-spline basis at parameters u: (len(u), count). Cox and de Boor."""
    if order == count == 2 and len(knots) == 4:                          # a straight line between two points: most edges
        t = np.clip((u - knots[1]) / (knots[2] - knots[1]), 0, 1)
        return np.stack([1 - t, t], 1)
    b = ((knots[None, :-1] <= u[:, None]) & (u[:, None] < knots[None, 1:])).astype(float)
    last = np.flatnonzero(knots[:-1] < knots[1:])[-1]
    b[u >= knots[last + 1], last] = 1.0
    for k in range(1, order):
        m = len(knots) - 1 - k
        d0, d1 = knots[k:k + m] - knots[:m], knots[k + 1:k + 1 + m] - knots[1:1 + m]
        w0 = np.where(d0 > 0, (u[:, None] - knots[:m]) / np.where(d0 > 0, d0, 1), 0)
        w1 = np.where(d1 > 0, (knots[k + 1:k + 1 + m] - u[:, None]) / np.where(d1 > 0, d1, 1), 0)
        b = w0 * b[:, :m] + w1 * b[:, 1:m + 1]
    return b[:, :count]


def _knots(el, name, n, o):
    k = el.nums(name)
    good = len(k) == n + o and (np.diff(k) >= 0).all() and k[o - 1] < k[n]
    return k if good else np.concatenate([np.zeros(o), np.arange(1, n - o + 1), np.full(o, n - o + 1.0)])


class Patch:
    def __init__(self, el):
        c = el.kid("controlPoint")
        p = c.nums("point") if c is not None else np.zeros(0)
        p = p[:len(p) // 3 * 3].reshape(-1, 3)
        self.nu, self.nv = int(el.num("uDimension", 0)), int(el.num("vDimension", 0))
        self.ou, self.ov = int(el.num("uOrder", 3)), int(el.num("vOrder", 3))
        n = self.nu * self.nv
        if self.nu < self.ou or self.nv < self.ov or min(self.ou, self.ov) < 2 or len(p) < n or not np.isfinite(p[:n]).all():
            raise ValueError("a NURBS surface whose sizes do not agree")
        w = el.nums("weight")
        w = w[:n] if len(w) >= n else np.ones(n)
        if not (w > 0).all():
            raise ValueError("a NURBS weight that is not positive")
        self.grid = np.concatenate([p[:n], w[:, None]], 1).reshape(self.nv, self.nu, 4)
        self.ku, self.kv = _knots(el, "uKnot", self.nu, self.ou), _knots(el, "vKnot", self.nv, self.ov)
        self.lo = np.array([self.ku[self.ou - 1], self.kv[self.ov - 1]])
        self.hi = np.array([self.ku[self.nu], self.kv[self.nv]])
        self.flat = self.ou == self.ov == 2 and self.nu == self.nv == 2 and np.ptp(w) == 0 and \
            np.linalg.norm(p[0] - p[1] - p[2] + p[3]) <= 1e-12 * max(np.ptp(p[:4], 0).max(), 1e-300)

    def at(self, uv):
        """Points (k, 3) at parameters (k, 2)."""
        uv = np.clip(uv, self.lo, self.hi)
        out, flat = np.empty((len(uv), 4)), self.grid.reshape(-1, 4)
        step = max(1, 2_000_000 // len(flat))
        for s in range(0, len(uv), step):
            q = uv[s:s + step]
            w = basis(self.kv, self.ov, self.nv, q[:, 1])[:, :, None] * basis(self.ku, self.ou, self.nu, q[:, 0])[:, None, :]
            out[s:s + step] = w.reshape(len(q), -1) @ flat
        return out[:, :3] / out[:, 3:]

    def normals(self, uv):
        """Unit normals du x dv by central differences; zero where the surface has none (a pole)."""
        h = (self.hi - self.lo) * 1e-5
        d = []
        for i in (0, 1):
            e = np.eye(2)[i] * h
            d.append((self.at(uv + e) - self.at(uv - e)))
        n = np.cross(*d)
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        size = max(np.ptp(self.grid[..., :3].reshape(-1, 3), 0).max(), 1e-300)
        return np.where(ln > 1e-16 * size * size, n / np.maximum(ln, 1e-300), 0.0)

    def spans(self, k, n, o):
        s = np.unique(k[o - 1:n + 1])
        return np.unique(np.concatenate([np.linspace(a, b, (1 if o == 2 else 8) + 1) for a, b in zip(s[:-1], s[1:])]))


class Run:
    """One curve of a trimming outline, on its patch."""

    def __init__(self, el, patch):
        self.patch = patch
        p = el.nums("controlPoint")
        self.p = p = p[:len(p) // 2 * 2].reshape(-1, 2)
        self.poly = el.tag == "ContourPolyline2D"
        n = len(p)
        if n < 2:
            raise ValueError("a trimming curve with fewer than two points")
        if self.poly:
            self.u = np.arange(n, dtype=float)
        else:
            o = self.o = int(el.num("order", 3))
            if n < o or o < 2:
                raise ValueError("a trimming curve with fewer control points than its order")
            w = el.nums("weight")
            self.w = w[:n] if len(w) >= n else np.ones(n)
            self.k, t = _knots(el, "knot", n, o), int(el.num("tessellation", 0))
            t = t if t > 0 else -t * n if t < 0 else 2 * n if o > 2 else 1
            self.u = np.linspace(self.k[o - 1], self.k[n], min(t, 20000) + 1)
            if o == 2:
                self.u = np.union1d(self.u, self.k[1:n + 1])
        self.uv = self.at(self.u)
        self.xyz = patch.at(self.uv)

    def at(self, u):
        if self.poly:
            return np.stack([np.interp(u, np.arange(len(self.p)), self.p[:, i]) for i in (0, 1)], 1)
        b = basis(self.k, self.o, len(self.p), u)
        q = (b @ self.p) / (b @ self.w)[:, None]
        return np.clip(q, self.patch.lo, self.patch.hi)

    def fit(self, tol):
        """More samples while a chord strays from the curve: a line in u and v can still bend in space."""
        for _ in range(9):
            mid = (self.u[1:] + self.u[:-1]) / 2
            q = self.at(mid)
            s = self.patch.at(q)
            off = np.linalg.norm(s - (self.xyz[1:] + self.xyz[:-1]) / 2, axis=1).max()
            if off <= tol or len(self.u) > 4000:
                break
            at = np.arange(1, len(self.u))
            self.u, self.uv, self.xyz = np.insert(self.u, at, mid), np.insert(self.uv, at, q, 0), np.insert(self.xyz, at, s, 0)

    def path(self, k=8):
        """(parameters, points in space, share of the length) along a finer sampling."""
        u = np.unique(np.concatenate([np.linspace(a, b, k + 1) for a, b in zip(self.u[:-1], self.u[1:])]))
        p = self.patch.at(self.at(u))
        s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
        return u, p, s / (s[-1] or 1.0)

    def follow(self, xyz, share):
        """Take the samples of another face's copy of this edge."""
        u, _, s = self.path()
        keep = np.concatenate([[True], np.diff(s) > 0])
        self.u = np.interp(share, s[keep], u[keep])
        self.u[0], self.u[-1] = u[0], u[-1]
        self.uv, self.xyz = self.at(self.u), xyz


def _outlines(el, patch):
    out = []
    for c in el.kids:
        if c.tag == "Contour2D":
            runs = [Run(k, patch) for k in c.kids if k.tag in ("NurbsCurve2D", "ContourPolyline2D")]
            if runs:
                out.append(runs)
    return out


def _corners(p, tol):
    """A number for each point, the same for points within tol of each other."""
    seen, out = {}, []
    for q in p:
        c = np.floor(q / tol).astype(int)
        hit = next((i for d in np.ndindex(3, 3, 3) for i in seen.get(tuple(c + d - 1), ()) if np.linalg.norm(p[i] - q) <= tol), None)
        if hit is None:
            hit = len(out)
            seen.setdefault(tuple(c), []).append(hit)
        out.append(hit)
    return np.array(out)


def _stitch(runs, size):
    """Give the copies of one edge on its two faces the same points: those of the finer copy."""
    tol = 1e-5 * size
    ends = np.concatenate([[r.xyz[0], r.xyz[-1]] for r in runs])
    c = _corners(ends, tol)
    by = {}
    for i, r in enumerate(runs):
        r.xyz[0], r.xyz[-1] = ends[c[2 * i]], ends[c[2 * i + 1]]
        by.setdefault((min(c[2 * i:2 * i + 2]), max(c[2 * i:2 * i + 2])), []).append(i)
    for (a, b), group in by.items():
        if len(group) < 2:
            continue
        paths = {i: runs[i].path() for i in group}
        probe = np.linspace(0, 1, 9)
        look = {i: np.stack([np.interp(probe, s, p[:, k]) for k in range(3)], 1) for i, (_, p, s) in paths.items()}
        left = sorted(group, key=lambda i: -len(runs[i].u))
        while left:
            i = left.pop(0)
            length = np.linalg.norm(np.diff(look[i], axis=0), axis=1).sum()
            if length <= tol:
                continue
            u, p, s = paths[i]
            share = np.interp(runs[i].u, u, s)
            for j in list(left):
                near = [np.abs(look[j] - x).max() for x in (look[i], look[i][::-1])]
                if min(near) < 2e-3 * length + tol:
                    turn = near[1] < near[0]
                    runs[j].follow(runs[i].xyz[::-1] if turn else runs[i].xyz, 1 - share[::-1] if turn else share)
                    left.remove(j)


def _refine(patch, uv, p, t, tol, most=200_000):
    """Split inner edges whose middle lies off the chord. Edges on the outline stay whole."""
    for _ in range(9):
        sid, ends, cnt = polygon.edges(t)
        inner = np.flatnonzero(cnt == 2)
        mid = uv[ends[inner]].mean(1)
        s = patch.at(mid)
        cut = np.linalg.norm(s - p[ends[inner]].mean(1), axis=1) > tol
        if not cut.any() or len(t) > most:
            break
        new = np.full(len(ends), -1)
        new[inner[cut]] = len(uv) + np.arange(cut.sum())
        uv, p = np.concatenate([uv, mid[cut]]), np.concatenate([p, s[cut]])
        m = new[sid]                                                     # the middle of side k (corner k to k + 1), or -1
        n = (m >= 0).sum(1)
        out = [t[n == 0]]
        i = np.flatnonzero(n == 3)
        a, b, c, x, y, z = *t[i].T, *m[i].T
        out += [np.stack(q, 1) for q in ((a, x, z), (x, b, y), (z, y, c), (x, y, z))]
        i = np.flatnonzero(n == 1)
        k = np.argmax(m[i] >= 0, 1)
        a, b, c = (t[i, (k + j) % 3] for j in range(3))
        out += [np.stack(q, 1) for q in ((a, m[i, k], c), (m[i, k], b, c))]
        i = np.flatnonzero(n == 2)
        k = np.argmin(m[i], 1)                                           # side k is whole: a -- b, c opposite
        a, b, c = (t[i, (k + j) % 3] for j in range(3))
        x, y = m[i, (k + 1) % 3], m[i, (k + 2) % 3]
        out += [np.stack(q, 1) for q in ((x, c, y), (a, b, x), (a, x, y))]
        t = polygon.flips(uv * patch.scale, np.concatenate(out), 12)
    return uv, p, t


def _scale(patch):
    """Length of a unit step of u and of v, on average, so that triangles are judged by their shape in space."""
    g = np.stack(np.meshgrid(*(np.linspace(a, b, 5) for a, b in zip(patch.lo, patch.hi)), indexing="ij"), 2)
    p = patch.at(g.reshape(-1, 2)).reshape(5, 5, 3)
    s = np.array([np.linalg.norm(np.diff(p, axis=i), axis=2).sum(i).mean() for i in (0, 1)]) / (patch.hi - patch.lo)
    return np.maximum(s, 1e-9 * max(s.max(), 1e-300))


def _mesh(el, patch, outlines, lose):
    if outlines:
        uv = np.concatenate([r.uv[:-1] for runs in outlines for r in runs])
        p = np.concatenate([r.xyz[:-1] for runs in outlines for r in runs])
        n = np.cumsum([sum(len(r.u) - 1 for r in runs) for runs in outlines])
        use, t, off = polygon.triangulate(np.split(uv, n[:-1]), patch.scale)
        if off > 1e-6:
            lose("NURBS faces whose outlines cross themselves (the triangles cover them only roughly)", el.name)
        if not len(t):
            return None
        uv, p = uv[use], p[use]
        if not patch.flat:
            uv, p, t = _refine(patch, uv, p, t, CHORD * max(float(np.ptp(p, 0).max()), 1e-300))
    else:
        u, v = patch.spans(patch.ku, patch.nu, patch.ou), patch.spans(patch.kv, patch.nv, patch.ov)
        uv = np.stack(np.broadcast_arrays(u[None, :], v[:, None]), 2).reshape(-1, 2)
        p = patch.at(uv)
        i, j = np.meshgrid(np.arange(len(v) - 1), np.arange(len(u) - 1), indexing="ij")
        a = (i * len(u) + j).ravel()
        t = np.stack([a, a + 1, a + len(u) + 1, a + len(u)], 1)[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
    n = patch.normals(uv)[t]
    flat = meshes.unit(meshes.face_vectors(p, t))[:, None, :]
    n = np.where((n * flat).sum(2, keepdims=True) > 0, n, flat)
    st = (uv - patch.lo) / (patch.hi - patch.lo)
    return Mesh(p, t, n, st[t], None, el.flag("solid", True))


def fingerprint(els) -> bytes:
    """The same for parts whose faces are written alike, however their nodes are named: three equal gears are sewn once."""
    h = hashlib.sha256()
    for el in els:
        for n in el.walk():
            h.update(repr((n.tag, sorted((k, v) for k, v in n.a.items() if k not in ("DEF", "USE", "id", "class")))).encode())
    return h.digest()


def shell(els, lose):
    """The meshes of the NURBS faces of one part, in one frame, with shared edges made the same on both sides."""
    faces = []
    for el in els:
        try:
            patch = Patch(el)
            faces.append((el, patch, _outlines(el, patch) if el.tag == "NurbsTrimmedSurface" else []))
        except (ValueError, IndexError) as exc:
            lose(f"{el.label()}: could not be read ({exc})")
            faces.append((el, None, []))
    runs = [r for _, _, o in faces for c in o for r in c]
    if runs:
        size = float(np.ptp(np.concatenate([r.xyz for r in runs]), 0).max()) or 1.0
        for _, patch, o in faces:
            if o:
                patch.scale = _scale(patch)
                own = max(float(np.ptp(np.concatenate([r.xyz for c in o for r in c]), 0).max()), 1e-300)
                for r in (r for c in o for r in c):
                    r.fit(2 * CHORD * own)
        _stitch(runs, size)
    out = []
    for el, patch, o in faces:
        try:
            out.append(None if patch is None else _mesh(el, patch, o, lose))
        except (ValueError, IndexError) as exc:
            lose(f"{el.label()}: could not be triangulated ({exc})")
            out.append(None)
    return out


def surface(el, lose):
    return shell([el], lose)[0]
