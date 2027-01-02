"""Geo-BIM: X3D Geospatial <-> 3D Tiles 1.1, IFC identity as glTF features (x3d_utils.geotiles, tools.geo_bim).

Fixtures are built here, byte by byte, so every expected number is derived in the test rather than
copied from a run. The witnesses that matter are independent ones:
  * the ENU root matrix is checked against the one x3d.loom's cesium-leg wrote for the Confluence studio,
    which CesiumJS 1.147 Transforms.eastNorthUpToFixedFrame matched to 2.4e-7 (loom receipt);
  * the Y-up bounding-box fault is the real one found in the cesium-x3d demo (root [300, 60, 300]);
    a correct box must pass, the planted one must fail.
"""

import asyncio
import json
import math
import os
import struct
import sys
from pathlib import Path

import pytest
from x3d_mcp.mcp_compat import FastMCP, call_tool

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from x3d_mcp.tools import geo_bim  # noqa: E402
from x3d_mcp.transfer import blobs  # noqa: E402
from x3d_mcp.x3d_utils import geotiles as g  # noqa: E402

# x3d.loom x3d.geo/cesium-leg results for 37.2284, -80.4234, 592.4 (x3d.demo cesium-twin/v1/data/tileset.json)
LOOM_CONFLUENCE_ROOT = [0.9860640643693993, 0.1663660450912419, 0.0, 0.0, -0.10065043568486373, 0.5965627038710697,
                        0.7962301364219302, 0.0, 0.1324656587789765, -0.7851339244936097, 0.6049938593519065, 0.0,
                        845999.5913974943, -5014303.2196909515, 3837964.739212848, 1.0]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in [n for n in os.environ if n.startswith(("X3D_MCP_BLOB", "X3D_MCP_ALLOWED"))]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("MCP_TRANSPORT", raising=False)
    blobs.reset()
    yield
    blobs.reset()


# ------------------------------------------------------------------ fixture builders

def box_mesh(sx, sy, sz):
    """A 12-triangle box centred at the origin, Y-up, counter-clockwise outward."""
    x, y, z = sx / 2, sy / 2, sz / 2
    p = [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z), (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]
    idx = [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 3, 7, 6, 3, 6, 2, 1, 2, 6, 1, 6, 5, 0, 4, 7, 0, 7, 3]
    return p, idx


def ifc_extras(gid, cls, name, surface="stone"):
    return {"x3d_transform_metadata": {"node": "MetadataSet", "name": "IFC", "reference": "IFC4", "value": [
        {"node": "MetadataString", "name": "GlobalId", "value": f'"{gid}"'},
        {"node": "MetadataString", "name": "class", "value": f'"{cls}"'},
        {"node": "MetadataString", "name": "Name", "value": f'"{name}"'},
        {"node": "MetadataSet", "name": "Pset_Test", "value": [
            {"node": "MetadataString", "name": "Surface", "value": f'"{surface}"'},
            {"node": "MetadataString", "name": "Status", "value": '"Reviewed"'}]}]}}


def make_glb(products, orphan=False):
    """products: list of (gid, cls, name, translation, scale). Each is a Transform node (IFC extras) with one mesh child."""
    binb = bytearray()
    views, accs, meshes, nodes = [], [], [], []

    def add(fmt, values, typ, target, minmax=False):
        flat = [c for v in values for c in (v if isinstance(v, tuple) else (v,))]
        binb.extend(b"\0" * (-len(binb) % 4))
        off = len(binb)
        binb.extend(struct.pack("<" + fmt * len(flat), *flat))
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(binb) - off, "target": target})
        a = {"bufferView": len(views) - 1, "componentType": 5126 if fmt == "f" else 5123, "count": len(values), "type": typ}
        if minmax:
            a["min"] = [min(v[k] for v in values) for k in range(3)]
            a["max"] = [max(v[k] for v in values) for k in range(3)]
        accs.append(a)
        return len(accs) - 1

    pos, idx = box_mesh(1, 2, 3)
    nor = [tuple(c / math.sqrt(sum(q * q for q in p)) for c in p) for p in pos]
    mesh = {"primitives": [{"attributes": {"POSITION": add("f", pos, "VEC3", 34962, True), "NORMAL": add("f", nor, "VEC3", 34962)},
                            "indices": add("H", idx, "SCALAR", 34963), "material": 0}]}
    meshes.append(mesh)
    root_children = []
    for gid, cls, name, t, s in products:
        nodes.append({"name": "g" + gid, "mesh": 0})
        nodes.append({"name": gid, "translation": t, "scale": s, "children": [len(nodes) - 1], "extras": ifc_extras(gid, cls, name)})
        root_children.append(len(nodes) - 1)
    if orphan:
        nodes.append({"name": "loose", "mesh": 0})
        root_children.append(len(nodes) - 1)
    nodes.append({"name": "IFC_ZUP_TO_YUP", "children": root_children})
    gltf = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [len(nodes) - 1]}], "nodes": nodes, "meshes": meshes,
            "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1]}}], "accessors": accs, "bufferViews": views,
            "buffers": [{"byteLength": len(binb) + (-len(binb) % 4)}]}
    return g.write_glb(gltf, bytes(binb))


