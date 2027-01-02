"""Geo-BIM helpers: X3D Geospatial <-> 3D Tiles 1.1, and IFC identity as glTF features.

Standard library only (json, math, struct, xml.etree), so the tools that use it are always registered.

The frames, stated once because every bug in this area is a frame bug:

  * WGS84 geodetic (lat, lon, ellipsoidal h)  ->  ECEF   (geodetic_to_ecef)
  * A 3D Tiles tile frame is +X east, +Y north, +Z up. The usual root transform is the local
    east-north-up frame at the site, column-major (enu_to_ecef), exactly what CesiumJS
    Transforms.eastNorthUpToFixedFrame returns.
  * glTF content is Y-up. A 3D Tiles runtime turns it to Z-up, so glTF (x, y, z) lands in the tile
    frame at (x, -z, y): x east, y up, z south. That is also X3D's GeoLocation local frame.
  * So a bounding box for glTF content, written in the tile frame, has half axes
    (east = x extent, north = z extent, up = y extent). Writing them Y-up is a silent bug that
    3d-tiles-validator cannot see (it does not know the content's extent); `inspect_tileset` checks it.

IFC identity: x3d.loom's ifc2x3d puts a MetadataSet name="IFC" on each product's Transform;
x3d-blender-io keeps it as glTF node extras `x3d_transform_metadata`. `ifc_features_glb` turns that
into EXT_mesh_features (a _FEATURE_ID_0 per vertex) + EXT_structural_metadata (one property table),
which CesiumJS, Unreal, Unity and Omniverse can pick, style and filter by GlobalId.
"""

from __future__ import annotations

import json
import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

WGS84_A = 6378137.0
WGS84_F = 1 / 298.257223563
WGS84_E2 = WGS84_F * (2 - WGS84_F)

GLB_MAGIC, CHUNK_JSON, CHUNK_BIN = 0x46546C67, 0x4E4F534A, 0x004E4942
COMP = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


# ------------------------------------------------------------------ geodesy

def geodetic_to_ecef(lat: float, lon: float, h: float) -> tuple[float, float, float]:
    la, lo = math.radians(lat), math.radians(lon)
    n = WGS84_A / math.sqrt(1 - WGS84_E2 * math.sin(la) ** 2)
    return ((n + h) * math.cos(la) * math.cos(lo), (n + h) * math.cos(la) * math.sin(lo),
            (n * (1 - WGS84_E2) + h) * math.sin(la))


def ecef_to_geodetic(x: float, y: float, z: float) -> tuple[float, float, float]:
    """Bowring's method with three refinements: sub-millimetre for any point near the surface."""
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - WGS84_E2))
    h = 0.0
    for _ in range(6):
        n = WGS84_A / math.sqrt(1 - WGS84_E2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - n if abs(lat) < math.radians(80) else z / math.sin(lat) - n * (1 - WGS84_E2)
        lat = math.atan2(z, p * (1 - WGS84_E2 * n / (n + h)))
    return math.degrees(lat), math.degrees(lon), h


def enu_to_ecef(lat: float, lon: float, h: float) -> list[float]:
    """Column-major 4x4 (3D Tiles `transform`): columns east, north, up, origin."""
    la, lo = math.radians(lat), math.radians(lon)
    e = (-math.sin(lo), math.cos(lo), 0.0)
    n = (-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la))
    u = (math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la))
    return [*e, 0.0, *n, 0.0, *u, 0.0, *geodetic_to_ecef(lat, lon, h), 1.0]


# ------------------------------------------------------------------ glb io

def read_glb(data: bytes) -> tuple[dict, bytes]:
    if len(data) < 20:
        raise ValueError("not a GLB: shorter than its header")
    magic, version, total = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC or version != 2:
        raise ValueError("not a GLB 2.0 (magic or version)")
    if total != len(data):
        raise ValueError(f"GLB header says {total} bytes, file has {len(data)}")
    jlen, jtype = struct.unpack_from("<II", data, 12)
    if jtype != CHUNK_JSON:
        raise ValueError("GLB first chunk is not JSON")
    gltf = json.loads(data[20:20 + jlen])
    off = 20 + jlen
    binchunk = b""
    if off + 8 <= len(data):
        blen, btype = struct.unpack_from("<II", data, off)
        if btype != CHUNK_BIN:
            raise ValueError("GLB second chunk is not BIN")
        binchunk = data[off + 8:off + 8 + blen]
    return gltf, binchunk


