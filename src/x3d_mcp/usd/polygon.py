"""Flat polygons with holes to triangles, for thousands of corners: ear clipping with a grid over the reflex corners
(only those can spoil an ear), then edge flips to a Delaunay triangulation so no needless slivers are left."""
from __future__ import annotations

import math

import numpy as np

_ASLANT = np.array([[math.cos(0.7346), math.sin(0.7346)], [-math.sin(0.7346), math.cos(0.7346)]])


def area(xy) -> float:
    x, y = xy[:, 0], xy[:, 1]
    return float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum() / 2)


def inside(q, loop) -> bool:
    """Even-odd test of one point against one closed loop (n, 2)."""
    a, b = loop, np.roll(loop, -1, 0)
    up = (a[:, 1] > q[1]) != (b[:, 1] > q[1])
    a, b = a[up], b[up]
    return bool((a[:, 0] + (q[1] - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1]) > q[0]).sum() % 2)


def regions(loops) -> list:
    """Loops in any order and direction to [[outer, hole, hole, ...], ...], outers counter-clockwise, holes clockwise."""
    loops = [np.asarray(x, float) for x in loops if len(x) >= 3]
    size = [abs(area(x)) for x in loops]
    order = [i for i in sorted(range(len(loops)), key=lambda i: -size[i]) if size[i] > 0]
    turn = lambda x, ccw: x if (area(x) > 0) == ccw else x[::-1]  # noqa: E731
    out, holder, depth = [], {}, {}
    for n, i in enumerate(order):
        parents = [j for j in order[:n] if inside(loops[i][0] * .5 + (loops[i][1]) * .5, loops[j])]
        depth[i] = len(parents)
        if depth[i] % 2 == 0:
            holder[i] = len(out)
            out.append([turn(loops[i], True)])
        else:
            out[holder[next(j for j in reversed(parents) if depth[j] % 2 == 0)]].append(turn(loops[i], False))
    return out


def _bridge(ring, hole, xy):
    """ring and hole (lists of point numbers) as one ring, joined at the hole's leftmost corner (Eberly)."""
    k = min(range(len(hole)), key=lambda i: tuple(xy[hole[i]]))
    m = xy[hole[k]]
    r = np.asarray(ring)
    a, b = xy[r], xy[np.roll(r, -1)]
    cross = (a[:, 1] >= m[1]) & (b[:, 1] <= m[1]) & (a[:, 1] != b[:, 1])          # sides going down on the left bound the inside
    if not cross.any():
        cross = ((a[:, 1] - m[1]) * (b[:, 1] - m[1]) <= 0) & (a[:, 1] != b[:, 1])
    i = np.flatnonzero(cross)
    x = a[i, 0] + (m[1] - a[i, 1]) * (b[i, 0] - a[i, 0]) / (b[i, 1] - a[i, 1])
    left = x <= m[0] + 1e-12 * abs(m[0])
    if not left.any():
        left[:] = True
    i, x = i[left], x[left]
    j = i[np.argmax(x)]
    hit = np.array([x.max(), m[1]])
    n = len(ring)
    at = int(j if a[j, 0] < b[j, 0] else (j + 1) % n)                              # the farther end of that side
    if not (np.array_equal(hit, a[j]) or np.array_equal(hit, b[j])):
        p = xy[r[at]]
        lo, hi = min(p[0], m[0]), max(p[0], m[0])
        tri = np.array([m, hit, p])
        s = lambda q0, q1, q: (q1[0] - q0[0]) * (q[:, 1] - q0[1]) - (q1[1] - q0[1]) * (q[:, 0] - q0[0])  # noqa: E731
        d = np.stack([s(tri[0], tri[1], a), s(tri[1], tri[2], a), s(tri[2], tri[0], a)])
        before, after = xy[np.roll(r, 1)], b
        cr = lambda u, v: u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]  # noqa: E731
        reflex = cr(a - before, after - a) <= 0
        here, there, to = cr(a - before, m - a) >= 0, cr(after - a, m - a) >= 0, (a != p).any(1)
        faces = np.where(reflex, here | there, here & there)                       # a bridge repeats corners: only one copy looks at m
        blocks = ((d >= 0).all(0) | (d <= 0).all(0)) & reflex & faces & to & (a[:, 0] >= lo) & (a[:, 0] <= hi)
        c = np.flatnonzero(blocks)
        if len(c):
            away = np.abs(a[c, 1] - m[1]) / np.maximum(np.abs(m[0] - a[c, 0]), 1e-300)
            at = int(c[np.lexsort((np.abs(m[0] - a[c, 0]), away))[0]])
    return ring[:at + 1] + hole[k:] + hole[:k + 1] + ring[at:]


