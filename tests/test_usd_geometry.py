"""The numpy half of the X3D <-> USD path: shapes, exact mass properties, polygons, NURBS shells, convex pieces."""
import math

import pytest

np = pytest.importorskip("numpy")

from x3d_mcp.usd import meshes, nurbs, polygon  # noqa: E402
from x3d_mcp.usd.complete import complete  # noqa: E402
from x3d_mcp.usd.frames import mat_quat, mats_quats, quat_mat, quats_mats, split_rigid  # noqa: E402
from x3d_mcp.usd.x3d_doc import Document  # noqa: E402
from x3d_mcp.usd.x3d_in import read_x3d  # noqa: E402


def scene(body, head=""):
    return f'<X3D profile="Full" version="4.0"><head>{head}</head><Scene>{body}</Scene></X3D>'


def shape(geometry, look="<Appearance><Material/></Appearance>"):
    return f"<Shape>{look}{geometry}</Shape>"


def one(geometry, **kw):
    a = read_x3d(scene(shape(geometry)), **kw)
    parts = [p for _, _, p, _ in a.parts()]
    assert len(parts) == 1, a.lost
    return parts[0].mesh, a


CUBE = "-1 -1 -1 1 -1 -1 1 1 -1 -1 1 -1 -1 -1 1 1 -1 1 1 1 1 -1 1 1"
CUBE_FACES = "0 3 2 1 -1 4 5 6 7 -1 0 1 5 4 -1 2 3 7 6 -1 1 2 6 5 -1 0 4 7 3 -1"


@pytest.mark.parametrize("geometry, volume, tol", [
    ('<Box size="1 2 3"/>', 6, 1e-12),
    ('<Sphere radius="2"/>', 4 / 3 * math.pi * 8, .02),
    ('<Cylinder radius="1" height="3"/>', 3 * math.pi, .01),
    ('<Cone bottomRadius="1" height="3"/>', math.pi, .01),
    (f'<IndexedFaceSet coordIndex="{CUBE_FACES}"><Coordinate point="{CUBE}"/></IndexedFaceSet>', 8, 1e-12),
    (f'<IndexedQuadSet index="{CUBE_FACES.replace("-1", "")}"><Coordinate point="{CUBE}"/></IndexedQuadSet>', 8, 1e-12),
    ('<Extrusion crossSection="1 1 1 -1 -1 -1 -1 1 1 1" spine="0 0 0 0 5 0"/>', 20, 1e-9),
], ids=["box", "sphere", "cylinder", "cone", "faces", "quads", "extrusion"])
def test_solids_close_and_weigh_what_they_should(geometry, volume, tol):
    m, a = one(geometry)
    m, _ = meshes.clean(m)
    m, _ = meshes.fix_winding(m)
    assert meshes.closed(m.tris)
    assert meshes.solid_properties(m.points, m.tris)[0] == pytest.approx(volume, rel=tol)
    assert not a.lost


def test_box_inertia_is_the_textbook_one():
    b = meshes.box((1, 2, 3))
    v, c, i = meshes.solid_properties(b.points + 5, b.tris)
    assert np.allclose(c, 5) and np.allclose(np.diag(i), [v / 12 * 13, v / 12 * 10, v / 12 * 5])


def test_a_concave_face_is_filled_not_fanned():
    m, _ = one('<IndexedFaceSet solid="false" coordIndex="0 1 2 3 4 5 -1"><Coordinate point="0 0 0 3 0 0 3 1 0 1 1 0 1 3 0 0 3 0"/></IndexedFaceSet>')
    assert meshes.surface_properties(m.points, m.tris)[0] == pytest.approx(5)


def test_indices_past_the_end_are_named_not_read():
    a = read_x3d(scene(shape('<IndexedTriangleSet index="0 1 2 0 1 99"><Coordinate point="0 0 0 1 0 0 0 1 0"/></IndexedTriangleSet>')))
    assert [len(p.mesh.tris) for _, _, p, _ in a.parts()] == [1]
    assert "points which do not exist" in a.lost[0] or "do not exist" in a.lost[0]


def test_lines_and_text_are_listed_as_lost():
    a = read_x3d(scene(shape('<Box/>') + shape('<IndexedLineSet coordIndex="0 1 -1"><Coordinate point="0 0 0 1 0 0"/></IndexedLineSet>') + shape('<Text string=\'"hi"\'/>')))
    assert any("IndexedLineSet" in x or "lines" in x for x in a.lost) and any("text" in x.lower() for x in a.lost)


# ------------------------------------------------------------------------------------------------ polygons
def circle(n, r=1.0, at=(0, 0)):
    a = np.arange(n) * 2 * np.pi / n
    return np.stack([r * np.cos(a) + at[0], r * np.sin(a) + at[1]], 1)


