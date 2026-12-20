"""X3D <-> MuJoCo bridge tools (contract x3d-mujoco/0.1) on MuJoCo's Python bindings.

validate_scene  X3D schema + semantic checks, plus the bridge contract when a scene or
                experiment package declares one (profile annotations, package consistency,
                and an actual MuJoCo compile).
mjcf_to_x3d     MJCF -> standard X3D 4.0 snapshot with a machine-readable loss report.
simulate        run MJCF, a bridge scene or an experiment package on native MuJoCo;
                returns a trial record (the browser's trial-v1 shape) and can write a package.

Untrusted input rules (bridge THREAT-MODEL.md): DTDs/entities refused, no MJCF includes,
file references or plugins, bounded ZIP inflation, size and time limits, path input and
package writing only over stdio.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from x3d_mcp.mcp_compat import FastMCP

from x3d_mcp.validation.semantic import validate_semantic as _validate_semantic
from x3d_mcp.validation.validate import validate_xml
from x3d_mcp.x3d_utils.source import _http_transport_active

PACKAGE_SUFFIX = ".zip"
MAX_FILE_BYTES = 2_000_000


def _load(content: str, path: str) -> tuple[str, str | bytes, str]:
    """Return (kind, data, label). kind: 'zip' (bytes) or 'text' (str)."""
    has_c, has_p = bool(content and content.strip()), bool(path and path.strip())
    if has_c == has_p:
        raise ValueError("Provide exactly one of `content` (inline text) or `path` (a local file).")
    if has_c:
        return "text", content, "inline content"
    if _http_transport_active():
        raise ValueError("Path input is disabled over the HTTP transport. Provide inline content instead.")
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"File not found: {p}")
    if p.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"{p.name} is larger than {MAX_FILE_BYTES} bytes")
    if p.suffix.lower() == PACKAGE_SUFFIX:
        return "zip", p.read_bytes(), p.name
    return "text", p.read_text(encoding="utf-8"), p.name


def _semantic_summary(text: str) -> dict:
    report = _validate_semantic(text)
    m = re.search(r"Found (\d+) error\(s\), (\d+) warning\(s\)", report)
    codes = re.findall(r"^- \*\*\[([a-z0-9-]+)\]\*\*", report, re.M)
    errors = re.findall(r"^## Errors\n\n((?:- .*\n?)+)", report, re.M)
    return {"errors": int(m.group(1)) if m else 0, "warnings": int(m.group(2)) if m else 0,
            "codes": {c: codes.count(c) for c in sorted(set(codes))},
            "errorLines": [ln[2:300] for ln in errors[0].strip().splitlines()][:10] if errors else []}


def _x3d_checks(text: str) -> dict:
    xsd = validate_xml(text)
    return {"xsd": {"valid": xsd["valid"], "schema_version": xsd.get("schema_version"), "errors": xsd["errors"][:10]},
            "semantic": _semantic_summary(text)}


def _is_mjcf(text: str) -> bool:
    return re.match(r"\s*(<\?xml[^>]*\?>\s*)?(<!--.*?-->\s*)*<mujoco\b", text, re.S) is not None


def _resolve_physics(kind: str, data, label: str) -> dict:
    """Turn any accepted input into {source, xml, recipe?, target?, scene?} for simulation."""
    from x3d_mcp.mujoco_bridge.scene_io import read_contact_arm_scene, read_package
    from x3d_mcp.mujoco_bridge.contract import compile_recipe
    from x3d_mcp.mujoco_bridge.safety import parse_xml
    from x3d_mcp.mujoco_bridge.scene_io import bridge_protocol_of
    if kind == "zip":
        pkg = read_package(data)
        return {"source": "experiment package", "xml": pkg["mjcf"], "recipe": pkg["recipe"], "target": pkg["target"],
                "scene": pkg["scene"]}
    if _is_mjcf(data):
        return {"source": "MJCF", "xml": data}
    root = parse_xml(data, "X3D")
    if root.tag == "X3D" and bridge_protocol_of(root):
        s = read_contact_arm_scene(data)
        return {"source": "bridge X3D scene (contact-arm/1)", "xml": compile_recipe(s["recipe"]), "recipe": s["recipe"],
                "target": s["target"], "scene": data}
    raise ValueError(f"{label}: expected MJCF (<mujoco>), a bridge X3D scene declaring x3d-mujoco/0.1 "
                     "with profile contact-arm/1, or an experiment package (.zip)")


def _thin(samples: list, n: int) -> list:
    if n <= 0 or len(samples) <= n:
        return samples
    step = (len(samples) - 1) / (n - 1)
    return [samples[round(i * step)] for i in range(n)]


def _out_path(package_out: str) -> Path:
    if _http_transport_active():
        raise ValueError("Writing packages is disabled over the HTTP transport.")
    p = Path(package_out).expanduser()
    if p.suffix.lower() != PACKAGE_SUFFIX:
        raise ValueError("package_out must end in .zip")
    if p.exists():
        raise ValueError(f"{p} already exists; choose a new file name (packages are never overwritten)")
    if not p.parent.is_dir():
        raise ValueError(f"Directory {p.parent} does not exist")
    return p


def validate_scene_impl(content: str = "", path: str = "") -> dict:
    from x3d_mcp.mujoco_bridge import PROTOCOL
    from x3d_mcp.mujoco_bridge.contract import compile_recipe
    from x3d_mcp.mujoco_bridge.safety import parse_xml
    from x3d_mcp.mujoco_bridge.scene_io import bridge_protocol_of, read_contact_arm_scene, read_package
    from x3d_mcp.mujoco_bridge.snapshot import compile_mjcf
    kind, data, label = _load(content, path)
    report: dict = {"input": label, "errors": []}
    if kind == "zip":
        try:
            pkg = read_package(data)
        except ValueError as exc:
            report.update(valid=False, kind="experiment package", errors=[str(exc)])
            return report
        text = pkg["scene"]
        report.update(kind="experiment package", members=pkg["members"],
                      package={"consistent": True, "checks": ["manifest, X3D annotations and MJCF agree",
                                                              "MJCF equals the MJCF regenerated from the recipe"]})
    else:
        text = data
        report["kind"] = "X3D scene"
        if _is_mjcf(text):
            report.update(valid=False, kind="MJCF", errors=["This is MJCF, not X3D: use mjcf_to_x3d to convert it, or simulate to run it."])
            return report
    try:
        root = parse_xml(text, "X3D")
    except ValueError as exc:
        report.update(valid=False, errors=[str(exc)])
        return report
    report.update(_x3d_checks(text))
    protocol = bridge_protocol_of(root)
    bridge: dict = {"declared": protocol}
    if protocol:
        if protocol != PROTOCOL:
            report["errors"].append(f"unsupported bridge protocol {protocol!r}; this server implements {PROTOCOL}")
        else:
            man_el = next((e for e in root.iter("MetadataString") if e.get("DEF") == "BridgeManifest"), None)
            try:
                man = json.loads(json.loads(man_el.get("value", ""))) if man_el is not None else {}
            except ValueError:
                man = {}
            bridge["profile"] = man.get("profile")
            if man.get("profile") == "contact-arm/1":
                try:
                    s = read_contact_arm_scene(text)
                    model = compile_mjcf(compile_recipe(s["recipe"]))
                    bridge.update(recipe=s["recipe"], target=s["target"], mjcfCompiles=True,
                                  model={"nbody": model.nbody, "ngeom": model.ngeom, "njnt": model.njnt,
                                         "nu": model.nu, "nsensor": model.nsensor},
                                  warnings=s["warnings"])
                except ValueError as exc:
                    report["errors"].append(f"contact-arm/1: {exc}")
            elif man.get("profile") == "mjcf-snapshot/0":
                bridge.update(losses=man.get("losses", []), counts=man.get("counts"), engine=man.get("engine"),
                              note="visual snapshot: dynamics stay in MuJoCo; this scene cannot be simulated by itself")
            else:
                report["errors"].append(f"unknown bridge profile {man.get('profile')!r}")
    report["bridge"] = bridge
    report["valid"] = (report["xsd"]["valid"] and report["semantic"]["errors"] == 0 and not report["errors"])
    return report


def mjcf_to_x3d_impl(content: str = "", path: str = "", keyframe: str = "", title: str = "",
                     validate: bool = True) -> dict:
    from x3d_mcp.mujoco_bridge.snapshot import mjcf_to_x3d
    kind, data, label = _load(content, path)
    if kind == "zip":
        from x3d_mcp.mujoco_bridge.scene_io import read_package
        data = read_package(data)["mjcf"]
    if not _is_mjcf(data):
        raise ValueError(f"{label}: MJCF (<mujoco> root) expected")
    out = mjcf_to_x3d(data, keyframe=keyframe, title=title or (Path(path).stem if path else ""))
    result = {"x3d": out["x3d"], "profile": out["manifest"]["profile"], "losses": out["losses"], "stats": out["stats"]}
    if validate:
        result["validation"] = _x3d_checks(out["x3d"])
    return result


def simulate_impl(content: str = "", path: str = "", steps: int = 0, keyframe: str = "", controller: str = "",
                  ctrl: list | None = None, target: list | None = None, record_every: int = 50,
                  max_returned_samples: int = 60, timeout_s: float = 30.0, package_out: str = "") -> dict:
    from x3d_mcp.mujoco_bridge.sim import simulate
    from x3d_mcp.mujoco_bridge.scene_io import write_package
    kind, data, label = _load(content, path)
    src = _resolve_physics(kind, data, label)
    is_arm = "recipe" in src
    if not controller:
        controller = "arm-pd" if is_arm else ("constant" if ctrl is not None else "none")
    spec: dict = {"type": controller}
    if controller == "constant":
        spec["ctrl"] = ctrl or []
    if controller == "arm-pd":
        spec["target"] = target if target is not None else src.get("target")
        if spec["target"] is None:
            raise ValueError("arm-pd needs `target` (two joint angles in radians)")
    if not keyframe and is_arm:
        keyframe = "home"  # the browser's "Measure 5 s" starts from the home keyframe
    if not steps:
        steps = 2500 if is_arm else 500
    out_path = _out_path(package_out) if package_out else None
    every = 1 if out_path else record_every
    trial = simulate(src["xml"], steps=steps, keyframe=keyframe, controller=spec, record_every=every,
                     timeout_s=timeout_s, include_xml=bool(out_path))
    result = {"source": src["source"], "steps": steps, "keyframe": keyframe or "qpos0", "controller": spec}
    if out_path:
        if not is_arm:
            raise ValueError("package_out needs a contact-arm/1 scene or package (general MJCF packages arrive with mjcf-core/1)")
        if spec.get("type") == "arm-pd" and spec["target"] != src["target"]:
            raise ValueError("package_out records the scene's own target; omit `target` or edit the scene")
        pkg = write_package(src["recipe"], src["target"], src["scene"],
                            {"trial.json": trial, "simulate-request.json": {k: v for k, v in result.items()}},
                            readme_note="records/trial.json was produced by the x3d_mcp simulate tool on native MuJoCo.")
        out_path.write_bytes(pkg)
        result["package"] = {"path": str(out_path), "bytes": len(pkg)}
    returned = dict(trial)
    returned.pop("xml", None)
    returned["samplesTotal"] = len(trial["samples"])
    returned["samples"] = _thin(trial["samples"], max_returned_samples)
    result["trial"] = returned
    return result


def _dump(fn, **kw) -> str:
    try:
        return json.dumps(fn(**kw), indent=2, ensure_ascii=False)
    except ValueError as exc:
        return json.dumps({"error": str(exc)}, indent=2, ensure_ascii=False)


def register(mcp: FastMCP):

    @mcp.tool()
    def validate_scene(content: str = "", path: str = "") -> str:
        """Validate an X3D scene or an X3D<->MuJoCo experiment package (bridge contract x3d-mujoco/0.1).

        Always: X3D XML Schema (XSD) and semantic checks (containerField, ROUTEs, DEF/USE...).
        When the scene declares the bridge contract (a MetadataSet named x3d-mujoco/0.1):
          - profile contact-arm/1: reads the physical annotations (lengths, masses, obstacle,
            joint targets), compiles them into MuJoCo and reports the model;
          - profile mjcf-snapshot/0 (from mjcf_to_x3d): reports the declared losses.
        For a .zip experiment package: also checks that manifest, X3D annotations and MJCF agree,
        with bounded decompression (ZIP bombs refused even when headers lie).

        Returns JSON {valid, kind, xsd, semantic, bridge, errors}. Hostile input is refused:
        DTDs/entities, scripts, URLs, includes, oversize files.

        Args:
            content: X3D XML text (inline). Provide exactly one of content or path.
            path: a local .x3d file or .zip experiment package (stdio transport only).
        """
        return _dump(validate_scene_impl, content=content, path=path)

    @mcp.tool()
    def mjcf_to_x3d(content: str = "", path: str = "", keyframe: str = "", title: str = "",
                    validate: bool = True) -> str:
        """Convert a MuJoCo MJCF model into a standard X3D 4.0 scene (a posed visual snapshot).

        MuJoCo compiles the model; each body becomes a Transform at its world pose (qpos0, or
        `keyframe`), each visible geom a Shape (sphere, box, cylinder, capsule, ellipsoid, plane,
        inline mesh), with masses, joint types and stable logical ids as Metadata. Coordinates are
        converted from MuJoCo Z-up to X3D Y-up. Everything that is NOT carried (joints as motion,
        actuators, sensors, contacts, textures...) is listed in `losses`; the scene embeds the same
        manifest. The result is checked with validate_x3d + validate_semantic unless validate=false.

        Refused for safety: <include>, file references (meshes/textures on disk), plugins.
        Limits: 200 bodies, 1000 geoms, 50000 mesh vertices.

        Returns JSON {x3d, profile, losses, stats, validation}.

        Args:
            content: MJCF XML text. Provide exactly one of content or path.
            path: a local MJCF .xml file, or a .zip experiment package (its mjcf/model.xml).
            keyframe: optional keyframe name to pose the snapshot.
            title: optional scene title.
            validate: run the X3D checks on the output (default true).
        """
        return _dump(mjcf_to_x3d_impl, content=content, path=path, keyframe=keyframe, title=title, validate=validate)

    @mcp.tool()
    def simulate(content: str = "", path: str = "", steps: int = 0, keyframe: str = "", controller: str = "",
                 ctrl: list[float] | None = None, target: list[float] | None = None, record_every: int = 50,
                 max_returned_samples: int = 60, timeout_s: float = 30.0, package_out: str = "") -> str:
        """Simulate MJCF, a bridge X3D scene, or an experiment package on native MuJoCo.

        Input kinds:
          - MJCF: runs from qpos0 (or `keyframe`), default 500 steps, controller "none" unless
            `ctrl` is given ("constant": one value per actuator, clamped to ctrlrange).
          - bridge scene / package (contact-arm/1): compiles the authored recipe and, by default,
            reproduces the browser's "Measure 5 s" trial exactly: home keyframe, 2500 steps,
            joint PD controller "arm-pd" to the scene's joint targets (override with `target`).
        Returns JSON {source, controller, trial}: trial has the browser's trial-v1 columns,
        thinned samples (max_returned_samples), metrics (peak contacts, peak control fraction,
        final qpos), final state and sensor data, and `truncated` if timeout_s was hit.

        package_out: write a new experiment package (.zip, never overwrites) = the scene's core
        members + records/trial.json with every step, importable by the browser bridge.

        Limits: 100000 steps, timeout_s at most 120. MJCF includes, files and plugins refused.

        Args:
            content: MJCF or X3D text (inline). Provide exactly one of content or path.
            path: a local .xml (MJCF), .x3d (bridge scene) or .zip (experiment package).
            steps: physics steps (0 = default for the input kind).
            keyframe: start keyframe name (default: qpos0; "home" for contact-arm).
            controller: "none" | "constant" | "arm-pd" (default chosen from the input).
            ctrl: constant control vector for "constant".
            target: two joint targets (radians) for "arm-pd".
            record_every: sample every N steps in the returned trial.
            max_returned_samples: cap on samples returned in the response.
            timeout_s: wall-clock budget; the run stops and reports truncated=true.
            package_out: optional path of a new .zip experiment package to write.
        """
        return _dump(simulate_impl, content=content, path=path, steps=steps, keyframe=keyframe,
                     controller=controller, ctrl=ctrl, target=target, record_every=record_every,
                     max_returned_samples=max_returned_samples, timeout_s=timeout_s, package_out=package_out)
