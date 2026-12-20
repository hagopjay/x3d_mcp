"""MJCF -> X3D 4.0 visual snapshot (profile mjcf-snapshot/0, experimental).

Compiles the MJCF with MuJoCo, poses it (qpos0 or a keyframe), and writes
standard X3D: one Transform per body at its world pose, one Shape per visible
geom in the body frame, physical facts as Metadata, and a manifest plus a
machine-readable loss report in a MetadataSet named x3d-mujoco/0.1.

Coordinates follow the bridge contract: MuJoCo Z-up -> X3D Y-up with the proper
rotation C: (x,y,z)_M -> (x,z,-y)_X applied to positions, and C q C^-1 to
rotations. A MuJoCo geom's local z axis therefore becomes X3D's local y axis,
which is the axis of X3D's Cylinder, so capsules and cylinders need no extra
rotation.

It is a *snapshot*: joints, actuators, sensors, contacts and dynamics stay in
MuJoCo and are listed as losses, never silently dropped.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from xml.sax.saxutils import quoteattr

import mujoco
import numpy as np

from x3d_mcp.mujoco_bridge import PROTOCOL
from x3d_mcp.mujoco_bridge.contract import mj_to_x3d, rotation_to_x3d
from x3d_mcp.mujoco_bridge.safety import check_model_size, clip_name, screen_mjcf

SNAPSHOT_PROFILE = "mjcf-snapshot/0"
_GT = mujoco.mjtGeom
_JT = {int(mujoco.mjtJoint.mjJNT_FREE): "free", int(mujoco.mjtJoint.mjJNT_BALL): "ball",
       int(mujoco.mjtJoint.mjJNT_SLIDE): "slide", int(mujoco.mjtJoint.mjJNT_HINGE): "hinge"}


def _f(x: float) -> str:
    """Compact, round-trippable number text for X3D attributes."""
    x = float(x)
    if x == 0:
        return "0"
    s = repr(round(x, 9))
    return s[:-2] if s.endswith(".0") else s


def _v(vals) -> str:
    return " ".join(_f(v) for v in vals)


def _def_id(prefix: str, name: str, index: int, used: set[str]) -> str:
    """A valid, unique X3D DEF (an XML ID-like token) derived from an input name."""
    base = re.sub(r"[^A-Za-z0-9_]", "_", name or "")[:48] or str(index)
    d = f"{prefix}_{base}"
    k = 2
    while d in used:
        d = f"{prefix}_{base}_{k}"
        k += 1
    used.add(d)
    return d


def _mf(*strings: str) -> str:
    """An MFString attribute value (quoted, escaped for XML by the caller via quoteattr)."""
    return " ".join(json.dumps(s, ensure_ascii=False) for s in strings)


def compile_mjcf(xml: str) -> mujoco.MjModel:
    """Screen (no includes, files or plugins), compile from a string, then apply size limits."""
    screen_mjcf(xml)
    try:
        model = mujoco.MjModel.from_xml_string(xml)
    except ValueError as exc:
        raise ValueError(f"MuJoCo could not compile the MJCF: {exc}") from exc
    check_model_size(model)
    return model


def _rgba(m, g) -> tuple[list[float], float]:
    mat = int(m.geom_matid[g])
    rgba = m.mat_rgba[mat] if mat >= 0 else m.geom_rgba[g]
    return [float(c) for c in rgba[:3]], float(rgba[3])


def _geom_shape(m, g, losses: dict[str, int]) -> str | None:
    """X3D geometry (possibly wrapped in a scaling Transform) for geom g, in X3D-local axes."""
    t, s = int(m.geom_type[g]), m.geom_size[g]
    if t == _GT.mjGEOM_SPHERE:
        return f'<Sphere radius="{_f(s[0])}"/>'
    if t == _GT.mjGEOM_BOX:  # half-sizes (x,y,z)_M -> full sizes in X3D axes (x, z, y)
        return f'<Box size="{_v([2 * s[0], 2 * s[2], 2 * s[1]])}"/>'
    if t == _GT.mjGEOM_CYLINDER:
        return f'<Cylinder radius="{_f(s[0])}" height="{_f(2 * s[1])}"/>'
    if t == _GT.mjGEOM_CAPSULE:
        return None  # composed by the caller (cylinder + two spheres)
    if t == _GT.mjGEOM_ELLIPSOID:
        return None  # composed by the caller (scaled sphere)
    if t == _GT.mjGEOM_PLANE:
        return None  # composed by the caller (thin box)
    if t == _GT.mjGEOM_MESH:
        return None  # composed by the caller (IndexedTriangleSet)
    name = {int(_GT.mjGEOM_HFIELD): "hfield", int(_GT.mjGEOM_SDF): "sdf"}.get(t, f"type{t}")
    losses[f"geom type {name} not converted"] = losses.get(f"geom type {name} not converted", 0) + 1
    return "SKIP"


def _appearance(rgb, alpha) -> str:
    tr = f' transparency="{_f(1 - alpha)}"' if alpha < 1 else ""
    return f'<Appearance><Material diffuseColor="{_v(rgb)}"{tr}/></Appearance>'


def _geom_x3d(m, g, losses) -> str | None:
    rgb, alpha = _rgba(m, g)
    if alpha <= 0:
        losses["fully transparent geoms omitted"] = losses.get("fully transparent geoms omitted", 0) + 1
        return None
    if int(m.geom_group[g]) >= 3:
        losses["geoms in groups >= 3 omitted (hidden by MuJoCo's default viewer)"] = \
            losses.get("geoms in groups >= 3 omitted (hidden by MuJoCo's default viewer)", 0) + 1
        return None
    app = _appearance(rgb, alpha)
    t, s = int(m.geom_type[g]), m.geom_size[g]
    shape = _geom_shape(m, g, losses)
    if shape == "SKIP":
        return None
    if shape is not None:
        body = f"<Shape>{app}{shape}</Shape>"
    elif t == _GT.mjGEOM_CAPSULE:
        r, h = _f(s[0]), _f(s[1])
        body = (f'<Shape>{app}<Cylinder radius="{r}" height="{_f(2 * s[1])}"/></Shape>'
                f'<Transform translation="0 {h} 0"><Shape>{app}<Sphere radius="{r}"/></Shape></Transform>'
                f'<Transform translation="0 -{h} 0"><Shape>{app}<Sphere radius="{r}"/></Shape></Transform>')
    elif t == _GT.mjGEOM_ELLIPSOID:
        body = f'<Transform scale="{_v([s[0], s[2], s[1]])}"><Shape>{app}<Sphere radius="1"/></Shape></Transform>'
    elif t == _GT.mjGEOM_PLANE:
        sx = s[0] if s[0] > 0 else 10.0
        sy = s[1] if s[1] > 0 else 10.0
        if s[0] <= 0 or s[1] <= 0:
            losses["infinite planes drawn as 20 m squares"] = losses.get("infinite planes drawn as 20 m squares", 0) + 1
        body = f'<Transform translation="0 -0.001 0"><Shape>{app}<Box size="{_v([2 * sx, 0.002, 2 * sy])}"/></Shape></Transform>'
    elif t == _GT.mjGEOM_MESH:
        mid = int(m.geom_dataid[g])
        va, vn = int(m.mesh_vertadr[mid]), int(m.mesh_vertnum[mid])
        fa, fn = int(m.mesh_faceadr[mid]), int(m.mesh_facenum[mid])
        verts = np.asarray(m.mesh_vert[va:va + vn])
        faces = np.asarray(m.mesh_face[fa:fa + fn]).reshape(-1)
        pts = " ".join(_v(mj_to_x3d(p)) for p in verts)
        body = (f'<Shape>{app}<IndexedTriangleSet solid="false" index="{" ".join(str(int(i)) for i in faces)}">'
                f'<Coordinate point="{pts}"/></IndexedTriangleSet></Shape>')
    else:  # pragma: no cover - every handled type returns above
        return None
    pos = mj_to_x3d(m.geom_pos[g])
    rot = rotation_to_x3d(m.geom_quat[g])
    attrs = f'translation="{_v(pos)}"' + (f' rotation="{_v(rot)}"' if abs(rot[3]) > 1e-12 else "")
    return f"<Transform {attrs}>{body}</Transform>"


def mjcf_to_x3d(xml: str, keyframe: str = "", title: str = "") -> dict:
    """Convert MJCF to an X3D 4.0 snapshot. Returns {x3d, losses, stats, manifest}."""
    model_name = screen_mjcf(xml).get("model", "")
    model = compile_mjcf(xml)
    data = mujoco.MjData(model)
    if keyframe:
        k = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_KEY, keyframe)
        if k < 0:
            raise ValueError(f"keyframe {clip_name(keyframe)!r} not found")
        mujoco.mj_resetDataKeyframe(model, data, k)
    mujoco.mj_forward(model, data)
    m, d = model, data
    losses: dict[str, int] = {}
    used: set[str] = set()
    name = lambda t, i: mujoco.mj_id2name(m, t, i) or ""  # noqa: E731

    bodies_x3d = []
    geoms_out = 0
    for b in range(m.nbody):
        geoms = [g for g in range(m.ngeom) if int(m.geom_bodyid[g]) == b]
        parts = [p for p in (_geom_x3d(m, g, losses) for g in geoms) if p]
        geoms_out += len(parts)
        bname = name(mujoco.mjtObj.mjOBJ_BODY, b) or ("world" if b == 0 else f"body{b}")
        joints = [(name(mujoco.mjtObj.mjOBJ_JOINT, j), _JT.get(int(m.jnt_type[j]), "?"))
                  for j in range(m.njnt) if int(m.jnt_bodyid[j]) == b]
        if b and not parts and not joints:
            continue
        logical = f"mj.body.{clip_name(bname)}"
        meta = [f'<MetadataString containerField="value" name="bridge.logicalId" value={quoteattr(_mf(logical))}/>']
        if b:
            meta.append(f'<MetadataDouble containerField="value" name="mass_kg" value="{_f(m.body_mass[b])}"/>')
        if joints:
            meta.append(f'<MetadataString containerField="value" name="joints" '
                        f'value={quoteattr(_mf(*[f"{clip_name(n) or "(unnamed)"}:{t}" for n, t in joints]))}/>')
        metaset = f'<MetadataSet containerField="metadata" name="mujoco_body">{"".join(meta)}</MetadataSet>'
        did = _def_id("Body", bname, b, used)
        if b == 0:
            bodies_x3d.append(f'<Transform DEF="{did}">{metaset}{"".join(parts)}</Transform>')
        else:
            pos, rot = mj_to_x3d(d.xpos[b]), rotation_to_x3d(d.xquat[b])
            r = f' rotation="{_v(rot)}"' if abs(rot[3]) > 1e-12 else ""
            bodies_x3d.append(f'<Transform DEF="{did}" translation="{_v(pos)}"{r}>{metaset}{"".join(parts)}</Transform>')

    # Everything the snapshot does not carry, stated rather than dropped.
    for label, n in [("joints (kinematic tree kept as metadata only)", m.njnt), ("actuators", m.nu),
                     ("sensors", m.nsensor), ("sites", m.nsite), ("tendons", m.ntendon),
                     ("equality constraints", m.neq), ("lights (one fixed X3D light is used)", m.nlight),
                     ("cameras", m.ncam), ("textures (flat material colours only)", m.ntex),
                     ("keyframes", m.nkey)]:
        if n:
            losses[f"{label} not represented in X3D"] = int(n)
    losses["dynamics, contacts and solver options stay in MuJoCo (no X3D RigidBodyPhysics mapping)"] = 1
    loss_list = [{"what": k, "count": v} for k, v in sorted(losses.items())]

    center, extent = mj_to_x3d(m.stat.center), float(m.stat.extent) or 1.0
    eye = [center[0], center[1] + 0.9 * extent, center[2] + 2.2 * extent]
    pitch = -math.atan2(0.9, 2.2)
    sha = hashlib.sha256(xml.encode("utf-8")).hexdigest()
    man = {
        "protocol": PROTOCOL, "profile": SNAPSHOT_PROFILE, "engine": f"MuJoCo {mujoco.__version__}",
        "source": {"sha256": sha, "model": clip_name(model_name)},
        "pose": {"keyframe": clip_name(keyframe) or None, "qpos": [float(x) for x in d.qpos[:64]]},
        "authority": {"dynamics": "MuJoCo", "presentation": "X3D"},
        "coordinates": {"mujoco": "Z-up metres, wxyz quaternions", "x3d": "Y-up metres, axis-angle rotations",
                        "basis": "(x,y,z)_M → (x,z,-y)_X"},
        "counts": {"nbody": int(m.nbody), "ngeom": int(m.ngeom), "geomsWritten": geoms_out, "njnt": int(m.njnt),
                   "nu": int(m.nu), "nsensor": int(m.nsensor)},
        "losses": loss_list,
    }
    t = clip_name(title) or "MuJoCo model snapshot"
    x3d = f"""<?xml version="1.0" encoding="UTF-8"?>
