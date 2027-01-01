"""Rotations, frames and rigid-body arithmetic shared by both sides. Quaternions are (w, x, y, z)."""
from __future__ import annotations

import math

import numpy as np

# X3D is +Y up, SimReady USD is +Z up. +90 degrees about X: (x, y, z) -> (x, -z, y). An X3D +Z front becomes -Y.
Y2Z = np.array([[1.0, 0, 0], [0, 0, -1.0], [0, 1.0, 0]])


def rot4(m3, t=(0.0, 0.0, 0.0)) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = m3
    m[:3, 3] = t
    return m


def axis_angle(ax, ang) -> np.ndarray:
    """3x3 rotation about an axis of any length; the identity for a zero axis, as X3D browsers do."""
    x, y, z = (float(v) for v in ax)
    n = math.sqrt(x * x + y * y + z * z)
    if n < 1e-12 or not math.isfinite(n) or not math.isfinite(ang):
        return np.eye(3)
    x, y, z = x / n, y / n, z / n
    c, s = math.cos(ang), math.sin(ang)
    v = 1 - c
    return np.array([[c + x * x * v, x * y * v - z * s, x * z * v + y * s],
                     [y * x * v + z * s, c + y * y * v, y * z * v - x * s],
                     [z * x * v - y * s, z * y * v + x * s, c + z * z * v]])


def mat_quat(m) -> np.ndarray:
    """3x3 rotation to a unit quaternion with w >= 0 (Shepperd's method)."""
    m = np.asarray(m, float)
    t = np.trace(m)
    k = int(np.argmax([t, m[0, 0], m[1, 1], m[2, 2]]))
    if k == 0:
        q = np.array([1 + t, m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]])
    elif k == 1:
        q = np.array([m[2, 1] - m[1, 2], 1 + m[0, 0] - m[1, 1] - m[2, 2], m[0, 1] + m[1, 0], m[0, 2] + m[2, 0]])
    elif k == 2:
        q = np.array([m[0, 2] - m[2, 0], m[0, 1] + m[1, 0], 1 - m[0, 0] + m[1, 1] - m[2, 2], m[1, 2] + m[2, 1]])
    else:
        q = np.array([m[1, 0] - m[0, 1], m[0, 2] + m[2, 0], m[1, 2] + m[2, 1], 1 - m[0, 0] - m[1, 1] + m[2, 2]])
    q /= np.linalg.norm(q)
    return -q if q[0] < 0 else q


def quat_mat(q) -> np.ndarray:
    w, x, y, z = np.asarray(q, float) / max(np.linalg.norm(q), 1e-300)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def quat_axis_angle(q):
    """(axis, angle) with 0 <= angle <= pi."""
    q = np.asarray(q, float) / np.linalg.norm(q)
    if q[0] < 0:
        q = -q
    s = float(np.linalg.norm(q[1:]))
    if s < 1e-12:
        return np.array([0.0, 0, 1.0]), 0.0
    return q[1:] / s, 2 * math.atan2(s, float(q[0]))


def split_rigid(m):
    """(rigid 4x4, residual 3x3): m = rigid @ residual, exactly. The residual holds scale, shear and mirroring and is
    baked into points; the rigid part is what USD and every physics engine accept as a pose."""
    m = np.asarray(m, float)
    a = m[:3, :3]
    if np.allclose(a.T @ a, np.eye(3), atol=1e-9) and np.linalg.det(a) > 0:
        r = a
    else:
        # A rotation times an axis-aligned scale keeps its own axes: normalised columns. Anything else: polar.
        n = np.linalg.norm(a, axis=0)
        c = a / np.where(n > 1e-300, n, 1.0)
        if n.min() > 1e-300 and np.allclose(c.T @ c, np.eye(3), atol=1e-9):
            r = c if np.linalg.det(c) > 0 else c * np.array([1.0, 1.0, -1.0])
        else:
            u, _, vt = np.linalg.svd(a)
            r = u @ vt
            if np.linalg.det(r) < 0:
                r = u @ np.diag([1.0, 1.0, -1.0]) @ vt
    # one clean-up step, so that a pose read from seven-digit text is orthonormal to double precision
    u, _, vt = np.linalg.svd(r)
    r = u @ vt
    return rot4(r, m[:3, 3]), r.T @ a


