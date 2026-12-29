"""Asset to an X3D 4.0 document: Transforms, IndexedTriangleSets, PhysicalMaterials, a RigidBodyCollection with its
ROUTEs, animation, viewpoints, metadata and labels. What X3D has no field for goes into MetadataSet "simready:physics"
or "simready:nonvisual", where x3d_in looks for it.

    write_x3d(asset) -> (text, {relative path: bytes of a picture})"""
from __future__ import annotations

import base64
import hashlib
import math
import re
from xml.sax.saxutils import escape

import numpy as np

from x3d_mcp.usd import meshes
from x3d_mcp.usd.frames import Y2Z, mat_quat, quat_axis_angle, rot4
from x3d_mcp.usd.model import Asset

FACT_META = {"author": "creator", "asset_license": "license", "category": "simready:category", "qcode": "simready:qcode",
             "asset_type": "simready:asset_type", "description": "description", "contributor": "contributor"}
ALSO = {"author": ("creator", "author", "dc.creator"), "asset_license": ("license", "rights", "dc.rights"), "category": ("simready:category", "category"),
        "qcode": ("simready:qcode", "wikidata", "qcode")}


def _n(x) -> str:
    x = float(x)
    if not math.isfinite(x):
        return "0"
    s = f"{x:.9g}"
    return "0" if s in ("-0", "0") else s


def _v(xs) -> str:
    return " ".join(_n(x) for x in xs)


def _many(a, digits) -> str:
    a = np.round(np.asarray(a, float), digits) + 0.0
    return " ".join([s[:-2] if s.endswith(".0") else s for s in map(repr, a.ravel().tolist())])


def _q(s) -> str:
    return escape(str(s), {'"': "&quot;", "\n": "&#10;", "\t": "&#9;", "\r": "&#13;"})


