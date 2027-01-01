"""A thumbnail of an Asset, drawn with numpy alone: z-buffer, one sun, one sky, no GPU and no browser."""
from __future__ import annotations

import numpy as np

from x3d_mcp.usd import meshes
from x3d_mcp.usd.x3d_in import png


def draw(asset, size=256, over=2, azimuth=-55.0, elevation=22.0) -> bytes:
    """A PNG of the asset from its front left, `over` times oversampled."""
    n = size * over
    v, f, c, nr = [], [], [], []
    at = 0
    for b, _, part, m in asset.parts():
        p = part.mesh.points @ m[:3, :3].T + m[:3, 3]
        mat = part.material
        col = np.asarray(mat.color if mat else (.8, .8, .8), float)
        if mat and "base" in mat.textures and col.min() > .95:
            col = np.array([.6, .6, .6])
        glow = np.asarray(mat.emissive if mat else (0, 0, 0), float)
        if mat and mat.opacity < .15:
            continue
        k = len(part.mesh.tris)
        base = part.mesh.colors.mean(1) if part.mesh.colors is not None else np.tile(col, (k, 1))
        v.append(p)
        f.append(part.mesh.tris + at)
        c.append(np.concatenate([base, np.tile(glow, (k, 1))], 1))
        nr.append(part.mesh.normals.mean(1) @ m[:3, :3].T)
        at += len(p)
    if not v:
        return png(size, size, 4, bytes(size * size * 4))
    v, f, c, nr = np.concatenate(v), np.concatenate(f), np.concatenate(c), meshes.unit(np.concatenate(nr))
    # the camera stands to the front left of whatever way the asset faces
    face = np.arctan2(asset.forward[1], asset.forward[0]) if asset.forward else -np.pi / 2
    a, e = face + np.radians(azimuth), np.radians(elevation)
    back = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    right = np.array([-np.sin(a), np.cos(a), 0.0])
    up = np.cross(back, right)
    s = v @ np.stack([right, up, back]).T
    lo, hi = np.percentile(s, .02, 0), np.percentile(s, 99.98, 0)          # a stray far point does not shrink the picture
    scale = .92 * n / max(1e-12, float((hi - lo)[:2].max()))
    x = (s[:, 0] - (lo[0] + hi[0]) / 2) * scale + n / 2
    y = n / 2 - (s[:, 1] - (lo[1] + hi[1]) / 2) * scale
    tri = np.stack([x[f], y[f], s[:, 2][f]], 2)
    depth, who = np.full(n * n, -np.inf), np.full(n * n, -1, np.int64)
    x0, x1 = np.floor(tri[:, :, 0].min(1)), np.ceil(tri[:, :, 0].max(1))
    y0, y1 = np.floor(tri[:, :, 1].min(1)), np.ceil(tri[:, :, 1].max(1))
    span = np.maximum(x1 - x0, y1 - y0) + 1
    seen = (x1 >= 0) & (y1 >= 0) & (x0 < n) & (y0 < n)
    step, last = 2, 0
    while last < 2 * n + 4:                                               # triangles of like size together, each on its own small grid
        idx = np.flatnonzero(seen & (span > last) & (span <= step))
        g = np.arange(step)
        for i in range(0, len(idx), max(1, (1 << 21) // (step * step))):
            k = idx[i:i + max(1, (1 << 21) // (step * step))]
            t = tri[k]
            px = (x0[k, None] + g)[:, None, :] + .5
            py = (y0[k, None] + g)[:, :, None] + .5
            d = [(t[:, j, 0], t[:, j, 1]) for j in range(3)]
            w = [(d[(j + 2) % 3][0][:, None, None] - d[(j + 1) % 3][0][:, None, None]) * (py - d[(j + 1) % 3][1][:, None, None])
                 - (d[(j + 2) % 3][1][:, None, None] - d[(j + 1) % 3][1][:, None, None]) * (px - d[(j + 1) % 3][0][:, None, None]) for j in range(3)]
            area = w[0] + w[1] + w[2]
            sg = np.sign(area)
            hit = (sg * w[0] >= 0) & (sg * w[1] >= 0) & (sg * w[2] >= 0) & (sg != 0) & (px >= 0) & (px < n) & (py >= 0) & (py < n)
            r, yy, xx = np.nonzero(hit)
            if not len(r):
                continue
            ar = area[r, yy, xx]
            z = sum(w[j][r, yy, xx] * t[r, j, 2] for j in range(3)) / ar
            at = (py[r, yy, 0] - .5).astype(np.int64) * n + (px[r, 0, xx] - .5).astype(np.int64)
            order = np.argsort(z, kind="stable")                          # the nearest is written last and stays
            at, z, r = at[order], z[order], r[order]
            closer = z > depth[at]
            depth[at[closer]], who[at[closer]] = z[closer], k[r[closer]]
        last, step = step, step * 2
    img = np.zeros((n * n, 4))
    on = who >= 0
    q = who[on]
    nn = nr[q] * np.where((nr[q] @ back) < 0, -1, 1)[:, None]
    sun = meshes.unit(back + .8 * up - .5 * right)
    light = .28 + .22 * (nn[:, 2:3] * .5 + .5) + .85 * np.clip(nn @ sun, 0, 1)[:, None]
    shine = .18 * np.clip(nn @ meshes.unit(sun + back), 0, 1)[:, None] ** 40
    rgb = np.clip(c[q, :3] * light + shine + c[q, 3:], 0, 1)
    img[on, :3], img[on, 3] = np.where(rgb <= .0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - .055), 1
    img = img.reshape(n, n, 4)
    img[..., :3] *= img[..., 3:]
    img = img.reshape(size, over, size, over, 4).mean((1, 3))
    img[..., :3] /= np.maximum(img[..., 3:], 1e-6)
    return png(size, size, 4, (np.clip(img, 0, 1) * 255 + .5).astype(np.uint8).tobytes())
