"""Vision passes (AOVs) from x3d.wgpu: the data a perception model trains or tests on.

  render_aovs   one X3D view -> rgb.png, instance.png, depth.pfm, normal.pfm, camera.json,
                labels.json and manifest.json, written by the `x3d-view aov` command

render_image shows a scene to a person or a model. render_aovs gives a program what it needs
to check what the picture says: an instance id per pixel that keeps the DEF and PROTO, planar
metric depth, world normals, and a pinhole sidecar (K, OpenCV and OpenGL extrinsics, which
image side fieldOfView spans). x3d.wgpu's own tests unproject every sample with rays built
from camera.json alone and find none wrong; this tool re-checks the file hashes the manifest
lists, so a folder that was changed after the render is reported, not trusted.

The renderer is a separate Rust binary (https://github.com/hagopjay/x3d.wgpu). The tool looks
for it at $X3D_VIEW_BIN, then `x3d-view` on PATH, and says so plainly when neither exists.
It runs headless on any Vulkan, Metal or DX12 driver, including Mesa lavapipe on a CPU.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from x3d_mcp.mcp_compat import FastMCP, Image

_BIN_ENV = "X3D_VIEW_BIN"
_TIMEOUT_S = 180
_MAX_SIDE = 4096


def find_binary() -> str | None:
    """$X3D_VIEW_BIN when it names a file, else `x3d-view` on PATH, else None."""
    env = os.environ.get(_BIN_ENV, "").strip()
    if env:
        return env if Path(env).is_file() else None
    return shutil.which("x3d-view")


def verify_manifest(out_dir: Path, manifest: dict) -> list[str]:
    """Files whose bytes no longer match the sha256 the manifest lists (missing files too)."""
    bad = []
    for name, digest in sorted(manifest.get("files", {}).items()):
        p = out_dir / name
        if not p.is_file():
            bad.append(f"{name}: missing")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            bad.append(f"{name}: sha256 differs from manifest")
    return bad


def run_aov(x3d_path: str, out_dir: str, *, viewpoint: int | None = None, time: float = 0.0,
            width: int = 1280, height: int = 720, binary: str | None = None) -> dict:
    """Run `x3d-view aov` and return its manifest plus camera, labels and a hash check.

    Raises RuntimeError with the renderer's own message when it refuses (an orthographic
    camera, a viewpoint index out of range, a file it cannot parse).
    """
    exe = binary or find_binary()
    if not exe:
        raise RuntimeError(
            f"x3d-view not found: build https://github.com/hagopjay/x3d.wgpu "
            f"(cargo build --release) and set {_BIN_ENV} to target/release/x3d-view, "
            f"or put x3d-view on PATH")
    for side in (width, height):
        if not 16 <= side <= _MAX_SIDE:
            raise ValueError(f"width and height must be 16..{_MAX_SIDE}, got {width}x{height}")
    cmd = [exe, "aov", x3d_path, "--out", out_dir, "--size", f"{width}x{height}",
           "--time", repr(float(time))]
    if viewpoint is not None:
        cmd += ["--viewpoint", str(int(viewpoint))]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_TIMEOUT_S)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        raise RuntimeError("x3d-view aov refused: " + (" | ".join(msg[-4:]) or f"exit {proc.returncode}"))
    out = Path(out_dir)
    manifest = json.loads((out / "manifest.json").read_text())
    camera = json.loads((out / "camera.json").read_text())
    labels = json.loads((out / "labels.json").read_text())
    return {
        "out_dir": str(out),
        "manifest": manifest,
        "camera": camera,
        "labels": labels,
        "hash_mismatches": verify_manifest(out, manifest),
    }


def _summary(res: dict) -> dict:
    """What a model needs to read the folder, without the per-instance list in full."""
    m, cam, labels = res["manifest"], res["camera"], res["labels"]
    visible = [l for l in labels.get("labels", []) if l.get("pixels", 0) > 0]
    visible.sort(key=lambda l: -l["pixels"])
    return {
        "out_dir": res["out_dir"],
        "files": sorted(m.get("files", {})),
        "hash_mismatches": res["hash_mismatches"],
        "size": m.get("size"),
        "covered_pixels": m.get("covered_pixels"),
        "visible_instances": m.get("visible_instances"),
        "depth": {"kind": cam.get("depth_kind"), "note": cam.get("depth_note"),
                  "step_m": m.get("depth_step_m"), "near": cam.get("near"), "far": cam.get("far")},
        "normal_step_deg": m.get("normal_step_deg"),
        "camera": {k: cam.get(k) for k in ("model", "fx", "fy", "cx", "cy", "fov_side",
                                           "field_of_view", "frames", "pixel_centre",
                                           "world_to_camera_opencv")},
        "id_rule": labels.get("id_rule"),
        "top_instances": [{k: l.get(k) for k in ("id", "def", "kind", "proto", "pixels")}
                          for l in visible[:20]],
        "limits": m.get("limits", []),
    }


def register(mcp: FastMCP):

    @mcp.tool()
    def render_aovs(
        path: str = "",
        content: str = "",
        out_dir: str = "",
        viewpoint: int | None = None,
        time: float = 0.0,
        width: int = 1280,
        height: int = 720,
    ):
        """Render one view of an X3D scene to vision passes: RGB, instance ids, metric depth, normals.

        Use it to make or check data for a perception model, to measure where things are in a
        frame (unproject a pixel with camera.json), or to test that a detector's masks agree with
        the scene. Writes seven files to out_dir and returns a JSON summary plus the RGB image.

        - instance.png: pixel = R + 256 G + 65536 B = instance + 1 (0 = background). One instance
          per drawn Shape, each USE its own; labels.json maps ids to DEF, node type and PROTO.
        - depth.pfm: planar metres along the view axis (OpenCV z), not distance along the ray.
        - normal.pfm: world-space unit normals, octahedral 12+12 bit (about 0.07 degree steps).
        - camera.json: pinhole K, world_to_camera in OpenCV and OpenGL frames, and which image
          side fieldOfView spans (X3D: the smaller one).

        Limits, also listed in the manifest: lines, points and glow are in no data pass; surfaces
        under half opaque are see-through there; orthographic viewpoints are refused.

        Args:
            path: An .x3d file on this machine (stdio). Relative Inline and textures resolve.
            content: X3D XML, when there is no file. Written to a temp file first.
            out_dir: Folder for the passes. Default: a new temp folder, named in the answer.
            viewpoint: 0-based <Viewpoint> index. Default: the bound one, or frame the scene.
            time: Seconds after load; TimeSensors and ROUTEs run up to this moment.
            width: Image width in pixels (16..4096).
            height: Image height in pixels (16..4096).
        """
        if bool(path) == bool(content):
            return json.dumps({"error": "give exactly one of path or content"}, indent=2)
        tmp = None
        try:
            if content:
                tmp = tempfile.TemporaryDirectory(prefix="x3d-aov-src-")
                src = Path(tmp.name) / "scene.x3d"
                src.write_text(content, encoding="utf-8")
                x3d_path = str(src)
            else:
                x3d_path = str(Path(path).expanduser())
                if not Path(x3d_path).is_file():
                    return json.dumps({"error": f"no such file: {path}"}, indent=2)
            dest = out_dir or tempfile.mkdtemp(prefix="x3d-aov-")
            res = run_aov(x3d_path, dest, viewpoint=viewpoint, time=time,
                          width=width, height=height)
        except (RuntimeError, ValueError, subprocess.TimeoutExpired, OSError) as e:
            return json.dumps({"error": str(e)}, indent=2)
        finally:
            if tmp is not None:
                tmp.cleanup()
        text = json.dumps(_summary(res), indent=2)
        rgb = Path(res["out_dir"]) / "rgb.png"
        if not rgb.is_file():
            return text
        return [Image(data=rgb.read_bytes(), format="png"), text]