SQUARE = np.array([[0, 0], [1, 0], [1, 1], [0, 1.0]])


def covered(loops):
    use, t, off = polygon.triangulate(loops)
    p = np.concatenate(loops)[use]
    e = p[t]
    a = ((e[:, 1, 0] - e[:, 0, 0]) * (e[:, 2, 1] - e[:, 0, 1]) - (e[:, 1, 1] - e[:, 0, 1]) * (e[:, 2, 0] - e[:, 0, 0])) / 2
    assert (a > 0).all()
    return a.sum(), off, len(t)


def test_a_plate_with_a_hundred_holes_in_rows():
    holes = [circle(24, .02, (x / 11, y / 11))[::-1 if x % 2 else 1] for x in range(1, 11) for y in range(1, 11)]
    area, off, n = covered([SQUARE, *holes])
    assert off < 1e-12 and area == pytest.approx(1 - 100 * abs(polygon.area(holes[0])))
    assert n == 4 + 2400 + 2 * 100 - 2


def test_islands_inside_holes():
    area, off, _ = covered([SQUARE * .1 + .45, SQUARE, SQUARE * .5 + .25, SQUARE * .8 + .1])
    assert off < 1e-12 and area == pytest.approx(1 - .64 + .25 - .01)


@pytest.mark.parametrize("seed", range(12))
def test_random_stars_are_covered_exactly(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(8, 200))
    a = (np.arange(n) + rng.uniform(0, .9, n)) * 2 * np.pi / n
    r = rng.uniform(.3, 1, n)
    area, off, t = covered([np.stack([r * np.cos(a), r * np.sin(a)], 1), circle(7, .1)])
    assert off < 1e-9 and t == n + 7


# ------------------------------------------------------------------------------------------------ NURBS
W = math.sqrt(.5)
RIM = [(1, 0, 1), (W, W, W), (0, 1, 1), (-W, W, W), (-1, 0, 1), (-W, -W, W), (0, -1, 1), (W, -W, W), (1, 0, 1)]      # x w, y w, w
KNOT = "0 0 0 1 1 2 2 3 3 4 4 4"


def nurbs_can(side_tessellation=8, rim_tessellation=11, height=2.0):
    """A closed cylinder as a CAD kernel writes it: a trimmed wall and two trimmed lids, each with its own copy of the rims."""
    wall = " ".join(f"{x} {y} {z * w}" for z in (0, height) for x, y, w in RIM)
    weights = " ".join(str(w) for _ in range(2) for *_, w in RIM)
    line = lambda a, b, t=1: f'<NurbsCurve2D controlPoint="{a[0]} {a[1]} {b[0]} {b[1]}" order="2" knot="0 0 1 1" tessellation="{t}"/>'  # noqa: E731
    out = [f'<NurbsTrimmedSurface uDimension="9" vDimension="2" uOrder="3" vOrder="2" uKnot="{KNOT}" vKnot="0 0 1 1" weight="{weights}">'
           f'<CoordinateDouble containerField="controlPoint" point="{wall}"/><Contour2D containerField="trimmingContour">'
           f'{line((0, 0), (4, 0), side_tessellation)}{line((4, 0), (4, 1))}{line((4, 1), (0, 1), side_tessellation)}{line((0, 1), (0, 0))}</Contour2D></NurbsTrimmedSurface>']
    rim = " ".join(f"{(x / w + 2) / 4 * w} {(y / w + 2) / 4 * w}" for x, y, w in RIM)
    for z in (0, height):
        out.append(f'<NurbsTrimmedSurface uDimension="2" vDimension="2" uOrder="2" vOrder="2" uKnot="0 0 1 1" vKnot="0 0 1 1">'
                   f'<CoordinateDouble containerField="controlPoint" point="-2 -2 {z} 2 -2 {z} -2 2 {z} 2 2 {z}"/><Contour2D containerField="trimmingContour">'
                   f'<NurbsCurve2D controlPoint="{rim}" weight="{" ".join(str(w) for *_, w in RIM)}" order="3" knot="{KNOT}" tessellation="{rim_tessellation}"/></Contour2D></NurbsTrimmedSurface>')
    return "".join(f'<CADFace DEF="f{i}" containerField="children">{shape(g)}</CADFace>' for i, g in enumerate(out))


@pytest.mark.parametrize("side, rim", [(8, 11), (40, 12), (1, 64)])
def test_cad_faces_are_sewn_into_a_closed_solid(side, rim):
    a = read_x3d(scene(f'<CADAssembly><CADPart DEF="can">{nurbs_can(side, rim)}</CADPart></CADAssembly>'))
    parts = [p for _, _, p, _ in a.parts()]
    assert len(parts) == 1, "the faces of one part and one look are one mesh"
    m, _ = meshes.fix_winding(parts[0].mesh)
    assert meshes.closed(m.tris), "edges sampled differently on their two faces must still meet"
    assert meshes.solid_properties(m.points, m.tris)[0] == pytest.approx(2 * math.pi, rel=.01)