TWO = [("0BS9eXx7vP39gdmaXysZ$N", "IfcColumn", "Entry portal", [2, 0, 0], [1, 1, 1]),
       ("1AAAAAAAAAAAAAAAAAAAAA", "IfcWall", "Mirrored wall", [-3, 0, 1], [-1, 1, 1])]


def read_table(glb):
    gltf, binchunk = g.read_glb(glb)
    md = gltf["extensions"]["EXT_structural_metadata"]
    table = md["propertyTables"][0]
    out = {}
    for pid, prop in table["properties"].items():
        vv, ov = gltf["bufferViews"][prop["values"]], gltf["bufferViews"][prop["stringOffsets"]]
        offs = struct.unpack_from("<" + "I" * (table["count"] + 1), binchunk, ov["byteOffset"])
        blob = binchunk[vv["byteOffset"]:vv["byteOffset"] + vv["byteLength"]]
        out[pid] = [blob[offs[i]:offs[i + 1]].decode() for i in range(table["count"])]
    return gltf, binchunk, out


# ------------------------------------------------------------------ geodesy

def test_enu_matches_loom_receipted_matrix():
    m = g.enu_to_ecef(37.2284, -80.4234, 592.4)
    assert max(abs(a - b) for a, b in zip(m[:12], LOOM_CONFLUENCE_ROOT[:12])) < 1e-12
    assert max(abs(a - b) for a, b in zip(m[12:15], LOOM_CONFLUENCE_ROOT[12:15])) < 1e-6  # metres


@pytest.mark.parametrize("lat,lon,h", [(37.2284, -80.4234, 592.4), (-33.86, 151.21, 10.0), (0.0, 0.0, 0.0), (64.1, -21.9, 2000.0)])
def test_geodetic_round_trip(lat, lon, h):
    la, lo, hh = g.ecef_to_geodetic(*g.geodetic_to_ecef(lat, lon, h))
    assert abs(la - lat) < 1e-9 and abs(lo - lon) < 1e-9 and abs(hh - h) < 1e-4


def test_glb_bounds_to_tile_box_is_z_up():
    # glTF y-up box 1 x 2 x 3 translated (2, 0, 0): east 1.5..2.5, north -1.5..1.5 (from z), up -1..1 (from y)
    glb = make_glb(TWO[:1])
    lo, hi = g.glb_bounds_yup(glb)
    box = g.yup_bounds_to_tile_box(lo, hi)
    assert box[:3] == pytest.approx([2.0, 0.0, 0.0]) and (box[3], box[7], box[11]) == pytest.approx((0.5, 1.5, 1.0))


# ------------------------------------------------------------------ IFC features

def test_ifc_features_table_and_ids():
    glb, rec = g.ifc_features_glb(make_glb(TWO), storeys={"0BS9eXx7vP39gdmaXysZ$N": "Ground gallery"})
    assert rec["features"] == 2 and rec["triangles_in"] == rec["triangles_out"] == 24
    assert rec["mesh_nodes_without_ifc_owner"] == 0 and rec["draw_primitives"] == 1
    gltf, binchunk, table = read_table(glb)
    assert set(gltf["extensionsUsed"]) >= {"EXT_mesh_features", "EXT_structural_metadata"}
    assert table["globalId"] == ["0BS9eXx7vP39gdmaXysZ$N", "1AAAAAAAAAAAAAAAAAAAAA"]
    assert table["ifcClass"] == ["IfcColumn", "IfcWall"]
    assert table["storey"] == ["Ground gallery", ""] and table["surface"] == ["stone", "stone"] and table["pset"][0] == "Pset_Test"
    prim = gltf["meshes"][0]["primitives"][0]
    fids = [v[0] for v in g.read_accessor(gltf, binchunk, prim["attributes"]["_FEATURE_ID_0"])]
    assert fids.count(0.0) == fids.count(1.0) == 8
    assert prim["extensions"]["EXT_mesh_features"]["featureIds"][0]["featureCount"] == 2


