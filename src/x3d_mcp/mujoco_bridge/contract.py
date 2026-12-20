"""The contact-arm/1 physical profile of contract x3d-mujoco/0.1, ported from the browser bridge.

Source of truth: X3D-MuJoCo Proto-Bridge 0.1, src/bridge/contract.ts and
src/bridge/model.ts. `compile_recipe` must produce the same MJCF bytes as the
browser's compileRecipe: experiment packages are checked by exact equality
(tests/test_bridge_tools.py compares against packages exported by the browser).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from x3d_mcp.mujoco_bridge import PROTOCOL

PROFILE = "contact-arm/1"
DEFAULT_RECIPE = {
    "profile": PROFILE, "upperLength": 0.55, "lowerLength": 0.45, "upperMass": 0.65, "lowerMass": 0.4,
    "obstacle": {"position": [0.88, 0.56, 0.34], "radius": 0.11},
}
DEFAULT_TARGET = [0.35, 0.6]
BINDINGS = [
    {"id": "arm.upper", "def": "BodyUpper", "mj": "upper", "authority": "MuJoCo", "role": "body"},
    {"id": "arm.lower", "def": "BodyLower", "mj": "lower", "authority": "MuJoCo", "role": "body"},
    {"id": "world.obstacle", "def": "ObstacleHandle", "mj": "obstacle", "authority": "X3D authoring → compile", "role": "static geom"},
    {"id": "arm.goal", "def": "TargetHandle", "mj": "shoulder/elbow targets", "authority": "X3D command → controller", "role": "controller target"},
    {"id": "sensor.tip_touch", "def": "ContactForce", "mj": "tip_touch", "authority": "MuJoCo", "role": "physical sensor"},
]
LOSSES = [
    "Experimental contact-arm/1 subset, not a general X3D↔MJCF converter.",
    "X3D cylinders/spheres illustrate MuJoCo capsule links; link collision is disabled, with contact at the spherical tip only.",
    "No native X3D RigidBodyPhysics conformance is claimed: MuJoCo is the external dynamics authority.",
    "Imported X3D is normalized to this profile. Only declared physical annotations, obstacle position/radius and joint targets are read; other presentation edits are reported as outside the importer contract.",
    "Snapshots and experiment records are not full integration-state replay checkpoints.",
]
# Joint-space PD used by the browser's "Measure 5 s" (src/mujoco/controllers.ts, arm-joint-pd-v1).
ARM_PD = {"recipe": "arm-joint-pd-v1", "formula": "u_i = 12*(target_i-q_i) - 2.4*qvel_i",
          "joints": ["shoulder", "elbow"], "clamp": "compiled actuator ctrlrange", "kp": 12.0, "kd": 2.4}

_TEMPLATE = (Path(__file__).parent / "data" / "contact_arm_template.xml").read_text("utf-8")


def js_num(x: float) -> str:
    """Format a number exactly as JavaScript's String(number) does (shortest round-trip digits)."""
    if not math.isfinite(x):
        raise ValueError("finite number required")
    if x == 0:
        return "0"
    if x == int(x) and abs(x) <= 2**53:
        return str(int(x))
    a = abs(x)
    if 1e-6 <= a < 1e21:
        return np.format_float_positional(x, unique=True, trim="-")
    mant, exp = np.format_float_scientific(x, unique=True, trim="-").split("e")
    return f"{mant}e{'+' if int(exp) >= 0 else '-'}{abs(int(exp))}"