def ears(xy, ring) -> list:
    """Ear clipping of one counter-clockwise ring of point numbers (corners may repeat along bridges)."""
    n = len(ring)
    if n < 3:
        return []
    px, py = xy[ring, 0], xy[ring, 1]
    ox, oy = float(px.min()), float(py.min())
    w, h = float(np.ptp(px)) or 1.0, float(np.ptp(py)) or 1.0
    cells = max(1, int(math.sqrt(n / 2)))
    kx, ky = cells / w * (1 - 1e-9), cells / h * (1 - 1e-9)
    X, Y = px.tolist(), py.tolist()
    gx, gy = ((px - ox) * kx).astype(int).tolist(), ((py - oy) * ky).astype(int).tolist()
    before, after = [n - 1, *range(n - 1)], [*range(1, n), 0]

    def turn(a, b, c):
        return (X[b] - X[a]) * (Y[c] - Y[a]) - (Y[b] - Y[a]) * (X[c] - X[a])

    grid, reflex = {}, set()
    for i in range(n):
        if turn(before[i], i, after[i]) <= 0:
            reflex.add(i)
            grid.setdefault((gx[i], gy[i]), set()).add(i)

    def drop(i):
        if i in reflex:
            reflex.discard(i)
            grid[gx[i], gy[i]].discard(i)

    def clear(a, b, c):
        ax, ay, bx, by, cx, cy = X[a], Y[a], X[b], Y[b], X[c], Y[c]
        x0, x1 = min(gx[a], gx[b], gx[c]), max(gx[a], gx[b], gx[c])
        y0, y1 = min(gy[a], gy[b], gy[c]), max(gy[a], gy[b], gy[c])
        if (x1 - x0 + 1) * (y1 - y0 + 1) > len(reflex):
            pools = (reflex,)
        else:
            pools = [s for i in range(x0, x1 + 1) for j in range(y0, y1 + 1) if (s := grid.get((i, j)))]
        for s in pools:
            for d in s:
                x, y = X[d], Y[d]
                if ((bx - ax) * (y - ay) - (by - ay) * (x - ax) >= 0 and (cx - bx) * (y - by) - (cy - by) * (x - bx) >= 0
                        and (ax - cx) * (y - cy) - (ay - cy) * (x - cx) >= 0):
                    if (x == ax and y == ay) or (x == bx and y == by) or (x == cx and y == cy):
                        continue
                    return False
        return True

    out, left, i, idle = [], n, 0, 0
    strict = True
    while left > 3:
        a, c = before[i], after[i]
        t = turn(a, i, c)
        if (t > 0 and clear(a, i, c)) or (not strict and t >= 0) or idle > 2 * left:
            if t != 0:
                out.append((ring[a], ring[i], ring[c]))
            after[a], before[c] = c, a
            drop(i)
            left -= 1
            for k in (a, c):
                if k in reflex and turn(before[k], k, after[k]) > 0:
                    drop(k)
            i, idle, strict = after[c], 0, True                                    # skip one: rounder triangles than a fan
        else:
            i, idle = c, idle + 1
            if idle > left:
                strict = False
    a, c = before[i], after[i]
    if turn(a, i, c) != 0:
        out.append((ring[a], ring[i], ring[c]))
    return out


