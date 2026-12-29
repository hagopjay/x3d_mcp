"""Asset to a SimReady USD folder.

    <out>/<name>/<name>.usd                      the asset: one default prim, +Z up, metres, kilograms
    <out>/<name>/textures/                       its pictures
    <out>/<name>/.thumbs/256x256/<name>.usd.png  its thumbnail
    <out>/<name>/runnables/physics/*.usda        what PhysX, Newton and MuJoCo want beyond UsdPhysics, each behind a variant
    <out>/<name>-stage.usda                      optional: a floor, a light, gravity and the asset above it, ready to play

Colliders are their own prims beside the visible meshes. The folder is built next to its place and moved in whole; a
folder that this writer did not make is never replaced."""
from __future__ import annotations

import datetime
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path

import numpy as np
from pxr import Gf, Kind, Sdf, Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade, Vt

from x3d_mcp.usd import meshes, picture
from x3d_mcp.usd.frames import inv_rigid, mat_quat, principal
from x3d_mcp.usd.model import Asset

T = Sdf.ValueTypeNames
WRITER = "x3d_mcp.usd"
ENGINES = ("PhysX", "Newton", "MuJoCo")
FPS = 60.0
REQUIRED = ("author", "asset_license", "category", "qcode")
# words that settle what lidar and radar see: token of omni:simready:nonvisual:base, and the word people label it with
SENSED = (("carbon|cfrp|epoxy", "carbon_fiber", "carbon fiber"), ("fib(re|er)glass|gfrp", "fiberglass", "fiberglass"), ("alumin|alsi|[267]0\\d\\d-?t\\d", "aluminum", "aluminum"),
          ("copper|brass", "brass", "brass"), ("bronze", "bronze", "bronze"), ("silver", "silver", "silver"), ("cast.?iron|\\biron\\b", "iron", "iron"),
          ("steel|chrome|42crmo|22mnb|metal", "steel", "steel"), ("rubber|tyre|tire", "rubber", "rubber"), ("glass|glazing|window|visor", "clear_glass", "glass"),
          ("mirror", "mirror", "mirror"), ("leather", "leather", "leather"), ("cloth|fabric|textile|cotton|wool|shirt|suit", "fabric", "fabric"),
          ("skin|flesh", "skin", "skin"), ("hair|fur", "fur_hair", "hair"), ("concrete|cement|screed", "concrete", "concrete"), ("brick", "brick", "brick"),
          ("marble", "marble", "marble"), ("stone|granite|rock", "stone", "stone"), ("asphalt|tarmac", "asphalt", "asphalt"), ("cardboard", "cardboard", "cardboard"),
          ("paper", "paper", "paper"), ("wood|oak|pine|timber|plywood", "wood", "wood"), ("grass|lawn", "leaf_grass", "grass"), ("gravel", "gravel", "gravel"),
          ("dirt|soil|earth", "dirt", "soil"), ("water", "water", "water"), ("snow", "snow", "snow"), ("\\bice\\b", "ice", "ice"), ("nylon", "nylon", "nylon"),
          ("pvc|vinyl", "pvc", "pvc"), ("plexi|acryl|polycarb", "plexiglass", "acrylic"), ("plast|polym|\\babs\\b|\\bpla\\b|petg", "plastic", "plastic"))


class NotOurs(Exception):
    """The target folder holds something this writer did not make."""


def ident(name, fallback="node") -> str:
    s = re.sub(r"\W", "_", name or "", flags=re.A).strip("_") or fallback
    return s if not s[0].isdigit() else "_" + s


class _Names:
    """Valid prim names, unique under each parent."""

    def __init__(self):
        self.used = {}

    def __call__(self, parent, name, fallback="node"):
        used = self.used.setdefault(parent, {})
        base = ident(name, fallback)
        n, k = base, used.get(base, 0)
        while n in used:
            k += 1
            n = f"{base}_{k + 1}"
        used[base] = k
        used.setdefault(n, 0)
        return f"{parent}/{n}"


def write_usd(asset: Asset, out_dir, *, name="", runtimes=True, stage=False, thumbnail=True, overwrite=False, grasp="auto", views=True,
              now=None) -> dict:
    """Write the folder and return what was written: {"usd", "folder", "files", "missing_facts", "notes", ...}."""
    out = Path(out_dir).expanduser().resolve()
    name = (ident(name) if name else re.sub(r"_+", "_", ident(asset.name, "asset"))[:60]).strip("_").lower() or "asset"
    out.mkdir(parents=True, exist_ok=True)
    home = out / name
    if home.exists() and not _ours(home, name):
        raise NotOurs(f"{home} exists and was not written by this tool; nothing was changed. Choose another out_dir or name.")
    if home.exists() and not overwrite:
        raise FileExistsError(f"{home} exists; pass overwrite=true to replace it")
    tmp = Path(tempfile.mkdtemp(prefix=f".{name}-", dir=out))
    try:
        w = _Writer(asset, tmp, name, runtimes, thumbnail, grasp, views, now)
        report = w.run()
        old = None
        if home.exists():
            old = Path(tempfile.mkdtemp(prefix=f".{name}-old-", dir=out))
            os.replace(home, old / name)
        try:
            os.replace(tmp, home)
        except OSError:
            if old:
                os.replace(old / name, home)
            raise
        if old:
            shutil.rmtree(old, ignore_errors=True)
        os.chmod(home, 0o755)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if stage:
        p = out / f"{name}-stage.usda"
        if p.exists() and WRITER not in p.read_text(errors="replace")[:4000]:
            raise NotOurs(f"{p} exists and was not written by this tool")
        _stage(asset, p, name, report["bounds"], runtimes and "PhysX" in report["runtimes"])
        report["stage"] = str(p)
    report.update(folder=str(home), usd=str(home / f"{name}.usd"),
                  files=sorted(str(f.relative_to(home)) for f in home.rglob("*") if f.is_file()),
                  bytes=sum(f.stat().st_size for f in home.rglob("*") if f.is_file()))
    return report


def _ours(home: Path, name) -> bool:
    if not home.is_dir() or home.is_symlink():
        return False
    if not any(home.iterdir()):
        return True
    layer = Sdf.Layer.FindOrOpen(str(home / f"{name}.usd")) if (home / f"{name}.usd").is_file() else None
    try:
        return bool(layer) and (layer.customLayerData.get("x3d") or {}).get("writer") == WRITER
    finally:
        if layer:                                                         # USD keeps layers by path: the next writer must not meet this one
            layer.Clear()
        del layer