def _finite(v, lo: float, hi: float, label: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < lo or v > hi:
        raise ValueError(f"{label}: finite value in [{js_num(lo)}, {js_num(hi)}] required")
    return float(v) if isinstance(v, float) else v


def parse_target(v) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ValueError("target: two angles required")
    return [_finite(v[0], -1.8, 1.8, "shoulder target"), _finite(v[1], -1.8, 1.8, "elbow target")]


def parse_recipe(v) -> dict:
    if not isinstance(v, dict):
        raise ValueError("recipe: object required")
    o = v.get("obstacle")
    if not isinstance(o, dict):
        raise ValueError("obstacle: object required")
    if v.get("profile") != PROFILE:
        raise ValueError(f"Expected physical profile {PROFILE}")
    p = o.get("position")
    if not isinstance(p, (list, tuple)) or len(p) != 3:
        raise ValueError("obstacle.position: xyz required")
    return {
        "profile": PROFILE,
        "upperLength": _finite(v.get("upperLength"), 0.25, 0.85, "upper length"),
        "lowerLength": _finite(v.get("lowerLength"), 0.2, 0.75, "lower length"),
        "upperMass": _finite(v.get("upperMass"), 0.1, 2, "upper mass"),
        "lowerMass": _finite(v.get("lowerMass"), 0.1, 2, "lower mass"),
        "obstacle": {
            "position": [_finite(p[0], 0.2, 1.1, "obstacle x"), _finite(p[1], 0.15, 0.95, "obstacle y"),
                         _finite(p[2], 0.34, 0.34, "obstacle z (fixed plane)")],
            "radius": _finite(o.get("radius"), 0.04, 0.18, "obstacle radius"),
        },
    }


def compile_recipe(recipe: dict) -> str:
    """Port of compileRecipe (model.ts): string substitutions on the curated arm MJCF."""
    r = parse_recipe(recipe)
    n = js_num
    pos = " ".join(n(c) for c in r["obstacle"]["position"])
    return (_TEMPLATE
            .replace('size="0.08 0.055" rgba=', 'size="0.08 0.055" mass="0" rgba=', 1)
            .replace('size="0.065 0.05" rgba=', 'size="0.065 0.05" mass="0" rgba=', 1)
            .replace('pos="0.88 0.56 0.34" size="0.11"', f'pos="{pos}" size="{n(r["obstacle"]["radius"])}"', 1)
            .replace('fromto="0 0 0 0.55 0 0"', f'fromto="0 0 0 {n(r["upperLength"])} 0 0"', 1)
            .replace('mass="0.65"', f'mass="{n(r["upperMass"])}"', 1)
            .replace('pos="0.55 0 0"', f'pos="{n(r["upperLength"])} 0 0"', 1)
            .replace('fromto="0 0 0 0.45 0 0"', f'fromto="0 0 0 {n(r["lowerLength"])} 0 0"', 1)
            .replace('mass="0.4"', f'mass="{n(r["lowerMass"])}"', 1)
            .replace('pos="0.45 0 0"', f'pos="{n(r["lowerLength"])} 0 0"'))


def manifest(recipe: dict, target) -> dict:
    return {
        "protocol": PROTOCOL, "profile": PROFILE, "recipe": parse_recipe(recipe), "target": parse_target(target),
        "authority": {"dynamics": "MuJoCo", "presentation": "X3D", "modelEdits": "explicit recipe recompilation"},
        "coordinates": {"mujoco": "Z-up metres, wxyz quaternions", "x3d": "Y-up metres, axis-angle rotations",
                        "basis": "(x,y,z)_M → (x,z,-y)_X"},
        "bindings": BINDINGS, "losses": LOSSES,
    }


# Coordinate convention shared with the browser (src/bridge/math.ts).
def mj_to_x3d(p) -> list[float]:
    x, y, z = (float(c) for c in p)
    return [x, z, -y]


def rotation_to_x3d(q) -> list[float]:
    """MuJoCo wxyz quaternion -> X3D axis-angle in the Y-up basis (q_X = C q_M C^-1)."""
    w, x, y, z = (float(c) for c in q)
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if not math.isfinite(n) or n < 1e-12:
        raise ValueError("Invalid quaternion")
    w, x, y, z = w / n, x / n, y / n, z / n
    if w < 0:
        w, x, y, z = -w, -x, -y, -z
    s = math.sqrt(x * x + y * y + z * z)
    return [0.0, 1.0, 0.0, 0.0] if s < 1e-10 else [x / s, z / s, -y / s, 2 * math.atan2(s, w)]