def edges(t):
    """Undirected edges of triangles: (edge number of each corner's side (m, 3), ends (k, 2), triangle count per edge)."""
    a, b = t, np.roll(t, -1, 1)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    n = int(t.max()) + 1
    key, sid, cnt = np.unique((lo * n + hi).ravel(), return_inverse=True, return_counts=True)
    return sid.reshape(-1, 3), np.stack([key // n, key % n], 1), cnt


def flips(xy, t, rounds=60):
    """Lawson flips, many at a time: each round turns a set of illegal edges no two of which share a triangle."""
    t = np.array(t, np.int64).reshape(-1, 3)
    n = int(t.max()) + 1 if len(t) else 0
    for r in range(rounds):
        x, y = t, np.roll(t, -1, 1)
        key = (np.minimum(x, y) * n + np.maximum(x, y)).ravel()
        order = np.argsort(key)
        key = key[order]
        two = np.flatnonzero(key[1:] == key[:-1])
        if (np.diff(two) == 1).any():                                    # three triangles at one edge: leave it alone
            break
        s0, s1 = order[two], order[two + 1]
        f0, k0, f1, k1 = s0 // 3, s0 % 3, s1 // 3, s1 % 3
        a, b, c = t[f0, k0], t[f0, (k0 + 1) % 3], t[f0, (k0 + 2) % 3]
        d, b2 = t[f1, (k1 + 2) % 3], t[f1, k1]
        A, B, C, D = xy[a], xy[b], xy[c], xy[d]
        cr = lambda p, q, r: (q[:, 0] - p[:, 0]) * (r[:, 1] - p[:, 1]) - (q[:, 1] - p[:, 1]) * (r[:, 0] - p[:, 0])  # noqa: E731
        dot = lambda p, q, r: ((p - r) * (q - r)).sum(1)  # noqa: E731
        s, u = dot(A, B, C), dot(A, B, D)
        cc, cd = np.abs(cr(C, A, B)), np.abs(cr(D, A, B))
        size = np.maximum(np.maximum(cc, cd), 1e-300) * np.maximum(np.abs(s) + np.abs(u), 1e-300)
        bad = (s * cd + u * cc < -1e-9 * size) & (cr(C, A, D) > 0) & (cr(C, D, B) > 0) & (b2 == b) & (c != d)
        i = np.flatnonzero(bad)
        if not len(i) or (r > 8 and len(i) < 0.002 * len(t)):            # a last handful of edges is not worth many more rounds
            break
        rank = np.full(len(t), len(two))                                         # an edge goes when it is first at both its triangles
        np.minimum.at(rank, f0[i], i)
        np.minimum.at(rank, f1[i], i)
        i = i[(rank[f0[i]] == i) & (rank[f1[i]] == i)]
        t[f0[i]] = np.stack([c[i], a[i], d[i]], 1)
        t[f1[i]] = np.stack([c[i], d[i], b[i]], 1)
    return t


def triangulate(loops, scale=(1.0, 1.0)):
    """Closed loops (n, 2) in any order and direction: (corners (k,), triangles, share of the area that came out wrong).

    corners are positions in the loops laid end to end; triangles name positions in corners and are counter-clockwise.
    scale is the length of a unit step along each axis, for the shape of the triangles only."""
    off, tagged = 0, []
    for x in loops:                                                      # the third column remembers where a corner came from
        x = np.asarray(x, float).reshape(-1, 2)
        y = np.concatenate([x, off + np.arange(len(x))[:, None]], 1)
        off += len(x)
        if len(y) > 1:
            y = y[(x != np.roll(x, 1, 0)).any(1)]
        tagged.append(y)
    corners, tris, off, want = [], [], 0, 0.0
    for region in regions(tagged):
        xyz = np.concatenate(region)
        xy = xyz[:, :2]
        ends = np.cumsum([0] + [len(x) for x in region])
        rings = [list(range(ends[k], ends[k + 1])) for k in range(len(region))]
        ring = rings[0]
        aslant = xy @ _ASLANT                                            # holes in rows and columns have no corners in line here
        for hole in sorted(rings[1:], key=lambda h: aslant[h, 0].min()):
            ring = _bridge(ring, hole, aslant)
        t = np.asarray(ears(xy, ring), np.int64).reshape(-1, 3)
        if len(t):
            e = xy[t]
            got = np.abs((e[:, 1, 0] - e[:, 0, 0]) * (e[:, 2, 1] - e[:, 0, 1]) - (e[:, 1, 1] - e[:, 0, 1]) * (e[:, 2, 0] - e[:, 0, 0])).sum() / 2
            tris.append(flips(xy * scale, t) + off)
            hold = area(region[0]) + sum(area(x) for x in region[1:])
            want += hold
            wrong = abs(got - hold) if len(tris) == 1 else wrong + abs(got - hold)
        corners.append(xyz[:, 2].astype(np.int64))
        off += len(xyz)
    if not tris:
        return np.zeros(0, np.int64), np.zeros((0, 3), np.int64), 1.0
    return np.concatenate(corners), np.concatenate(tris), wrong / want if want > 0 else 1.0