def test_nurbs_control_points_come_multiplied_by_their_weights():
    """X3D browsers and CAD exporters agree on this; read the other way a cylinder is a bumpy octagon."""
    wall = " ".join(f"{x} {y} {z * w}" for z in (0, 1) for x, y, w in RIM)
    weights = " ".join(str(w) for _ in range(2) for *_, w in RIM)
    doc = Document(scene(shape(f'<NurbsPatchSurface uDimension="9" vDimension="2" uOrder="3" vOrder="2" uKnot="{KNOT}" vKnot="0 0 1 1" weight="{weights}">'
                               f'<CoordinateDouble containerField="controlPoint" point="{wall}"/></NurbsPatchSurface>')))
    el = next(e for e in doc.scene.walk() if e.tag == "NurbsPatchSurface")
    m = nurbs.surface(el, lambda *_: None)
    assert np.allclose(np.hypot(m.points[:, 0], m.points[:, 1]), 1, atol=1e-12)
    n = m.normals.reshape(-1, 3)
    p = m.points[m.tris].reshape(-1, 3)
    assert np.allclose(np.abs((n[:, :2] * p[:, :2]).sum(1)), 1, atol=1e-6), "normals are the surface's own, not the triangles'"


# ------------------------------------------------------------------------------------------------ convex pieces, frames
def test_convex_pieces_follow_a_ring_better_than_its_hull():
    m, _ = one('<Extrusion solid="false" convex="false" crossSection="2 2 2 -2 -2 -2 -2 2 2 2 1 1 -1 1 -1 -1 1 -1 1 1 2 2" spine="0 0 0 0 1 0"/>')
    m, _ = meshes.clean(m)
    whole = meshes.hull_volume(meshes.hull(m.points))
    pieces = meshes.compound(m.points, m.tris, .03, 12)
    assert whole == pytest.approx(16) and sum(meshes.hull_volume(h) for h in pieces) < 13.5
    for q, t in pieces:
        c = q.mean(0)
        assert ((np.cross(q[t[:, 1]] - q[t[:, 0]], q[t[:, 2]] - q[t[:, 0]]) * (q[t[:, 0]] - c)).sum(1) >= -1e-9).all()


def test_split_rigid_puts_scale_and_mirroring_in_the_rest():
    rng = np.random.default_rng(3)
    for m in rng.normal(size=(20, 3, 3)):
        a = np.eye(4)
        a[:3, :3] = m
        rigid, rest = split_rigid(a)
        assert np.linalg.det(rigid[:3, :3]) == pytest.approx(1) and np.allclose(rigid[:3, :3] @ rest, m)


def test_many_rotations_at_once_agree_with_one_at_a_time():
    q = np.random.default_rng(4).normal(size=(50, 4))
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    m = quats_mats(q)
    assert np.allclose(m, [quat_mat(x) for x in q])
    assert np.allclose(np.abs((mats_quats(m) * np.array([mat_quat(x) for x in m])).sum(1)), 1)


# ------------------------------------------------------------------------------------------------ filling in
def test_masses_come_from_what_the_file_says_first():
    part = lambda n, kg="", at=0: f'<Transform DEF="{n}" translation="{at} 0 0"><MetadataSet name="p">{kg}</MetadataSet>{shape("<Box size=%r/>" % "1 1 1")}</Transform>'  # noqa: E731
    kg = lambda v, n="massKg": f'<MetadataDouble name="{n}" value="{v}"/>'  # noqa: E731
    a = complete(read_x3d(scene(f'<Transform DEF="T">{part("a", kg(3))}{part("b", kg(1000, "massG"), 4)}</Transform>'.replace("massG", "massKg"))))
    b = a.bodies[0]
    assert b.mass == pytest.approx(1003) and "2 stated part masses" in b.mass_source
    assert b.com[0] == pytest.approx(4 * 1000 / 1003) and b.kind == "dynamic"
    a = complete(read_x3d(scene(part("a"))), density=7850)
    assert a.bodies[0].mass == pytest.approx(7850)
    a = complete(read_x3d(scene(part("a"))))
    assert a.bodies[0].mass == pytest.approx(1000) and any("density" in x for x in a.assumed), "a guess is always named"


def test_big_things_stand_still_unless_told():
    big = scene(shape('<Box size="30 3 30"/>'))
    assert complete(read_x3d(big)).bodies[0].kind == "static"
    assert complete(read_x3d(big), kind="dynamic").bodies[0].kind == "dynamic"
    with pytest.raises(ValueError):
        complete(read_x3d(big), kind="floating")
    with pytest.raises(ValueError, match="exactly one moving body"):
        complete(read_x3d(big), mass=3)
