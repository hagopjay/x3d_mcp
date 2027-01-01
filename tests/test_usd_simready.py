"""X3D <-> USD SimReady: reader, writer, the way back, the comparison, the tools and the command line.

NVIDIA's validator and MuJoCo are optional; the tests that need them skip without them. Everything else needs usd-core."""
import copy
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pxr", reason="usd extra not installed")

from pxr import Sdf, Usd, UsdGeom, UsdPhysics, UsdShade  # noqa: E402

from x3d_mcp.mcp_compat import FastMCP, call_tool  # noqa: E402
from x3d_mcp.tools import usd_simready  # noqa: E402
from x3d_mcp.transfer import blobs  # noqa: E402
from x3d_mcp.usd import __main__ as cli  # noqa: E402
from x3d_mcp.usd import cross, judge  # noqa: E402
from x3d_mcp.usd.compare import compare  # noqa: E402
from x3d_mcp.usd.complete import complete  # noqa: E402
from x3d_mcp.usd.usd_in import read_usd  # noqa: E402
from x3d_mcp.usd.usd_out import write_usd  # noqa: E402
from x3d_mcp.usd.x3d_in import read_x3d  # noqa: E402
from x3d_mcp.validation.semantic import semantic_diagnostics  # noqa: E402
from x3d_mcp.validation.validate import validate_xml  # noqa: E402

FACTS = {"author": "Example Studio", "license": "CC-BY-4.0", "category": "cart", "qcode": "Q42177"}


def png(rgb=(200, 40, 20)):
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + bytes(rgb) * 4 for _ in range(4)))) + chunk(b"IEND", b""))


def scene(body, head=""):
    return (f'<X3D profile="Full" version="4.0"><head><meta name="title" content="cart.x3d"/>{head}</head><Scene>{body}</Scene></X3D>')


CART = scene("""
<WorldInfo title="Cart"/>
<Viewpoint DEF="Front" description="Front" position="0 1 5"/>
<Transform DEF="Bed" translation="0 .5 0"><MetadataSet name="simready"><MetadataSet containerField="value" name="semantics:labels">
  <MetadataString containerField="value" name="class" value='"cart" "bed"'/></MetadataSet>
  <MetadataString containerField="value" name="note" value='"flat &amp; long"'/></MetadataSet>
 <Shape DEF="BedShape"><Appearance DEF="Paint"><PhysicalMaterial baseColor=".8 .1 .1" roughness=".4" metallic="0"><ImageTexture containerField="baseTexture" url='"wood.png"'/></PhysicalMaterial></Appearance>
  <Box size="1 .1 2"/></Shape>
 <Transform DEF="Flag" translation="0 .5 .9"><Shape><Appearance DEF="Red"><Material diffuseColor="1 0 0" transparency=".5"/></Appearance><Box size=".02 .8 .02"/></Shape></Transform>
</Transform>
<Transform DEF="Wheel" translation=".6 .3 0" rotation="0 1 0 .3"><Shape DEF="WheelShape"><Appearance DEF="Tyre"><Material diffuseColor=".1 .1 .1"/></Appearance>
  <Cylinder radius=".3" height=".1"/></Shape></Transform>
<Transform DEF="Spinner"><Shape><Appearance USE="Red"/><Sphere radius=".05"/></Shape></Transform>
<TimeSensor DEF="Clock" cycleInterval="2" loop="true"/>
<PositionInterpolator DEF="Move" key="0 .5 1" keyValue="0 2 0 1 2 0 0 2 0"/>
<ROUTE fromNode="Clock" fromField="fraction_changed" toNode="Move" toField="set_fraction"/>
<ROUTE fromNode="Move" fromField="value_changed" toNode="Spinner" toField="set_translation"/>
<RigidBodyCollection DEF="Physics" gravity="0 -9.81 0">
 <RigidBody containerField="bodies" DEF="BedBody" position="0 .5 0" mass="20" inertia="7 0 0 0 8 0 0 0 2" centerOfMass="0 .01 0">
  <CollidableShape containerField="geometry" DEF="BedHit"><Shape><Box size="1 .1 2"/></Shape></CollidableShape></RigidBody>
 <RigidBody containerField="bodies" DEF="WheelBody" position=".6 .3 0" orientation="0 1 0 .3" mass="3" inertia=".07 0 0 0 .13 0 0 0 .07">
  <CollidableShape containerField="geometry" DEF="WheelHit"><Shape><Cylinder radius=".3" height=".1"/></Shape></CollidableShape></RigidBody>
 <CollisionCollection containerField="collider" bounce=".2" frictionCoefficients=".6 .7"><CollidableShape containerField="collidables" USE="BedHit"/></CollisionCollection>
 <SingleAxisHingeJoint containerField="joints" DEF="Axle" anchorPoint=".6 .3 0" axis="1 0 0" minAngle="-1" maxAngle="2">
  <RigidBody containerField="body1" USE="WheelBody"/><RigidBody containerField="body2" USE="BedBody"/></SingleAxisHingeJoint>
</RigidBodyCollection>
<ROUTE fromNode="BedBody" fromField="position" toNode="Bed" toField="translation"/><ROUTE fromNode="BedBody" fromField="orientation" toNode="Bed" toField="rotation"/>
<ROUTE fromNode="WheelBody" fromField="position" toNode="Wheel" toField="translation"/><ROUTE fromNode="WheelBody" fromField="orientation" toNode="Wheel" toField="rotation"/>
""")