def test_ifc_features_bakes_transforms_and_keeps_winding_under_mirror():
    glb, _ = g.ifc_features_glb(make_glb(TWO))
    gltf, binchunk = g.read_glb(glb)
    prim = gltf["meshes"][0]["primitives"][0]
    P = g.read_accessor(gltf, binchunk, prim["attributes"]["POSITION"])
    F = [v[0] for v in g.read_accessor(gltf, binchunk, prim["attributes"]["_FEATURE_ID_0"])]
    I = [v[0] for v in g.read_accessor(gltf, binchunk, prim["indices"])]
    xs1 = [p[0] for p, f in zip(P, F) if f == 1.0]
    assert min(xs1) == pytest.approx(-3.5) and max(xs1) == pytest.approx(-2.5)
    # every triangle of the mirrored product must still face away from its centre (-3, 0, 1)
    for t in range(0, len(I), 3):
        a, b, c = (P[k] for k in I[t:t + 3])
        if F[I[t]] != 1.0:
            continue
        n = [(b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]),
             (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
             (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])]
        mid = [(a[k] + b[k] + c[k]) / 3 - (-3, 0, 1)[k] for k in range(3)]
        assert sum(n[k] * mid[k] for k in range(3)) > 0


def textured(glb):
    """make_glb's box with texture coordinates, byte colours, a texture in a buffer view and an extension on its material."""
    gltf, binb = g.read_glb(glb)
    binb = bytearray(binb)

    def add(blob, **accessor):
        binb.extend(b"\0" * (-len(binb) % 4))
        gltf["bufferViews"].append({"buffer": 0, "byteOffset": len(binb), "byteLength": len(blob)})
        binb.extend(blob)
        if accessor:
            gltf["accessors"].append({"bufferView": len(gltf["bufferViews"]) - 1, **accessor})
            return len(gltf["accessors"]) - 1
        return len(gltf["bufferViews"]) - 1
    uv = [(k / 8, 1 - k / 8) for k in range(8)]
    at = gltf["meshes"][0]["primitives"][0]["attributes"]
    at["TEXCOORD_0"] = add(struct.pack("<16f", *(c for v in uv for c in v)), componentType=5126, count=8, type="VEC2")
    at["COLOR_0"] = add(bytes([255, 51, 0, 255] * 8), componentType=5121, normalized=True, count=8, type="VEC4")
    gltf["images"] = [{"mimeType": "image/png", "bufferView": add(PNG)}]
    gltf["samplers"], gltf["textures"] = [{"wrapS": 10497}], [{"source": 0, "sampler": 0}]
    gltf["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    gltf["materials"][0]["extensions"] = {"KHR_materials_ior": {"ior": 1.5}}
    gltf["extensionsUsed"] = ["KHR_materials_ior", "KHR_mesh_quantization"]
    gltf["extensionsRequired"] = ["KHR_mesh_quantization"]
    gltf["buffers"] = [{"byteLength": len(binb) + (-len(binb) % 4)}]
    return g.write_glb(gltf, bytes(binb)), uv


PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63f8cfc0f01f0005000"
                    "1ff89993d1d0000000049454e44ae426082")


def test_ifc_features_leaves_out_a_column_that_is_blank_everywhere():
    """A storey nobody gave made a buffer view of length 0: invalid glTF, and CesiumJS refuses the whole table."""
    glb, rec = g.ifc_features_glb(make_glb(TWO))
    gltf, _, table = read_table(glb)
    assert all(v["byteLength"] > 0 for v in gltf["bufferViews"])
    assert "storey" not in table and "storey" not in rec["columns"]
    schema = gltf["extensions"]["EXT_structural_metadata"]["schema"]["classes"]["IfcElement"]["properties"]
    assert set(schema) == set(table) == set(rec["columns"])
    assert rec["table"][0]["storey"] == ""                                       # the receipt still names it