def inv_rigid(m) -> np.ndarray:
    r = m[:3, :3].T
    return rot4(r, -r @ m[:3, 3])


def basis_from(axis, up=None) -> np.ndarray:
    """A right-handed frame whose +X is `axis`; `up`, when given and not parallel, fixes +Z's side."""
    x = np.asarray(axis, float)
    n = np.linalg.norm(x)
    x = x / n if n > 1e-12 else np.array([1.0, 0, 0])
    h = np.asarray(up, float) if up is not None else np.eye(3)[int(np.argmin(np.abs(x)))]
    z = h - x * (h @ x)
    n = np.linalg.norm(z)
    if n < 1e-9:
        return basis_from(axis)
    z /= n
    return np.stack([x, np.cross(z, x), z], 1)


def principal(inertia):
    """(diagonal moments, quaternion of the principal axes) of a symmetric 3x3 inertia tensor."""
    i = np.asarray(inertia, float)
    i = (i + i.T) / 2
    if np.allclose(i, np.diag(np.diag(i)), atol=1e-12 * max(1e-300, np.abs(i).max())):
        return np.diag(i).copy(), np.array([1.0, 0, 0, 0])
    w, v = np.linalg.eigh(i)
    if np.linalg.det(v) < 0:
        v[:, 0] *= -1
    return w, mat_quat(v)


def inertia_ok(inertia, tol=1e-6) -> bool:
    """Positive moments that satisfy the triangle inequality: what a real body can have."""
    w = np.linalg.eigvalsh((np.asarray(inertia, float) + np.asarray(inertia, float).T) / 2)
    return bool(w[0] > 0 and w[0] + w[1] >= w[2] * (1 - tol))


def steiner(mass, r) -> np.ndarray:
    r = np.asarray(r, float)
    return mass * (r @ r * np.eye(3) - np.outer(r, r))


def combine(parts):
    """(mass, centre, inertia about the centre) of [(mass, centre, inertia about own centre)]."""
    m = sum(p[0] for p in parts)
    if m <= 0:
        return 0.0, np.zeros(3), np.zeros((3, 3))
    c = sum(p[0] * np.asarray(p[1], float) for p in parts) / m
    i = sum(np.asarray(p[2], float) + steiner(p[0], np.asarray(p[1], float) - c) for p in parts)
    return m, c, i


# ------------------------------------------------------------------------------------------------ many at once
def steady(q):
    """No quaternion on the far side of the one before it."""
    sign = np.where((q[1:] * q[:-1]).sum(1) < 0, -1.0, 1.0)
    return q * np.concatenate([[1.0], np.cumprod(sign)])[:, None]


def quats_mats(q):
    w, x, y, z = (q / np.linalg.norm(q, axis=1, keepdims=True)).T
    return np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), 2 * (x * y + z * w), 1 - 2 * (x * x + z * z),
                     2 * (y * z - x * w), 2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], 1).reshape(-1, 3, 3)


def mats_quats(m):
    """Many rotations to quaternions: the best conditioned of Shepperd's four forms for each."""
    d = np.stack([1 + m[:, 0, 0] + m[:, 1, 1] + m[:, 2, 2], 1 + m[:, 0, 0] - m[:, 1, 1] - m[:, 2, 2],
                  1 - m[:, 0, 0] + m[:, 1, 1] - m[:, 2, 2], 1 - m[:, 0, 0] - m[:, 1, 1] + m[:, 2, 2]], 1)
    a, b, c = m[:, 2, 1] - m[:, 1, 2], m[:, 0, 2] - m[:, 2, 0], m[:, 1, 0] - m[:, 0, 1]
    e, f, g = m[:, 0, 1] + m[:, 1, 0], m[:, 0, 2] + m[:, 2, 0], m[:, 1, 2] + m[:, 2, 1]
    forms = np.stack([np.stack([d[:, 0], a, b, c], 1), np.stack([a, d[:, 1], e, f], 1), np.stack([b, e, d[:, 2], g], 1), np.stack([c, f, g, d[:, 3]], 1)], 1)
    q = forms[np.arange(len(m)), d.argmax(1)]
    return q / np.linalg.norm(q, axis=1, keepdims=True)
