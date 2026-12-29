"""X3D to Asset: what the file says, in SimReady's frame, and a list of what it does not say or USD cannot hold.

    read_x3d(data, base_dir=None, ...) -> Asset

X3D is +Y up in units the file may change; the Asset is +Z up, metres, kilograms. Every local frame is turned the
same way, so an upright body has an identity orientation on both sides.

Where facts live in the X3D file (docs/usd-simready.md has the table):
    rigid bodies   RigidBody in a RigidBodyCollection; what it moves is found through its ROUTEs
    extra physics  MetadataSet "simready:physics" on a RigidBody, CollidableShape or joint
    provenance     <meta name="creator | license | simready:category | simready:qcode | ..."/>
    labels         MetadataSet "semantics:labels" on any node
    sensors        MetadataSet "simready:nonvisual" on an Appearance or its material
This module never guesses a mass or a collider; complete.py does that, in the open.
"""
from __future__ import annotations

import base64
import math
import re
import struct
import zlib
from dataclasses import replace
from pathlib import Path

import numpy as np

from x3d_mcp.usd import meshes, nurbs, x3d_geometry
from x3d_mcp.usd.frames import Y2Z, axis_angle, basis_from, inertia_ok, inv_rigid, mat_quat, mats_quats, quats_mats, rot4, split_rigid, steady
from x3d_mcp.usd.model import Asset, Body, Collider, Joint, Light, Material, Node, Part, Surface, Texture, View
from x3d_mcp.usd.x3d_doc import Document, El, strings

PLACED = {"Transform", "HAnimJoint", "HAnimHumanoid", "HAnimSite", "CADPart", "EspduTransform"}
GROUPS = {"Group", "StaticGroup", "Anchor", "Billboard", "Collision", "CADAssembly", "CADLayer", "CADFace", "HAnimSegment", "Inline",
          "Viewport", "Layer", "LayerSet", "PickableGroup", "ViewpointGroup", "GeoLocation", "GeoTransform"} | PLACED
SKIPPED_ROLES = {"proxy", "joints", "segments", "sites", "viewpoints", "motions", "skinCoord", "skinNormal", "metadata"}
SILENT = {"WorldInfo", "NavigationInfo", "Background", "TextureBackground", "TimeSensor", "PositionInterpolator", "ScalarInterpolator",
          "OrientationInterpolator", "ColorInterpolator", "Viewpoint", "OrthoViewpoint", "Shape", "RigidBodyCollection", "TouchSensor",
          "CollidableShape", "CollidableOffset", "ProximitySensor", "VisibilitySensor", "BooleanFilter", "BooleanSequencer", "BooleanToggle",
          "BooleanTrigger", "IntegerSequencer", "IntegerTrigger", "TimeTrigger", "KeySensor", "StringSensor", "LoadSensor", "Fog",
          "CollisionSensor", "DirectionalLight", "PointLight", "SpotLight", "PlaneSensor", "CylinderSensor", "SphereSensor",
          "FogCoordinate", "CollisionCollection", "RigidBody", "MotorJoint", "CADFace", "EnvironmentLight"}
OWN_SETS = ("semantics:labels", "simready:physics", "simready:nonvisual")
MAX_VISITS, MAX_TRIANGLES = 250_000, 40_000_000
MERGE_ABOVE = 16
PIXELS = {1: 0, 2: 4, 3: 2, 4: 6}


def srgb(c):
    c = np.asarray(c, float)
    return np.where(c <= 0.04045, c / 12.92, ((np.maximum(c, 0) + 0.055) / 1.055) ** 2.4)


def png(width, height, channels, rows: bytes) -> bytes:
    """A PNG file from rows top to bottom, 8 bits per channel."""
    raw = b"".join(b"\0" + rows[i * width * channels:(i + 1) * width * channels] for i in range(height))
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, PIXELS[channels], 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def turned(m, scale=1.0):
    """A rigid or affine 4x4 of the X3D frame, said in the +Z-up frame."""
    return rot4(Y2Z @ m[:3, :3] @ Y2Z.T, Y2Z @ m[:3, 3] * scale)


def read_x3d(data, base_dir=None, *, name="", source="", colors="auto", forward=None, only="", animation=True) -> Asset:
    """Read an X3D XML document.

    colors: "srgb" or "linear" says how the numbers in colour fields are meant; "auto" takes PhysicalMaterial as
    linear and Material as sRGB, unless the file says <meta name="simready:colorspace" content="srgb|linear"/>.
    forward: the direction the thing faces, as an X3D axis such as "+Z" or "+X"; the file's own simready:forward wins.
    only: the DEF of one node to take out of a larger scene (the car without its race track)."""
    return _Reader(data, base_dir, name, source, colors, forward, animation, only).run()