@pytest.fixture(autouse=True)
def _stdio(monkeypatch):
    for n in [n for n in os.environ if n.startswith(("X3D_MCP_BLOB", "X3D_MCP_ALLOWED"))] + ["MCP_TRANSPORT"]:
        monkeypatch.delenv(n, raising=False)
    blobs.reset()
    yield
    blobs.reset()


@pytest.fixture(scope="module")
def cart(tmp_path_factory):
    d = tmp_path_factory.mktemp("cart")
    (d / "wood.png").write_bytes(png())
    (d / "cart.x3d").write_text(CART)
    asset = complete(read_x3d(CART, d, source="cart.x3d"))
    asset.facts.update(cross.clean_facts(FACTS))
    rep = write_usd(asset, d / "usd", stage=True)
    return d, asset, rep


# --------------------------------------------------------------------------------------------- X3D -> USD
def test_the_usd_says_what_the_x3d_said(cart):
    _, _, rep = cart
    st = Usd.Stage.Open(rep["usd"])
    assert UsdGeom.GetStageUpAxis(st) == "Z" and UsdGeom.GetStageMetersPerUnit(st) == 1 and UsdPhysics.GetStageKilogramsPerUnit(st) == 1
    prims = {p.GetName(): p for p in st.Traverse()}
    assert UsdPhysics.MassAPI(next(p for p in st.Traverse() if p.HasAPI(UsdPhysics.RigidBodyAPI) and "ed" in p.GetName())).GetMassAttr().Get() == 20
    x = UsdGeom.XformCache()
    bed = next(p for p in st.Traverse() if p.HasAPI(UsdPhysics.RigidBodyAPI) and "ed" in p.GetName())
    assert np.allclose(x.GetLocalToWorldTransform(bed).ExtractTranslation(), (0, 0, .5)), "half a metre up is +Z in USD"
    j = UsdPhysics.RevoluteJoint(prims["Axle"])
    assert j.GetLowerLimitAttr().Get() == pytest.approx(np.degrees(-1)) and j.GetUpperLimitAttr().Get() == pytest.approx(np.degrees(2))
    assert [t.pathString.split("/")[-1].lower()[:3] for t in (*j.GetBody0Rel().GetTargets(), *j.GetBody1Rel().GetTargets())] == ["bed", "whe"]
    surfaces = [UsdPhysics.MaterialAPI(p) for p in st.Traverse() if p.HasAPI(UsdPhysics.MaterialAPI)]
    assert any(s.GetStaticFrictionAttr().Get() == pytest.approx(.7) and s.GetDynamicFrictionAttr().Get() == pytest.approx(.6)
               and s.GetRestitutionAttr().Get() == pytest.approx(.2) for s in surfaces)
    md = st.GetRootLayer().customLayerData["SimReady_Metadata"]
    assert md["author"] == "Example Studio" and md["qcode"] == "Q42177" and md["rigid_body_count"] == 2 and md["mass"] == 23
    assert not rep["missing_facts"]


def test_every_engine_has_its_switch_and_all_are_off(cart):
    st = Usd.Stage.Open(cart[2]["usd"])
    root = st.GetDefaultPrim()
    assert set(root.GetVariantSets().GetNames()) == {"PhysX", "Newton", "MuJoCo"}
    assert all(root.GetVariantSet(n).GetVariantSelection() == "Disabled" for n in ("PhysX", "Newton", "MuJoCo"))
    root.GetVariantSet("MuJoCo").SetVariantSelection("Enabled")
    hit = [p for p in st.Traverse() if p.HasAPI(UsdPhysics.CollisionAPI)]
    assert hit and all("MjcCollisionAPI" in str(p.GetMetadata("apiSchemas")) for p in hit)