def write_glb(gltf: dict, binchunk: bytes) -> bytes:
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    binchunk = bytes(binchunk) + b"\0" * (-len(binchunk) % 4)
    total = 12 + 8 + len(js) + (8 + len(binchunk) if binchunk else 0)
    out = struct.pack("<III", GLB_MAGIC, 2, total) + struct.pack("<II", len(js), CHUNK_JSON) + js
    if binchunk:
        out += struct.pack("<II", len(binchunk), CHUNK_BIN) + binchunk
    return out


def read_accessor(gltf: dict, binchunk: bytes, idx: int) -> list[tuple]:
    a = gltf["accessors"][idx]
    bv = gltf["bufferViews"][a["bufferView"]]
    fmt, size = COMP[a["componentType"]]
    n = NCOMP[a["type"]]
    stride = bv.get("byteStride", size * n)
    base = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    return [struct.unpack_from("<" + fmt * n, binchunk, base + i * stride) for i in range(a["count"])]


def _as_float(gltf: dict, idx: int, rows: list[tuple]) -> list[tuple]:
    """A normalized integer accessor means numbers from 0 to 1 (UNSIGNED_*) or -1 to 1 (signed)."""
    a = gltf["accessors"][idx]
    if not a.get("normalized"):
        return rows
    top = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}[a["componentType"]]
    return [tuple(max(c / top, -1.0) for c in v) for v in rows]


def _extensions_in(tree) -> set:
    """The names of every extension object anywhere in a glTF tree."""
    if isinstance(tree, list):
        return set().union(*map(_extensions_in, tree)) if tree else set()
    if not isinstance(tree, dict):
        return set()
    return set(tree.get("extensions", {})).union(*(_extensions_in(v) for k, v in tree.items() if k != "extras"))


def _node_matrix(node: dict) -> list[list[float]]:
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    t = node.get("translation", [0, 0, 0])
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    s = node.get("scale", [1, 1, 1])
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)] + [[0, 0, 0, 1]]


def _mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _xp(m, p):
    return tuple(m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2] + m[i][3] for i in range(3))


