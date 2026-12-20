"""Read bridge scenes and experiment packages; write packages (contract x3d-mujoco/0.1).

Ports of readScene (src/bridge/scene.ts) and importBundle (src/bridge/package.ts),
with one deliberate difference: ZIP members are inflated with a hard byte cap
(safety.bounded_read), closing the lying-header ZIP bomb gap (T11) that the
browser importer still has.
"""

from __future__ import annotations

import io
import json
import zipfile

from x3d_mcp.mujoco_bridge import PROTOCOL
from x3d_mcp.mujoco_bridge.contract import LOSSES, PROFILE, compile_recipe, manifest, parse_recipe, parse_target
from x3d_mcp.mujoco_bridge.safety import UnsafeInput, bounded_read, open_package, parse_xml

MAX_SCENE_CHARS = 200_000
ALLOWED_NODES = {
    "X3D", "head", "meta", "unit", "Scene", "WorldInfo", "MetadataSet", "MetadataString", "MetadataDouble",
    "NavigationInfo", "Background", "Viewpoint", "DirectionalLight", "Transform", "Shape", "Appearance",
    "Material", "Box", "Cylinder", "Sphere", "TouchSensor", "PlaneSensor", "Switch", "ROUTE",
}
MAX_DEPTH = 64
CORE_MEMBERS = ("manifest.json", "x3d/scene.x3d", "mjcf/model.xml")


def bridge_protocol_of(root) -> str | None:
    """The contract a scene declares (MetadataSet name), or None for a plain X3D scene."""
    for el in root.iter("MetadataSet"):
        if el.get("name", "").startswith("x3d-mujoco/"):
            return el.get("name")
    return None


def read_contact_arm_scene(xml: str) -> dict:
    """Read the supported annotations from a contact-arm/1 scene. Returns {recipe, target, warnings}."""
    if len(xml) > MAX_SCENE_CHARS:
        raise UnsafeInput("X3D profile import limit is 200 KB")
    root = parse_xml(xml, "X3D")
    if root.tag != "X3D":
        raise ValueError("Well-formed X3D XML required")
    defs: dict[str, object] = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag not in ALLOWED_NODES:
            raise UnsafeInput(f"Unsupported node {el.tag}; only the declared script-free profile is accepted")
        depth = sum(1 for _ in el.iterancestors())
        if depth > MAX_DEPTH:
            raise UnsafeInput(f"Scene nesting deeper than {MAX_DEPTH} is outside the profile")
        for name in el.attrib:
            local = name.split("}")[-1]
            if local.lower().startswith("on") or local.lower().endswith("url"):
                raise UnsafeInput("Executable or external-resource attributes are outside this profile")
        d = el.get("DEF")
        if d:
            if d in defs:
                raise ValueError(f"Duplicate DEF {d}")
            defs[d] = el

    def node(name):
        if name not in defs:
            raise ValueError(f"Missing bridge node {name}")
        return defs[name]

    data = node("BridgeManifest").get("value", "")
    try:
        m = json.loads(json.loads(data))  # MFString holding one JSON string whose value is the manifest
    except (ValueError, TypeError) as exc:
        raise ValueError("BridgeManifest must contain one quoted JSON manifest string") from exc
    if not isinstance(m, dict) or m.get("protocol") != PROTOCOL or m.get("profile") != PROFILE:
        raise ValueError("Unsupported embedded bridge profile")
    r = parse_recipe(m.get("recipe"))

    def scalar(d):
        parts = node(d).get("value", "").split()
        try:
            vals = [float(p) for p in parts]
        except ValueError:
            vals = []
        if len(vals) != 1 or not all(v == v and abs(v) != float("inf") for v in vals):
            raise ValueError(f"{d}: one finite number required")
        return vals[0]

    r["upperLength"], r["lowerLength"] = scalar("UpperLength"), scalar("LowerLength")
    r["upperMass"], r["lowerMass"] = scalar("UpperMass"), scalar("LowerMass")
    try:
        p = [float(c) for c in node("ObstacleHandle").get("translation", "").split()]
    except ValueError:
        p = []
    if len(p) != 3 or p[2] != 0:
        raise ValueError("ObstacleHandle must remain in its local xy authoring plane")
    r["obstacle"]["position"] = [p[0], p[1], 0.34]
    try:
        r["obstacle"]["radius"] = float(node("ObstacleGeometry").get("radius", "nan"))
    except ValueError:
        r["obstacle"]["radius"] = float("nan")
    try:
        target = parse_target([float(c) for c in node("JointTargets").get("value", "").split()])
    except ValueError as exc:
        raise ValueError(f"JointTargets: {exc}") from exc
    return {"recipe": parse_recipe(r), "target": target, "manifest": m,
            "warnings": [LOSSES[3], "Serialized body poses, sensor values and drag state are observations only; import resets physics to home."]}


def read_package(data: bytes) -> dict:
    """Port of importBundle with bounded inflation. Returns {recipe, target, scene, mjcf, members, warnings}."""
    z = open_package(data)
    names = set(z.namelist())
    for n in CORE_MEMBERS:
        if n not in names:
            raise ValueError(f"Missing package member {n}")
    try:
        m = json.loads(bounded_read(z, "manifest.json").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"manifest.json is not JSON: {exc}") from exc
    if not isinstance(m, dict) or m.get("protocol") != PROTOCOL or m.get("profile") != PROFILE:
        raise ValueError("Unsupported package profile")
    scene = bounded_read(z, "x3d/scene.x3d").decode("utf-8")
    parsed = read_contact_arm_scene(scene)
    if parse_recipe(m.get("recipe")) != parsed["recipe"] or parse_target(m.get("target")) != parsed["target"]:
        raise ValueError("Manifest and X3D physical annotations disagree. Import the edited X3D directly to normalize it.")
    mjcf = bounded_read(z, "mjcf/model.xml").decode("utf-8")
    if mjcf != compile_recipe(parsed["recipe"]):
        raise ValueError("MJCF is inconsistent with the declared physical profile")
    return {**parsed, "scene": scene, "mjcf": mjcf, "members": sorted(names)}


def write_package(recipe: dict, target, scene: str, records: dict[str, object], readme_note: str = "") -> bytes:
    """Write an x3d-mujoco/0.1 experiment package: the three core members plus records/*.json.

    `scene` is carried verbatim (it must read back to the same recipe and target);
    the MJCF is regenerated, so the package always passes the browser's consistency check.
    """
    parsed = read_contact_arm_scene(scene)
    if parsed["recipe"] != parse_recipe(recipe) or parsed["target"] != parse_target(target):
        raise ValueError("scene annotations differ from the recipe/target being packaged")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest(recipe, target), indent=2, ensure_ascii=False))
        z.writestr("x3d/scene.x3d", scene)
        z.writestr("mjcf/model.xml", compile_recipe(recipe))
        for name, obj in records.items():
            if "/" in name or ".." in name or not name.endswith(".json"):
                raise ValueError(f"record name {name!r}: a plain *.json file name is required")
            z.writestr(f"records/{name}", json.dumps(obj, indent=2, ensure_ascii=False))
        z.writestr("README.txt", "X3D↔MuJoCo experimental contact-arm/1 package (written by x3d_mcp's bridge tools).\n"
                   "Open x3d/scene.x3d in an X3D browser; import the ZIP into the prototype to compile the supported physical annotations.\n"
                   + (readme_note + "\n" if readme_note else ""))
    return buf.getvalue()