def test_the_folder_stands_alone(cart, tmp_path):
    """Every path in it is relative: moved elsewhere, it still opens with its pictures."""
    shutil.copytree(cart[2]["folder"], tmp_path / "moved")
    a = read_usd(next((tmp_path / "moved").glob("*.usd")))
    assert not [x for x in a.lost if "missing" in x]
    assert {m.name: list(m.textures) for m in a.materials()}["Paint"] == ["base"]
    text = "".join(Sdf.Layer.FindOrOpen(str(p)).ExportToString() for p in Path(cart[2]["folder"]).rglob("*.usd*") if p.suffix != ".png")
    assert str(cart[0]) not in text


def test_material_labels_views_motion_and_metadata_cross(cart):
    a = read_usd(cart[2]["usd"])
    looks = {m.name: m for m in a.materials()}
    assert looks["Red"].opacity == pytest.approx(.5) and looks["Paint"].roughness == pytest.approx(.4)
    assert looks["Paint"].color == pytest.approx((.8, .1, .1), abs=1e-5), "PhysicalMaterial is linear already"
    assert looks["Tyre"].color[0] == pytest.approx(.01002, abs=1e-4), "a classic Material is sRGB and USD is linear"
    assert next(iter(looks["Paint"].textures.values())).read() == png(), "the picture's bytes are untouched"
    bed = next(b for b in a.bodies if b.name.startswith("Bed"))
    found = {**bed.labels, **bed.root.labels}
    assert found["class"] == ["cart", "bed"]
    assert "flat & long" in repr([n.metadata for n, _ in bed.root.walk()] + [bed.metadata])
    assert [v.name for v in a.views] == ["Front"]
    t, pos, _ = next(n.anim for _, r, _ in a.trees() for n, _ in r.walk() if n.anim)
    assert t[-1] == pytest.approx(2, abs=.05) and np.allclose(pos[np.argmin(abs(t - 1))], (1, 0, 2), atol=1e-6)


def test_there_and_back_agrees_on_everything(cart):
    d, asset, rep = cart
    there = read_usd(rep["usd"])
    r = compare(asset, there)
    assert r["same"], r["changed"]
    text, files, report = cross.to_x3d(rep["usd"], d / "back")
    assert report["read_back"]["agrees"], report["read_back"]["changed"]
    assert validate_xml(text)["valid"] is True
    bad = [x for x in semantic_diagnostics(text) if x.level != "info"]
    assert not bad, bad[:3]
    again = compare(asset, read_x3d(text, d / "back"))
    assert again["same"], again["changed"]


def shift(b):
    b.bodies[0].pose = b.bodies[0].pose.copy()
    b.bodies[0].pose[0, 3] += .01


CHANGES = {
    "mass": lambda b: setattr(b.bodies[0], "mass", b.bodies[0].mass * 1.01),
    "place": shift,
    "centre of mass": lambda b: setattr(b.bodies[0], "com", b.bodies[0].com + .005),
    "inertia": lambda b: setattr(b.bodies[0], "inertia", b.bodies[0].inertia * 1.05),
    "joint limit": lambda b: setattr(b.joints[0], "upper", b.joints[0].upper + .02),
    "joint ends": lambda b: (setattr(b.joints[0], "a", b.joints[0].b), setattr(b.joints[0], "b", None)),
    "a collider": lambda b: b.bodies[0].colliders.pop(),
    "friction": lambda b: setattr(b.bodies[0].colliders[0].surface, "static_friction", .1),
    "colour": lambda b: setattr(b.materials()[0], "color", (.3, .3, .3)),
    "picture": lambda b: [m.textures.clear() for m in b.materials()],
    "a shape": lambda b: next(b.parts())[2].mesh.points.__imul__(1.01),
    "label": lambda b: [n.labels.clear() for _, r, _ in b.trees() for n, _ in r.walk()] + [x.labels.clear() for x in b.bodies],
    "metadata": lambda b: [n.metadata.clear() for _, r, _ in b.trees() for n, _ in r.walk()] + [x.metadata.clear() for x in b.bodies],
    "author": lambda b: b.facts.update(author="someone else"),
    "gravity": lambda b: setattr(b, "gravity", (0, 0, -1.62)),
    "motion": lambda b: [setattr(n, "anim", (n.anim[0], n.anim[1] + .05, n.anim[2])) for _, r, _ in b.trees() for n, _ in r.walk() if n.anim],
    "view": lambda b: b.views.clear(),
}