def _normal_matrix(m):
    a = [row[:3] for row in m[:3]]
    det = (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
           + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    if abs(det) < 1e-300:
        return [[1, 0, 0], [0, 1, 0], [0, 0, 1]], det
    inv = [[0.0] * 3 for _ in range(3)]
    for i in range(3):
        for j in range(3):
            r = [k for k in range(3) if k != j]
            c = [k for k in range(3) if k != i]
            inv[i][j] = (-1) ** (i + j) * (a[r[0]][c[0]] * a[r[1]][c[1]] - a[r[0]][c[1]] * a[r[1]][c[0]]) / det
    return [[inv[j][i] for j in range(3)] for i in range(3)], det


def _world_matrices(gltf: dict) -> dict[int, list[list[float]]]:
    nodes = gltf.get("nodes", [])
    out = {}
    scene = gltf.get("scenes", [{}])[gltf.get("scene", 0)] if gltf.get("scenes") else {"nodes": list(range(len(nodes)))}

    def walk(i, parent):
        m = _mul(parent, _node_matrix(nodes[i]))
        out[i] = m
        for c in nodes[i].get("children", []):
            walk(c, m)
    ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    for r in scene.get("nodes", []):
        walk(r, ident)
    return out


def glb_bounds_yup(data: bytes) -> tuple[list[float], list[float]]:
    """World-space min/max of all mesh positions in the glTF (Y-up) frame, node transforms applied."""
    gltf, binchunk = read_glb(data)
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for i, m in _world_matrices(gltf).items():
        node = gltf["nodes"][i]
        if "mesh" not in node:
            continue
        for prim in gltf["meshes"][node["mesh"]]["primitives"]:
            for p in read_accessor(gltf, binchunk, prim["attributes"]["POSITION"]):
                q = _xp(m, p)
                for k in range(3):
                    lo[k] = min(lo[k], q[k])
                    hi[k] = max(hi[k], q[k])
    if lo[0] == math.inf:
        raise ValueError("the glb has no mesh positions")
    return lo, hi


def yup_bounds_to_tile_box(lo, hi, pad: float = 0.0) -> list[float]:
    """3D Tiles `box` in the Z-up tile frame for glTF content with Y-up bounds lo/hi."""
    east, north, up = (lo[0], hi[0]), (-hi[2], -lo[2]), (lo[1], hi[1])
    c = [(a + b) / 2 for a, b in (east, north, up)]
    h = [(b - a) / 2 + pad for a, b in (east, north, up)]
    return [c[0], c[1], c[2], h[0], 0, 0, 0, h[1], 0, 0, 0, h[2]]


def b3dm_glb(data: bytes) -> bytes:
    """The GLB inside a b3dm, after its 28-byte header and the feature and batch tables."""
    magic, version, total, ftj, ftb, btj, btb = struct.unpack_from("<4sIIIIII", data, 0)
    if magic != b"b3dm":
        raise ValueError("not a b3dm")
    return data[28 + ftj + ftb + btj + btb:]


def b3dm_alignment_issues(data: bytes) -> list[str]:
    """3D Tiles 1.0: every section after the 28-byte header (which the feature table JSON follows directly)
    must start on an 8-byte boundary, and the byte length must be a multiple of 8."""
    magic, version, total, ftj, ftb, btj, btb = struct.unpack_from("<4sIIIIII", data, 0)
    issues = []
    o = 28
    for name, size in (("feature table JSON", ftj), ("feature table binary", ftb), ("batch table JSON", btj), ("batch table binary", btb)):
        if size and o % 8 and name != "feature table JSON":
            issues.append(f"{name} starts at byte {o}, not a multiple of 8")
        o += size
    if o % 8:
        issues.append(f"GLB starts at byte {o}, not a multiple of 8")
    if total % 8:
        issues.append(f"byteLength {total} is not a multiple of 8")
    if total != len(data):
        issues.append(f"header byteLength {total} but the file has {len(data)} bytes")
    return issues


# ------------------------------------------------------------------ X3D Geospatial

def geo_place_x3d(text: str, lat: float, lon: float, h: float, note: str = "") -> tuple[str, dict]:
    """Wrap a scene's content in GeoLocation (GD WE, ellipsoidal metres) and declare Geospatial level 1.

    WorldInfo, NavigationInfo and Background stay at the Scene root; Viewpoints are dropped (their
    local coordinates mean nothing on the globe; add a GeoViewpoint instead). Same rule as x3d.loom
    x3d.geo/cesium-leg/geo_place.py, whose output CesiumJS was checked against (45/45 roof rays, 0.34 mm).
    """
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"latitude {lat} or longitude {lon} out of range (did you swap them?)")
    root = ET.fromstring(text)
    if root.tag != "X3D":
        raise ValueError("not an X3D XML document")
    scene = root.find("Scene")
    if scene is None:
        raise ValueError("the document has no Scene")
    if scene.find(".//GeoLocation") is not None:
        raise ValueError("the scene already has a GeoLocation; place it once")
    root.set("profile", "Full")
    head = root.find("head")
    if head is None:
        head = ET.Element("head")
        root.insert(0, head)
    if not any(c.tag == "component" and c.get("name") == "Geospatial" for c in head):
        comps = [i for i, c in enumerate(head) if c.tag == "component"]
        head.insert(comps[-1] + 1 if comps else 0, ET.Element("component", {"name": "Geospatial", "level": "1"}))
    ET.SubElement(head, "meta", {"name": "geo:placement", "content": f"{lat} {lon} {h} (GD WE, ellipsoidal height) {note}".strip()})
    keep = {"WorldInfo", "NavigationInfo", "Background", "MetadataSet", "MetadataString"}
    move = [c for c in scene if c.tag not in keep]
    for c in move:
        scene.remove(c)
    gl = ET.SubElement(scene, "GeoLocation", {"DEF": "GEO_PLACE", "geoSystem": '"GD" "WE"', "geoCoords": f"{lat!r} {lon!r} {h!r}"})
    dropped = 0
    for c in move:
        if c.tag == "Viewpoint":
            dropped += 1
            continue
        gl.append(c)
    ET.indent(root)
    out = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE X3D PUBLIC "ISO//Web3D//DTD X3D 4.0//EN" '
           '"https://www.web3d.org/specifications/x3d-4.0.dtd">\n' + ET.tostring(root, encoding="unicode") + "\n")
    return out, {"geoCoords": [lat, lon, h], "children_moved": len(move) - dropped, "viewpoints_dropped": dropped}


