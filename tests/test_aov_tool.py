"""render_aovs: x3d.wgpu's vision passes behind an MCP tool.

The renderer's own tests check every sample against CPU rays. These check the seam: that the
tool runs the binary it says, that a file read back through camera.json lands where the scene
put the geometry, that a refusal comes back as an error and not as a folder, and that a
changed file is caught by the manifest hashes. Tests that need x3d-view skip without it
($X3D_VIEW_BIN or PATH).
"""

import asyncio
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from x3d_mcp.mcp_compat import call_tool, tool_content  # noqa: E402
from x3d_mcp.tools import aov  # noqa: E402

HAS_BIN = aov.find_binary() is not None
needs_bin = pytest.mark.skipif(not HAS_BIN, reason="x3d-view not built (set X3D_VIEW_BIN)")

# A 1 m box whose front face is the plane z = 0.5, seen square-on from z = 5.5: the centre pixel
# is 5 m deep and unprojects to (0, 0, 0.5). A sphere off to the right is a second instance.
SCENE = """<?xml version="1.0" encoding="UTF-8"?>
<X3D profile="Interchange" version="4.0"><Scene>
  <Viewpoint position="0 0 5.5" fieldOfView="0.785398"/>
  <DirectionalLight direction="0 0 -1"/>
  <Transform DEF="Crate"><Shape><Appearance><Material diffuseColor="0.8 0.5 0.2"/></Appearance><Box size="1 1 1"/></Shape></Transform>
  <Transform DEF="Ball" translation="1.6 0 0"><Shape><Appearance><Material/></Appearance><Sphere radius="0.4"/></Shape></Transform>
</Scene></X3D>"""

ORTHO = SCENE.replace('<Viewpoint position="0 0 5.5" fieldOfView="0.785398"/>',
                      '<OrthoViewpoint position="0 0 5.5"/>')


def read_pfm(path: Path) -> np.ndarray:
    raw = path.read_bytes()
    parts = raw.split(b"\n", 3)
    kind, (w, h), scale = parts[0], map(int, parts[1].split()), float(parts[2])
    ch = 3 if kind == b"PF" else 1
    data = np.frombuffer(parts[3], dtype="<f4" if scale < 0 else ">f4").reshape(h, w, ch)
    return data[::-1]  # PFM rows run bottom to top


def read_ids(path: Path) -> np.ndarray:
    from PIL import Image
    a = np.asarray(Image.open(path).convert("RGB")).astype(np.int64)
    return a[..., 0] + 256 * a[..., 1] + 65536 * a[..., 2]


def unproject(cam: dict, u: float, v: float, z: float) -> np.ndarray:
    """Pixel centre (u, v) at planar depth z -> world point, from camera.json alone."""
    p_cam = np.array([(u - cam["cx"]) / cam["fx"] * z, (v - cam["cy"]) / cam["fy"] * z, z, 1.0])
    w2c = np.array(cam["world_to_camera_opencv"])
    return (np.linalg.inv(w2c) @ p_cam)[:3]


def test_needs_exactly_one_source():
    from x3d_mcp.mcp_compat import FastMCP
    srv = FastMCP("t")
    aov.register(srv)
    for args in ({}, {"path": "a.x3d", "content": "<X3D/>"}):
        out = asyncio.run(call_tool(srv, "render_aovs", args))
        assert "exactly one" in json.loads(tool_content(out)[0].text)["error"]


def test_missing_binary_is_an_error_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.setenv("X3D_VIEW_BIN", str(tmp_path / "nope"))
    assert aov.find_binary() is None
    with pytest.raises(RuntimeError, match="x3d-view not found"):
        aov.run_aov(str(tmp_path / "s.x3d"), str(tmp_path / "out"))


def test_size_bounds(tmp_path):
    with pytest.raises(ValueError):
        aov.run_aov("s.x3d", str(tmp_path), width=8, binary="/bin/true")


@needs_bin
def test_passes_land_where_the_scene_put_the_geometry(tmp_path):
    src = tmp_path / "s.x3d"
    src.write_text(SCENE)
    res = aov.run_aov(str(src), str(tmp_path / "out"), width=320, height=240)
    out, cam = Path(res["out_dir"]), res["camera"]
    assert res["hash_mismatches"] == []
    assert cam["fov_side"] == "height" and cam["depth_kind"] == "planar"

    depth, ids = read_pfm(out / "depth.pfm")[..., 0], read_ids(out / "instance.png")
    normal = read_pfm(out / "normal.pfm")
    assert depth.shape == ids.shape == (240, 320)
    i, j = 160, 120  # pixel centre (160.5, 120.5): just off the optical axis
    assert abs(depth[j, i] - 5.0) < 1e-3
    world = unproject(cam, i + 0.5, j + 0.5, float(depth[j, i]))
    assert np.allclose(world, [0.5 / cam["fx"] * 5.0, -0.5 / cam["fy"] * 5.0, 0.5], atol=2e-3)
    assert np.allclose(normal[j, i], [0, 0, 1], atol=2e-3)

    by_id = {l["id"]: l for l in res["labels"]["labels"]}
    assert by_id[int(ids[j, i])]["def"] == "Crate"
    ball_px = np.argwhere(np.vectorize(lambda v: by_id.get(int(v), {}).get("def") == "Ball")(ids))
    assert len(ball_px) > 50 and ball_px[:, 1].min() > i  # the ball is to the right
    assert ids[0, 0] == 0  # background


@needs_bin
def test_orthographic_is_refused(tmp_path):
    src = tmp_path / "o.x3d"
    src.write_text(ORTHO)
    with pytest.raises(RuntimeError, match="refused"):
        aov.run_aov(str(src), str(tmp_path / "out"), width=64, height=64)


@needs_bin
def test_changed_file_is_caught(tmp_path):
    src = tmp_path / "s.x3d"
    src.write_text(SCENE)
    res = aov.run_aov(str(src), str(tmp_path / "out"), width=64, height=48)
    out = Path(res["out_dir"])
    d = bytearray((out / "depth.pfm").read_bytes())
    d[-1] ^= 1
    (out / "depth.pfm").write_bytes(bytes(d))
    assert aov.verify_manifest(out, res["manifest"]) == ["depth.pfm: sha256 differs from manifest"]


@needs_bin
def test_tool_returns_image_and_summary(tmp_path):
    from x3d_mcp.mcp_compat import FastMCP
    srv = FastMCP("t")
    aov.register(srv)
    out = asyncio.run(call_tool(srv, "render_aovs", {"content": SCENE, "out_dir": str(tmp_path / "o"),
                                                    "width": 160, "height": 120}))
    parts = tool_content(out)
    kinds = [p.type for p in parts]
    assert "image" in kinds
    summary = json.loads(next(p.text for p in parts if p.type == "text"))
    assert summary["hash_mismatches"] == [] and summary["visible_instances"] == 2
    assert {t["def"] for t in summary["top_instances"]} == {"Crate", "Ball"}