@pytest.mark.parametrize("what", CHANGES)
def test_the_comparison_notices(cart, what):
    """A check that cannot fail proves nothing: each thing it claims to compare is changed once."""
    b = copy.deepcopy(read_usd(cart[2]["usd"]))
    assert compare(cart[1], b)["same"]
    CHANGES[what](b)
    assert not compare(cart[1], b)["same"], f"a changed {what} went unnoticed"


def test_only_our_own_folder_is_ever_replaced(cart, tmp_path):
    asset = cart[1]
    (tmp_path / "cart").mkdir()
    (tmp_path / "cart" / "thesis.txt").write_text("years of work")
    with pytest.raises(Exception, match="."):
        write_usd(asset, tmp_path, name="cart", overwrite=True)
    assert (tmp_path / "cart" / "thesis.txt").read_text() == "years of work"
    write_usd(asset, tmp_path, name="mine")
    with pytest.raises(FileExistsError):
        write_usd(asset, tmp_path, name="mine")
    b = copy.deepcopy(asset)
    b.bodies[0].mass = 77.0
    rep = write_usd(b, tmp_path, name="mine", overwrite=True)
    assert read_usd(rep["usd"]).bodies[0].mass == 77, "a rewritten file is read anew, not from memory"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cart", "mine"], "nothing half-written is left"


def test_what_is_assumed_and_missing_is_said(tmp_path):
    r = cross.to_usd(scene('<Shape><Box size="1 1 1"/></Shape>'), tmp_path, check=False, trial=False)
    assert set(r["missing_facts"]) >= {"author", "category", "qcode"} and r["read_back"]["agrees"]
    assert any("weigh" in x or "density" in x for x in r["assumed"])
    assert any("Never invent" in x for x in r["next"]) and any("mass" in x.lower() for x in r["next"])


def test_fixed_scenery_uses_the_mesh_it_shows_as_its_collider(tmp_path):
    hill = '<Shape><IndexedFaceSet solid="false" coordIndex="0 1 2 3 -1 3 2 4 -1"><Coordinate point="0 0 0 0 0 40 40 0 40 40 9 0 50 0 40"/></IndexedFaceSet></Shape>'
    r = cross.to_usd(scene(hill), tmp_path, check=False)
    assert r["moving_bodies"] == 0 and r["trial"]["ok"] is None
    st = Usd.Stage.Open(r["usd"])
    meshes = [p for p in st.Traverse() if p.IsA(UsdGeom.Mesh)]
    assert len(meshes) == 1 and meshes[0].HasAPI(UsdPhysics.CollisionAPI)


# --------------------------------------------------------------------------------------------- hard X3D
def test_prototypes_use_and_inline(tmp_path):
    (tmp_path / "part.x3d").write_text(scene('<Shape><Box size="1 1 1"/></Shape>'))
    a = read_x3d(scene("""
      <ProtoDeclare name="Post"><ProtoInterface><field name="h" accessType="initializeOnly" type="SFVec3f" value="1 1 1"/></ProtoInterface>
        <ProtoBody><Shape><Box><IS><connect nodeField="size" protoField="h"/></IS></Box></Shape></ProtoBody></ProtoDeclare>
      <ProtoInstance name="Post"><fieldValue name="h" value="2 4 6"/></ProtoInstance>
      <Transform translation="10 0 0"><Group DEF="G"><Inline url='"part.x3d"'/></Group></Transform><Transform translation="20 0 0" scale="-2 1 1"><Group USE="G"/></Transform>"""), tmp_path)
    lo, hi = a.bounds()
    assert np.allclose(lo, (-1, -3, -2)) and np.allclose(hi, (21, 3, 2)) and len(list(a.parts())) == 3 and not a.lost
    for _, _, p, m in a.parts():
        q = p.mesh.points
        v = np.einsum("ij,ij->", q[p.mesh.tris[:, 0]], np.cross(q[p.mesh.tris[:, 1]], q[p.mesh.tris[:, 2]]))
        assert v > 0, "a mirrored part must not turn inside out"