def read_geolocation(text: str) -> tuple[float, float, float]:
    root = ET.fromstring(text)
    gl = root.find(".//GeoLocation")
    if gl is None:
        raise ValueError("no GeoLocation in the scene: place it first (geo_place_x3d)")
    system = (gl.get("geoSystem") or '"GD" "WE"').replace('"', " ").split()
    if system[:1] != ["GD"] or (len(system) > 1 and system[1] != "WE"):
        raise ValueError(f'geoSystem {gl.get("geoSystem")!r}: only "GD" "WE" (WGS84 geodetic) is supported')
    vals = [float(v) for v in (gl.get("geoCoords") or "").replace(",", " ").split()]
    if len(vals) != 3:
        raise ValueError("GeoLocation geoCoords must hold latitude longitude height")
    lat, lon, h = vals
    if "longitude_first" in system:
        lat, lon = lon, lat
    return lat, lon, h


def tileset_for_glb(lat: float, lon: float, h: float, glb: bytes, content_uri: str,
                    geometric_error: float | None = None, extras: dict | None = None) -> dict:
    """A one-tile 3D Tiles 1.1 tileset: ENU root at the site, box from the content's own vertices."""
    lo, hi = glb_bounds_yup(glb)
    box = yup_bounds_to_tile_box(lo, hi)
    diag = math.sqrt(sum((b - a) ** 2 for a, b in zip(lo, hi)))
    ge = diag if geometric_error is None else geometric_error
    ts = {"asset": {"version": "1.1", "generator": "x3d_mcp tileset_from_geo_x3d"},
          "geometricError": ge,
          "root": {"transform": enu_to_ecef(lat, lon, h), "boundingVolume": {"box": box},
                   "geometricError": 0.0, "refine": "REPLACE", "content": {"uri": content_uri}}}
    if extras:
        ts["extras"] = extras
    return ts


# ------------------------------------------------------------------ IFC identity -> glTF features

IFC_PROPS = [  # (property id, source key, description)
    ("globalId", "GlobalId", "IfcRoot.GlobalId (22-char IFC base64)"),
    ("ifcClass", "class", "IFC entity, e.g. IfcColumn"),
    ("name", "Name", "IfcRoot.Name"),
    ("storey", "storey", "IfcBuildingStorey.Name containing the product, when known"),
    ("status", "Status", "Pset Status"),
    ("surface", "Surface", "Pset Surface"),
    ("role", "Role", "Pset Role"),
    ("pset", "pset", "name of the property set these values came from"),
]


def _unq(s) -> str:
    s = str(s)
    return s[1:-1] if len(s) >= 2 and s[0] == '"' and s[-1] == '"' else s


def ifc_record(extras: dict | None) -> dict | None:
    md = (extras or {}).get("x3d_transform_metadata")
    if not md or md.get("name") != "IFC":
        return None
    rec = {"pset": ""}
    for v in md.get("value", []):
        if v.get("node") == "MetadataSet":
            rec["pset"] = v.get("name", "")
            for p in v.get("value", []):
                rec[p.get("name")] = _unq(p.get("value", ""))
        else:
            rec[v.get("name")] = _unq(v.get("value", ""))
    return rec if rec.get("GlobalId") else None


