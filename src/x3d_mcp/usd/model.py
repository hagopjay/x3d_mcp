"""The Asset: what an X3D scene and a USD stage have in common, in SimReady's frame (metres, kilograms, +Z up).

Bodies carry world poses. Nodes form a tree under each body (and one tree for the scenery that belongs to no body);
a node's pose is relative to its parent and rigid, and scale, shear and mirroring are already in the points.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

QI = (1.0, 0.0, 0.0, 0.0)


@dataclass
class Mesh:
    points: np.ndarray                         # (n, 3)
    tris: np.ndarray                           # (m, 3) counter-clockwise seen from outside
    normals: np.ndarray                        # (m, 3, 3) one per corner
    uvs: np.ndarray | None = None              # (m, 3, 2)
    colors: np.ndarray | None = None           # (m, 3, 3) linear RGB, one per corner
    solid: bool = False                        # X3D solid TRUE: back faces need not be drawn


@dataclass
class Texture:
    path: str = ""                             # a file on disk ...
    data: bytes = b""                          # ... or its bytes
    name: str = "texture"
    ext: str = ".png"
    wrap: tuple = ("repeat", "repeat")
    transform: tuple | None = None             # (scale (s, t), rotation radians, translation (s, t)) of the coordinates

    def read(self) -> bytes:
        if self.data:
            return self.data
        with open(self.path, "rb") as f:
            return f.read()


@dataclass
class Material:
    name: str = "Material"
    color: tuple = (0.8, 0.8, 0.8)             # linear RGB
    roughness: float = 0.5
    metallic: float = 0.0
    opacity: float = 1.0
    emissive: tuple = (0.0, 0.0, 0.0)
    alpha_cutoff: float = 0.0
    textures: dict = field(default_factory=dict)   # base, normal, occlusion, metallic_roughness, emissive -> Texture
    normal_scale: float = 1.0
    occlusion_strength: float = 1.0
    labels: dict = field(default_factory=dict)     # taxonomy -> [values]
    nonvisual: tuple | None = None             # (base, coating, (attributes...)) for lidar and radar


@dataclass
class Part:
    name: str
    mesh: Mesh
    material: Material | None = None
    labels: dict = field(default_factory=dict)
    metadata: list = field(default_factory=list)   # nested [{name, type, reference, value | children}]
    collide: bool = True                       # False inside an X3D Collision node that is switched off


@dataclass
class Node:
    name: str
    pose: np.ndarray = field(default_factory=lambda: np.eye(4))
    parts: list = field(default_factory=list)
    children: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)
    metadata: list = field(default_factory=list)
    anim: tuple | None = None                  # (times seconds, positions (k, 3), quaternions (k, 4))

    def walk(self, pose=None):
        """(node, pose of the node in the frame of the tree's root), depth first."""
        pose = self.pose if pose is None else pose @ self.pose
        yield self, pose
        for c in self.children:
            yield from c.walk(pose)


@dataclass
class Surface:
    name: str = "Surface"
    static_friction: float = 0.5
    dynamic_friction: float = 0.5
    restitution: float = 0.0


@dataclass
class Collider:
    kind: str                                  # box, sphere, capsule, cylinder, cone, hull, mesh
    size: tuple = ()                           # box: full x y z; sphere: r; capsule, cylinder, cone: r, h (axis +Z)
    pose: np.ndarray = field(default_factory=lambda: np.eye(4))
    points: np.ndarray | None = None           # hull, mesh
    tris: np.ndarray | None = None
    surface: Surface | None = None
    name: str = "collider"
    enabled: bool = True
    metadata: list = field(default_factory=list)


@dataclass
class Body:
    name: str
    root: Node
    kind: str = "dynamic"                      # dynamic, kinematic, static
    pose: np.ndarray = field(default_factory=lambda: np.eye(4))
    mass: float | None = None
    com: np.ndarray | None = None              # in the body's frame
    inertia: np.ndarray | None = None          # 3x3 about the centre of mass, body axes
    velocity: tuple = (0.0, 0.0, 0.0)
    spin: tuple = (0.0, 0.0, 0.0)              # radians per second, world axes
    colliders: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)
    metadata: list = field(default_factory=list)
    mass_source: str = ""