@pytest.mark.parametrize("url", ["../secret.x3d", "/etc/hostname", "file:///etc/hostname", "http://127.0.0.1:9/x.x3d", "%2e%2e/secret.x3d"])
def test_a_scene_reads_nothing_outside_its_folder(tmp_path, url):
    (tmp_path / "secret.x3d").write_text(scene('<Shape><Box size="9 9 9"/></Shape>'))
    (tmp_path / "secret.png").write_bytes(png())
    (tmp_path / "in").mkdir()
    a = read_x3d(scene(f"""<Inline url='"{url}"'/><Shape><Appearance><Material/><ImageTexture url='"{url.replace("x3d", "png")}"'/></Appearance><Box/></Shape>"""), tmp_path / "in")
    assert len(list(a.parts())) == 1 and not a.materials()[0].textures and any("Inline" in x for x in a.lost)
    b = read_x3d(scene(f"""<Inline url='"{url}"'/><Shape><Box/></Shape>"""))
    assert len(list(b.parts())) == 1


def test_hostile_documents_are_refused_quickly(tmp_path):
    bomb = "".join(f'<Group DEF="G{i}">' + (f'<Group USE="G{i - 1}"/>' * 10 if i else "<Shape><Box/></Shape>") + "</Group>" for i in range(12))
    with pytest.raises(ValueError, match="more than"):
        read_x3d(scene(bomb))
    (tmp_path / "me.x3d").write_text(scene("""<Inline url='"me.x3d"'/>"""))
    with pytest.raises(ValueError, match="nested|itself"):
        read_x3d((tmp_path / "me.x3d").read_text(), tmp_path)
    for declared in ('SYSTEM "file:///etc/hostname"', '"boom"'):
        entity = f'<!DOCTYPE X3D [<!ENTITY x {declared}>]>' + scene('<WorldInfo title="&x;"/><Shape><Box/></Shape>')
        for data in (entity, entity.encode("utf-16"), '<?xml version="1.0" encoding="UTF-16"?>'.encode("utf-16") + entity.encode("utf-16")[2:]):
            with pytest.raises(ValueError, match="entities"):
                read_x3d(data)
            with pytest.raises(ValueError, match="entities"):
                cross.annotate(data, {"author": "A"})
    assert len(list(read_x3d(scene("<Shape><Box/></Shape>").encode("utf-16")).parts())) == 1
    latin = b'<?xml version="1.0" encoding="ISO-8859-1"?>' + scene('<WorldInfo title="caf\xe9"/><Shape><Box/></Shape>').replace("cart.x3d", "").encode("latin-1")
    assert read_x3d(latin).title.startswith("caf\xe9")
    for junk in ("", "not xml", "<X3D/>", "<html><body/></html>", "{}"):
        with pytest.raises(ValueError):
            read_x3d(cross.text_of(junk))


def test_colours_are_read_as_the_file_says():
    look = lambda c: f'<Shape><Appearance><PhysicalMaterial baseColor="{c}"/></Appearance><Box/></Shape>'  # noqa: E731
    first = lambda *a, **k: read_x3d(*a, **k).materials()[0].color[0]  # noqa: E731
    assert first(scene(look(".5 .5 .5"))) == pytest.approx(.5)
    assert first(scene(look(".5 .5 .5")), colors="srgb") == pytest.approx(.21404, abs=1e-4)
    assert first(scene(look(".5 .5 .5"), '<meta name="simready:colorspace" content="srgb"/>')) == pytest.approx(.21404, abs=1e-4)


# --------------------------------------------------------------------------------------------- USD from elsewhere
def foreign(path, up="Y", units=.01):
    """A crate as another tool writes it: centimetres, +Y up, a Cube with a scale, a payload of grams."""
    st = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(st, up)
    UsdGeom.SetStageMetersPerUnit(st, units)
    UsdPhysics.SetStageKilogramsPerUnit(st, .001)
    w = UsdGeom.Xform.Define(st, "/World")
    st.SetDefaultPrim(w.GetPrim())
    x = UsdGeom.Xform.Define(st, "/World/Crate")
    x.AddTranslateOp().Set((0, 100, 0) if up == "Y" else (0, 0, 100))
    UsdPhysics.RigidBodyAPI.Apply(x.GetPrim())
    UsdPhysics.MassAPI.Apply(x.GetPrim()).CreateMassAttr(5000)
    c = UsdGeom.Cube.Define(st, "/World/Crate/Box")
    c.CreateSizeAttr(2)
    c.AddScaleOp().Set((50, 25, 10) if up == "Y" else (50, 10, 25))
    UsdPhysics.CollisionAPI.Apply(c.GetPrim())
    k = UsdGeom.Cylinder.Define(st, "/World/Crate/Pin")
    k.CreateAxisAttr("X")
    k.CreateRadiusAttr(5)
    k.CreateHeightAttr(40)
    k.AddTranslateOp().Set((0, 40, 0) if up == "Y" else (0, 0, 40))
    st.GetRootLayer().Save()
    return path