def ifc_features_glb(data: bytes, storeys: dict | None = None) -> tuple[bytes, dict]:
    """GLB with IFC node extras -> GLB with EXT_mesh_features + EXT_structural_metadata.

    Node transforms are baked, primitives merged per material and set of attributes, triangles kept one for one.
    Texture coordinates, vertex colours, textures, samplers and images come along. A column that is blank for every
    product is left out of the schema and the table: glTF has no empty buffer view, and CesiumJS cannot read one. Every
    mesh node must belong to an IFC product (itself or an ancestor carries the IFC MetadataSet);
    `receipt["mesh_nodes_without_ifc_owner"]` counts the ones that do not (they are skipped).
    `storeys` maps GlobalId -> storey name when the caller knows it (e.g. from an IFC snapshot).
    """
    gltf, binchunk = read_glb(data)
    nodes = gltf.get("nodes", [])
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    world = _world_matrices(gltf)

    def owner(i):
        while True:
            rec = ifc_record(nodes[i].get("extras"))
            if rec:
                return rec
            if i not in parent:
                return None
            i = parent[i]

    def values(prim, name):
        k = prim["attributes"][name]
        return _as_float(gltf, k, read_accessor(gltf, binchunk, k))

    features, fid_of, groups = [], {}, {}
    orphans = tris_in = 0
    for i, n in enumerate(nodes):
        if "mesh" not in n or i not in world:
            continue
        if "EXT_mesh_gpu_instancing" in n.get("extensions", {}):
            raise ValueError(f"node {i}: EXT_mesh_gpu_instancing (its copies would be lost here; write the glb without it)")
        rec = owner(i)
        prims = gltf["meshes"][n["mesh"]]["primitives"]
        if rec is None:
            orphans += 1
            continue
        gid = rec["GlobalId"]
        if gid not in fid_of:
            if storeys and gid in storeys:
                rec["storey"] = storeys[gid]
            fid_of[gid] = len(features)
            features.append(rec)
        fid = fid_of[gid]
        m = world[i]
        nm, det = _normal_matrix(m)
        for prim in prims:
            if prim.get("mode", 4) != 4:
                raise ValueError(f"mesh {n['mesh']}: primitive mode {prim.get('mode')} (only triangles are handled)")
            pos = values(prim, "POSITION")
            nor = values(prim, "NORMAL") if "NORMAL" in prim["attributes"] else None
            idx = [k[0] for k in read_accessor(gltf, binchunk, prim["indices"])] if "indices" in prim else list(range(len(pos)))
            extra = tuple(sorted(k for k in prim["attributes"] if k == "COLOR_0" or k.startswith("TEXCOORD_")))
            if "COLOR_0" in extra and gltf["accessors"][prim["attributes"]["COLOR_0"]]["type"] == "VEC3":
                extra += ("rgb",)                                       # three and four channels cannot share an accessor
            g = groups.setdefault((prim.get("material", -1), extra), {"P": [], "N": [], "F": [], "I": [], "X": {k: [] for k in extra if k != "rgb"}})
            for k, rows in g["X"].items():
                rows.extend(values(prim, k))
            base = len(g["P"])
            g["P"].extend(_xp(m, p) for p in pos)
            if nor:
                for q in nor:
                    v = [nm[k][0] * q[0] + nm[k][1] * q[1] + nm[k][2] * q[2] for k in range(3)]
                    L = math.sqrt(sum(c * c for c in v)) or 1.0
                    g["N"].append(tuple(c / L for c in v))
            else:
                g["N"].extend((0.0, 1.0, 0.0) for _ in pos)
            g["F"].extend([float(fid)] * len(pos))
            if det < 0:
                for t in range(0, len(idx) - 2, 3):
                    idx[t + 1], idx[t + 2] = idx[t + 2], idx[t + 1]
            g["I"].extend(base + k for k in idx)
            tris_in += len(idx) // 3
    if not features:
        raise ValueError("no node carries an IFC MetadataSet (x3d_transform_metadata name='IFC'): "
                         "is this glb from x3d.loom ifc2x3d through x3d-blender-io?")

    out_bin, views, accs = bytearray(), [], []

    def view(blob, target=None):
        out_bin.extend(b"\0" * (-len(out_bin) % 4))
        v = {"buffer": 0, "byteOffset": len(out_bin), "byteLength": len(blob)}
        if target:
            v["target"] = target
        out_bin.extend(blob)
        views.append(v)
        return len(views) - 1

    def acc(values, ctype, typ, target, minmax=False):
        fmt, _ = COMP[ctype]
        flat = [c for v in values for c in (v if isinstance(v, tuple) else (v,))]
        a = {"bufferView": view(struct.pack("<" + fmt * len(flat), *flat), target), "componentType": ctype,
             "count": len(values), "type": typ}
        if minmax:
            k = NCOMP[typ]
            a["min"] = [min(v[j] for v in values) for j in range(k)]
            a["max"] = [max(v[j] for v in values) for j in range(k)]
        accs.append(a)
        return len(accs) - 1

    prims, tris_out = [], 0
    for (mat, _), g in sorted(groups.items()):
        p = {"attributes": {"POSITION": acc(g["P"], 5126, "VEC3", 34962, True),
                            "NORMAL": acc(g["N"], 5126, "VEC3", 34962),
                            "_FEATURE_ID_0": acc(g["F"], 5126, "SCALAR", 34962)},
             "indices": acc(g["I"], 5125 if len(g["P"]) > 65535 else 5123, "SCALAR", 34963), "mode": 4,
             "extensions": {"EXT_mesh_features": {"featureIds": [
                 {"featureCount": len(features), "attribute": 0, "propertyTable": 0, "label": "ifcProduct"}]}}}
        for k, rows in g["X"].items():
            p["attributes"][k] = acc(rows, 5126, "VEC%d" % len(rows[0]), 34962)
        if mat >= 0:
            p["material"] = mat
        prims.append(p)
        tris_out += len(g["I"]) // 3

    table = {}
    columns = [c for c in IFC_PROPS if any(str(f.get(c[1], "")) for f in features)]
    for pid, key, _ in columns:
        blob, offs = bytearray(), [0]
        for f in features:
            blob.extend(str(f.get(key, "")).encode("utf-8"))
            offs.append(len(blob))
        table[pid] = {"values": view(bytes(blob)), "stringOffsets": view(struct.pack("<" + "I" * len(offs), *offs)),
                      "stringOffsetType": "UINT32"}

    src_scene = gltf["scenes"][gltf.get("scene", 0)] if gltf.get("scenes") else {}
    out = {"asset": {"version": "2.0", "generator": "x3d_mcp ifc_features_glb"},
           "extensions": {"EXT_structural_metadata": {
               "schema": {"id": "ifc4_x3d", "name": "IFC4 product identity carried through X3D",
                          "classes": {"IfcElement": {"properties": {pid: {"type": "STRING", "description": d}
                                                                    for pid, _, d in columns}}}},
               "propertyTables": [{"name": "ifcProducts", "class": "IfcElement", "count": len(features),
                                   "properties": table}]}},
           "scene": 0, "scenes": [{"nodes": [0], "extras": src_scene.get("extras", {})}],
           "nodes": [{"name": "ifc_features", "mesh": 0}],
           "meshes": [{"name": "ifc_features", "primitives": prims}],
           "materials": gltf.get("materials", []), "accessors": accs, "bufferViews": views}
    for key in ("textures", "samplers"):
        if gltf.get(key):
            out[key] = gltf[key]
    for img in gltf.get("images", []):
        img = dict(img)
        if "bufferView" in img:
            v = gltf["bufferViews"][img["bufferView"]]
            img["bufferView"] = view(binchunk[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]])
        out.setdefault("images", []).append(img)
    out["buffers"] = [{"byteLength": len(out_bin) + (-len(out_bin) % 4)}]
    used = _extensions_in(out)                                          # what is left, not what the source had
    out["extensionsUsed"] = sorted(used)
    if used & set(gltf.get("extensionsRequired", [])):
        out["extensionsRequired"] = sorted(used & set(gltf["extensionsRequired"]))
    glb = write_glb(out, bytes(out_bin))
    receipt = {"features": len(features), "mesh_nodes_without_ifc_owner": orphans, "triangles_in": tris_in,
               "triangles_out": tris_out, "draw_primitives": len(prims),
               "columns": [pid for pid, _, _ in columns],
               "classes": _count(f.get("class", "") for f in features),
               "table": [{"featureId": k, **{pid: f.get(key, "") for pid, key, _ in IFC_PROPS}}
                         for k, f in enumerate(features)]}
    return glb, receipt