class _Reader:
    def __init__(self, data, base_dir, name, source, colors, forward, animation, only=""):
        self.asset = Asset()
        self.base = Path(base_dir).resolve() if base_dir else None
        self.doc = Document(data, base_dir, self.asset.lose)
        if only:
            self._pick(only)
        self.args = (name, source, colors, forward, animation)
        self.len = self.doc.units.get("length", 1.0)
        self.kg = self.doc.units.get("mass", 1.0)
        self.rad = self.doc.units.get("angle", 1.0)
        self.meshes, self.looks, self.same_look, self.texs, self.tinted = {}, {}, {}, {}, {}
        self.driven, self.moves = {}, {}
        self.visits = self.triangles = 0

    # ----------------------------------------------------------------------------------------- document
    def _pick(self, only):
        """Leave one node of the scene, with the rigid bodies that have to do with it."""
        el = next((e for e in self.doc.scene.walk() if e.name == only and e.target is None), None)
        if el is None or not (el.tag in GROUPS or el.tag == "Shape"):
            names = [e.name for e in self.doc.scene.walk() if e.name and e.target is None and e.tag in PLACED | {"Group", "CADAssembly"}]
            raise ValueError(f"only={only!r} names no Transform, Group or Shape here; there are: {', '.join(names[:30]) or 'none with a DEF'}")
        inside = {id(e.base) for e in el.walk()}
        moves = {id(a) for a, f, b, _ in self.doc.routes if a.tag == "RigidBody" and id(b) in inside}
        keep = [e for e in self.doc.scene.kids if e.tag == "WorldInfo"]
        for r in [e for e in self.doc.scene.walk() if e.tag == "RigidBodyCollection" and e.target is None]:
            mine = [k for k in r.kids if k.tag == "RigidBody" and k.uid in moves]
            if mine:
                got = {k.uid for k in mine}
                held = [k for k in r.kids if k.tag.endswith("Joint") and all(x.uid in got for x in k.kids if x.tag == "RigidBody")]
                keep.append(El(r.tag, r.a, mine + held + [k for k in r.kids if k.tag in ("CollisionCollection", "MetadataSet")], r.role))
        self.doc.scene = El("Scene", {}, [*keep, el], "scene")
        self.asset.lose(f"everything in the file but {only}, left out as asked")

    def run(self) -> Asset:
        a, doc = self.asset, self.doc
        name, source, colors, forward, animation = self.args
        a.head = list(doc.head)
        head = {}
        for k, v in doc.head:
            head.setdefault(k.lower(), v.strip())
        info = next((e for e in doc.scene.kids if e.tag == "WorldInfo"), None)
        a.title = head.get("title") or (info.a.get("title", "") if info else "") or name
        clean = lambda t: re.sub(r"\.(x3dz?|xml)$", "", (t or "").strip(), flags=re.I)  # noqa: E731
        a.title = clean(a.title)
        a.name = name or clean(Path(source).name if source else "") or a.title or "asset"
        a.source = source
        space = head.get("simready:colorspace", "").lower() or (colors or "auto").lower()
        if space not in ("auto", "srgb", "linear"):
            raise ValueError("colors must be auto, srgb or linear")
        self.space = space
        self._facts(head)
        self._forward(head.get("simready:forward") or forward)
        self._thumbnail(head.get("image"))
        for k, v in doc.units.items():
            if v != 1.0 and k not in ("length", "mass", "angle"):
                a.lose(f"UNIT {k} {v:g} (only length, mass and angle units are converted)")
        self._find_motion(animation)
        rbcs = self._find_bodies()
        self.stack = []
        self._children(doc.scene.kids, a.scenery, np.eye(4), np.eye(4), None, 0)
        for rbc, where in rbcs:
            self._physics(rbc, where)
        ground = {b.name for b in a.bodies if b.kind == "static" and not b.colliders and not b.labels and not any(n.parts for n, _ in b.root.walk())}
        if ground:                                                       # a fixed body with nothing to see or touch only holds joints: the world
            a.bodies = [b for b in a.bodies if b.name not in ground]
            for j in a.joints:
                j.a, j.b = (None if x in ground else x for x in (j.a, j.b))
        if not a.bodies:
            for el, where in self.proxies + self.free_colliders:
                self._contact(el, where)
        a.labels = self._labels(info) if info is not None else {}
        world = next((e for e in doc.scene.kids if e.tag == "Transform" or e.tag == "Group"), None)
        if world is not None and len([e for e in doc.scene.kids if e.tag in GROUPS or e.tag == "Shape"]) == 1:
            a.labels = {**self._labels(world), **a.labels}
        return a

    def _facts(self, head):
        pick = lambda *ks: next((head[k] for k in ks if head.get(k)), None)  # noqa: E731
        facts = {"author": pick("creator", "author", "dc.creator"), "asset_license": pick("license", "rights", "dc.rights"),
                 "category": pick("simready:category", "category"), "qcode": pick("simready:qcode", "wikidata", "qcode"),
                 "asset_type": pick("simready:asset_type", "asset_type"), "asset_name": self.asset.title,
                 "description": pick("description"), "features": pick("simready:features"), "contributor": pick("contributor")}
        self.asset.facts = {k: v for k, v in facts.items() if v}

    def _forward(self, text):
        axes = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}
        v = None
        if text:
            m = re.fullmatch(r"\s*([+-]?)([xyzXYZ])\s*", text)
            v = np.array(axes[m[2].lower()], float) * (-1 if m[1] == "-" else 1) if m else None
            if v is None:
                n = np.array([float(x) for x in re.findall(r"[-+.\deE]+", text)]) if re.search(r"\d", text) else np.zeros(0)
                v = n / np.linalg.norm(n) if len(n) == 3 and np.linalg.norm(n) > 0 else None
            if v is None:
                raise ValueError(f"forward {text!r} is not an axis such as +Z or three numbers")
        else:
            v = np.array([0, 0, 1.0])
            self.asset.assume("the model faces +Z, the front of an X3D or glTF model (say otherwise with <meta name=\"simready:forward\" content=\"+X\"/>)")
        self.asset.forward = tuple(float(x) for x in Y2Z @ v + 0.0)

    def _thumbnail(self, url):
        if url:
            t = self._image([url], "thumbnail")
            if t is not None:
                self.asset.thumbnail = t

    # ----------------------------------------------------------------------------------------- metadata
    @staticmethod
    def _sets(el):
        """The nodes in an element's metadata field, with our wrapper around several of them taken off."""
        for s in el.kids:
            if s.tag == "MetadataSet" and (s.a.get("name") or "").strip() == "simready":
                yield from (k for k in s.kids if k.tag.startswith("Metadata"))
            else:
                yield s

    def _labels(self, el) -> dict:
        out = {}
        for s in self._sets(el):
            if s.tag == "MetadataSet" and (s.a.get("name") or "").strip() == "semantics:labels":
                for m in s.kids:
                    v = [x for x in strings(m.a.get("value")) if x.strip()]
                    if m.tag == "MetadataString" and m.a.get("name") and v:
                        have = out.setdefault(m.a["name"].strip(), [])
                        have += [x for x in v if x not in have]
        return out

    def _own(self, el, name) -> dict:
        """The values of one of our MetadataSets on a node: {name: [strings] | array}."""
        for s in self._sets(el):
            if s.tag == "MetadataSet" and (s.a.get("name") or "").strip() == name:
                return {m.a.get("name"): self._value(m) for m in s.kids if m.tag.startswith("Metadata") and m.a.get("name")}
        return {}

    @staticmethod
    def _value(m):
        if m.tag == "MetadataString":
            return strings(m.a.get("value"))
        if m.tag == "MetadataBoolean":
            return [t.lower() == "true" for t in (m.a.get("value") or "").replace(",", " ").split()]
        v = m.nums("value").tolist()
        return [int(x) for x in v if x == x and abs(x) < 1e18] if m.tag == "MetadataInteger" else v

    def _meta(self, el, depth=0) -> list:
        out = []
        for m in self._sets(el):
            if m.tag not in ("MetadataSet", "MetadataString", "MetadataFloat", "MetadataDouble", "MetadataInteger", "MetadataBoolean"):
                continue
            if m.a.get("name") in OWN_SETS or depth > 20:
                continue
            row = {"name": m.a.get("name", ""), "type": m.tag[8:]}
            if m.a.get("reference"):
                row["reference"] = m.a["reference"]
            row["value"] = self._meta(m, depth + 1) if m.tag == "MetadataSet" else self._value(m)
            out.append(row)
        return out

    # ------------------------------------------------------------------------------------------- motion
    def _find_motion(self, animation):
        """TimeSensor -> interpolator -> Transform chains, by the Transform they end in."""
        clock, key = {}, {}
        for a, f, b, g in self.doc.routes:
            if a.tag == "TimeSensor" and f == "fraction" and g == "fraction":
                clock[id(b)] = a
        for a, f, b, g in self.doc.routes:
            if f != "value" or a.tag not in ("PositionInterpolator", "OrientationInterpolator"):
                if a.tag == "RigidBody" and f in ("position", "orientation") and b.tag in PLACED:
                    self.driven.setdefault(id(b), (a, set()))[1].add(f)
                elif b.tag in GROUPS and a.tag not in ("RigidBody",) and g in ("whichChoice", "translation", "rotation", "scale"):
                    self.asset.lose(f"motion driven by {a.tag}", b.label())
                elif a.tag.endswith("Interpolator") and f == "value":
                    self.asset.lose(f"animation of {b.tag}.{g} by {a.tag}")
                continue
            if b.tag in PLACED and g in ("translation", "rotation") and id(a) in clock:
                key.setdefault(id(b), {})[g] = (a, clock[id(a)])
            elif b.tag in PLACED and g in ("scale", "center"):
                self.asset.lose(f"animation of {b.tag} {g}", b.name)
        if key and not animation:
            self.asset.lose(f"animation of {len(key)} node(s), left out as asked")
            return
        for k, tracks in key.items():
            out = {}
            for field, (interp, timer) in tracks.items():
                keys, w = interp.nums("key"), 3 if field == "translation" else 4
                v = interp.nums("keyValue")
                if not len(keys) or len(v) < len(keys) * w or not np.isfinite(keys).all() or not np.isfinite(v).all():
                    self.asset.lose(f"{interp.label()}: keys and values do not match")
                    continue
                out[field] = (keys * timer.num("cycleInterval", 1.0), v[:len(keys) * w].reshape(-1, w))
            if out:
                self.moves[k] = out

    def _sampled(self, el, tracks, local):
        """(times, positions, quaternions) of a moving Transform at every key, in the Asset's frame; turns are split so that no step exceeds 30 degrees."""
        times = [np.unique(t) for t, _ in tracks.values()]
        t = np.unique(np.concatenate(times))
        quats = None
        if "rotation" in tracks:
            kt, kv = tracks["rotation"]
            q = np.stack([mat_quat(axis_angle(r[:3], r[3] * self.rad)) for r in kv])
            for i in range(1, len(q)):
                q[i] = -q[i] if q[i] @ q[i - 1] < 0 else q[i]
            step = 2 * np.arccos(np.clip((q[1:] * q[:-1]).sum(1), -1, 1))
            more = [np.linspace(a, b, int(math.ceil(s / math.radians(30))) + 1)[1:-1] for a, b, s in zip(kt[:-1], kt[1:], step) if s > math.radians(30) and b > a]
            t = np.unique(np.concatenate([t, *more])) if more else t
            quats = (kt, q)
        n = len(t)
        here = self._local(el, {"rotation": np.eye(3), "translation": np.zeros(3)})
        c, stretch = el.vec("center", (0, 0, 0)), here[:3, :3]            # T C (R) (SR S -SR) -C
        if "translation" in tracks:
            kt, kv = tracks["translation"]
            move = np.stack([np.interp(t, kt, kv[:, d]) for d in range(3)], 1)
        else:
            move = np.tile(el.vec("translation", (0, 0, 0)), (n, 1))
        if quats is None:
            r = np.tile(self._local(el, {"translation": np.zeros(3)})[:3, :3] @ np.linalg.inv(stretch), (n, 1, 1))
        else:
            r = quats_mats(_slerp(*quats, t))
        a, at = local[:3, :3], local[:3, 3]
        m = r @ stretch
        place = (move + c - m @ c) @ a.T + at
        if np.allclose(a.T @ a, np.eye(3), atol=1e-9) and np.linalg.det(a) > 0 and np.linalg.eigvalsh((stretch + stretch.T) / 2)[0] > 0:
            turn = a @ r                                                 # a rotation times a stretch: its rigid part is the rotation
        else:
            turn = np.stack([split_rigid(rot4(a @ x))[0][:3, :3] for x in m])
        quat = steady(mats_quats(Y2Z @ turn @ Y2Z.T))
        return t, place @ Y2Z.T * self.len, quat

    # -------------------------------------------------------------------------------------- scene graph
    def _local(self, el, over=None) -> np.ndarray:
        """X3D 10.4.4: T C R SR S -SR -C."""
        if el.tag not in PLACED:
            return np.eye(4)
        over = over or {}
        r4 = lambda n: el.vec(n, (0, 0, 1, 0))  # noqa: E731
        t = over.get("translation", el.vec("translation", (0, 0, 0)))
        r = over.get("rotation")
        if r is None:
            q = r4("rotation")
            r = axis_angle(q[:3], q[3] * self.rad)
        s, c, so = el.vec("scale", (1, 1, 1)), el.vec("center", (0, 0, 0)), r4("scaleOrientation")
        m = r
        if (s != 1).any():
            o = axis_angle(so[:3], so[3] * self.rad)
            m = r @ o @ np.diag(np.where(s == 0, 1e-9, s)) @ o.T
        return rot4(m, t + c - m @ c)

    def _children(self, kids, node, local, world, tree, depth, collide=True):
        """`local`: from here to the frame of `node`; `world`: from here to the scene; both in the file's frame."""
        done = self._cad(kids, node, local, collide)
        for el in kids:
            if el.uid in done:
                continue
            if el.role in SKIPPED_ROLES:
                continue
            self.visits += 1
            if self.visits > MAX_VISITS:
                raise ValueError(f"the scene draws more than {MAX_VISITS:,} nodes; nested USE multiplies them")
            if el.tag == "Shape":
                self._shape(el, node, local, collide)
            elif el.tag == "Switch":
                which = int(el.num("whichChoice", -1))
                shown = [k for k in el.kids if k.role != "metadata"]
                if len(shown) > 1 or not 0 <= which < len(shown):
                    self.asset.lose("Switch choices that are not shown", el.name)
                if 0 <= which < len(shown):
                    self._children([shown[which]], node, local, world, tree, depth + 1, collide)
            elif el.tag in ("LOD", "GeoLOD"):
                levels = [k for k in el.kids if k.role != "metadata"]
                if len(levels) > 1:
                    self.asset.lose("levels of detail after the first", el.name)
                self._children(levels[:1], node, local, world, tree, depth + 1, collide)
            elif el.tag in GROUPS:
                self._group(el, node, local, world, tree, depth, collide)
            elif el.tag in ("Viewpoint", "OrthoViewpoint"):
                self._view(el, world)
            elif el.tag in ("DirectionalLight", "PointLight", "SpotLight"):
                self._light(el, world)
            elif el.tag in ("CollidableShape", "CollidableOffset"):
                self.free_colliders.append((el, world))
                place = self._place(el)
                self._children([k for k in el.kids if k.tag in ("Shape", "CollidableShape", "CollidableOffset")], node, local @ place,
                               world @ place, tree, depth + 1, collide)
            elif el.tag not in SILENT and not el.tag.startswith("Metadata"):
                self.asset.lose(el.tag + {"Script": " (behaviour)", "Sound": "", "ParticleSystem": " (particles)"}.get(el.tag, ""))

    def _cad(self, kids, node, local, collide) -> set:
        """The NURBS faces of a CAD part, sewn along their shared edges and joined into one mesh per look."""
        faces = []
        for el in kids:
            inside = [k for k in el.kids if k.role != "metadata"] if el.tag == "CADFace" else [el]
            geo = [next((g for g in s.kids if g.tag in ("NurbsTrimmedSurface", "NurbsPatchSurface")), None) for s in inside if s.tag == "Shape"]
            if len(inside) == len(geo) == 1 and geo[0] is not None and el.flag("visible", True) and inside[0].flag("visible", True):
                faces.append((el, inside[0], geo[0]))
        if len(faces) < 2 or sum(g.tag == "NurbsTrimmedSurface" for _, _, g in faces) < 2:
            return set()
        if any((g.uid, 0) not in self.meshes for _, _, g in faces):
            els = [g for _, _, g in faces]
            key = ("shell", nurbs.fingerprint(els))
            if key not in self.meshes:
                self.meshes[key] = nurbs.shell(els, self.asset.lose)
            self.meshes.update({(g.uid, 0): m for g, m in zip(els, self.meshes[key])})
        by = {}
        for el, shape, _ in faces:
            self.visits += 2
            one = Node("")
            self._shape(shape, one, local, collide)
            for p in one.parts:
                p.labels = {**self._labels(el), **p.labels}
                by.setdefault((id(p.material), p.collide, repr(p.labels)), []).append(p)
        for ps in by.values():
            m, _ = meshes.clean(meshes.join([p.mesh for p in ps]))
            node.parts.append(Part(node.name if len(by) == 1 else f"{node.name}_{ps[0].material.name}", m, ps[0].material, ps[0].labels, [], ps[0].collide))
        if any(el.kids and self._meta(el) or self._meta(s) for el, s, _ in faces):
            self.asset.lose("names and metadata of single CAD faces (the faces of a part are sewn into one mesh)")
        return {el.uid for el, _, _ in faces}

    def _group(self, el, node, local, world, tree, depth, collide):
        if depth > 300:
            raise ValueError("the scene is nested more than 300 deep")
        if not el.flag("visible", True):
            self.asset.lose("hidden nodes (visible FALSE)", el.name)
            return
        if el.uid in self.stack:
            raise ValueError(f"{el.label()} contains itself")
        if el.tag in ("GeoLocation", "GeoTransform"):
            self.asset.lose(f"{el.tag}: the place on Earth (kept only as metadata; geometry stays at the origin)")
        if el.tag == "Billboard":
            self.asset.lose("Billboard turning towards the viewer")
        if el.tag == "HAnimHumanoid" and any(k.role == "skin" for k in el.kids):
            self.asset.lose("skin deformation of an HAnimHumanoid (written in its rest pose)")
        if el.tag == "Collision":
            collide = collide and el.flag("enabled", True)
            for p in el.kids:
                if p.role == "proxy" and collide:
                    self.proxies.append((p, world))
                    collide = False                                       # the proxy stands in for the visible shapes
        kids = el.kids
        if el.tag == "CADLayer" and el.a.get("visible"):
            on = [w.lower() == "true" for w in el.a["visible"].replace(",", " ").split()]
            shown = [k for k in kids if k.role != "metadata"]
            kids = [k for i, k in enumerate(shown) if i >= len(on) or on[i]]
        self.stack.append(el.uid)
        tracks = self.moves.get(el.uid)
        body = self.of_body.get(el.uid)
        if body is not None and body.root is None:
            self._body_tree(el, body, world, kids, depth, collide)
        else:
            here = self._local(el)
            m, w = local @ here, world @ here
            labels, meta = self._labels(el), self._meta(el)
            if el.name or labels or meta or tracks:
                rigid, rest = split_rigid(m)
                child = Node(el.name or el.a.get("name", "") or el.tag, turned(rigid, self.len), labels=labels, metadata=meta)
                if tracks:
                    child.anim = self._sampled(el, tracks, local)
                node.children.append(child)
                node, m = child, rot4(rest)
            self._children(kids, node, m, w, tree, depth + 1, collide)
            self._merge(node)
        self.stack.pop()

    def _body_tree(self, el, body, world, kids, depth, collide):
        """A Transform that a RigidBody moves becomes the root of that body's tree."""
        over = {}
        fields = self.driven.get(el.uid, (None, set()))[1]
        pose = body.x3d_pose
        if "position" in fields:
            over["translation"] = pose[:3, 3]
        if "orientation" in fields:
            over["rotation"] = pose[:3, :3]
        shown = world @ self._local(el, over)
        root = Node(body.name, np.eye(4), labels=self._labels(el), metadata=self._meta(el))
        body.root = root
        if self.moves.get(el.uid):
            self.asset.lose("recorded motion of rigid bodies (the simulator moves them)", el.name)
        inner = inv_rigid(body.x3d_world) @ shown
        self._children(kids, root, inner, shown, body, depth + 1, collide)
        self._merge(root)

    def _merge(self, node):
        """Many copies of one look under one node (cells, bolts, bricks) become one mesh; a few stay apart."""
        by = {}
        for p in node.parts:
            if not p.labels and not p.metadata:
                by.setdefault((id(p.material), p.collide), []).append(p)
        for (_, collide), ps in by.items():
            if len(ps) > MERGE_ABOVE:
                keep = {id(p) for p in ps[1:]}
                ps[0].mesh, ps[0].name = meshes.join([p.mesh for p in ps]), f"{ps[0].name}_x{len(ps)}"
                node.parts = [p for p in node.parts if id(p) not in keep]

    def _shape(self, el, node, local, collide):
        if not el.flag("visible", True):
            self.asset.lose("hidden nodes (visible FALSE)", el.name)
            return
        geo = next((k for k in el.kids if k.role == "geometry" or k.tag in x3d_geometry.READERS), None)
        look = next((k for k in el.kids if k.tag == "Appearance"), None)
        if geo is None:
            return
        mat = self._material(look)
        m = self._mesh(geo, look)
        if m is None or not len(m.tris):
            return
        self.triangles += len(m.tris)
        if self.triangles > MAX_TRIANGLES:
            raise ValueError(f"the scene draws more than {MAX_TRIANGLES:,} triangles")
        m = meshes.moved(m, local[:3, :3], local[:3, 3])
        m = meshes.moved(m, Y2Z * self.len)
        if m.colors is not None and mat is not None and not self._linear(look):
            m = _with(m, colors=srgb(m.colors))
        if m.colors is not None and "base" in mat.textures:               # X3D multiplies the two; UsdPreviewSurface takes one
            c = m.colors.reshape(-1, 3)
            if np.ptp(c, 0).max() > .02:
                self.asset.lose("colours per vertex under a picture (the picture is kept, tinted by their mean)", el.name)
            tint = tuple(round(float(x), 5) for x in np.clip(c.mean(0) * mat.color, 0, 1))
            m = _with(m, colors=None)
            if tint != tuple(mat.color):
                mat = self.tinted.setdefault((id(mat), tint), replace(mat, color=tint, textures=dict(mat.textures)))
        labels = self._labels(el)
        name = el.name or geo.name
        if mat.name == "Material":                                        # a look nobody named is called after its picture or its first shape
            pic = next(iter(mat.textures.values()), None)
            mat.name = (pic.name if pic is not None and pic.name not in ("texture", "pixels") else "") or (name or node.name) + "_look"
        node.parts.append(Part(name or "mesh", m, mat, labels, self._meta(el), collide))

    def _mesh(self, geo, look):
        tt = next((k for k in look.kids if k.tag in ("TextureTransform", "MultiTextureTransform")), None) if look else None
        if tt is None and look:                                           # X3D 4 also allows it beside a material's texture
            tt = None
        if tt is not None and tt.tag == "MultiTextureTransform":
            tt = next((k for k in tt.kids if k.tag == "TextureTransform"), None)
        k = (geo.uid, tt.uid if tt is not None else 0)
        if k not in self.meshes:
            m = x3d_geometry.read(geo, self.asset.lose)
            if m is not None:
                m, _ = meshes.clean(m)
                if tt is not None and m.uvs is not None:
                    c, s, t = tt.vec("center", (0, 0)), tt.vec("scale", (1, 1)), tt.vec("translation", (0, 0))
                    a = tt.num("rotation", 0.0) * self.rad
                    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
                    m = _with(m, uvs=((m.uvs + t + c) @ r.T) * s - c)     # X3D 18.4.8: Tc' = -C S R C T Tc
            self.meshes[k] = m
        return self.meshes[k]

    # --------------------------------------------------------------------------------------- appearance
    def _linear(self, look) -> bool:
        if self.space != "auto":
            return self.space == "linear"
        return bool(look) and any(k.tag == "PhysicalMaterial" for k in look.kids)

    def _material(self, look):
        key = look.uid if look is not None else 0
        if key in self.looks:
            return self.looks[key]
        a = self.asset
        kinds = ("Material", "PhysicalMaterial", "UnlitMaterial", "TwoSidedMaterial")
        el = next((k for k in look.kids if k.tag in kinds and k.role != "backMaterial"), None) if look is not None else None
        lin = (lambda c: tuple(float(x) for x in np.clip(c, 0, None))) if self._linear(look) else (lambda c: tuple(float(x) for x in srgb(np.clip(c, 0, None))))
        m = Material((look.name if look is not None else "") or (el.name if el is not None else "") or "Material")
        if el is None:
            a.assume("shapes without a material are written as matte light grey (X3D draws them unlit white)")
        elif el.tag == "PhysicalMaterial":
            m.color, m.emissive = lin(el.vec("baseColor", (1, 1, 1))), lin(el.vec("emissiveColor", (0, 0, 0)))
            m.metallic, m.roughness = el.num("metallic", 1.0), el.num("roughness", 1.0)
        elif el.tag == "UnlitMaterial":
            m.color, m.emissive, m.roughness = (0.0, 0.0, 0.0), lin(el.vec("emissiveColor", (1, 1, 1))), 1.0
        else:
            if el.tag == "TwoSidedMaterial" and el.flag("separateBackColor", False):
                a.lose("a second colour for back faces (TwoSidedMaterial)")
            m.color, m.emissive = lin(el.vec("diffuseColor", (.8, .8, .8))), lin(el.vec("emissiveColor", (0, 0, 0)))
            m.roughness = math.sqrt(2 / (2 + 128 * min(1.0, max(0.0, el.num("shininess", 0.2)))))
            m.metallic = 0.0
        if el is not None:
            m.opacity = 1.0 - min(1.0, max(0.0, el.num("transparency", 0.0)))
            m.normal_scale, m.occlusion_strength = el.num("normalScale", 1.0), el.num("occlusionStrength", 1.0)
        m.roughness, m.metallic = min(1.0, max(0.0, m.roughness)), min(1.0, max(0.0, m.metallic))
        roles = {"baseTexture": "base", "diffuseTexture": "base", "normalTexture": "normal", "occlusionTexture": "occlusion",
                 "metallicRoughnessTexture": "metallic_roughness", "emissiveTexture": "emissive"}
        if look is not None:
            sources = [(k, "base" if el is None or el.tag != "UnlitMaterial" else "emissive") for k in look.kids if k.role == "texture"]
            sources += [(k, roles.get(k.role)) for k in (el.kids if el is not None else []) if k.tag.endswith("Texture") or k.role in roles]
            for t, slot in sources:
                if slot is None:
                    a.lose(f"{t.role} of a {el.tag}")
                    continue
                tex = self._texture(t)
                if tex is not None:
                    m.textures[slot] = tex
            if "base" in m.textures and el is None:
                m.color = (1.0, 1.0, 1.0)
            mode, cut = (look.a.get("alphaMode") or "AUTO").upper(), look.num("alphaCutoff", 0.5)
            if mode == "MASK":
                m.alpha_cutoff = cut
            for k in look.kids:
                if k.tag in ("ComposedShader", "PackagedShader", "ProgramShader"):
                    a.lose(f"{k.tag} (shader programs)")
                elif k.tag == "FillProperties" and k.flag("hatched", True):
                    a.lose("FillProperties hatching")
            m.labels = self._labels(look)
            if el is not None:
                m.labels = {**self._labels(el), **m.labels}
            nv = self._own(look, "simready:nonvisual") or (self._own(el, "simready:nonvisual") if el is not None else {})
            if nv.get("base"):
                m.nonvisual = (nv["base"][0], (nv.get("coating") or ["none"])[0], tuple(nv.get("attributes") or ["none"]))
        same = repr((m.name if look is not None and look.name else "", m.color, m.roughness, m.metallic, m.opacity, m.emissive, m.alpha_cutoff,
                     sorted((k, id(v)) for k, v in m.textures.items()), m.normal_scale, m.occlusion_strength, m.labels, m.nonvisual))
        m = self.looks[key] = self.same_look.setdefault(same, m)          # equal looks written out again are one material
        return m

    def _texture(self, el):
        if el.uid in self.texs:
            return self.texs[el.uid]
        t, self.texs[el.uid] = None, None
        if el.tag == "MultiTexture":
            inner = [k for k in el.kids if k.tag.endswith("Texture")]
            if len(inner) > 1:
                self.asset.lose("MultiTexture layers after the first")
            t = self._texture(inner[0]) if inner else None
        elif el.tag == "PixelTexture":
            t = self._pixels(el)
        elif el.tag == "ImageTexture":
            t = self._image(strings(el.a.get("url")), el.name or "texture")
        else:
            self.asset.lose(f"{el.tag} (not a still picture in a file)")
        if t is not None and el.tag != "MultiTexture":
            wrap = ["repeat" if el.flag(k, True) else "clamp" for k in ("repeatS", "repeatT")]
            p = next((k for k in el.kids if k.tag == "TextureProperties"), None)
            if p is not None:
                modes = {"REPEAT": "repeat", "CLAMP": "clamp", "CLAMP_TO_EDGE": "clamp", "CLAMP_TO_BOUNDARY": "clamp", "MIRRORED_REPEAT": "mirror"}
                wrap = [modes.get((p.a.get(k) or "REPEAT").upper(), "repeat") for k in ("boundaryModeS", "boundaryModeT")]
            t.wrap = tuple(wrap)
        self.texs[el.uid] = t
        return t

    def _pixels(self, el):
        parts = (el.a.get("image") or "").replace(",", " ").split()
        try:
            w, h, c = (int(x) for x in parts[:3])
            v = np.array([int(x, 0) for x in parts[3:3 + w * h]], dtype=np.uint64)
        except (ValueError, OverflowError):
            w = h = c = 0
            v = np.zeros(0, np.uint64)
        if not (w > 0 and h > 0 and 1 <= c <= 4 and len(v) == w * h):
            self.asset.lose(f"{el.label()}: PixelTexture whose pixels do not match its size")
            return None
        px = np.stack([(v >> np.uint64(8 * (c - 1 - k))) & np.uint64(255) for k in range(c)], 1).astype(np.uint8)
        return Texture(data=png(w, h, c, px.reshape(h, w, c)[::-1].tobytes()), name=el.name or "pixels", ext=".png")

    def _image(self, urls, name):
        for u in urls:
            m = re.match(r"^data:image/([\w.+-]+)?(;base64)?,(.*)$", u, re.S | re.I)
            if m:
                try:
                    data = base64.b64decode(re.sub(r"\s+", "", m[3])) if m[2] else m[3].encode("latin-1")
                except (ValueError, UnicodeEncodeError):
                    continue
                t = self._still(data, name)
                if t:
                    return t
            elif self.base is not None and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", u):
                p = (self.base / u.split("#")[0].split("?")[0]).resolve()
                if p.is_relative_to(self.base) and p.is_file():
                    t = self._still(p.read_bytes(), p.stem)
                    if t:
                        return t
        first = (urls[0][:60] if urls else "(no url)")
        self.asset.lose(f"picture {first}: " + ("no folder was given to look in" if self.base is None else "not a readable picture in the scene's folder; nothing is downloaded"))
        return None

    def _still(self, data, name):
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return Texture(data=data, name=name, ext=".png")
        if data[:3] == b"\xff\xd8\xff":
            return Texture(data=data, name=name, ext=".jpg")
        try:                                                             # GIF, WebP and others: USD readers want PNG or JPEG
            import io

            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                out = io.BytesIO()
                im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB").save(out, "PNG")
            return Texture(data=out.getvalue(), name=name, ext=".png")
        except Exception:  # noqa: BLE001 - no Pillow, or bytes that are no picture: the caller reports it
            return None

    # --------------------------------------------------------------------------------- views and lights
    def _view(self, el, world):
        q = el.vec("orientation", (0, 0, 1, 0))
        m = world @ rot4(axis_angle(q[:3], q[3] * self.rad), el.vec("position", (0, 0, 10)))
        r = split_rigid(m)[0]
        if el.tag == "OrthoViewpoint":
            self.asset.lose("OrthoViewpoint (written as no camera)")
            return
        pose = rot4(Y2Z @ r[:3, :3], Y2Z @ r[:3, 3] * self.len)             # a camera looks along its own -Z on both sides
        self.asset.views.append(View(el.a.get("description") or el.name or "View", pose, el.num("fieldOfView", math.pi / 4) * self.rad))

    def _light(self, el, world):
        kind = {"DirectionalLight": "sun", "PointLight": "point", "SpotLight": "spot"}[el.tag]
        if not el.flag("on", True):
            return
        d = Y2Z @ world[:3, :3] @ el.vec("direction", (0, 0, -1))
        b = basis_from(-d)                                               # +X along -direction; turn it to +Z
        r = np.stack([b[:, 1], b[:, 2], b[:, 0]], 1)
        p = Y2Z @ (world[:3, :3] @ el.vec("location", (0, 0, 0)) + world[:3, 3]) * self.len
        self.asset.lights.append(Light(el.name or el.tag, kind, rot4(r, p), tuple(float(x) for x in el.vec("color", (1, 1, 1))),
                                       el.num("intensity", 1.0), el.num("cutOffAngle", math.pi / 2) * self.rad))

    def _drawn(self) -> int:
        """How many nodes the scene draws with every USE counted, without drawing them: each node is added up once."""
        size, order, todo = {}, [], [self.doc.scene]
        seen = set()
        while todo:
            el = todo.pop()
            if el.uid not in seen:
                seen.add(el.uid)
                order.append(el)
                todo += el.kids
        for _ in range(60):                                              # settles in as many rounds as the scene is deep, usually two
            was = dict(size)
            for el in reversed(order):
                if el.tag in GROUPS or el.tag in ("Scene", "Switch"):
                    size[el.uid] = min(10 ** 9, 1 + sum(size.get(k.uid, 0) for k in el.kids))
                elif el.tag == "Shape":
                    size[el.uid] = 1
            if was == size:
                break
        return size.get(self.doc.scene.uid, 0)

    # ------------------------------------------------------------------------------------------ physics
    def _find_bodies(self):
        """Make the bodies first, so that the scene walk can hang what they move under them."""
        self.of_body, self.bodies, self.free_colliders, self.proxies = {}, {}, [], []
        found = []
        if self._drawn() > MAX_VISITS:
            raise ValueError(f"the scene draws more than {MAX_VISITS:,} nodes; nested USE multiplies them")

        holds = {}                                                       # does anything below a node hold a collection? asked once per node

        def any_below(el):
            if el.uid not in holds:
                holds[el.uid] = False
                holds[el.uid] = any(k.tag == "RigidBodyCollection" or any_below(k) for k in el.kids)
            return holds[el.uid]

        def seek(kids, world, depth):
            for el in kids:
                if el.tag != "RigidBodyCollection" and not any_below(el):
                    continue
                if el.tag == "RigidBodyCollection" and el.target is None:
                    found.append((el, world))
                elif el.tag in GROUPS and depth < 300:
                    seek(el.kids, world @ self._local(el), depth + 1)
                elif el.tag == "Switch":
                    seek(el.kids, world, depth + 1)

        seek(self.doc.scene.kids, np.eye(4), 0)
        placed = {}
        for e in self._named():
            placed.setdefault(e.name.lower(), e)
        for rbc, world in found:
            for el in rbc.of("RigidBody"):
                if el.uid in self.bodies:
                    continue
                b = self._body(el.base, split_rigid(world)[0])
                self.bodies[el.uid] = b
                self.asset.bodies.append(b)
                hit = [k for k, (owner, _) in self.driven.items() if owner is el.base]
                if not hit and el.name:
                    stem = re.sub(r"(?i)^rb[_-]|[_\- ]?(rigid)?body$", "", el.name)
                    t = placed.get(stem.lower()) if stem and stem.lower() != el.name.lower() else None
                    if t is not None and id(t) not in self.of_body:
                        hit = [id(t)]
                        self.asset.assume("which Transform a rigid body moves, matched by name (the file has no ROUTE between them)", el.name)
                for k in hit[:1]:
                    self.of_body[k] = b
                    t = next((f.name for a_, _, f, _ in self.doc.routes if a_ is el.base and id(f) == k), "")
                    if t and el.name == t + "_body":                       # how x3d_out names the pair
                        b.name = t
        return found

    def _named(self):
        seen = set()

        def go(kids, depth):
            for el in kids:
                if el.tag in GROUPS and el.uid not in seen and depth < 300:
                    seen.add(el.uid)
                    if el.name and el.tag in PLACED:
                        yield el.base
                    yield from go(el.kids, depth + 1)

        yield from go(self.doc.scene.kids, 0)

    def _body(self, el, world):
        q, ex = el.vec("orientation", (0, 0, 1, 0)), self._own(el, "simready:physics")
        pose = rot4(axis_angle(q[:3], q[3] * self.rad), el.vec("position", (0, 0, 0)))
        kind = "static" if el.flag("fixed", False) else "kinematic" if (ex.get("kinematic") or [False])[0] else "dynamic"
        b = Body(el.name or "Body", None, kind)
        b.x3d_pose, b.x3d_world = pose, world @ pose
        b.pose = turned(b.x3d_world, self.len)
        if kind != "static":
            if "mass" in el.a and el.num("mass", 0) > 0:
                b.mass, b.mass_source = el.num("mass", 0) * self.kg, "RigidBody.mass"
            if "centerOfMass" in el.a:
                b.com = Y2Z @ el.vec("centerOfMass", (0, 0, 0)) * self.len
            i = el.nums("inertia")
            if len(i) == 9 and np.isfinite(i).all() and b.mass:
                i = i.reshape(3, 3)
                if inertia_ok(i, 1e-3) and not (np.allclose(i, np.eye(3)) and abs(b.mass - 1) > 1e-9):
                    b.inertia = Y2Z @ ((i + i.T) / 2) @ Y2Z.T * self.kg * self.len ** 2
                elif i.any() and not np.allclose(i, np.eye(3)):
                    self.asset.assume(f"{b.name}: the inertia in the file is not one a real body can have; it is computed from the shape instead")
            b.velocity = tuple(Y2Z @ world[:3, :3] @ el.vec("linearVelocity", (0, 0, 0)) * self.len)
            b.spin = tuple(Y2Z @ world[:3, :3] @ el.vec("angularVelocity", (0, 0, 0)) * self.rad)
        b.labels, b.metadata = self._labels(el), self._meta(el)
        for f, d in (("forces", ""), ("torques", "")):
            if el.nums(f).any():
                self.asset.lose(f"{b.name}: constant {f}")
        if not el.flag("useGlobalGravity", True):
            b.metadata.append({"name": "useGlobalGravity", "type": "Boolean", "value": [False]})
        b.x3d = el
        return b

    def _physics(self, rbc, world):
        a = self.asset
        g = Y2Z @ world[:3, :3] @ rbc.vec("gravity", (0, -9.8, 0)) * self.len
        if a.bodies and (rbc is not None):
            a.gravity = tuple(float(x) for x in g + 0.0)
        surfaces, off = {}, set()
        for cc in rbc.of("CollisionCollection"):
            mu, own = cc.vec("frictionCoefficients", (0, 0)), self._own(cc, "simready:physics")
            s = Surface(cc.name or "Surface", float((own.get("staticFriction") or [max(mu)])[0]), float((own.get("dynamicFriction") or [min(mu)])[0]),
                        float(min(1.0, max(0.0, cc.num("bounce", 0.0)))))
            s.static_friction = max(s.static_friction, s.dynamic_friction)
            for e in self._collidables(cc.kids):
                surfaces[e.uid] = s
                if not cc.flag("enabled", True):
                    off.add(e.uid)
        for el in rbc.of("RigidBody"):
            b = self.bodies[el.uid]
            shapes = [k for k in el.kids if k.tag in ("CollidableShape", "CollidableOffset")]
            pose = b.x3d_pose
            # The standard places a collidable in its body's frame. Files written from a running simulation repeat the
            # body's own pose there instead (that is what a physics engine reports); those are recognised and undone.
            m0 = [self._place(s) for s in shapes]
            moved = not np.allclose(pose, np.eye(4), atol=1e-6)
            same = [np.allclose(m, pose, atol=2e-3 + 1e-4 * np.abs(pose).max()) for m in m0]
            in_world = moved and bool(shapes) and all(same) and not self._own(rbc, "simready:physics").get("collisionShapesAreIn")
            if in_world:
                a.assume("collision shapes that repeat their body's own position are taken as centred on the body")
            if b.root is None:
                b.root = Node(b.name)
                b.root.x3d_from_colliders = True
            for s, m in zip(shapes, m0):
                self._collider(s, b, np.eye(4) if in_world else m, surfaces, off)
        for j in rbc.kids:
            if j.tag.endswith("Joint"):
                self._joint(j, split_rigid(world)[0])

    def _collidables(self, kids):
        for k in kids:
            if k.tag == "CollidableShape":
                yield k
            elif k.tag in ("CollidableOffset", "CollisionSpace"):
                yield from self._collidables(k.kids)

    def _place(self, el):
        q = el.vec("rotation", (0, 0, 1, 0))
        return rot4(axis_angle(q[:3], q[3] * self.rad), el.vec("translation", (0, 0, 0)))

    def _collider(self, el, b, m, surfaces, off, surface=None):
        if el.tag == "CollidableOffset":
            for k in el.kids:
                if k.tag in ("CollidableShape", "CollidableOffset"):
                    self._collider(k, b, m @ self._place(k), surfaces, off)
            return
        shape = next((k for k in el.kids if k.tag == "Shape"), None)
        geo = next((k for k in shape.kids if k.tag in x3d_geometry.READERS), None) if shape is not None else None
        if geo is None:
            self.asset.lose(f"{el.label()}: a collision shape without a surface")
            return
        c = self._solid(geo, el.name or "collider", m)
        if c is None:
            return
        ex = self._own(el, "simready:physics")
        c.surface = surfaces.get(el.uid)
        if ex.get("dynamicFriction") or ex.get("staticFriction"):
            d = float((ex.get("dynamicFriction") or ex.get("staticFriction"))[0])
            c.surface = Surface(el.name or "Surface", max(d, float((ex.get("staticFriction") or [d])[0])), d, float((ex.get("restitution") or [0.0])[0]))
        if (ex.get("shape") or [""])[0] == "hull" and c.points is not None:
            c.kind = "hull"
        if (ex.get("shape") or [""])[0] == "capsule" and ex.get("radius") and ex.get("height"):
            c.kind, c.size, c.points, c.tris = "capsule", (float(ex["radius"][0]) * self.len, float(ex["height"][0]) * self.len), None, None
        c.enabled = el.flag("enabled", True) and el.uid not in off
        c.metadata = self._meta(el)
        b.colliders.append(c)
        if getattr(b.root, "x3d_from_colliders", False):                  # nothing else shows this body: draw what it hits with
            self._shape(shape, b.root, m, True)

    def _contact(self, el, world):
        """A collision shape in the scene that no RigidBody owns: a Collision proxy or a loose CollidableShape."""
        if el.tag == "Shape":
            geo = next((k for k in el.kids if k.tag in x3d_geometry.READERS), None)
            rigid, rest = split_rigid(world)
            if geo is not None:
                c = self._solid(geo, el.name or "proxy", rigid)
                if c is not None and not np.allclose(rest, np.eye(3), atol=1e-9):
                    m = meshes.moved(meshes.moved(self._mesh(geo, None), rest), Y2Z * self.len)
                    c = Collider("mesh", (), turned(rigid, self.len), m.points, m.tris, name=el.name or "proxy")
                if c is not None:
                    self.asset.contact.append(c)
        elif el.tag in GROUPS or el.tag in ("CollidableShape", "CollidableOffset"):
            inner = world @ (self._local(el) if el.tag in GROUPS else self._place(el))
            for k in el.kids:
                if k.role != "metadata":
                    self._contact(k, inner)

    def _solid(self, geo, name, m):
        """An X3D shape used for contact, as the exact primitive where there is one."""
        r, s, L = turned(m, self.len), abs, self.len
        n = lambda k, d: s(geo.num(k, d)) * L  # noqa: E731
        if geo.tag == "Box":
            x, y, z = np.abs(geo.vec("size", (2, 2, 2))) * L
            return Collider("box", (x, z, y), r, name=name)
        if geo.tag == "Sphere":
            return Collider("sphere", (n("radius", 1),), r, name=name)
        if geo.tag == "Cylinder":
            return Collider("cylinder", (n("radius", 1), n("height", 2)), r, name=name)
        if geo.tag == "Cone" and geo.num("topRadius", 0) == 0:
            return Collider("cone", (n("bottomRadius", 1), n("height", 2)), r, name=name)
        mesh = self._mesh(geo, None)
        if mesh is None or not len(mesh.tris):
            return None
        mesh = meshes.moved(mesh, Y2Z * L)
        return Collider("mesh", (), r, mesh.points, mesh.tris, name=name)

    def _joint(self, el, world):
        a, J = self.asset, el.base
        ex = self._own(J, "simready:physics")
        who = {k.role: self.bodies.get(k.uid) for k in el.kids if k.tag == "RigidBody"}
        # A joint angle in X3D is that of body1 against body2; USD measures the second body against the first.
        child, parent = who.get("body1"), who.get("body2")
        name = el.name or el.tag
        if child is None and parent is None:
            a.lose(f"{el.label()}: joins no body")
            return
        at = world[:3, :3] @ el.vec("anchorPoint", (0, 0, 0)) + world[:3, 3]
        axis = lambda k, d: Y2Z @ world[:3, :3] @ el.vec(k, d)  # noqa: E731
        kind = lower = upper = None
        frame = np.eye(3)
        if el.tag == "BallJoint":
            kind = "ball"
        elif el.tag == "SingleAxisHingeJoint":
            kind, frame = "hinge", basis_from(axis("axis", (0, 1, 0)))
            lo, hi = el.num("minAngle", -math.pi) * self.rad, el.num("maxAngle", math.pi) * self.rad
            if lo <= hi and not (lo <= -math.pi + 1e-6 and hi >= math.pi - 1e-6):
                lower, upper = lo, hi
        elif el.tag == "SliderJoint":
            kind, frame = "slider", basis_from(axis("axis", (0, 1, 0)))
            lo, hi = el.num("minSeparation", 0.0) * self.len, el.num("maxSeparation", 1.0) * self.len
            if lo <= hi:
                lower, upper = lo, hi
            at = (child or parent).x3d_world[:3, 3]
            if len(ex.get("anchor") or ()) == 3:
                at = world[:3, :3] @ np.array(ex["anchor"], float) + world[:3, 3]
            if lower == upper == 0:
                kind = "fixed"                                            # a slider that cannot slide: X3D's only rigid joint
        elif el.tag in ("UniversalJoint", "DoubleAxisHingeJoint"):
            kind, frame = "universal", basis_from(axis("axis1", (1, 0, 0)))
            y = axis("axis2", (0, 1, 0))
            z = np.cross(frame[:, 0], y)
            if np.linalg.norm(z) > 1e-9:
                z /= np.linalg.norm(z)
                frame = np.stack([frame[:, 0], np.cross(z, frame[:, 0]), z], 1)
            if el.tag == "DoubleAxisHingeJoint":
                kind = "universal"
                lo, hi = el.num("minAngle1", -math.pi) * self.rad, el.num("maxAngle1", math.pi) * self.rad
                if lo <= hi and not (lo <= -math.pi + 1e-6 and hi >= math.pi - 1e-6):
                    lower, upper = lo, hi
                    a.lose(f"{el.label()}: suspension and motor settings")
        else:
            a.lose(f"{el.label()}: a {el.tag} has no counterpart in USD physics")
            return
        drive = {k: float(ex[k][0]) for k in ("stiffness", "damping", "max_force", "target_position", "target_velocity") if ex.get(k)}
        a.joints.append(Joint(name, kind, parent.name if parent else None, child.name if child else None,
                              rot4(frame, Y2Z @ at * self.len), lower, upper, drive or None))


def _with(m, **change):
    from dataclasses import replace
    return replace(m, **change)


def _slerp(keys, q, t):
    if len(keys) == 1:
        return np.tile(q[0], (len(t), 1))
    i = np.clip(np.searchsorted(keys, t, side="right") - 1, 0, len(keys) - 2)
    gap = keys[i + 1] - keys[i]
    f = np.clip((t - keys[i]) / np.where(gap > 0, gap, 1), 0, 1)[:, None]
    w = np.arccos(np.clip((q[i] * q[i + 1]).sum(1), -1, 1))[:, None]
    s = np.sin(w)
    flat = s < 1e-9
    s = np.where(flat, 1, s)
    return np.where(flat, (1 - f) * q[i] + f * q[i + 1], (np.sin((1 - f) * w) * q[i] + np.sin(f * w) * q[i + 1]) / s)


__all__ = ["read_x3d", "El", "srgb", "png", "turned"]