@pytest.mark.parametrize("up", ["Y", "Z"])
def test_a_usd_in_centimetres_and_grams_becomes_metres_and_kilograms(tmp_path, up):
    a = read_usd(foreign(tmp_path / "crate.usda", up))
    b = a.bodies[0]
    assert b.mass == pytest.approx(5) and np.allclose(b.pose[:3, 3], (0, 0, 1))
    lo, hi = a.bounds()
    assert np.allclose(lo, (-.5, -.1, .75), atol=1e-6) and np.allclose(hi, (.5, .1, 1.45), atol=1e-6)
    text, _, r = cross.to_x3d(tmp_path / "crate.usda")
    assert r["read_back"]["agrees"], r["read_back"]["changed"]
    assert validate_xml(text)["valid"] is True
    back = read_x3d(text)
    assert back.bodies[0].mass == pytest.approx(5) and np.allclose(back.bounds()[1], hi, atol=1e-6)


def test_a_strangers_usd_cannot_reach_out_of_its_folder(tmp_path):
    foreign(tmp_path / "secret.usda")
    (tmp_path / "box").mkdir()
    st = Usd.Stage.CreateNew(str(tmp_path / "box" / "a.usda"))
    p = UsdGeom.Xform.Define(st, "/A").GetPrim()
    st.SetDefaultPrim(p)
    p.GetReferences().AddReference("../secret.usda")
    st.GetRootLayer().Save()
    assert read_usd(tmp_path / "box" / "a.usda").bodies
    with pytest.raises(ValueError, match="outside"):
        read_usd(tmp_path / "box" / "a.usda", within=tmp_path / "box")


# --------------------------------------------------------------------------------------------- facts
def test_annotate_writes_only_what_it_is_told():
    plain = scene('<!-- keep me --><Transform DEF="Hub"><MetadataString name="old" value=\'"x"\'/><Shape DEF="S"><Appearance DEF="A"/><Box/></Shape></Transform>',
                  '<meta name="creator" content="Somebody"/>')
    doc, done = cross.annotate(plain, {"license": "MIT", "qcode": "Q1"}, forward="+X", masses={"Hub": 4}, materials={"A": "rubber"}, labels={"S": {"class": ["hub"]}})
    assert "keep me" in doc and any("massKg" in x for x in done)
    a = complete(read_x3d(doc))
    assert a.facts["author"] == "Somebody" and a.facts["asset_license"] == "MIT" and np.allclose(a.forward, (1, 0, 0))
    assert a.bodies[0].mass == pytest.approx(4)
    assert not [d for d in semantic_diagnostics(doc) if d.check == "sfnode-multiple"], "a metadata field holds one node"
    assert "old" in repr([n.metadata for _, r, _ in a.trees() for n, _ in r.walk()])
    twice, again = cross.annotate(doc, {"license": "MIT", "qcode": "Q1"}, forward="+X", masses={"Hub": 4}, materials={"A": "rubber"}, labels={"S": {"class": ["hub"]}})
    assert twice == doc or not [x for x in again if "replaced" in x]
    for bad in ({"qcode": "car"}, {"colour": "red"}):
        with pytest.raises(ValueError):
            cross.annotate(plain, bad)
    with pytest.raises(ValueError, match="Hub"):
        cross.annotate(plain, {}, masses={"Nope": 1})


# --------------------------------------------------------------------------------------------- referees
def test_without_the_validator_the_answer_says_so(cart, monkeypatch):
    monkeypatch.setenv("X3D_MCP_SIMREADY_VALIDATE", "/nowhere/simready-validate")
    r = judge.judge(cart[2]["usd"])
    assert r["available"] is False and r["passed"] is None and "not installed" in r["why"]