def test_ifc_features_keeps_textures_coordinates_and_colours():
    src, uv = textured(make_glb(TWO))
    glb, rec = g.ifc_features_glb(src)
    gltf, binb = g.read_glb(glb)
    at = gltf["meshes"][0]["primitives"][0]["attributes"]
    got = g.read_accessor(gltf, binb, at["TEXCOORD_0"])
    assert len(got) == 16 and all(got[k] == pytest.approx(uv[k % 8]) for k in range(16))
    assert g.read_accessor(gltf, binb, at["COLOR_0"])[0] == pytest.approx((1, 0.2, 0, 1))
    tex = gltf["textures"][gltf["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
    v = gltf["bufferViews"][gltf["images"][tex["source"]]["bufferView"]]
    assert binb[v["byteOffset"]:v["byteOffset"] + v["byteLength"]] == PNG and gltf["samplers"][tex["sampler"]] == {"wrapS": 10497}


def test_ifc_features_names_only_the_extensions_it_still_has():
    """Everything is written as floats, so a file that still required KHR_mesh_quantization would turn viewers away for nothing."""
    gltf, _ = g.read_glb(g.ifc_features_glb(textured(make_glb(TWO))[0])[0])
    assert gltf["extensionsUsed"] == ["EXT_mesh_features", "EXT_structural_metadata", "KHR_materials_ior"]
    assert "extensionsRequired" not in gltf


def test_ifc_features_refuses_instances_it_would_lose():
    gltf, binb = g.read_glb(make_glb(TWO))
    gltf["nodes"][0]["extensions"] = {"EXT_mesh_gpu_instancing": {"attributes": {}}}
    with pytest.raises(ValueError, match="EXT_mesh_gpu_instancing"):
        g.ifc_features_glb(g.write_glb(gltf, binb))


def test_ifc_features_does_not_merge_primitives_with_different_attributes():
    gltf, binb = g.read_glb(textured(make_glb(TWO))[0])
    plain = {k: v for k, v in gltf["meshes"][0]["primitives"][0]["attributes"].items() if k in ("POSITION", "NORMAL")}
    gltf["meshes"].append({"primitives": [{**gltf["meshes"][0]["primitives"][0], "attributes": plain}]})
    next(n for n in gltf["nodes"] if n.get("name", "").startswith("g1AAA"))["mesh"] = 1
    out, _ = g.read_glb(g.ifc_features_glb(g.write_glb(gltf, binb))[0])
    for p in out["meshes"][0]["primitives"]:
        assert len({out["accessors"][a]["count"] for a in p["attributes"].values()}) == 1
    assert sorted(len(p["attributes"]) for p in out["meshes"][0]["primitives"]) == [3, 5]


def test_ifc_features_counts_orphans_and_refuses_non_ifc():
    _, rec = g.ifc_features_glb(make_glb(TWO, orphan=True))
    assert rec["mesh_nodes_without_ifc_owner"] == 1 and rec["features"] == 2
    with pytest.raises(ValueError, match="IFC MetadataSet"):
        g.ifc_features_glb(make_glb([], orphan=True))


# ------------------------------------------------------------------ X3D Geospatial

SCENE = ('<X3D profile="Immersive" version="4.0"><head><meta name="title" content="t"/></head><Scene>'
         '<WorldInfo title="t"/><Viewpoint position="0 2 10"/><Transform DEF="B"><Shape><Box/></Shape></Transform></Scene></X3D>')


def test_geo_place_wraps_and_round_trips():
    doc, summary = g.geo_place_x3d(SCENE, 37.2284, -80.4234, 592.4, note="demo")
    assert summary == {"geoCoords": [37.2284, -80.4234, 592.4], "children_moved": 1, "viewpoints_dropped": 1}
    assert '<component name="Geospatial" level="1"' in doc and 'profile="Full"' in doc
    assert g.read_geolocation(doc) == (37.2284, -80.4234, 592.4)
    with pytest.raises(ValueError, match="already has a GeoLocation"):
        g.geo_place_x3d(doc, 1, 1, 1)


def test_geo_place_rejects_swapped_coordinates():
    with pytest.raises(ValueError, match="swap"):
        g.geo_place_x3d(SCENE, -80.4234 - 100, 37.2284, 0)


# ------------------------------------------------------------------ tileset inspection

def write_tiles(tmp_path, box):
    glb = make_glb(TWO[:1])
    (tmp_path / "c.glb").write_bytes(glb)
    ts = {"asset": {"version": "1.1"}, "geometricError": 10,
          "root": {"transform": g.enu_to_ecef(37.2284, -80.4234, 592.4), "boundingVolume": {"box": box},
                   "geometricError": 0, "refine": "REPLACE", "content": {"uri": "c.glb"}}}
    (tmp_path / "tileset.json").write_text(json.dumps(ts))
    return ts


def test_inspect_passes_a_correct_tileset(tmp_path):
    lo, hi = g.glb_bounds_yup(make_glb(TWO[:1]))
    ts = write_tiles(tmp_path, g.yup_bounds_to_tile_box(lo, hi, pad=0.1))
    r = g.inspect_tileset(ts, tmp_path)
    assert r["verdict"] == "ok", r["findings"]
    assert r["root_frame"]["lat"] == pytest.approx(37.2284) and r["root_frame"]["h_ellipsoidal_m"] == pytest.approx(592.4, abs=1e-3)
    assert r["root_frame"]["max_diff_from_enu_at_origin"] < 1e-9


def test_inspect_catches_the_y_up_box(tmp_path):
    # the content spans north -1.5..1.5 and up -1..1; a Y-up writer puts (east, up, north) = (0.5, 1, 1.5)
    ts = write_tiles(tmp_path, [2, 0, 0, 0.5, 0, 0, 0, 1.0, 0, 0, 0, 1.5])
    r = g.inspect_tileset(ts, tmp_path)
    codes = [f["code"] for f in r["findings"]]
    assert r["verdict"] == "error" and codes == ["CONTENT_OUTSIDE_BOX"]
    assert "written Y-up" in r["findings"][0]["message"]


def test_inspect_flags_a_tilted_root_and_bad_height(tmp_path):
    lo, hi = g.glb_bounds_yup(make_glb(TWO[:1]))
    ts = write_tiles(tmp_path, g.yup_bounds_to_tile_box(lo, hi, pad=0.1))
    good = g.enu_to_ecef(37.2284, -80.4234, 592.4)
    swapped = g.enu_to_ecef(-80.4234, 37.2284, 592.4)  # lat/lon swap: rotation of another place at this origin
    ts["root"]["transform"] = swapped[:12] + good[12:]
    codes = [f["code"] for f in g.inspect_tileset(ts, tmp_path)["findings"]]
    assert "ROOT_NOT_ENU" in codes
    ts["root"]["transform"] = g.enu_to_ecef(37.2284, -80.4234, -5000)
    codes = [f["code"] for f in g.inspect_tileset(ts, tmp_path)["findings"]]
    assert "ROOT_HEIGHT_SUSPECT" in codes


def test_b3dm_alignment():
    glb = make_glb(TWO[:1])
    ft = b'{"BATCH_LENGTH":0}'
    bad = struct.pack("<4sIIIIII", b"b3dm", 1, 28 + len(ft) + len(glb), len(ft), 0, 0, 0) + ft + glb
    assert any("GLB starts" in i for i in g.b3dm_alignment_issues(bad))
    pad = ft + b" " * (-(28 + len(ft)) % 8)
    body = pad + glb
    body += b"\0" * (-(28 + len(body)) % 8)
    good = struct.pack("<4sIIIIII", b"b3dm", 1, 28 + len(body), len(pad), 0, 0, 0) + body
    assert g.b3dm_alignment_issues(good) == []
    assert g.b3dm_glb(good)[:4] == b"glTF"


# ------------------------------------------------------------------ the tools, through FastMCP

@pytest.fixture(scope="module")
def mcp():
    m = FastMCP("t")
    geo_bim.register(m)
    return m


def call(mcp, name, **args):
    out = asyncio.run(call_tool(mcp, name, args))
    content = out[0] if isinstance(out, tuple) else out
    return json.loads(content[0].text)


def test_tools_end_to_end(mcp, tmp_path):
    placed = call(mcp, "geo_place_x3d", latitude=37.2284, longitude=-80.4234, height=592.4, content=SCENE)
    assert placed["children_moved"] == 1
    (tmp_path / "placed.x3d").write_text(placed["document"])
    (tmp_path / "src.glb").write_bytes(make_glb(TWO))
    feats = call(mcp, "ifc_features_glb", path=str(tmp_path / "src.glb"), out_path=str(tmp_path / "f.glb"), table_rows=1)
    assert feats["verdict"] == "ok" and feats["features"] == 2 and len(feats["table_head"]) == 1
    ts = call(mcp, "tileset_from_geo_x3d", content_uri="f.glb", x3d_path=str(tmp_path / "placed.x3d"),
              glb_path=str(tmp_path / "f.glb"), out_path=str(tmp_path / "tileset.json"))
    assert ts["findings"] == [] and ts["geoCoords"] == [37.2284, -80.4234, 592.4]
    r = call(mcp, "tileset_inspect", path=str(tmp_path / "tileset.json"))
    assert r["verdict"] == "ok" and r["features"]["total"] == 2 and "globalId" in r["features"]["properties"]


def test_tools_return_errors_not_exceptions(mcp):
    assert "error" in call(mcp, "geo_place_x3d", latitude=137, longitude=0, height=0, content=SCENE)
    assert "error" in call(mcp, "tileset_inspect")
    assert "error" in call(mcp, "ifc_features_glb", path="/nonexistent.glb")