def _mf(values) -> str:
    return _q(" ".join('"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values))


def back(m) -> np.ndarray:
    """A pose of the +Z-up frame in X3D's +Y-up frame."""
    return rot4(Y2Z.T @ m[:3, :3] @ Y2Z, Y2Z.T @ m[:3, 3])


def _turn(r) -> str:
    ax, an = quat_axis_angle(mat_quat(r))
    return "0 0 1 0" if an < 1e-12 else _v((*ax, an))


def write_x3d(asset: Asset, *, embed=False, texture_dir="textures", simulate=False):
    """embed: pictures as data URIs inside the document. simulate: let an X3D browser run the physics on load; off by
    default, because a model without a floor would fall out of view."""
    return _Writer(asset, embed, texture_dir, simulate).run()


WRAP = "simready"                                                          # a metadata field holds one node; several sets go inside this one


class _Writer:
    def __init__(self, asset, embed, texture_dir, simulate):
        self.a, self.embed, self.dir, self.simulate = asset, embed, texture_dir.strip("/"), simulate
        self.out, self.names, self.files = [], set(), {}
        self.geo, self.looks, self.pics = {}, {}, {}
        self.routes, self.motion = [], []
        self.surface = None

    def say(self, depth, text):
        self.out.append(" " * depth + text)

    def name(self, wanted, fallback="node") -> str:
        n = re.sub(r"[\s\"'<>&#,\[\]{}\\]+", "_", (wanted or "").strip()) or fallback
        if n[0].isdigit() or n[0] in "+-.":
            n = "_" + n
        base, k = n, 1
        while n in self.names:
            k += 1
            n = f"{base}_{k}"
        self.names.add(n)
        return n

    def run(self):
        a = self.a
        say = self.say
        say(0, '<?xml version="1.0" encoding="UTF-8"?>')
        say(0, '<!DOCTYPE X3D PUBLIC "ISO//Web3D//DTD X3D 4.0//EN" "https://www.web3d.org/specifications/x3d-4.0.dtd">')
        say(0, '<X3D profile="Full" version="4.0" xmlns:xsd="http://www.w3.org/2001/XMLSchema-instance" '
               'xsd:noNamespaceSchemaLocation="https://www.web3d.org/specifications/x3d-4.0.xsd">')
        say(1, "<head>")
        self._head()
        say(1, "</head>")
        say(1, "<Scene>")
        inner = self._labels(3, a.labels) if a.labels else None
        t = _q(a.title or a.name)
        self._node(2, f'<WorldInfo title="{t}"', inner)
        for v in a.views:
            r = Y2Z.T @ v.pose[:3, :3]                                    # a camera's own axes are the same on both sides
            say(2, f'<Viewpoint DEF="{self.name(v.name, "View")}" description="{_q(v.name)}" position="{_v(Y2Z.T @ v.pose[:3, 3])}" '
                   f'orientation="{_turn(r)}" fieldOfView="{_n(min(max(v.fov, .01), 3.14))}"/>')
        self.shown, bodies = {}, {id(b): self.name(b.name, "Body") for b in a.bodies if re.search(r"(?i).[-_ ]?body$", b.name)}   # joints know bodies by these names
        for b in a.bodies:
            stem = re.sub(r"(?i)[-_ ]?body$", "", b.name)
            show = stem if stem and stem != b.name else b.name
            d = self.name(show, "Body")
            say(2, f'<Transform DEF="{d}" {self._pose(b.pose)}>')
            self._inside(3, b.root)
            say(2, "</Transform>")
            self.shown[id(b)] = (d, bodies.get(id(b)) or self.name(b.name if show != b.name else d + "_body"))
        if a.scenery.parts or a.scenery.children:
            say(2, f'<Group DEF="{self.name("Scenery")}">')
            self._inside(3, a.scenery)
            say(2, "</Group>")
        if a.bodies:
            self._physics()
        self._animation()
        for r in self.routes:
            say(2, '<ROUTE fromNode="%s" fromField="%s" toNode="%s" toField="%s"/>' % r)
        say(1, "</Scene>")
        say(0, "</X3D>")
        return "\n".join(self.out) + "\n", {} if self.embed else dict(self.files)

    def _node(self, depth, start, inner):
        if inner:
            self.say(depth, start + ">")
            self.out += inner
            self.say(depth, f"</{start[1:].split()[0]}>")
        else:
            self.say(depth, start + "/>")

    def _head(self):
        a = self.a
        rows, seen = [], set()
        ours = {"simready:colorspace", "simready:forward", "image", "simready:features"}
        said = {n: k for k, meta in FACT_META.items() for n in ALSO.get(k, (meta,))}
        for k, v in a.head:
            fact = said.get(k.lower())
            v = a.facts.get(fact) or v                                    # a fact given or corrected since wins over the old line
            if k.lower() not in ours and (k, v) not in seen:
                seen.add((k, v))
                rows.append((k, v))
        have = {k.lower() for k, _ in rows}
        if "title" not in have:
            rows.insert(0, ("title", a.title or a.name))
        for k, meta in FACT_META.items():
            if a.facts.get(k) and not have & set(ALSO.get(k, (meta,))) and not (k == "asset_type" and a.facts[k] in ("prop", "articulated")):
                rows.append((meta, a.facts[k]))
        if "generator" not in have:
            rows.append(("generator", "x3d_mcp"))
        f = ["semantic_labels"] if a.labels else []
        moving = [b for b in a.bodies if b.kind != "static"]
        f += ["rigid_bodies"] if moving else []
        f += ["multibody"] if len(moving) > 1 else []
        f += ["material_labels"] if a.materials() and all(m.labels.get("material") for m in a.materials()) else []
        rows.append(("simready:features", a.facts.get("features") or " ".join(f) or "none"))
        rows.append(("simready:colorspace", "linear"))
        if a.forward:
            v = Y2Z.T @ np.asarray(a.forward) + 0.0
            k = int(np.argmax(np.abs(v)))
            rows.append(("simready:forward", ("+" if v[k] > 0 else "-") + "XYZ"[k] if abs(v[k]) > 1 - 1e-9 else _v(v)))
        if a.thumbnail is not None:
            t = a.thumbnail
            f = f"{self.dir}/thumbnail{t.ext}"
            if not self.embed:
                self.files[f] = t.read()
                rows.append(("Image", f))
        for k, v in rows:
            self.say(2, f'<meta name="{_q(k)}" content="{_q(v)}"/>')

    # ------------------------------------------------------------------------------------------ metadata
    def _labels(self, depth, labels) -> list:
        """Lines of a semantics:labels set, or an empty list."""
        rows = [(t, [str(x) for x in v]) for t, v in (labels or {}).items() if v]
        if not rows:
            return []
        p = " " * depth
        return [p + '<MetadataSet containerField="metadata" name="semantics:labels" reference="https://openusd.org/release/api/usd_semantics_page_front.html">',
                *(f'{p} <MetadataString containerField="value" name="{_q(t)}" value="{_mf(v)}"/>' for t, v in rows), p + "</MetadataSet>"]

    def _set(self, depth, name, values, role="metadata") -> list:
        p = " " * depth
        rows = []
        for k, v in values.items():
            v = v if isinstance(v, (list, tuple)) else [v]
            if not v:
                continue
            if isinstance(v[0], bool):
                rows.append(f'<MetadataBoolean containerField="value" name="{_q(k)}" value="{" ".join(str(x).lower() for x in v)}"/>')
            elif isinstance(v[0], str):
                rows.append(f'<MetadataString containerField="value" name="{_q(k)}" value="{_mf(v)}"/>')
            else:
                rows.append(f'<MetadataDouble containerField="value" name="{_q(k)}" value="{_v(v)}"/>')
        return [f'{p}<MetadataSet containerField="{role}" name="{_q(name)}">', *(f"{p} {r}" for r in rows), p + "</MetadataSet>"] if rows else []

    def _rows(self, depth, rows, role) -> list:
        """The nested metadata an X3D file had, as it was."""
        out, p = [], " " * depth
        for r in rows:
            ref = f' reference="{_q(r["reference"])}"' if r.get("reference") else ""
            head = f'{p}<Metadata{r["type"]} containerField="{role}" name="{_q(r.get("name", ""))}"{ref}'
            v = r["value"]
            if r["type"] == "Set":
                out += [head + ">", *self._rows(depth + 1, v, "value"), f"{p}</MetadataSet>"]
            else:
                text = _mf(v) if r["type"] == "String" else " ".join(str(x).lower() for x in v) if r["type"] == "Boolean" else " ".join(repr(x) for x in v)
                out.append(f'{head} value="{text}"/>')
        return out

    def _about(self, depth, labels, metadata, extra=None) -> list:
        """Everything for one node's metadata field. The field holds one node, so several go into a set."""
        return self._one(depth, [self._labels(depth, labels), extra or [], *(self._rows(depth, [r], "metadata") for r in metadata)])

    @staticmethod
    def _one(depth, parts) -> list:
        parts = [x for x in parts if x]
        if len(parts) < 2:
            return parts[0] if parts else []
        p = " " * depth
        inner = [" " + line for x in parts for line in (x[0].replace('containerField="metadata"', 'containerField="value"', 1), *x[1:])]
        return [f'{p}<MetadataSet containerField="metadata" name="{WRAP}">', *inner, p + "</MetadataSet>"]

    # ------------------------------------------------------------------------------------------ geometry
    def _pose(self, pose) -> str:
        m = back(pose)
        out = []
        if np.abs(m[:3, 3]).max() > 0:
            out.append(f'translation="{_v(m[:3, 3])}"')
        r = _turn(m[:3, :3])
        if r != "0 0 1 0":
            out.append(f'rotation="{r}"')
        return " ".join(out) or 'translation="0 0 0"'

    def _inside(self, depth, node):
        self.out += self._about(depth, node.labels, node.metadata)
        for p in node.parts:
            self._shape(depth, p)
        for c in node.children:
            d = self.name(c.name)
            self.say(depth, f'<Transform DEF="{d}" {self._pose(c.pose)}>')
            if c.anim:
                self.motion.append((d, c.anim))
            self._inside(depth + 1, c)
            self.say(depth, "</Transform>")

    def _shape(self, depth, p):
        d = f' DEF="{self.name(p.name)}"' if p.name and p.name != "mesh" else ""
        wrap = "" if p.collide else '<Collision enabled="false">'
        self.say(depth, f"{wrap}<Shape{d}>")
        self.out += self._about(depth + 1, p.labels, p.metadata)
        if p.material is not None:
            self._look(depth + 1, p.material)
        self._triangles(depth + 1, p.mesh)
        self.say(depth, "</Shape>" + ("</Collision>" if wrap else ""))

    def _triangles(self, depth, m, collider=False):
        pts = m.points @ Y2Z
        key = hashlib.sha256(b"".join(x.tobytes() for x in (pts.round(9), m.tris, *(() if collider else (m.normals.round(5),)),
                                                            *(x.round(6) for x in (m.uvs, m.colors) if x is not None))) + bytes([m.solid, collider])).digest()
        if key in self.geo:
            self.say(depth, f'<IndexedTriangleSet USE="{self.geo[key]}"/>')
            return
        self.geo[key] = d = self.name("Mesh")
        flat = collider or np.abs(m.normals - m.normals[:, :1]).max() < 2e-4
        size = max(float(np.ptp(pts, 0).max()), 1e-9)
        digits = max(0, min(12, 7 - math.floor(math.log10(max(size, float(np.abs(pts).max()))))))
        cols = [m.tris.reshape(-1, 1).astype(float)]
        if not flat:
            cols.append((m.normals @ Y2Z).reshape(-1, 3).round(4) + 0.0)
        if m.uvs is not None and not collider:
            cols.append(m.uvs.reshape(-1, 2).round(6) + 0.0)
        if m.colors is not None and not collider:
            cols.append(m.colors.reshape(-1, 3).round(5) + 0.0)
        if len(cols) == 1:
            index, rows = m.tris.ravel(), None
        else:
            rows, index = _rows_of(np.concatenate(cols, 1))
        npv = ' normalPerVertex="false"' if flat else ""
        solid = "" if m.solid else ' solid="false"'
        self.say(depth, f'<IndexedTriangleSet DEF="{d}"{npv}{solid} index="{" ".join(map(str, index.reshape(-1).tolist()))}">')
        q = pts if rows is None else pts[rows[:, 0].astype(np.int64)]
        self.say(depth + 1, f'<Coordinate point="{_many(q, digits)}"/>')
        k = 1
        if not flat:
            self.say(depth + 1, f'<Normal vector="{_many(rows[:, k:k + 3], 4)}"/>')
            k += 3
        if m.uvs is not None and not collider:
            self.say(depth + 1, f'<TextureCoordinate point="{_many(rows[:, k:k + 2], 6)}"/>')
            k += 2
        if m.colors is not None and not collider:
            self.say(depth + 1, f'<Color color="{_many(np.clip(rows[:, k:k + 3], 0, 1), 5)}"/>')
        self.say(depth, "</IndexedTriangleSet>")

    # ---------------------------------------------------------------------------------------- appearance
    def _look(self, depth, m):
        if id(m) in self.looks:
            self.say(depth, f'<Appearance USE="{self.looks[id(m)]}"/>')
            return
        self.looks[id(m)] = d = self.name(m.name, "Look")
        cut = f' alphaMode="MASK" alphaCutoff="{_n(m.alpha_cutoff)}"' if m.alpha_cutoff else ""
        self.say(depth, f'<Appearance DEF="{d}"{cut}>')
        nv = m.nonvisual and {"base": m.nonvisual[0], "coating": m.nonvisual[1], "attributes": list(m.nonvisual[2])}
        self.out += self._one(depth + 1, [self._labels(depth + 1, m.labels), self._set(depth + 1, "simready:nonvisual", nv) if nv else []])
        clip = lambda c: _v(np.clip(c, 0, 1))  # noqa: E731
        if max(m.emissive) > 1:
            self.a.lose("glow brighter than white (X3D colours end at 1)", m.name)
        start = (f'<PhysicalMaterial baseColor="{clip(m.color)}" metallic="{_n(m.metallic)}" roughness="{_n(m.roughness)}"'
                 + (f' transparency="{_n(1 - m.opacity)}"' if m.opacity < 1 else "") + (f' emissiveColor="{clip(m.emissive)}"' if max(m.emissive) > 0 else "")
                 + (f' normalScale="{_n(m.normal_scale)}"' if m.normal_scale != 1 else "")
                 + (f' occlusionStrength="{_n(m.occlusion_strength)}"' if m.occlusion_strength != 1 else ""))
        role = {"base": "baseTexture", "normal": "normalTexture", "occlusion": "occlusionTexture", "metallic_roughness": "metallicRoughnessTexture", "emissive": "emissiveTexture"}
        self._node(depth + 1, start, [self._picture(depth + 2, m.textures[k], r) for k, r in role.items() if k in m.textures])
        self.say(depth, "</Appearance>")

    def _picture(self, depth, t, role) -> str:
        if id(t) in self.pics:
            return f'{" " * depth}<ImageTexture USE="{self.pics[id(t)]}" containerField="{role}"/>'
        self.pics[id(t)] = d = self.name(t.name + "_picture")
        data = t.read()
        if self.embed:
            url = f"data:image/{'jpeg' if t.ext == '.jpg' else 'png'};base64," + base64.b64encode(data).decode()
        else:
            stem = re.sub(r"[^\w.-]+", "_", t.name) or "picture"
            url, k = f"{self.dir}/{stem}{t.ext}", 1
            while self.files.get(url, data) != data:
                k += 1
                url = f"{self.dir}/{stem}_{k}{t.ext}"
            self.files[url] = data
        if "mirror" in t.wrap:
            self.a.lose("mirrored repeats of pictures (written as plain repeats)", t.name)
        wrap = "".join(f' repeat{k}="false"' for k, w in zip("ST", t.wrap) if w == "clamp")
        return f'{" " * depth}<ImageTexture DEF="{d}" containerField="{role}" url="{_mf([url])}"{wrap}/>'

    # ------------------------------------------------------------------------------------------- physics
    def _physics(self):
        a, say = self.a, self.say
        common = {}
        for b in a.bodies:
            for c in b.colliders:
                if c.surface:
                    k = (c.surface.static_friction, c.surface.dynamic_friction, c.surface.restitution)
                    common[k] = common.get(k, 0) + 1
        main = max(common, key=common.get) if common else None
        on = "true" if self.simulate else "false"
        say(2, f'<RigidBodyCollection DEF="{self.name("Physics")}" enabled="{on}" gravity="{_v(Y2Z.T @ np.asarray(a.gravity, float))}">')
        self.out += self._set(3, "simready:physics", {"collisionShapesAreIn": "body"})
        shapes = {}
        if any(b.colliders for b in a.bodies):
            s = main or (0.5, 0.5, 0.0)
            say(3, f'<CollisionCollection containerField="collider" DEF="{self.name("Contact")}" bounce="{_n(s[2])}" frictionCoefficients="{_n(s[1])} {_n(s[1])}">')
            if s[0] != s[1]:
                self.out += self._set(4, "simready:physics", {"staticFriction": s[0], "dynamicFriction": s[1]})
            for b in a.bodies:
                for c in b.colliders:
                    shapes.setdefault(id(b), []).append(self._collidable(4, b, c, main))
            say(3, "</CollisionCollection>")
        for b in a.bodies:
            show, d = self.shown[id(b)]
            m = back(b.pose)
            t = [f'<RigidBody containerField="bodies" DEF="{d}" position="{_v(m[:3, 3])}" orientation="{_turn(m[:3, :3])}"']
            if b.kind == "static":
                t.append('fixed="true"')
            else:
                if b.mass:
                    t.append(f'mass="{_n(b.mass)}"')
                if b.com is not None:
                    t.append(f'centerOfMass="{_v(Y2Z.T @ b.com)}"')
                if b.inertia is not None:
                    t.append(f'inertia="{_v((Y2Z.T @ b.inertia @ Y2Z).ravel())}"')
                if any(b.velocity):
                    t.append(f'linearVelocity="{_v(Y2Z.T @ np.asarray(b.velocity))}"')
                if any(b.spin):
                    t.append(f'angularVelocity="{_v(Y2Z.T @ np.asarray(b.spin))}"')
            inner = self._about(4, b.labels, b.metadata, self._set(4, "simready:physics", {"kinematic": True}) if b.kind == "kinematic" else None)
            inner += [f'    <CollidableShape containerField="geometry" USE="{s}"/>' for s in shapes.get(id(b), [])]
            self._node(3, " ".join(t), inner)
            if b.kind != "static":
                self.routes += [(d, "position", show, "translation"), (d, "orientation", show, "rotation")]
        names = {b.name: self.shown[id(b)][1] for b in a.bodies}
        if any(x not in names for j in a.joints for x in (j.a, j.b)):     # X3D joins two bodies: what is held by the world needs one that stands still
            names[None] = self.name("World")
            say(3, f'<RigidBody containerField="bodies" DEF="{names[None]}" fixed="true"/>')
        for j in a.joints:
            self._joint(j, names)
        say(2, "</RigidBodyCollection>")

    def _collidable(self, depth, b, c, main) -> str:
        d = self.name(f"{self.shown[id(b)][0]}_{re.sub(r'^collision_', '', c.name)}_contact")
        self.say(depth, f'<CollidableShape containerField="collidables" DEF="{d}" {self._pose(c.pose)}' + ("" if c.enabled else ' enabled="false"') + ">")
        ex = {}
        if c.surface and (c.surface.static_friction, c.surface.dynamic_friction, c.surface.restitution) != main:
            ex = {"staticFriction": c.surface.static_friction, "dynamicFriction": c.surface.dynamic_friction, "restitution": c.surface.restitution}
        s = c.size
        if c.kind == "hull":
            ex["shape"] = "hull"
        elif c.kind == "capsule":
            ex.update(shape="capsule", radius=s[0], height=s[1])
        self.out += self._about(depth + 1, {}, c.metadata, self._set(depth + 1, "simready:physics", ex))
        self.say(depth + 1, '<Shape containerField="shape">')
        e = depth + 2
        if c.kind == "box":
            self.say(e, f'<Box size="{_v((s[0], s[2], s[1]))}"/>')
        elif c.kind == "sphere":
            self.say(e, f'<Sphere radius="{_n(s[0])}"/>')
        elif c.kind == "cylinder":
            self.say(e, f'<Cylinder radius="{_n(s[0])}" height="{_n(s[1])}"/>')
        elif c.kind == "cone":
            self.say(e, f'<Cone bottomRadius="{_n(s[0])}" height="{_n(s[1])}"/>')
        else:
            m = _capsule(*s) if c.kind == "capsule" else meshes.Mesh(c.points, c.tris, np.zeros((len(c.tris), 3, 3)), solid=True)
            self._triangles(e, m, True)
        self.say(depth + 1, "</Shape>")
        self.say(depth, "</CollidableShape>")
        return d

    def _joint(self, j, names):
        r, at = Y2Z.T @ j.frame[:3, :3], Y2Z.T @ j.frame[:3, 3]
        d = self.name(j.name, "Joint")
        ex = dict(j.drive or {})
        turn = f'anchorPoint="{_v(at)}"'
        if j.kind == "ball":
            tag, f = "BallJoint", turn
        elif j.kind == "hinge":
            tag, f = "SingleAxisHingeJoint", f'{turn} axis="{_v(r[:, 0])}"' + (f' minAngle="{_n(j.lower)}" maxAngle="{_n(j.upper)}"' if j.lower is not None else "")
        elif j.kind in ("slider", "fixed"):
            lo, hi = (0, 0) if j.kind == "fixed" else (j.lower, j.upper) if j.lower is not None else (1, -1)     # X3D: low above high means no stops
            tag, f = "SliderJoint", f'axis="{_v(r[:, 0])}" minSeparation="{_n(lo)}" maxSeparation="{_n(hi)}"'
            ex["anchor"] = [float(x) for x in at]
            if j.kind == "fixed":
                ex["kind"] = "fixed"
        else:
            tag, f = "UniversalJoint", f'{turn} axis1="{_v(r[:, 0])}" axis2="{_v(r[:, 1])}"'
            if j.lower is not None:
                tag, f = "DoubleAxisHingeJoint", f + f' minAngle1="{_n(j.lower)}" maxAngle1="{_n(j.upper)}"'
                ex["kind"] = "universal"
        self.say(3, f'<{tag} containerField="joints" DEF="{d}" {f}>')
        self.out += self._set(4, "simready:physics", ex)
        for role, who in (("body1", j.b), ("body2", j.a)):                 # X3D turns body1 against body2; USD the second against the first
            self.say(4, f'<RigidBody containerField="{role}" USE="{names[who if who in names else None]}"/>')
        self.say(3, f"</{tag}>")

    # ----------------------------------------------------------------------------------------- animation
    def _animation(self):
        clocks = {}
        for d, (times, pos, quat) in self.motion:
            span = float(times[-1])
            if span <= 0:
                continue
            key = " ".join(_n(t / span) for t in np.clip(times, 0, None))
            if span not in clocks:
                clocks[span] = self.name("Clock")
                self.say(2, f'<TimeSensor DEF="{clocks[span]}" cycleInterval="{_n(span)}" loop="true"/>')
            p = np.asarray(pos) @ Y2Z
            if np.ptp(p, 0).max() > 1e-9:
                n = self.name(d + "_path")
                self.say(2, f'<PositionInterpolator DEF="{n}" key="{key}" keyValue="{_many(p, 7)}"/>')
                self.routes += [(clocks[span], "fraction_changed", n, "set_fraction"), (n, "value_changed", d, "translation")]
            q = np.asarray(quat)
            if np.ptp(q, 0).max() > 1e-9:
                n = self.name(d + "_turn")
                v = []
                for x in q:
                    ax, an = quat_axis_angle(x)
                    v += [*(Y2Z.T @ ax), an]
                self.say(2, f'<OrientationInterpolator DEF="{n}" key="{key}" keyValue="{_many(v, 7)}"/>')
                self.routes += [(clocks[span], "fraction_changed", n, "set_fraction"), (n, "value_changed", d, "rotation")]


def _rows_of(table):
    """Unique rows and the index of each: by hash, far faster than sorting whole rows."""
    a = np.ascontiguousarray(table)
    key = a.view(np.dtype((np.void, a.dtype.itemsize * a.shape[1]))).ravel()
    _, first, inv = np.unique(key, return_index=True, return_inverse=True)
    order = np.argsort(first)                                             # keep the order of first use: smaller numbers, better caches
    rank = np.empty_like(order)
    rank[order] = np.arange(len(order))
    return a[first[order]], rank[inv.reshape(-1)]


def _capsule(r, h):
    m = meshes.sphere(r, 24)
    p = m.points.copy()
    p[:, 1] += np.where(p[:, 1] >= -1e-12, h / 2, -h / 2)
    return meshes.moved(meshes.Mesh(p, m.tris, m.normals, solid=True), Y2Z)