def _count(items):
    out = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


# ------------------------------------------------------------------ tileset inspection

def _mat_cols(t):
    return [t[0:3], t[4:7], t[8:11], t[12:15]]


def inspect_tileset(tileset: dict, base: Path | None = None, max_tiles: int = 2000) -> dict:
    """Facts and findings about a tileset that a schema validator does not give.

    Checks: the root transform is an orthonormal ENU frame and where it sits on Earth (lat, lon,
    ellipsoidal h; a negative or huge h usually means a datum or unit slip); with `base` (the folder
    of tileset.json), each local glb/b3dm content: its extent in the tile frame against the tile's box
    (the Y-up box bug), b3dm 8-byte alignment, and EXT_mesh_features / EXT_structural_metadata.
    """
    findings, tiles, contents = [], [], []
    root = tileset.get("root") or {}
    version = (tileset.get("asset") or {}).get("version")
    out = {"asset_version": version, "geometricError": tileset.get("geometricError")}
    t = root.get("transform")
    if t and len(t) == 16:
        cols = _mat_cols(t)
        norms = [math.sqrt(sum(c * c for c in col)) for col in cols[:3]]
        dots = [sum(a * b for a, b in zip(cols[i], cols[j])) for i, j in ((0, 1), (0, 2), (1, 2))]
        lat, lon, h = ecef_to_geodetic(*cols[3])
        ref = enu_to_ecef(lat, lon, h)
        worst = max(abs(a - b) for a, b in zip(t[:12], ref[:12]))
        out["root_frame"] = {"lat": round(lat, 8), "lon": round(lon, 8), "h_ellipsoidal_m": round(h, 3),
                             "axis_norms": [round(v, 9) for v in norms], "axis_dots": [round(v, 9) for v in dots],
                             "max_diff_from_enu_at_origin": worst}
        if any(abs(v - 1) > 1e-6 for v in norms) or any(abs(v) > 1e-6 for v in dots):
            findings.append({"severity": "warning", "code": "ROOT_NOT_ORTHONORMAL",
                             "message": "root transform axes are scaled or skewed; 3D Tiles allows it, but a georeference should not need it"})
        elif worst > 1e-6:
            findings.append({"severity": "warning", "code": "ROOT_NOT_ENU",
                             "message": f"root rotation differs from east-north-up at its own origin by {worst:.2e}; "
                                        "if the model should stand upright, this is a lat/lon or axis slip"})
        if not -500 <= h <= 9000:
            findings.append({"severity": "warning", "code": "ROOT_HEIGHT_SUSPECT",
                             "message": f"root origin is {h:.1f} m above the WGS84 ellipsoid; check orthometric vs ellipsoidal height and units"})
    elif root:
        out["root_frame"] = None

    def walk(tile, depth, parent_tf=None):
        if len(tiles) >= max_tiles:
            return
        bv = tile.get("boundingVolume", {})
        rec = {"depth": depth, "refine": tile.get("refine"), "geometricError": tile.get("geometricError"),
               "volume": next(iter(bv), None), "content": (tile.get("content") or {}).get("uri")}
        tiles.append(rec)
        if base is not None and rec["content"] and not str(rec["content"]).startswith(("http:", "https:")):
            contents.append(_inspect_content(base / rec["content"], tile, findings))
        for c in tile.get("children", []):
            walk(c, depth + 1)
    if root:
        walk(root, 0)
    out["tiles"] = len(tiles)
    out["max_depth"] = max((t["depth"] for t in tiles), default=0)
    out["refine"] = _count(t["refine"] for t in tiles if t["refine"])
    out["volumes"] = _count(t["volume"] for t in tiles)
    out["contents_checked"] = len(contents)
    feats = [c for c in contents if c.get("features")]
    if feats:
        out["features"] = {"tiles_with_features": len(feats), "total": sum(c["features"]["count"] for c in feats),
                           "properties": sorted({p for c in feats for p in c["features"]["properties"]})}
    out["content_kinds"] = _count(c.get("kind") for c in contents)
    out["findings"] = findings
    out["verdict"] = "ok" if not any(f["severity"] in ("error", "warning") for f in findings) else \
        ("error" if any(f["severity"] == "error" for f in findings) else "warning")
    return out