def _v3(a):
    return Gf.Vec3f(*(float(x) for x in a))


def _q(q, kind=Gf.Quatf):
    return kind(float(q[0]), *(float(x) for x in q[1:]))


class _Writer:
    def __init__(self, asset, folder, name, runtimes, thumbnail, grasp, views, now):
        self.a, self.dir, self.name = asset, folder, name
        self.opts = (runtimes, thumbnail, grasp, views)
        self.now = now
        self.names, self.looks, self.surfs, self.files = _Names(), {}, {}, {}
        self.body_paths, self.colliders, self.notes, self.drawn = {}, [], [], {}
        self.stats = dict(meshes=0, triangles=0, repaired={})

    # ------------------------------------------------------------------------------------------- the file
    def run(self) -> dict:
        a = self.a
        runtimes, thumbnail, grasp, views = self.opts
        path = self.dir / f"{self.name}.usd"
        layer = Sdf.Layer.CreateNew(str(path), {"format": "usdc"})
        st = self.st = Usd.Stage.Open(layer)
        UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(st, 1.0)
        UsdPhysics.SetStageKilogramsPerUnit(st, 1.0)
        self.root = "/" + ident(a.name if ident(a.name).lower() == self.name else self.name, "Asset")
        root = UsdGeom.Xform.Define(st, self.root)
        self.rp = rp = root.GetPrim()
        st.SetDefaultPrim(rp)
        self.names.used["/"] = {self.root[1:]: 0}
        self.has_joints = bool(a.joints)
        for s in ("Materials", "PhysicsMaterials", "Joints", "Scenery", "Views"):
            self.names.used.setdefault(self.root, {})[s] = 0
        any_anim = False
        for b, tree, _ in a.trees():
            if b is None:
                if not (tree.parts or tree.children):
                    continue
                p = f"{self.root}/Scenery"
                UsdGeom.Xform.Define(st, p)
            else:
                p = self.names(self.root, b.name, "Body")
                x = UsdGeom.Xform.Define(st, p)
                self._place(x, b.pose)
                self.body_paths[b.name] = p
                self._remember(x.GetPrim(), b.name, p, b.metadata + tree.metadata)
                self._label(x.GetPrim(), {**tree.labels, **b.labels})
            any_anim |= self._tree(tree, p, True)
            if b is not None:
                self._body(b, p)
        if any_anim:
            st.SetTimeCodesPerSecond(FPS)
            st.SetFramesPerSecond(FPS)
            st.SetStartTimeCode(0)
            st.SetEndTimeCode(round(max(float(n.anim[0].max()) for _, r, _ in a.trees() for n, _ in r.walk() if n.anim) * FPS, 6))
        self._joints()
        if views:
            for v in a.views:
                c = UsdGeom.Camera.Define(st, self.names(f"{self.root}/Views", v.name, "View"))
                self._place(c, v.pose)
                fov = min(max(v.fov, .01), 3.0)
                c.CreateFocalLengthAttr(float(20.955 / (2 * math.tan(fov / 2))))
                c.CreateHorizontalApertureAttr(20.955)
                c.CreateVerticalApertureAttr(20.955)
                c.CreateClippingRangeAttr(Gf.Vec2f(max(1e-4, v.near or .01), v.far or 1e6))
                self._remember(c.GetPrim(), v.name, str(c.GetPath()), [])
            if a.views:
                UsdGeom.Scope.Define(st, f"{self.root}/Views")
        elif a.views:
            a.lose("viewpoints, left out as asked")
        if a.lights:
            a.lose("lights (an asset brings none of its own; the stage it is placed in has them)", ", ".join(x.name for x in a.lights[:3]))
        lo, hi = a.bounds()
        self.bounds = (lo, hi)
        if grasp is True or (grasp == "auto" and len([b for b in a.bodies if b.kind != "static"]) == 1):
            self._grasp(grasp is True)
        self._root_facts(lo, hi)
        if thumbnail:
            self._thumb()
        done = self._engines() if runtimes else []
        st.GetRootLayer().Save()
        missing = [k for k in REQUIRED if not a.facts.get(k)]
        rep = {"name": self.name, "default_prim": self.root, "bounds": [[round(float(x), 6) for x in lo], [round(float(x), 6) for x in hi]],
               "bodies": len(a.bodies), "moving_bodies": sum(b.kind != "static" for b in a.bodies), "joints": len(a.joints),
               "colliders": len(self.colliders), "mass_kg": self.md["mass"], **self.stats,
               "materials": len(self.looks), "textures": len(self.files), "runtimes": done, "missing_facts": missing, "notes": self.notes}
        del self.st, self.rp, st, layer
        return rep

    def _place(self, x, pose):
        x = UsdGeom.Xformable(x)
        x.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*(float(v) for v in pose[:3, 3] + 0.0)))
        x.AddOrientOp(UsdGeom.XformOp.PrecisionFloat).Set(_q(mat_quat(pose[:3, :3])))
        return x

    def _remember(self, prim, name, path, metadata):
        """The X3D name when USD could not keep it, the metadata whole, and its plain values as attributes to look at."""
        keep = {}
        if name and name != path.rsplit("/", 1)[1]:
            keep["DEF"] = name
        if metadata:
            keep["metadata"] = json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
            for r in _flat(metadata):
                self._shown(prim, r)
        if keep:
            prim.SetCustomDataByKey("x3d", keep)

    def _shown(self, prim, row):
        v, kind = row["value"], row["type"]
        n = "x3d:" + ":".join(ident(p, "value") for p in row["path"])[:120]
        if not v or prim.HasAttribute(n):
            return
        one = len(v) == 1
        t = {"String": (T.String, T.StringArray), "Boolean": (T.Bool, T.BoolArray), "Integer": (T.Int64, T.Int64Array)}.get(kind, (T.Double, T.DoubleArray))
        try:
            prim.CreateAttribute(n, t[0] if one else t[1], True, Sdf.VariabilityUniform).Set(v[0] if one else v)
        except (TypeError, ValueError, OverflowError):
            pass                                                          # still whole in customData

    def _label(self, prim, labels):
        from pxr import UsdSemantics
        for tax, values in labels.items():
            t = ident(tax, "class")
            api = UsdSemantics.LabelsAPI(prim, t) if prim.HasAPI(UsdSemantics.LabelsAPI, t) else UsdSemantics.LabelsAPI.Apply(prim, t)
            api.CreateLabelsAttr().Set(Vt.TokenArray([str(v) for v in values]))

    # ---------------------------------------------------------------------------------------- what is seen
    def _tree(self, node, path, top=False) -> bool:
        anim = False
        if not top:
            x = UsdGeom.Xform.Define(self.st, path)
            if node.anim:
                anim = True
                x = UsdGeom.Xformable(x)
                t, o = x.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble), x.AddOrientOp(UsdGeom.XformOp.PrecisionFloat)
                times, pos, quat = node.anim
                still = np.ptp(pos, 0).max() < 1e-9
                t.Set(Gf.Vec3d(*map(float, node.pose[:3, 3])))
                o.Set(_q(mat_quat(node.pose[:3, :3])))
                for k, s in enumerate(times):
                    if not still:
                        t.Set(Gf.Vec3d(*map(float, pos[k])), round(float(s) * FPS, 6))
                    o.Set(_q(quat[k]), round(float(s) * FPS, 6))
            else:
                self._place(x, node.pose)
            self._remember(x.GetPrim(), node.name, path, node.metadata)
            self._label(x.GetPrim(), node.labels)
        for p in node.parts:
            self._mesh(p, self.names(path, p.name, "mesh"))
        for c in node.children:
            anim |= self._tree(c, self.names(path, c.name))
        return anim

    def _mesh(self, part, path):
        m, rep = meshes.clean(part.mesh)
        for k, v in rep.items():
            self.stats["repaired"][k] = self.stats["repaired"].get(k, 0) + v
        if not len(m.tris):
            return
        g = UsdGeom.Mesh.Define(self.st, path)
        pts = m.points.astype(np.float32)
        g.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(pts))
        g.CreateFaceVertexCountsAttr(Vt.IntArray(len(m.tris), 3))
        g.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(m.tris.astype(np.int32).ravel()))
        g.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        g.CreateExtentAttr([_v3(pts.min(0)), _v3(pts.max(0))])
        if not m.solid:
            g.CreateDoubleSidedAttr(True)
        n, how = self._least(m.normals, m.tris, len(pts))
        g.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(n))
        g.SetNormalsInterpolation(how)
        pv = UsdGeom.PrimvarsAPI(g)
        mat = part.material
        textured = mat is not None and mat.textures
        if m.uvs is not None and textured:
            v, idx = np.unique(m.uvs.reshape(-1, 2).astype(np.float32), axis=0, return_inverse=True)
            p = pv.CreatePrimvar("st", T.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
            p.Set(Vt.Vec2fArray.FromNumpy(v))
            p.SetIndices(Vt.IntArray.FromNumpy(idx.reshape(-1).astype(np.int32)))
        if m.colors is not None:
            v, idx = np.unique(m.colors.reshape(-1, 3).astype(np.float32), axis=0, return_inverse=True)
            p = pv.CreatePrimvar("displayColor", T.Color3fArray, UsdGeom.Tokens.faceVarying)
            p.Set(Vt.Vec3fArray.FromNumpy(v))
            p.SetIndices(Vt.IntArray.FromNumpy(idx.reshape(-1).astype(np.int32)))
        else:
            c = mat.color if mat else (.8, .8, .8)
            if mat and max(mat.emissive) > max(c):
                c = mat.emissive
            pv.CreatePrimvar("displayColor", T.Color3fArray, UsdGeom.Tokens.constant).Set([_v3(np.clip(c, 0, 1))])
        if mat is not None and mat.opacity < 1:
            pv.CreatePrimvar("displayOpacity", T.FloatArray, UsdGeom.Tokens.constant).Set([float(mat.opacity)])
        if mat is not None:
            UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(self._look(mat, m.colors is not None))
        self._remember(g.GetPrim(), part.name, path, part.metadata)
        self._label(g.GetPrim(), part.labels)
        self.drawn.setdefault(id(part.mesh.points), []).append(path)
        self.stats["meshes"] += 1
        self.stats["triangles"] += len(m.tris)

    @staticmethod
    def _least(normals, tris, n):
        """The smallest form that keeps every corner's normal: one per point, one per face, else one per corner."""
        c = normals.reshape(-1, 3).astype(np.float32)
        per = np.zeros((n, 3), np.float32)
        per[tris.ravel()] = c
        if np.abs(per[tris.ravel()] - c).max() < 2e-4:
            return Vt.Vec3fArray.FromNumpy(per), UsdGeom.Tokens.vertex
        f = normals[:, 0].astype(np.float32)
        if np.abs(normals - normals[:, :1]).max() < 2e-4:
            return Vt.Vec3fArray.FromNumpy(f), UsdGeom.Tokens.uniform
        return Vt.Vec3fArray.FromNumpy(c), UsdGeom.Tokens.faceVarying

    # ------------------------------------------------------------------------------------------ materials
    def _file(self, tex):
        if id(tex) not in self.files:
            d = self.dir / "textures"
            d.mkdir(exist_ok=True)
            stem = ident(tex.name, "texture")[:60]
            taken = {f for f in self.files.values()}
            data = tex.read()
            for f in taken:
                if (d / f).read_bytes() == data:
                    self.files[id(tex)] = f
                    return f
            f, k = stem + tex.ext, 1
            while f.lower() in {x.lower() for x in taken}:
                k += 1
                f = f"{stem}_{k}{tex.ext}"
            (d / f).write_bytes(data)
            self.files[id(tex)] = f
        return self.files[id(tex)]

    def _look(self, m, vertex_colors=False):
        key = (id(m), vertex_colors)
        if key in self.looks:
            return self.looks[key]
        st = self.st
        scope = f"{self.root}/Materials"
        if not self.looks:
            UsdGeom.Scope.Define(st, scope)
        path = self.names(scope, m.name, "Material")
        M = UsdShade.Material.Define(st, path)
        self._remember(M.GetPrim(), m.name, path, [])
        self._preview(M, path, m, vertex_colors)
        self._open_pbr(M, path, m, vertex_colors)
        nv, word = m.nonvisual, None
        if nv is None:
            text = " ".join([re.sub(r"[_\-.]+", " ", m.name), *m.labels.get("material", [])])
            hit = next(((b, w) for r, b, w in SENSED if re.search(r, text, re.I)), None)
            if hit is None:
                hit = ("clear_glass", "glass") if m.opacity < .7 else ("steel", "metal") if m.metallic >= .5 else ("plastic", "plastic")
                self.a.assume("what lidar and radar see, guessed from the look (metal as steel, clear as glass, the rest as plastic)", m.name)
            else:
                self.a.assume("what lidar and radar see, taken from the material's name or label", m.name)
            shine = "none"
            nv, word = (hit[0], shine, ("visually_transparent",) if m.opacity < .7 else ("emissive",) if max(m.emissive) > .05 else ("none",)), hit[1]
        p = M.GetPrim()
        p.CreateAttribute("omni:simready:nonvisual:base", T.Token).Set(nv[0])
        p.CreateAttribute("omni:simready:nonvisual:coating", T.Token).Set(nv[1])
        p.CreateAttribute("omni:simready:nonvisual:attributes", T.TokenArray).Set(Vt.TokenArray(list(nv[2])))
        labels = dict(m.labels)
        labels.setdefault("material", [word or nv[0].replace("_", " ")])
        self._label(p, labels)
        self.looks[key] = M
        return M

    def _shader(self, path, kind, **inputs):
        s = UsdShade.Shader.Define(self.st, path)
        s.CreateIdAttr(kind)
        for k, (t, v) in inputs.items():
            i = s.CreateInput(k, t)
            if isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], UsdShade.Shader):
                i.ConnectToSource(v[0].ConnectableAPI(), v[1])
            else:
                i.Set(v)
        return s

    @staticmethod
    def _alpha(tex) -> bool:
        d = tex.read()[:26]
        return d[:4] == b"\x89PNG" and len(d) > 25 and d[25] in (4, 6)

    def _preview(self, M, path, m, vertex_colors):
        S = self._shader(path + "/PreviewSurface", "UsdPreviewSurface")
        M.CreateSurfaceOutput().ConnectToSource(S.ConnectableAPI(), "surface")
        S.CreateOutput("surface", T.Token)
        put = lambda k, t, v: S.CreateInput(k, t).Set(v)  # noqa: E731
        put("roughness", T.Float, float(m.roughness))
        put("metallic", T.Float, float(m.metallic))
        put("opacity", T.Float, float(m.opacity))
        if m.alpha_cutoff:
            put("opacityThreshold", T.Float, float(m.alpha_cutoff))
        c = S.CreateInput("diffuseColor", T.Color3f)
        if vertex_colors:
            M.GetPrim().SetCustomDataByKey("x3d:color", _v3(m.color))
            r = self._shader(path + "/VertexColor", "UsdPrimvarReader_float3", varname=(T.String, "displayColor"))
            r.CreateOutput("result", T.Float3)
            c.ConnectToSource(r.ConnectableAPI(), "result")
        else:
            c.Set(_v3(m.color))
        if max(m.emissive) > 0:
            put("emissiveColor", T.Color3f, _v3(m.emissive))
        if not m.textures:
            return
        uv = self._shader(path + "/UV", "UsdPrimvarReader_float2", varname=(T.String, "st"))
        uv.CreateOutput("result", T.Float2)

        def image(slot, space, scale=None, bias=None, use=""):
            t = m.textures[slot]
            s = self._shader(f"{path}/{use or slot.title().replace('_', '')}Image", "UsdUVTexture", file=(T.Asset, Sdf.AssetPath("./textures/" + self._file(t))),
                             sourceColorSpace=(T.Token, space), st=(T.Float2, (uv, "result")), wrapS=(T.Token, t.wrap[0]), wrapT=(T.Token, t.wrap[1]))
            if scale is not None:
                s.CreateInput("scale", T.Float4).Set(Gf.Vec4f(*map(float, scale)))
            if bias is not None:
                s.CreateInput("bias", T.Float4).Set(Gf.Vec4f(*map(float, bias)))
            return s

        def link(name, t, s, out):
            s.CreateOutput(out, T.Float3 if out == "rgb" else T.Float)
            S.CreateInput(name, t).ConnectToSource(s.ConnectableAPI(), out)

        if "base" in m.textures and not vertex_colors:
            link("diffuseColor", T.Color3f, image("base", "sRGB", (*m.color, 1) if min(m.color) < 1 else None), "rgb")
            if self._alpha(m.textures["base"]):                           # alpha is not a colour: read again, as plain numbers
                link("opacity", T.Float, image("base", "raw", (1, 1, 1, m.opacity) if m.opacity < 1 else None, use="Opacity"), "a")
        if "normal" in m.textures:
            k = m.normal_scale
            link("normal", T.Normal3f, image("normal", "raw", (2 * k, 2 * k, 2, 1), (-k, -k, -1, 0)), "rgb")
        if "occlusion" in m.textures:
            k = m.occlusion_strength
            link("occlusion", T.Float, image("occlusion", "raw", *(((k, k, k, 1), (1 - k, 1 - k, 1 - k, 0)) if k != 1 else ())), "r")
        if "metallic_roughness" in m.textures:
            s = image("metallic_roughness", "raw", (1, m.roughness, m.metallic, 1) if min(m.roughness, m.metallic) < 1 else None)
            link("roughness", T.Float, s, "g")
            link("metallic", T.Float, s, "b")
        if "emissive" in m.textures:
            link("emissiveColor", T.Color3f, image("emissive", "sRGB", (*m.emissive, 1) if min(m.emissive) != 1 else None), "rgb")

    def _open_pbr(self, M, path, m, vertex_colors):
        """The same look as MaterialX OpenPBR, for renderers that read it."""
        base = path + "/OpenPBR"
        glow = max(m.emissive)
        S = self._shader(base, "ND_open_pbr_surface_surfaceshader", base_color=(T.Color3f, _v3(m.color)), base_metalness=(T.Float, float(m.metallic)),
                         specular_roughness=(T.Float, float(m.roughness)), geometry_opacity=(T.Float, float(m.opacity)))
        if glow > 0:
            S.CreateInput("emission_color", T.Color3f).Set(_v3(np.asarray(m.emissive) / max(1, glow)))
            S.CreateInput("emission_luminance", T.Float).Set(float(1000.0 * max(1, glow)))
        M.CreateSurfaceOutput("mtlx").ConnectToSource(S.ConnectableAPI(), "out")
        S.CreateOutput("out", T.Token)

        def node(n, kind, out, **inputs):
            s = self._shader(f"{path}/Mtlx{n}", kind, **inputs)
            s.CreateOutput("out", out)
            return s, "out"

        if vertex_colors:
            c = node("VertexColor", "ND_geompropvalue_color3", T.Color3f, geomprop=(T.String, "displayColor"))
            S.CreateInput("base_color", T.Color3f).ConnectToSource(c[0].ConnectableAPI(), "out")
        if not m.textures:
            return
        uv = node("UV", "ND_geompropvalue_vector2", T.Float2, geomprop=(T.String, "st"))
        modes = {"repeat": "periodic", "clamp": "clamp", "mirror": "mirror"}

        def image(slot, kind, t, colour=False):
            x = m.textures[slot]
            s = node(slot.title().replace("_", ""), f"ND_image_{kind}", t, file=(T.Asset, Sdf.AssetPath("./textures/" + self._file(x))), texcoord=(T.Float2, uv),
                     uaddressmode=(T.String, modes[x.wrap[0]]), vaddressmode=(T.String, modes[x.wrap[1]]))
            if colour:
                s[0].GetInput("file").GetAttr().SetColorSpace("srgb_texture")
            return s

        def link(name, t, s):
            S.CreateInput(name, t).ConnectToSource(s[0].ConnectableAPI(), s[1])

        if "base" in m.textures and not vertex_colors:
            s = image("base", "color3", T.Color3f, True)
            if min(m.color) < 1:
                s = node("BaseTint", "ND_multiply_color3", T.Color3f, in1=(T.Color3f, s), in2=(T.Color3f, _v3(m.color)))
            link("base_color", T.Color3f, s)
            if self._alpha(m.textures["base"]):
                t = m.textures["base"]
                s = node("Rgba", "ND_image_color4", T.Color4f, file=(T.Asset, Sdf.AssetPath("./textures/" + self._file(t))), texcoord=(T.Float2, uv),
                         uaddressmode=(T.String, modes[t.wrap[0]]), vaddressmode=(T.String, modes[t.wrap[1]]))
                link("geometry_opacity", T.Float, node("Alpha", "ND_extract_color4", T.Float, **{"in": (T.Color4f, s), "index": (T.Int, 3)}))
        if "metallic_roughness" in m.textures:
            s = image("metallic_roughness", "vector3", T.Float3)
            for ch, name, k in ((1, "specular_roughness", m.roughness), (2, "base_metalness", m.metallic)):
                x = node(name.title().replace("_", ""), "ND_extract_vector3", T.Float, **{"in": (T.Float3, s), "index": (T.Int, ch)})
                if k < 1:
                    x = node(name.title().replace("_", "") + "Factor", "ND_multiply_float", T.Float, in1=(T.Float, x), in2=(T.Float, float(k)))
                link(name, T.Float, x)
        if "normal" in m.textures:
            s = image("normal", "vector3", T.Float3)
            link("geometry_normal", T.Float3, node("NormalMap", "ND_normalmap_float", T.Float3, **{"in": (T.Float3, s), "scale": (T.Float, float(m.normal_scale))}))
        if "emissive" in m.textures:
            link("emission_color", T.Color3f, image("emissive", "color3", T.Color3f, True))

    # -------------------------------------------------------------------------------------------- physics
    def _body(self, b, path):
        p = self.st.GetPrimAtPath(path)
        if b.kind != "static":
            rb = UsdPhysics.RigidBodyAPI.Apply(p)
            if b.kind == "kinematic":
                rb.CreateKinematicEnabledAttr(True)
            if any(b.velocity):
                rb.CreateVelocityAttr(_v3(b.velocity))
            if any(b.spin):
                rb.CreateAngularVelocityAttr(_v3(np.degrees(b.spin)))
            ma = UsdPhysics.MassAPI.Apply(p)
            ma.CreateMassAttr(float(b.mass))
            ma.CreateCenterOfMassAttr(_v3(b.com))
            d, q = principal(b.inertia)
            ma.CreateDiagonalInertiaAttr(_v3(d))
            ma.CreatePrincipalAxesAttr(_q(q))
            p.SetCustomDataByKey("x3d:mass_source", b.mass_source)
        else:
            p.SetCustomDataByKey("x3d:static", True)
        for c in b.colliders:
            seen = self.drawn.get(id(c.points)) if c.kind == "mesh" and b.kind == "static" else None
            if seen:                                                     # the visible mesh is the collider: say so on it, not in a copy
                q = seen.pop(0)
                g = self.st.GetPrimAtPath(q)
                if not c.enabled:
                    UsdPhysics.CollisionAPI.Apply(g).CreateCollisionEnabledAttr(False)
                UsdPhysics.CollisionAPI.Apply(g)
                UsdPhysics.MeshCollisionAPI.Apply(g)
                UsdShade.MaterialBindingAPI.Apply(g).Bind(self._surface(c.surface), UsdShade.Tokens.weakerThanDescendants, "physics")
                self.colliders.append((q, "mesh"))
                continue
            self._collider(c, self.names(path, "collision_" + ident(re.sub(r"^collision_", "", c.name), "shape")))

    def _collider(self, c, path):
        st, s = self.st, c.size
        if c.kind == "box":
            g = UsdGeom.Cube.Define(st, path)
            g.CreateSizeAttr(1.0)
            g.CreateExtentAttr([(-.5, -.5, -.5), (.5, .5, .5)])
        elif c.kind == "sphere":
            g = UsdGeom.Sphere.Define(st, path)
            g.CreateRadiusAttr(float(s[0]))
            g.CreateExtentAttr([_v3([-s[0]] * 3), _v3([s[0]] * 3)])
        elif c.kind in ("cylinder", "capsule", "cone"):
            g = {"cylinder": UsdGeom.Cylinder, "capsule": UsdGeom.Capsule, "cone": UsdGeom.Cone}[c.kind].Define(st, path)
            g.CreateAxisAttr("Z")
            g.CreateRadiusAttr(float(s[0]))
            g.CreateHeightAttr(float(s[1]))
            h = s[1] / 2 + (s[0] if c.kind == "capsule" else 0)
            g.CreateExtentAttr([_v3((-s[0], -s[0], -h)), _v3((s[0], s[0], h))])
        else:
            m, _ = meshes.clean(meshes.Mesh(c.points, c.tris, np.zeros((len(c.tris), 3, 3))))
            if not len(m.tris):
                return
            g = UsdGeom.Mesh.Define(st, path)
            pts = m.points.astype(np.float32)
            g.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(pts))
            g.CreateFaceVertexCountsAttr(Vt.IntArray(len(m.tris), 3))
            g.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(m.tris.astype(np.int32).ravel()))
            g.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            g.CreateExtentAttr([_v3(pts.min(0)), _v3(pts.max(0))])
            n, how = self._least(meshes.corner_normals(m.points, m.tris), m.tris, len(pts))
            g.CreateNormalsAttr(n)
            g.SetNormalsInterpolation(how)
        x = self._place(g, c.pose)
        if c.kind == "box":
            x.AddScaleOp().Set(_v3(s))
        p = g.GetPrim()
        api = UsdPhysics.CollisionAPI.Apply(p)
        if not c.enabled:
            api.CreateCollisionEnabledAttr(False)
        if c.kind in ("hull", "mesh"):
            mc = UsdPhysics.MeshCollisionAPI.Apply(p)
            if c.kind == "hull":
                mc.CreateApproximationAttr(UsdPhysics.Tokens.convexHull)
        g.CreatePurposeAttr(UsdGeom.Tokens.guide)
        UsdShade.MaterialBindingAPI.Apply(p).Bind(self._surface(c.surface), UsdShade.Tokens.weakerThanDescendants, "physics")
        self._remember(p, "", path, c.metadata)
        self.colliders.append((path, c.kind))

    def _surface(self, s):
        key = (s.static_friction, s.dynamic_friction, s.restitution)
        if key not in self.surfs:
            scope = f"{self.root}/PhysicsMaterials"
            if not self.surfs:
                UsdGeom.Scope.Define(self.st, scope)
            M = UsdShade.Material.Define(self.st, self.names(scope, s.name, "Contact"))
            a = UsdPhysics.MaterialAPI.Apply(M.GetPrim())
            a.CreateStaticFrictionAttr(float(s.static_friction))
            a.CreateDynamicFrictionAttr(float(s.dynamic_friction))
            a.CreateRestitutionAttr(float(s.restitution))
            self.surfs[key] = M
        return self.surfs[key]

    def _joints(self):
        a, st = self.a, self.st
        if not a.joints:
            return
        scope = f"{self.root}/Joints"
        UsdGeom.Scope.Define(st, scope)
        poses = {b.name: b.pose for b in a.bodies}
        kinds = {b.name: b.kind for b in a.bodies}
        group = {}

        def find(x):
            while group.get(x, x) != x:
                x = group[x]
            return x

        loops = 0
        for j in a.joints:
            path = self.names(scope, j.name, "joint")
            J = {"fixed": UsdPhysics.FixedJoint, "ball": UsdPhysics.SphericalJoint, "hinge": UsdPhysics.RevoluteJoint,
                 "slider": UsdPhysics.PrismaticJoint, "universal": UsdPhysics.Joint}[j.kind].Define(st, path)
            for k, who in enumerate((j.a, j.b)):
                # no partner: the joint holds on to the asset itself, so that it moves along when the asset is placed
                pose = poses.get(who, np.eye(4))
                local = inv_rigid(pose) @ j.frame
                rel = (J.CreateBody0Rel, J.CreateBody1Rel)[k]()
                rel.SetTargets([self.body_paths.get(who, self.root)])
                (J.CreateLocalPos0Attr, J.CreateLocalPos1Attr)[k](_v3(local[:3, 3]))
                (J.CreateLocalRot0Attr, J.CreateLocalRot1Attr)[k](_q(mat_quat(local[:3, :3])))
            J.CreateCollisionEnabledAttr(False)
            if j.kind in ("hinge", "slider"):
                J.CreateAxisAttr("X")
                f = math.degrees if j.kind == "hinge" else float
                if j.lower is not None:
                    J.CreateLowerLimitAttr(f(j.lower))
                    J.CreateUpperLimitAttr(f(j.upper))
            elif j.kind == "universal":
                for dof in ("transX", "transY", "transZ", "rotZ"):         # low above high locks a direction
                    L = UsdPhysics.LimitAPI.Apply(J.GetPrim(), dof)
                    L.CreateLowAttr(1.0)
                    L.CreateHighAttr(-1.0)
                if j.lower is not None:
                    L = UsdPhysics.LimitAPI.Apply(J.GetPrim(), "rotX")
                    L.CreateLowAttr(math.degrees(j.lower))
                    L.CreateHighAttr(math.degrees(j.upper))
            if j.drive and j.kind in ("hinge", "slider"):
                turn = j.kind == "hinge"
                D = UsdPhysics.DriveAPI.Apply(J.GetPrim(), "angular" if turn else "linear")
                D.CreateTypeAttr("force")
                per = math.pi / 180 if turn else 1.0                      # USD measures turning drives in degrees
                d = j.drive
                D.CreateStiffnessAttr(d.get("stiffness", 0.0) * per)
                D.CreateDampingAttr(d.get("damping", 0.0) * per)
                if "max_force" in d:
                    D.CreateMaxForceAttr(d["max_force"])
                if "target_position" in d:
                    D.CreateTargetPositionAttr(d["target_position"] / per)
                if "target_velocity" in d:
                    D.CreateTargetVelocityAttr(d["target_velocity"] / per)
            self._remember(J.GetPrim(), j.name, path, [])
            u, v = (find(x if kinds.get(x, "static") != "static" else "\0world") for x in (j.a, j.b))
            if u == v:
                J.CreateExcludeFromArticulationAttr(True)
                loops += 1
            else:
                group[u] = v
        UsdPhysics.ArticulationRootAPI.Apply(self.rp)
        if loops:
            self.notes.append(f"{loops} joint(s) close a loop and are left out of the articulation (solved as constraints)")

    def _grasp(self, forced):
        """A line across the narrowest side through the centre of mass, where two fingers would close (SimReady GSP.001)."""
        b = next((b for b in self.a.bodies if b.kind != "static"), None)
        if b is None:
            return
        pts = [p.mesh.points @ m[:3, :3].T + m[:3, 3] for n, m in b.root.walk() for p in n.parts]
        if not pts:
            return
        q = np.concatenate(pts)
        c = b.com
        lo, hi = q.min(0), q.max(0)
        ax = int(np.argmin((hi - lo)[:2])) if min((hi - lo)[:2]) <= 0.10 else int(np.argmin(hi - lo))
        if (hi - lo)[ax] > 0.10 and not forced:
            return
        near = q[np.linalg.norm(np.delete(q - c, ax, 1), axis=1) < .25 * float(np.linalg.norm(hi - lo))]
        near = near if len(near) else q
        ends = np.tile(c, (2, 1)).astype(float)
        ends[0, ax], ends[1, ax] = near[:, ax].min(), near[:, ax].max()
        g = UsdGeom.BasisCurves.Define(self.st, f"{self.body_paths[b.name]}/grasp_identifier")
        g.CreateTypeAttr(UsdGeom.Tokens.linear)
        g.CreatePointsAttr([_v3(x) for x in ends])
        g.CreateCurveVertexCountsAttr([2])
        g.CreateWidthsAttr([0.002])
        g.SetWidthsInterpolation(UsdGeom.Tokens.constant)
        g.CreateExtentAttr(UsdGeom.Boundable.ComputeExtentFromPlugins(g, Usd.TimeCode.Default()))
        g.CreatePurposeAttr(UsdGeom.Tokens.guide)
        self.a.assume("a grasp line across the narrowest side, through the centre of mass")

    # ---------------------------------------------------------------------------------- facts on the root
    def _root_facts(self, lo, hi):
        a, rp = self.a, self.rp
        Usd.ModelAPI(rp).SetKind(Kind.Tokens.component)
        Usd.ModelAPI(rp).SetAssetName(self.name)
        labels = {k: list(v) for k, v in a.labels.items()}
        q = a.facts.get("qcode", "")
        if re.fullmatch(r"Q\d+", q):
            labels.setdefault("wikidata_qcode", [q])
        if a.facts.get("category"):
            labels.setdefault("class", [a.facts["category"]])
        self._label(rp, labels)
        if a.forward:
            rp.CreateAttribute("simready:assetFrame:forwardDirection", T.Vector3f, True, Sdf.VariabilityUniform).Set(_v3(a.forward))
        extents = UsdGeom.ModelAPI.Apply(rp)
        box = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy, UsdGeom.Tokens.guide]).ComputeUntransformedBound(rp).ComputeAlignedRange()
        if not box.IsEmpty():
            extents.SetExtentsHint([Gf.Vec3f(box.GetMin()), Gf.Vec3f(box.GetMax())])
        f, size = a.facts, hi - lo
        moving = [b for b in a.bodies if b.kind != "static"]
        when = self.now or datetime.datetime.fromtimestamp(int(os.environ.get("SOURCE_DATE_EPOCH", 0)) or datetime.datetime.now().timestamp(), datetime.timezone.utc)
        md = {"asset_name": f.get("asset_name") or a.title or self.name, "asset_type": f.get("asset_type") or ("articulated" if a.joints else "prop"),
              "author": f.get("author"), "asset_license": f.get("asset_license"), "category": f.get("category"), "qcode": q or None,
              "description": f.get("description"), "source_file": a.source or f"{self.name}.x3d", "usd_date_generated": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
              "rigid_body_count": len(moving), "asset_extents": _v3(size), "mass": float(sum(b.mass or 0 for b in moving or a.bodies))}
        self.md = {k: v for k, v in md.items() if v is not None and v != ""}
        self._layer_data({})
        doc = a.title or self.name
        self.st.GetRootLayer().documentation = f"{doc}\nWritten from X3D by {WRITER}."

    def _layer_data(self, variants):
        a = self.a
        x3d = {"writer": WRITER, "head": json.dumps(a.head, ensure_ascii=False), "title": a.title or "", "lost": json.dumps(a.lost, ensure_ascii=False),
               "assumed": json.dumps(a.assumed, ensure_ascii=False), "gravity": json.dumps([round(float(g), 9) for g in a.gravity])}
        md = dict(self.md)
        if variants:
            md["Variants"] = {"Physics": variants}
        self.st.GetRootLayer().customLayerData = {**self.md, "SimReady_Metadata": md, "x3d": x3d}

    def _thumb(self):
        d = self.dir / ".thumbs" / "256x256"
        d.mkdir(parents=True)
        t, data = self.a.thumbnail, None
        if t is not None:
            try:
                import io

                from PIL import Image
                with Image.open(io.BytesIO(t.read())) as im:
                    im = im.convert("RGBA")
                    im.thumbnail((256, 256))
                    page = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
                    page.paste(im, ((256 - im.width) // 2, (256 - im.height) // 2))
                    out = io.BytesIO()
                    page.save(out, "PNG")
                    data = out.getvalue()
            except Exception:  # noqa: BLE001 - no Pillow or an odd picture: draw one instead
                raw = t.read()
                data = raw if raw[:24][16:24] == b"\0\0\x01\0\0\0\x01\0" else None
        (d / f"{self.name}.usd.png").write_bytes(data or picture.draw(self.a))

    # ------------------------------------------------------------------------------- one switch per engine
    def _engines(self) -> list:
        moving = [b for b in self.a.bodies if b.kind != "static"]
        if not self.colliders and not moving:
            return []
        rough = [p for p, k in self.colliders if k == "mesh"]
        done, variants = [], {}
        (self.dir / "runnables" / "physics").mkdir(parents=True)
        for n in ENGINES:
            if n == "MuJoCo" and rough:
                self.notes.append(f"no MuJoCo switch: {len(rough)} collider(s) are exact triangle meshes, which MuJoCo would close to their convex hull; "
                                  "use collider=compound for one")
                continue
            layer = Sdf.Layer.CreateNew(str(self.dir / "runnables" / "physics" / f"{n.lower()}.usda"))
            s = Usd.Stage.Open(layer)
            UsdGeom.SetStageUpAxis(s, UsdGeom.Tokens.z)
            UsdGeom.SetStageMetersPerUnit(s, 1.0)
            UsdPhysics.SetStageKilogramsPerUnit(s, 1.0)
            s.SetDefaultPrim(s.OverridePrim(self.root))
            getattr(self, "_" + n.lower())(s, moving)
            layer.Save()
            v = self.rp.GetVariantSets().AddVariantSet(n)
            for o in ("Disabled", "Enabled"):
                v.AddVariant(o)
            v.SetVariantSelection("Enabled")
            with v.GetVariantEditContext():
                self.rp.GetPayloads().AddPayload(f"./runnables/physics/{n.lower()}.usda")
            v.SetVariantSelection("Disabled")
            done.append(n)
            variants[n] = {"prim": self.root, "variantSetName": n, "activateOption": "Enabled"}
        self._layer_data(variants)
        return done

    @staticmethod
    def _over(s, path, apis, **attrs):
        p = s.OverridePrim(path)
        ops = Sdf.TokenListOp()
        ops.prependedItems = apis
        p.SetMetadata("apiSchemas", ops)
        for k, (t, v, uniform) in attrs.items():
            p.CreateAttribute(k.replace("__", ":"), t, False, Sdf.VariabilityUniform if uniform else Sdf.VariabilityVarying).Set(v)

    def _reach(self):
        """Contact distance fit to the asset's size: PhysX's 2 cm default is a gap the size of a small part."""
        size = float((self.bounds[1] - self.bounds[0]).max())
        return float(min(0.02, max(0.0005, 0.01 * size)))

    def _physx(self, s, moving):
        r = self._reach()
        for b in moving:
            self._over(s, self.body_paths[b.name], ["PhysxRigidBodyAPI"], physxRigidBody__solverPositionIterationCount=(T.Int, 16, False),
                       physxRigidBody__enableCCD=(T.Bool, r < 0.002, False))
        for p, _ in self.colliders:
            self._over(s, p, ["PhysxCollisionAPI"], physxCollision__contactOffset=(T.Float, r, False), physxCollision__restOffset=(T.Float, 0.0, False))
        if self.has_joints:
            self._over(s, self.root, ["PhysxArticulationAPI"], physxArticulation__enabledSelfCollisions=(T.Bool, False, False),
                       physxArticulation__solverPositionIterationCount=(T.Int, 16, False))

    def _newton(self, s, moving):
        for p, k in self.colliders:
            self._over(s, p, ["NewtonCollisionAPI"] + (["NewtonMeshCollisionAPI"] if k in ("hull", "mesh") else []),
                       newton__contactMargin=(T.Float, 0.0, False), newton__contactGap=(T.Float, self._reach(), False))
        if self.has_joints:
            self._over(s, self.root, ["NewtonArticulationRootAPI"], newton__selfCollisionEnabled=(T.Bool, False, False))

    def _mujoco(self, s, moving):
        for p, k in self.colliders:
            self._over(s, p, ["MjcCollisionAPI"], mjc__group=(T.Int, 3, True), mjc__condim=(T.Int, 3, True))


def _flat(rows, path=()):
    for r in rows:
        here = (*path, r.get("name") or r.get("type", "value"))
        if r.get("type") == "Set":
            yield from _flat(r["value"], path if len(rows) == 1 and not path else here)
        else:
            yield {"path": here, "type": r.get("type", "String"), "value": r["value"]}


def _stage(asset, path, name, bounds, physx):
    """A floor, a sun, gravity and the asset just above the floor: open it and press play."""
    if path.exists():
        path.unlink()
    lay = Sdf.Layer.CreateNew(str(path))
    st = Usd.Stage.Open(lay)
    lay.documentation = f"A test stage for {name}. Written by {WRITER}."
    UsdGeom.SetStageUpAxis(st, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    UsdPhysics.SetStageKilogramsPerUnit(st, 1.0)
    st.SetDefaultPrim(UsdGeom.Xform.Define(st, "/World").GetPrim())
    g = np.asarray(asset.gravity, float)
    ps = UsdPhysics.Scene.Define(st, "/World/PhysicsScene")
    n = float(np.linalg.norm(g))
    ps.CreateGravityDirectionAttr(_v3(g / n if n else (0, 0, -1)))
    ps.CreateGravityMagnitudeAttr(n)
    (lo, hi), size = bounds, 0.0
    size = max(h - low for low, h in zip(lo, hi))
    sun = UsdLux.DistantLight.Define(st, "/World/Sun")
    sun.CreateIntensityAttr(3000.0)
    sun.CreateAngleAttr(1.0)
    UsdGeom.Xformable(sun).AddRotateXYZOp().Set(Gf.Vec3f(50, 0, 30))
    UsdLux.DomeLight.Define(st, "/World/Sky").CreateIntensityAttr(500.0)
    if any(b.kind != "static" for b in asset.bodies):
        f = UsdGeom.Cube.Define(st, "/World/Floor")
        w = max(1.0, 6 * size)
        f.CreateSizeAttr(1.0)
        f.CreateExtentAttr([(-.5, -.5, -.5), (.5, .5, .5)])
        f.CreateDisplayColorAttr([Gf.Vec3f(.3, .32, .34)])
        x = UsdGeom.Xformable(f)
        x.AddTranslateOp().Set(Gf.Vec3d((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, -w / 100))
        x.AddScaleOp().Set(Gf.Vec3f(w, w, w / 50))
        UsdPhysics.CollisionAPI.Apply(f.GetPrim())
    a = UsdGeom.Xform.Define(st, f"/World/{ident(name)}")
    a.GetPrim().GetReferences().AddReference(f"./{name}/{name}.usd")
    if any(b.kind == "static" for b in asset.bodies) is False:
        ops = UsdGeom.Xformable(a)
        ops.ClearXformOpOrder()
        ops.AddTranslateOp().Set(Gf.Vec3d(0, 0, -lo[2] + .02 * size))
    if physx:
        a.GetPrim().GetVariantSets().GetVariantSet("PhysX").SetVariantSelection("Enabled")
    lay.Save()