<X3D profile="Interchange" version="4.0">
<head><unit category="length" name="metre" conversionFactor="1"/><unit category="angle" name="radian" conversionFactor="1"/><unit category="mass" name="kilogram" conversionFactor="1"/><meta name="title" content={quoteattr(t)}/><meta name="generator" content={quoteattr(f"x3d_mcp mjcf_to_x3d ({SNAPSHOT_PROFILE}, MuJoCo {mujoco.__version__})")}/></head>
<Scene>
<WorldInfo title={quoteattr(t)} info={quoteattr(_mf("Visual snapshot of a MuJoCo model. Dynamics stay in MuJoCo; see the manifest's losses."))}>
<MetadataSet DEF="BridgeContract" containerField="metadata" name="{PROTOCOL}">
<MetadataString DEF="BridgeManifest" containerField="value" name="manifest" value={quoteattr(_mf(json.dumps(man, ensure_ascii=False)))}/>
</MetadataSet>
</WorldInfo>
<NavigationInfo type='"EXAMINE" "ANY"' headlight="true"/>
<Background skyColor=".025 .045 .075"/>
<Viewpoint DEF="HomeView" description="Overview" position="{_v(eye)}" orientation="1 0 0 {_f(pitch)}" centerOfRotation="{_v(center)}"/>
<DirectionalLight direction="-.4 -1 -.3" intensity="0.8"/>
{chr(10).join(bodies_x3d)}
</Scene></X3D>
"""
    return {"x3d": x3d, "manifest": man, "losses": loss_list,
            "stats": {"bytes": len(x3d.encode("utf-8")), **man["counts"]}}