def _inspect_content(path: Path, tile: dict, findings: list) -> dict:
    rec = {"uri": path.name}
    if not path.is_file():
        findings.append({"severity": "error", "code": "CONTENT_MISSING", "message": f"{path.name}: not found"})
        return rec
    data = path.read_bytes()
    if data[:4] == b"b3dm":
        rec["kind"] = "b3dm"
        for issue in b3dm_alignment_issues(data):
            findings.append({"severity": "error", "code": "B3DM_ALIGNMENT", "message": f"{path.name}: {issue}"})
        glb = b3dm_glb(data)
    elif data[:4] == b"glTF":
        rec["kind"] = "glb"
        glb = data
    else:
        rec["kind"] = path.suffix.lstrip(".") or "unknown"
        return rec
    try:
        gltf, _ = read_glb(glb)
        lo, hi = glb_bounds_yup(glb)
    except (ValueError, KeyError, struct.error) as exc:
        findings.append({"severity": "error", "code": "CONTENT_UNREADABLE", "message": f"{path.name}: {exc}"})
        return rec
    tight = yup_bounds_to_tile_box(lo, hi)
    rec["extent_tile_frame"] = {"east": [tight[0] - tight[3], tight[0] + tight[3]],
                                "north": [tight[1] - tight[7], tight[1] + tight[7]],
                                "up": [tight[2] - tight[11], tight[2] + tight[11]]}
    box = (tile.get("boundingVolume") or {}).get("box")
    # axis-aligned boxes only (half axes on the diagonal); a rotated box is left alone
    if box and len(box) == 12 and not any(box[i] for i in (4, 5, 6, 8, 9, 10)):
        half = (abs(box[3]), abs(box[7]), abs(box[11]))
        ctr = box[:3]
        tol = 0.01 + 0.001 * max(half)
        outside = []
        for k, axis in enumerate(("east", "north", "up")):
            lo_k, hi_k = rec["extent_tile_frame"][axis]
            if lo_k < ctr[k] - half[k] - tol or hi_k > ctr[k] + half[k] + tol:
                outside.append(f"{axis} {lo_k:.2f}..{hi_k:.2f} vs box {ctr[k] - half[k]:.2f}..{ctr[k] + half[k]:.2f}")
        if outside:
            # a Y-up box puts the content's height in the north slot and its northing in the up slot
            swapped = half[2] >= tight[7] - tol and half[1] < tight[7] - tol
            findings.append({"severity": "error", "code": "CONTENT_OUTSIDE_BOX",
                             "message": f"{path.name}: content leaves its tile's box ({'; '.join(outside)}). "
                                        + ("The box's north and up half axes look swapped: it was probably written Y-up. "
                                           "A tile frame is Z-up (x east, y north, z up)." if swapped else
                                           "Cesium culls and refines by this box, so parts can vanish.")})
    ext = (gltf.get("extensions") or {}).get("EXT_structural_metadata")
    if ext:
        tables = ext.get("propertyTables", [])
        rec["features"] = {"count": sum(t.get("count", 0) for t in tables),
                           "properties": sorted({p for t in tables for p in t.get("properties", {})})}
    elif "EXT_mesh_features" in gltf.get("extensionsUsed", []):
        rec["features"] = {"count": 0, "properties": []}
    return rec
