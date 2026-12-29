"""Any USD file to an Asset, in metres, kilograms and +Z up: the other half of the round trip, and the way in for USD
that was made elsewhere. It reads what the stage says and shares no code with usd_out."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
from pxr import Ar, Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade

from x3d_mcp.usd import meshes
from x3d_mcp.usd.frames import inv_rigid, mats_quats, quat_mat, rot4, split_rigid, steady
from x3d_mcp.usd.model import Asset, Body, Collider, Joint, Material, Mesh, Node, Part, Surface, Texture, View

MAX_TRIANGLES = 40_000_000
HEAD = {"author": "creator", "asset_license": "license", "category": "simready:category", "qcode": "simready:qcode", "asset_type": "simready:asset_type",
        "description": "description"}


def _np(m) -> np.ndarray:
    return np.array(m, float).T                                          # Gf multiplies rows; we multiply columns


def read_usd(path, *, variants=None, animation=True, within=None) -> Asset:
    """Read a .usd, .usda, .usdc or .usdz file. variants: {set name: choice} on the default prim.

    within: a folder the asset must not reach out of, for files that strangers sent."""
    path = str(Path(path).expanduser().resolve())
    layer = Sdf.Layer.FindOrOpen(path)
    if layer is None:
        raise ValueError(f"{Path(path).name} could not be opened as USD")
    st = Usd.Stage.Open(layer, Sdf.Layer.CreateAnonymous())
    for k, v in (variants or {}).items():
        st.GetDefaultPrim().GetVariantSets().GetVariantSet(k).SetVariantSelection(v)
    if within is not None:
        within = Path(within).resolve()
        for x in st.GetUsedLayers():
            if x.realPath and not Path(re.sub(r"\[.*$", "", x.realPath)).resolve().is_relative_to(within):
                raise ValueError("the USD refers to layers outside its own folder")
    return _Reader(st, path, animation, within).run()


class _Reader:
    def __init__(self, stage, path, animation, within=None):
        self.st, self.path, self.animation, self.within = stage, path, animation, within
        self.a = Asset()
        self.root = stage.GetDefaultPrim() or next(iter(stage.GetPseudoRoot().GetChildren()), None)
        if not self.root:
            raise ValueError("the USD stage has no prims")
        self.m = UsdGeom.GetStageMetersPerUnit(stage)
        self.kg = UsdPhysics.GetStageKilogramsPerUnit(stage)
        self.turn = np.eye(3) if UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.z else np.array([[1.0, 0, 0], [0, 0, -1], [0, 1, 0]])
        self.looks, self.surfs, self.twins = {}, {}, {}
        self.xf = UsdGeom.XformCache(Usd.TimeCode.Default())
        self.fps = stage.GetTimeCodesPerSecond() or 24.0
        self.triangles = 0

    # Local frames keep their own axes for a +Z-up file; a +Y-up file is turned everywhere, like X3D (see x3d_in).
    def _pose(self, m):
        return rot4(self.turn @ m[:3, :3] @ self.turn.T, self.turn @ m[:3, 3] * self.m)

    def _world(self, prim):
        return _np(self.xf.GetLocalToWorldTransform(prim))

    def run(self) -> Asset:
        a, st = self.a, self.st
        self._facts()
        bodies = [p for p in self._prims() if p.HasAPI(UsdPhysics.RigidBodyAPI)]
        fixed = [p for p in self._prims() if p.GetCustomDataByKey("x3d:static")]
        fixed += self._bare_colliders(bodies + fixed)
        self.of = {}
        for p in bodies + fixed:
            b = self._body(p, p in fixed)
            self.of[p.GetPath()] = b
            a.bodies.append(b)
        for b, p in zip(a.bodies, bodies + fixed):
            self._tree(p, b.root, np.eye(4), b, True)
        self._tree(self.root, a.scenery, self._world(self.root), None, True)
        a.scenery.name, a.scenery.labels, a.scenery.metadata = "Scenery", {}, []
        top = a.scenery.children
        if len(top) == 1 and top[0].name == "Scenery" and not a.scenery.parts:
            a.scenery = top[0]
        elif not any(n.parts for n, _ in a.scenery.walk()):
            a.scenery.children = []
        self._joints()
        self._views()
        scene = next((UsdPhysics.Scene(p) for p in st.Traverse() if p.IsA(UsdPhysics.Scene)), None)
        if scene:
            d, g = scene.GetGravityDirectionAttr().Get(), scene.GetGravityMagnitudeAttr().Get()
            d = np.array(d, float) if d is not None and Gf.Vec3f(d).GetLength() > 0 else self.turn.T @ np.array([0, 0, -1.0])
            a.gravity = tuple(self.turn @ d / np.linalg.norm(d) * ((g * self.m) if g is not None and math.isfinite(g) and g >= 0 else 9.81))
        lights = [p for p in st.Traverse() if p.GetTypeName().endswith("Light")]
        if lights:
            a.lose("USD lights", lights[0].GetName())
        return a

    def _prims(self):
        return Usd.PrimRange(self.root, Usd.TraverseInstanceProxies())

    def _bare_colliders(self, bodies):
        """Prims whose colliders belong to no rigid body: one static body for each top branch that holds some."""
        out, under = [], {p.GetPath() for p in bodies}
        for p in self._prims():
            if p.HasAPI(UsdPhysics.CollisionAPI) and not any(x in under for x in p.GetPath().GetPrefixes()):
                q = p
                while q.GetParent() and q.GetParent() != self.root and not q.GetParent().IsPseudoRoot():
                    q = q.GetParent()
                q = q if q.IsA(UsdGeom.Xform) else q.GetParent()
                if q and q not in out and not q.IsPseudoRoot():
                    out.append(q)
        return [q for q in out if not any(o != q and q.GetPath().HasPrefix(o.GetPath()) for o in out)]

    # -------------------------------------------------------------------------------------------- facts
    def _facts(self):
        a, st = self.a, self.st
        data = dict(st.GetRootLayer().customLayerData)
        md = {k: v for k, v in {**{k: v for k, v in data.items() if not isinstance(v, dict)}, **dict(data.get("SimReady_Metadata") or {})}.items()
              if not isinstance(v, dict)}
        x3d = dict(data.get("x3d") or {})
        a.source = Path(self.path).name
        a.name = self.name(self.root)
        load = lambda k, d: json.loads(x3d[k]) if isinstance(x3d.get(k), str) else d  # noqa: E731
        try:
            a.head = [tuple(x) for x in load("head", [])]
            for x in load("lost", []):
                a.lose(x)
            for x in load("assumed", []):
                a.assume(x)
            if x3d.get("gravity"):
                a.gravity = tuple(float(x) for x in load("gravity", []))
        except (ValueError, TypeError):
            a.lose("the X3D notes in customLayerData, which are damaged")
        a.facts = {k: str(md[k]) for k in ("author", "asset_license", "category", "qcode", "asset_type", "asset_name", "description")
                   if md.get(k) and not (k == "asset_type" and md[k] in ("prop", "articulated"))}         # those two are our own defaults
        a.title = x3d.get("title") or a.facts.get("asset_name") or a.name
        named = {k.lower() for k, _ in a.head}
        same = {"author": ("creator", "author", "dc.creator"), "asset_license": ("license", "rights", "dc.rights"), "category": ("simready:category", "category"),
                "qcode": ("simready:qcode", "wikidata", "qcode")}
        for k, meta in HEAD.items():
            if a.facts.get(k) and not named & set(same.get(k, (meta,))) and not (k == "asset_type" and a.facts[k] in ("prop", "articulated")):
                a.head.append((meta, a.facts[k]))
        f = self.root.GetAttribute("simready:assetFrame:forwardDirection")
        if f and f.Get() is not None:
            v = self.turn @ np.array(f.Get(), float)
            a.forward = tuple(float(x) for x in v / (np.linalg.norm(v) or 1))
        a.labels = self._labels(self.root)
        thumbs = Path(self.path).parent / ".thumbs" / "256x256"
        for n in (Path(self.path).name + ".png", Path(self.path).name + ".jpg"):
            if (thumbs / n).is_file():
                a.thumbnail = Texture(path=str(thumbs / n), name=Path(self.path).stem, ext=n[-4:])

    def name(self, prim) -> str:
        return (prim.GetCustomDataByKey("x3d:DEF") if prim.HasCustomDataKey("x3d:DEF") else None) or prim.GetName()

    def _metadata(self, prim) -> list:
        text = prim.GetCustomDataByKey("x3d:metadata")
        if text:
            try:
                return json.loads(text)
            except ValueError:
                self.a.lose("damaged X3D metadata", prim.GetName())
        return []

    def _labels(self, prim) -> dict:
        out = {}
        for s in prim.GetAppliedSchemas():
            m = re.match(r"SemanticsLabelsAPI:(.+)", s)
            if m:
                v = prim.GetAttribute(f"semantics:labels:{m[1]}").Get()
                if v:
                    out[m[1]] = [str(x) for x in v]
            m = re.match(r"SemanticsAPI:(.+)", s)                         # the older Omniverse form
            if m:
                k, v = (prim.GetAttribute(f"semantic:{m[1]}:params:semantic{w}").Get() for w in ("Type", "Data"))
                if k and v:
                    out.setdefault(str(k), []).append(str(v))
        return out

    # ------------------------------------------------------------------------------------ what is seen
    def _tree(self, prim, node, frame, body, top=False):
        """Read the children of `prim` into `node`; `frame` is the residual 4x4 from the prim's own frame to the node's."""
        if top:
            rigid, rest = split_rigid(self._world(prim))
            if body is None:                                              # the default prim's own place belongs to the user of the asset
                rigid, rest = np.eye(4), np.eye(3)
            frame = rot4(rest)
            if prim.IsA(UsdGeom.Gprim) and not prim.HasAPI(UsdPhysics.CollisionAPI):
                self._part(prim, node, frame, body)
        for c in prim.GetFilteredChildren(Usd.TraverseInstanceProxies(Usd.PrimDefaultPredicate)):
            if c.GetPath() in self.of or c.IsA(UsdShade.Material) or c.IsA(UsdPhysics.Joint) or c.IsA(UsdPhysics.Scene):
                continue
            img = UsdGeom.Imageable(c)
            if img and img.GetVisibilityAttr().Get() == UsdGeom.Tokens.invisible:
                self.a.lose("invisible prims", c.GetName())
                continue
            x = UsdGeom.Xformable(c)
            if x and x.GetResetXformStack():
                m = np.linalg.inv(self._world(prim)) @ self._world(c)
            else:
                m = _np(x.GetLocalTransformation(Usd.TimeCode.Default())) if x else np.eye(4)
            here = frame @ m
            if c.HasAPI(UsdPhysics.CollisionAPI) and body is not None:
                self._collider(c, body)
                if self._purpose(c) in ("guide", "proxy"):
                    continue
            if c.IsA(UsdGeom.Gprim):
                if self._purpose(c) == "guide":
                    continue
                self._part(c, node, here, body)
                self._tree(c, node, here, body)
                continue
            if not c.IsA(UsdGeom.Xform):
                if c.IsA(UsdGeom.PointInstancer):
                    self.a.lose("point instancers", c.GetName())
                    continue
                self._tree(c, node, here, body)
                continue
            rigid, rest = split_rigid(here)
            child = Node(self.name(c), self._pose(rigid), labels=self._labels(c), metadata=self._metadata(c))
            times = UsdGeom.Xformable(c).GetTimeSamples()
            if len(times) > 1 and self.animation:
                ms = frame @ np.array([x.GetLocalTransformation(t) for t in times], float).transpose(0, 2, 1)
                r = ms[:, :3, :3]
                if np.abs(r.transpose(0, 2, 1) @ r - np.eye(3)).max() > 1e-6 or np.linalg.det(r).min() < 0:
                    r = np.stack([split_rigid(k)[0][:3, :3] for k in ms])
                child.anim = (np.array(times) / self.fps, ms[:, :3, 3] @ self.turn.T * self.m, steady(mats_quats(self.turn @ r @ self.turn.T)))
            elif len(times) > 1:
                self.a.lose("animation, left out as asked", c.GetName())
            node.children.append(child)
            self._tree(c, child, rot4(rest), body)

    @staticmethod
    def _purpose(prim) -> str:
        return UsdGeom.Imageable(prim).ComputePurpose()

    def _part(self, prim, node, m, body):
        mesh = self._mesh(prim)
        if mesh is None or not len(mesh.tris):
            return
        self.triangles += len(mesh.tris)
        if self.triangles > MAX_TRIANGLES:
            raise ValueError(f"the stage draws more than {MAX_TRIANGLES:,} triangles")
        mesh = meshes.moved(mesh, m[:3, :3], m[:3, 3])
        mesh = meshes.moved(mesh, self.turn * self.m)
        subsets = UsdShade.MaterialBindingAPI(prim).GetMaterialBindSubsets() if prim.IsA(UsdGeom.Mesh) else []
        if subsets:
            corner = np.asarray(self.face_of)
            left = np.ones(len(mesh.tris), bool)
            for s in subsets:
                pick = np.isin(corner, np.asarray(s.GetIndicesAttr().Get() or [], np.int64)) & left
                left &= ~pick
                if pick.any():
                    node.parts.append(Part(s.GetPrim().GetName(), _some(mesh, pick), self._look(s.GetPrim())))
            if not left.any():
                return
            mesh = _some(mesh, left)
        node.parts.append(Part(self.name(prim), mesh, self._look(prim), self._labels(prim), self._metadata(prim)))

    def _mesh(self, prim):
        """The prim's surface in its own frame, as triangles."""
        self.face_of = None
        if prim.IsA(UsdGeom.Mesh):
            g = UsdGeom.Mesh(prim)
            p, count, idx = g.GetPointsAttr().Get(Usd.TimeCode.EarliestTime()), g.GetFaceVertexCountsAttr().Get(), g.GetFaceVertexIndicesAttr().Get()
            if not p or not count or not idx:
                return None
            p, count, idx = np.asarray(p, float), np.asarray(count, np.int64), np.asarray(idx, np.int64)
            if count.sum() != len(idx) or idx.min() < 0 or idx.max() >= len(p) or not np.isfinite(p).all():
                self.a.lose("meshes whose arrays do not agree", prim.GetName())
                return None
            if g.GetSubdivisionSchemeAttr().Get() != UsdGeom.Tokens.none:
                self.a.lose("subdivision (the control cage is kept as the surface)", prim.GetName())
            start = np.cumsum(count) - count
            corner, face = [], []
            for n in np.unique(count):
                f = np.flatnonzero(count == n)
                if n < 3:
                    continue
                pos = start[f][:, None] + np.arange(n)
                if n == 3:
                    corner.append(pos)
                    face.append(f)
                    continue
                for i, row in zip(f, pos):
                    t = np.asarray(meshes.triangulate(p, idx[row]), np.int64).reshape(-1, 3)
                    corner.append(row[t])
                    face.append(np.full(len(t), i))
            if not corner:
                return None
            corner, face = np.concatenate(corner), np.concatenate(face)
            order = np.argsort(face, kind="stable")
            corner, face = corner[order], face[order]
            t = idx[corner]
            self.face_of = face

            def spread(values, how, width):
                v = np.asarray(values, float)
                v = v.reshape(-1, width) if v.ndim == 1 else v
                pick = {"constant": np.zeros_like(corner), "uniform": np.repeat(face[:, None], 3, 1), "vertex": t, "varying": t, "faceVarying": corner}.get(how)
                return v[pick] if pick is not None and len(v) > pick.max() else None

            nrm = None
            if g.GetNormalsAttr().Get():
                nrm = spread(g.GetNormalsAttr().Get(), g.GetNormalsInterpolation(), 3)
            if nrm is None:
                nrm = meshes.corner_normals(p, t, math.radians(30))
            api = UsdGeom.PrimvarsAPI(prim)
            uv = next((v for v in (api.FindPrimvarWithInheritance(n) for n in ("st", "st0", "UVMap", "map1", "st_0")) if v and v.HasValue()), None)
            uv = spread(uv.ComputeFlattened(), uv.GetInterpolation(), 2) if uv else None
            col = api.GetPrimvar("displayColor")
            col = spread(col.ComputeFlattened(), col.GetInterpolation(), 3) if col and col.HasValue() and col.GetInterpolation() != "constant" else None
            if g.GetOrientationAttr().Get() == UsdGeom.Tokens.leftHanded:
                t, nrm, uv, col, self.face_of = t[:, ::-1], nrm[:, ::-1], None if uv is None else uv[:, ::-1], None if col is None else col[:, ::-1], face
            return Mesh(p, t, nrm, uv, col, not g.GetDoubleSidedAttr().Get())
        kind = prim.GetTypeName()
        s = {k: prim.GetAttribute(k).Get() for k in ("size", "radius", "height", "axis")}
        y2 = {"X": np.array([[0, 1.0, 0], [-1, 0, 0], [0, 0, 1]]), "Y": np.eye(3), "Z": np.array([[1.0, 0, 0], [0, 0, -1], [0, 1, 0]])}
        if kind == "Cube":
            return meshes.box([s["size"]] * 3)
        if kind == "Sphere":
            return meshes.sphere(s["radius"])
        if kind in ("Cylinder", "Cone", "Capsule"):
            r, h = float(s["radius"]), float(s["height"])
            if kind == "Capsule":
                self.a.lose("rounded ends of visible capsules", prim.GetName())
                h += 2 * r
            return meshes.moved(meshes.lathe(r, 0 if kind == "Cone" else r, h), y2[s["axis"] or "Z"])
        self.a.lose(f"{kind} geometry", prim.GetName())
        return None

    # ---------------------------------------------------------------------------------------- materials
    def _look(self, prim):
        M = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
        if not M:
            c = UsdGeom.PrimvarsAPI(prim).GetPrimvar("displayColor")
            c = c.Get() if c and c.HasValue() and c.GetInterpolation() == "constant" else None
            if not c:
                self.a.assume("a plain light grey look for meshes that name none", prim.GetName())
                return self.looks.setdefault("plain", Material("plain"))
            key = tuple(round(float(x), 6) for x in c[0])
            return self.looks.setdefault(key, Material(f"color_{len(self.looks)}", key))
        key = str(M.GetPath())
        if key in self.looks:
            return self.looks[key]
        m = Material(self.name(M.GetPrim()))
        s = M.ComputeSurfaceSource()[0]
        if s and s.GetIdAttr().Get() == "UsdPreviewSurface":
            self._preview(s, m)
        elif s or M.GetPrim().GetAttribute("outputs:mdl:surface"):
            self.a.lose("materials that are not UsdPreviewSurface (their display colour is kept)", M.GetPrim().GetName())
            c = UsdGeom.PrimvarsAPI(prim).GetPrimvar("displayColor")
            if c and c.HasValue():
                m.color = tuple(float(x) for x in c.Get()[0])
        p = M.GetPrim()
        m.labels = self._labels(p)
        nv = [p.GetAttribute(f"omni:simready:nonvisual:{k}").Get() for k in ("base", "coating", "attributes")]
        if nv[0]:
            m.nonvisual = (str(nv[0]), str(nv[1] or "none"), tuple(str(x) for x in nv[2] or ("none",)))
        twin = (m.name, tuple(round(x, 5) for x in m.color), m.roughness, m.metallic, m.opacity, m.emissive, m.alpha_cutoff, repr(m.labels), m.nonvisual,
                tuple(sorted((k, t.name) for k, t in m.textures.items())), m.normal_scale, m.occlusion_strength)
        self.looks[key] = m = self.twins.setdefault(twin, m)              # a look on meshes with and without vertex colours is two USD materials
        return m

    def _preview(self, s, m):
        def value(name, default):
            i = s.GetInput(name)
            v = i.Get() if i else None
            return default if v is None else v

        def picture(name):
            i = s.GetInput(name)
            if not i or not i.HasConnectedSource():
                return None, None, None
            src = i.GetConnectedSource()
            t = UsdShade.Shader(src[0].GetPrim())
            if t.GetIdAttr().Get() != "UsdUVTexture":
                return None, None, None
            f = t.GetInput("file")
            f = f.Get() if f else None
            scale = t.GetInput("scale")
            scale = scale.Get() if scale else None
            wrap = tuple({"clamp": "clamp", "mirror": "mirror"}.get(str(t.GetInput(k).Get()) if t.GetInput(k) else "", "repeat") for k in ("wrapS", "wrapT"))
            return self._picture(f, wrap), (1.0,) * 4 if scale is None else tuple(float(x) for x in scale), src[1]

        three = lambda v: tuple(float(x) for x in v)  # noqa: E731
        m.color, m.emissive = three(value("diffuseColor", (.18, .18, .18))), three(value("emissiveColor", (0, 0, 0)))
        i = s.GetInput("diffuseColor")
        if i and i.HasConnectedSource() and UsdShade.Shader(i.GetConnectedSource()[0].GetPrim()).GetIdAttr().Get() == "UsdPrimvarReader_float3":
            m.color = three(s.GetPrim().GetParent().GetCustomDataByKey("x3d:color") or (1, 1, 1))      # the points carry the colour
        m.roughness, m.metallic, m.opacity = float(value("roughness", .5)), float(value("metallic", 0.0)), float(value("opacity", 1.0))
        m.alpha_cutoff = float(value("opacityThreshold", 0.0))
        if value("useSpecularWorkflow", 0):
            self.a.lose("specular workflow of UsdPreviewSurface", m.name)
        t, k, _ = picture("diffuseColor")
        if t:
            m.textures["base"], m.color = t, k[:3]
        _, k, ch = picture("opacity")
        if k:
            m.opacity = k[3] if ch == "a" else 1.0
        t, k, _ = picture("normal")
        if t:
            m.textures["normal"], m.normal_scale = t, k[0] / 2 if k[0] != 1 else 1.0
        t, k, _ = picture("occlusion")
        if t:
            m.textures["occlusion"], m.occlusion_strength = t, k[0]
        t, k, ch = picture("roughness")
        u, ku, cu = picture("metallic")
        if t and ch == "g":
            m.textures["metallic_roughness"], m.roughness = t, k[1]
            m.metallic = ku[2] if u and cu == "b" else m.metallic
        elif t or u:
            self.a.lose("roughness or metalness pictures that are not packed the glTF way (G and B)", m.name)
        t, k, _ = picture("emissiveColor")
        if t:
            m.textures["emissive"], m.emissive = t, k[:3]

    def _picture(self, asset, wrap):
        if not asset:
            return None
        key = ("tex", asset.resolvedPath or asset.path, wrap)
        if key not in self.looks:
            t, data = None, None
            if asset.resolvedPath and (self.within is None or Path(re.sub(r"\[.*$", "", asset.resolvedPath)).resolve().is_relative_to(self.within)):
                r = Ar.GetResolver().OpenAsset(Ar.ResolvedPath(asset.resolvedPath))
                data = bytes(r.GetBuffer()) if r else None
            if data:
                ext = ".jpg" if data[:3] == b"\xff\xd8\xff" else ".png" if data[:4] == b"\x89PNG" else ""
                if ext:
                    t = Texture(data=data, name=re.split(r"[\\/\[\]]", asset.path.rstrip("]"))[-1].rsplit(".", 1)[0], ext=ext, wrap=wrap)
            if t is None:
                self.a.lose("pictures that are missing or neither PNG nor JPEG", asset.path)
            self.looks[key] = t
        return self.looks[key]

    # ------------------------------------------------------------------------------------------ physics
    def _body(self, p, fixed):
        rigid, rest = split_rigid(self._world(p))
        if self.root.GetPath() != p.GetPath():
            base = split_rigid(self._world(self.root))[0]
            rigid = inv_rigid(base) @ rigid
        b = Body(self.name(p), Node(self.name(p)), "static" if fixed else "dynamic", self._pose(rigid), labels=self._labels(p), metadata=self._metadata(p))
        b.usd_rest = rest
        if fixed:
            return b
        api = UsdPhysics.RigidBodyAPI(p)
        if api.GetKinematicEnabledAttr().Get():
            b.kind = "kinematic"
        if api.GetRigidBodyEnabledAttr().Get() is False:
            b.kind = "static"
        v, w = api.GetVelocityAttr().Get(), api.GetAngularVelocityAttr().Get()
        b.velocity = tuple(self.turn @ np.array(v, float) * self.m) if v else (0.0, 0.0, 0.0)
        b.spin = tuple(self.turn @ np.radians(np.array(w, float))) if w else (0.0, 0.0, 0.0)
        if p.HasAPI(UsdPhysics.MassAPI):
            ma = UsdPhysics.MassAPI(p)
            mass = ma.GetMassAttr().Get()
            if mass and mass > 0:
                b.mass, b.mass_source = float(mass) * self.kg, p.GetCustomDataByKey("x3d:mass_source") or "MassAPI"
            c = ma.GetCenterOfMassAttr().Get()
            if c is not None and all(math.isfinite(x) for x in c):
                b.com = self.turn @ (rest @ np.array(c, float)) * self.m
            d, q = ma.GetDiagonalInertiaAttr().Get(), ma.GetPrincipalAxesAttr().Get()
            if d is not None and min(d) > 0:
                r = quat_mat([q.GetReal(), *q.GetImaginary()]) if q is not None and q.GetLength() > 0 else np.eye(3)
                b.inertia = self.turn @ (r @ np.diag(np.array(d, float)) @ r.T) @ self.turn.T * self.kg * self.m ** 2
        return b

    def _collider(self, p, b):
        owner = next(q for q, x in self.of.items() if x is b)
        m = np.linalg.inv(split_rigid(self._world(self.st.GetPrimAtPath(owner)))[0]) @ self._world(p)
        rigid, rest = split_rigid(m)
        k = np.linalg.norm(rest, axis=0)
        plain = np.allclose(rest, np.diag(np.diag(rest)), atol=1e-9 * max(1, k.max()))
        kind, get = p.GetTypeName(), lambda n: float(p.GetAttribute(n).Get())
        c = None
        ax = p.GetAttribute("axis").Get() if p.HasAttribute("axis") else "Z"
        to = {"X": np.array([[0, 0, 1.0], [1, 0, 0], [0, 1, 0]]), "Y": np.array([[0, 1.0, 0], [0, 0, 1], [1, 0, 0]]), "Z": np.eye(3)}[ax or "Z"]
        i = "XYZ".index(ax or "Z")
        r = [k[j] for j in range(3) if j != i]
        if self.turn[2, 2] == 0:                                          # our frame is turned against this file's: undo that on the axis
            to = to if kind in ("Cube", "Sphere") else self._axis(i)
        if kind == "Cube" and plain:
            size = np.abs(self.turn @ (k * get("size")))
            c = Collider("box", tuple(size * self.m), self._pose(rigid))
        elif kind == "Sphere" and np.ptp(k) < 1e-6 * k.max():
            c = Collider("sphere", (get("radius") * k[0] * self.m,), self._pose(rigid))
        elif kind in ("Cylinder", "Cone", "Capsule") and plain and abs(r[0] - r[1]) < 1e-6 * k.max():
            c = Collider(kind.lower(), (get("radius") * r[0] * self.m, get("height") * k[i] * self.m), self._pose(rigid) @ rot4(to))
        else:
            mesh = self._mesh(p)
            if mesh is None:
                return
            mesh = meshes.moved(meshes.moved(mesh, rest), self.turn * self.m)
            hull = p.HasAPI(UsdPhysics.MeshCollisionAPI) and UsdPhysics.MeshCollisionAPI(p).GetApproximationAttr().Get() in ("convexHull", "convexDecomposition")
            c = Collider("hull" if hull or not p.IsA(UsdGeom.Mesh) else "mesh", (), self._pose(rigid), mesh.points, mesh.tris)
        c.name, c.metadata = self.name(p), self._metadata(p)
        c.enabled = UsdPhysics.CollisionAPI(p).GetCollisionEnabledAttr().Get() is not False
        M = UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial("physics")[0]
        if M and M.GetPrim().HasAPI(UsdPhysics.MaterialAPI):
            a = UsdPhysics.MaterialAPI(M.GetPrim())
            s = Surface(self.name(M.GetPrim()), *(float(x.Get() or 0) for x in (a.GetStaticFrictionAttr(), a.GetDynamicFrictionAttr(), a.GetRestitutionAttr())))
            c.surface = self.surfs.setdefault(str(M.GetPath()), s)
        b.colliders.append(c)

    def _axis(self, i):
        """A +Y-up file: the rotation that takes +Z to where its axis i went."""
        z = self.turn[:, i]
        x = np.eye(3)[(int(np.argmax(np.abs(z))) + 1) % 3]
        return np.stack([x, np.cross(z, x), z], 1)

    def _joints(self):
        kinds = {"PhysicsFixedJoint": "fixed", "PhysicsSphericalJoint": "ball", "PhysicsRevoluteJoint": "hinge", "PhysicsPrismaticJoint": "slider"}
        base = split_rigid(self._world(self.root))[0]
        for p in self.st.Traverse():
            if not p.IsA(UsdPhysics.Joint):
                continue
            j = UsdPhysics.Joint(p)
            kind = kinds.get(p.GetTypeName())
            if kind is None:
                locked = {d for d in ("transX", "transY", "transZ", "rotX", "rotY", "rotZ") if p.HasAPI(UsdPhysics.LimitAPI, d)
                          and (UsdPhysics.LimitAPI(p, d).GetLowAttr().Get() or 0) > (UsdPhysics.LimitAPI(p, d).GetHighAttr().Get() or 0)}
                kind = "universal" if locked == {"transX", "transY", "transZ", "rotZ"} else None
                if kind is None:
                    self.a.lose("joints with free combinations of directions", p.GetName())
                    continue
            who, frames = [], []
            for rel, pos, rot in ((j.GetBody0Rel(), j.GetLocalPos0Attr(), j.GetLocalRot0Attr()), (j.GetBody1Rel(), j.GetLocalPos1Attr(), j.GetLocalRot1Attr())):
                t = rel.GetTargets()
                q = self.st.GetPrimAtPath(t[0]) if t else None
                owner = q
                while owner and owner.GetPath() not in self.of and not owner.IsPseudoRoot():
                    owner = owner.GetParent()
                b = self.of.get(owner.GetPath()) if owner else None
                who.append(b.name if b else None)
                x, r = pos.Get() or (0, 0, 0), rot.Get()
                w = self._world(q) if q else np.eye(4)
                s = split_rigid(w)
                at = w @ np.array([*map(float, x), 1.0])
                frames.append(inv_rigid(base) @ rot4(s[0][:3, :3] @ (quat_mat([r.GetReal(), *r.GetImaginary()]) if r else np.eye(3)), at[:3]))
            axis = p.GetAttribute("physics:axis").Get() if p.HasAttribute("physics:axis") else "X"
            to_x = {"X": np.eye(3), "Y": np.array([[0, 0, 1.0], [1, 0, 0], [0, 1, 0]]), "Z": np.array([[0, 1.0, 0], [0, 0, 1], [1, 0, 0]])}[axis or "X"]
            f = frames[0] if who[0] or not who[1] else frames[1]
            f = rot4(self.turn @ f[:3, :3] @ to_x, self.turn @ f[:3, 3] * self.m)
            J = Joint(self.name(p), kind, who[0], who[1], f)
            if kind in ("hinge", "slider"):
                per = math.pi / 180 if kind == "hinge" else self.m
                lo, hi = p.GetAttribute("physics:lowerLimit").Get(), p.GetAttribute("physics:upperLimit").Get()
                if lo is not None and hi is not None and math.isfinite(lo) and math.isfinite(hi):
                    J.lower, J.upper = lo * per, hi * per
                d = UsdPhysics.DriveAPI(p, "angular" if kind == "hinge" else "linear")
                if p.HasAPI(UsdPhysics.DriveAPI, "angular" if kind == "hinge" else "linear"):
                    get = lambda x: x.Get()  # noqa: E731
                    out = {"stiffness": (get(d.GetStiffnessAttr()) or 0) * (self.kg * self.m ** 2 * 180 / math.pi if kind == "hinge" else self.kg),
                           "damping": (get(d.GetDampingAttr()) or 0) * (self.kg * self.m ** 2 * 180 / math.pi if kind == "hinge" else self.kg)}
                    mf = get(d.GetMaxForceAttr())
                    if mf is not None and math.isfinite(mf):
                        out["max_force"] = mf * self.kg * (self.m ** 2 if kind == "hinge" else self.m)
                    for k, x in (("target_position", d.GetTargetPositionAttr()), ("target_velocity", d.GetTargetVelocityAttr())):
                        if get(x) is not None and x.HasAuthoredValue():
                            out[k] = get(x) * per
                    J.drive = {k: float(v) for k, v in out.items()}
            elif kind == "universal" and p.HasAPI(UsdPhysics.LimitAPI, "rotX"):
                L = UsdPhysics.LimitAPI(p, "rotX")
                J.lower, J.upper = math.radians(L.GetLowAttr().Get()), math.radians(L.GetHighAttr().Get())
            self.a.joints.append(J)

    def _views(self):
        base = split_rigid(self._world(self.root))[0]
        for p in self._prims():
            if p.IsA(UsdGeom.Camera):
                c = UsdGeom.Camera(p)
                m = inv_rigid(base) @ split_rigid(self._world(p))[0]
                f, h, v = c.GetFocalLengthAttr().Get(), c.GetHorizontalApertureAttr().Get(), c.GetVerticalApertureAttr().Get()
                self.a.views.append(View(self.name(p), rot4(self.turn @ m[:3, :3], self.turn @ m[:3, 3] * self.m), 2 * math.atan(min(h, v) / (2 * f)) if f else .785))


def _some(m, pick):
    t = m.tris[pick]
    used, new = np.unique(t, return_inverse=True)
    return Mesh(m.points[used], new.reshape(-1, 3), m.normals[pick], None if m.uvs is None else m.uvs[pick], None if m.colors is None else m.colors[pick], m.solid)


__all__ = ["read_usd"]