@dataclass
class Joint:
    name: str
    kind: str                                  # fixed, ball, hinge, slider, universal
    a: str | None                              # body name, None for the world
    b: str | None
    frame: np.ndarray = field(default_factory=lambda: np.eye(4))   # world; +X is the axis (universal: +X on a, +Y on b)
    lower: float | None = None                 # radians or metres
    upper: float | None = None
    drive: dict | None = None                  # SI: stiffness, damping, max_force, target_position, target_velocity


@dataclass
class View:
    name: str
    pose: np.ndarray
    fov: float = 0.7854                        # radians, X3D's meaning: the smaller of the two angles
    near: float = 0.0
    far: float = 0.0


@dataclass
class Light:
    name: str
    kind: str                                  # sun, point, spot
    pose: np.ndarray                           # shines along -Z
    color: tuple = (1.0, 1.0, 1.0)
    intensity: float = 1.0
    cutoff: float = 1.5708


@dataclass
class Asset:
    name: str = "asset"
    title: str = ""
    bodies: list = field(default_factory=list)
    scenery: Node = field(default_factory=lambda: Node("Scenery"))
    joints: list = field(default_factory=list)
    gravity: tuple = (0.0, 0.0, -9.81)
    facts: dict = field(default_factory=dict)      # SimReady provenance, only what the file states
    head: list = field(default_factory=list)       # every <meta> as (name, content)
    labels: dict = field(default_factory=dict)
    forward: tuple | None = None               # unit vector, +Z-up frame
    thumbnail: Texture | None = None
    contact: list = field(default_factory=list)    # colliders the scene states outside any rigid body
    views: list = field(default_factory=list)
    lights: list = field(default_factory=list)
    losses: dict = field(default_factory=dict)     # what could not be carried -> the nodes concerned
    guesses: dict = field(default_factory=dict)    # what the file does not say and was filled in -> where
    source: str = ""

    def lose(self, what: str, who: str = "") -> None:
        self.losses.setdefault(what, []).append(who)

    def assume(self, what: str, who: str = "") -> None:
        self.guesses.setdefault(what, []).append(who)

    @staticmethod
    def _told(d) -> list:
        """One line per kind, with how many nodes it is about and the first few names."""
        out = []
        for what, who in d.items():
            names = list(dict.fromkeys(w for w in who if w))
            tail = ", ".join(names[:3]) + (", ..." if len(names) > 3 else "")
            out.append(what if not names else f"{what}: {tail}" if len(names) < 4 else f"{what}: {len(names)} nodes ({tail})")
        return out

    @property
    def lost(self) -> list:
        return self._told(self.losses)

    @property
    def assumed(self) -> list:
        return self._told(self.guesses)

    def trees(self):
        """(body or None, root node, world pose of the root's frame)."""
        for b in self.bodies:
            yield b, b.root, b.pose
        yield None, self.scenery, np.eye(4)

    def parts(self):
        """(body or None, node, part, world pose of the part's points)."""
        for b, root, base in self.trees():
            for node, pose in root.walk():
                for p in node.parts:
                    yield b, node, p, base @ pose

    def materials(self) -> list:
        seen = {}
        for _, _, p, _ in self.parts():
            if p.material is not None:
                seen.setdefault(id(p.material), p.material)
        return list(seen.values())

    def bounds(self):
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for _, _, p, m in self.parts():
            if len(p.mesh.points):
                w = p.mesh.points @ m[:3, :3].T + m[:3, 3]
                lo, hi = np.minimum(lo, w.min(0)), np.maximum(hi, w.max(0))
        return (lo, hi) if np.isfinite(lo).all() else (np.zeros(3), np.zeros(3))