@pytest.mark.skipif(judge.program() is None, reason="NVIDIA's simready-validate is not installed")
def test_nvidias_validator_passes_the_cart_and_fails_a_broken_one(cart, tmp_path):
    r = judge.judge(cart[2]["usd"])
    assert r["passed"] and r["version"] == "5.0.0", r["blocking"]
    shutil.copytree(cart[2]["folder"], tmp_path / "cart")
    usd = next((tmp_path / "cart").glob("*.usd"))
    lay = Sdf.Layer.FindOrOpen(str(usd))
    data = dict(lay.customLayerData)
    data["SimReady_Metadata"] = {k: v for k, v in data["SimReady_Metadata"].items() if k != "author"}
    data.pop("author", None)
    lay.customLayerData = data
    st = Usd.Stage.Open(lay)
    UsdGeom.SetStageMetersPerUnit(st, .01)
    lay.Save()
    assert judge.judge(usd, version="5.0.0")["passed"] is False


def test_the_drop_test_lands_and_can_fail(cart):
    pytest.importorskip("mujoco")
    from x3d_mcp.usd.trial import drop
    a = read_usd(cart[2]["usd"])
    r = drop(a, seconds=1)
    assert r["ok"], r
    b = copy.deepcopy(a)
    for x in b.bodies:
        x.colliders.clear()
    assert drop(b, seconds=1)["ok"] is False, "a body with nothing to land on falls through"


# --------------------------------------------------------------------------------------------- tools, command line
@pytest.fixture
def tools():
    m = FastMCP("usd-test")
    usd_simready.register(m)

    async def go(name, **kw):
        r = await call_tool(m, name, kw)
        text = r if isinstance(r, str) else r[0].text if isinstance(r, (list, tuple)) else r.content[0].text
        return json.loads(text)
    return go


def run(coro):
    import asyncio
    return asyncio.run(coro)


def test_tools_over_stdio(cart, tools, tmp_path):
    r = run(tools("x3d_to_usd", path=str(cart[0] / "cart.x3d"), out_dir=str(tmp_path), facts=FACTS, check=False, trial=False, usdz=True))
    assert r["read_back"]["agrees"] and Path(r["usd"]).is_file() and Path(r["stage"]).is_file(), r
    z = read_usd(r["usdz"])
    assert compare(cart[1], z)["same"], "the one-file package holds the same asset"
    back = run(tools("usd_to_x3d", path=r["usd"]))
    assert back["read_back"]["agrees"] and "data:image/png" in back["document"]
    assert run(tools("usd_round_trip", path=str(cart[0] / "cart.x3d")))["agrees"] is True
    assert "error" in run(tools("x3d_to_usd", path=str(cart[0] / "cart.x3d"), out_dir=str(tmp_path)))
    assert "exactly one" in run(tools("x3d_to_usd", path="a.x3d", content=CART))["error"]
    assert "out_dir" in run(tools("x3d_to_usd", content=CART))["error"]
    assert "error" in run(tools("usd_to_x3d", path=str(cart[0] / "cart.x3d")))
    assert "error" in run(tools("simready_check", path="/nowhere.usd"))
    assert "document" in run(tools("simready_annotate_x3d", content=CART, author="A. Author"))


def test_zip_paths_are_kept_inside(tmp_path):
    import io
    for bad in ("../evil.usda", "/tmp/evil.usda"):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("a.usda", "#usda 1.0\n")
            z.writestr(bad, "#usda 1.0\n")
        with pytest.raises(ValueError, match="unsafe"):
            usd_simready._unpack(b.getvalue(), tmp_path)
    with pytest.raises(ValueError):
        usd_simready._unpack(b"hello", tmp_path)


def test_the_batch_command_goes_on_past_a_bad_file(cart, tmp_path):
    (tmp_path / "bad.x3d").write_text("<X3D/>")
    r = subprocess.run([sys.executable, "-m", "x3d_mcp.usd", "usd", str(tmp_path / "bad.x3d"), str(cart[0] / "cart.x3d"), "-o", str(tmp_path / "out"),
                        "--author", "A", "--no-check", "--no-trial", "--json"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 1 and '"error"' in r.stdout and (tmp_path / "out" / "cart" / "cart.usd").is_file(), r.stderr
    assert cli.main(["note", str(cart[0] / "cart.x3d"), "--author", "B", "-o", str(tmp_path / "noted.x3d")]) == 0
    assert 'content="B"' in (tmp_path / "noted.x3d").read_text()
