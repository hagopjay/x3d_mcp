"""Tests for the X3D <-> MuJoCo bridge tools (validate_scene, mjcf_to_x3d, simulate).

Fixtures in tests/fixtures/bridge/ come from the browser bridge (X3D-MuJoCo Proto-Bridge 0.1,
MuJoCo 3.17.0 WASM): its sample scene and package, a package exported by WebKit after a real
mouse drag in the Playwright smoke test, and three browser trials (Chromium, Firefox, WebKit),
trimmed to what replay needs. They make these cross-implementation tests: Python must agree
with what the browser actually produced.
"""

import asyncio
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

mujoco = pytest.importorskip("mujoco")

from x3d_mcp.mujoco_bridge.contract import DEFAULT_RECIPE, DEFAULT_TARGET, compile_recipe, js_num, mj_to_x3d  # noqa: E402
from x3d_mcp.mujoco_bridge.safety import UnsafeInput, MAX_BODIES  # noqa: E402
from x3d_mcp.mujoco_bridge.scene_io import read_contact_arm_scene, read_package, write_package  # noqa: E402
from x3d_mcp.mujoco_bridge.sim import simulate  # noqa: E402
from x3d_mcp.mujoco_bridge.snapshot import mjcf_to_x3d  # noqa: E402
from x3d_mcp.tools.bridge_tools import mjcf_to_x3d_impl, simulate_impl, validate_scene_impl  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "bridge"
SCENE = FIX / "contact-arm.x3d"
PACKAGE = FIX / "contact-arm-experiment.zip"
EDITED = FIX / "webkit-edited-experiment.zip"
BROWSERS = ["chromium", "firefox", "webkit"]


def _zip(members: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in members.items():
            z.writestr(k, v)
    return buf.getvalue()


def _core(pkg: Path) -> dict[str, bytes]:
    z = zipfile.ZipFile(pkg)
    return {n: z.read(n) for n in ("manifest.json", "x3d/scene.x3d", "mjcf/model.xml")}


# ---------------------------------------------------------------- contract parity with the browser

@pytest.mark.parametrize("pkg", [PACKAGE, EDITED])
def test_compile_recipe_is_byte_identical_to_browser_mjcf(pkg):
    core = _core(pkg)
    recipe = json.loads(core["manifest.json"])["recipe"]
    assert compile_recipe(recipe) == core["mjcf/model.xml"].decode()


def test_js_number_formatting_matches_javascript():
    # Expected strings are Node 24's String(x).
    cases = {1.0: "1", 0.1 + 0.2: "0.30000000000000004", 1e-7: "1e-7", 5e-5: "0.00005", 1e21: "1e+21",
             2.0 ** 60: "1152921504606847000", -0.0: "0", 0.7375069778016183: "0.7375069778016183"}
    for x, s in cases.items():
        assert js_num(x) == s, x


def test_read_browser_scene_and_packages():
    s = read_contact_arm_scene(SCENE.read_text())
    assert s["recipe"] == DEFAULT_RECIPE and s["target"] == DEFAULT_TARGET
    p = read_package(EDITED.read_bytes())
    assert p["recipe"]["obstacle"]["position"][0] == pytest.approx(0.7375069778016183, abs=0)


# ---------------------------------------------------------------- simulate: native vs browser WASM

@pytest.mark.parametrize("browser", BROWSERS)
def test_simulate_replays_browser_trial_to_a_few_ulp(browser):
    t = json.loads((FIX / f"trial-{browser}.json").read_text())
    trial = simulate(t["xml"], steps=t["steps"], keyframe="home",
                     controller={"type": "arm-pd", "target": t["controller"]["target"]}, record_every=1)
    assert [c["id"] for c in trial["columns"]] == t["columns"]
    assert trial["metrics"]["steps"] == 2500 and len(trial["samples"]) == 2501
    assert trial["start"]["qpos"] == t["start"]["qpos"]
    for native, wasm in zip(trial["metrics"]["finalQpos"], t["finalQpos"]):
        assert abs(native - wasm) < 1e-12  # measured: 2e-16 .. 6e-16 after 2500 contact steps
    mid, last = trial["samples"][1000], trial["samples"][-1]
    assert mid["t"] == pytest.approx(t["sample1000"]["t"], abs=1e-12)
    for i, cid in enumerate(t["columns"]):
        tol = 1e-6 if cid in ("niter", "energy") else 1e-9
        assert mid["v"][i] == pytest.approx(t["sample1000"]["v"][i], abs=tol), cid
        assert last["v"][i] == pytest.approx(t["lastSample"]["v"][i], abs=tol), cid


def test_simulate_tool_defaults_reproduce_measure_5s_from_a_scene():
    r = simulate_impl(path=str(SCENE))
    assert r["source"].startswith("bridge X3D scene")
    assert r["steps"] == 2500 and r["keyframe"] == "home"
    assert r["controller"] == {"type": "arm-pd", "target": DEFAULT_TARGET}
    tr = r["trial"]
    assert tr["metrics"]["peakContacts"] == 1 and tr["metrics"]["finite"]
    assert tr["samplesTotal"] == 51 and len(tr["samples"]) == 51  # every 50 steps, under the 60 cap


def test_simulate_package_out_writes_importable_package(tmp_path):
    out = tmp_path / "run.zip"
    r = simulate_impl(path=str(EDITED), package_out=str(out))
    assert r["package"]["path"] == str(out)
    pkg = read_package(out.read_bytes())  # passes the same consistency checks as the browser importer
    z = zipfile.ZipFile(out)
    trial = json.loads(z.read("records/trial.json"))
    assert len(trial["samples"]) == 2501 and trial["xml"] == pkg["mjcf"]
    assert len(r["trial"]["samples"]) == 60  # response thinned, package complete
    with pytest.raises(ValueError, match="already exists"):
        simulate_impl(path=str(EDITED), package_out=str(out))


def test_simulate_plain_mjcf_with_constant_control():
    xml = """<mujoco><worldbody><body><joint name="h" type="hinge" axis="0 1 0"/>
      <geom type="capsule" fromto="0 0 0 0 0 -0.5" size="0.02" mass="1"/></body></worldbody>
      <actuator><motor joint="h" ctrllimited="true" ctrlrange="-1 1"/></actuator></mujoco>"""
    r = simulate_impl(content=xml, steps=200, ctrl=[5.0])
    assert r["controller"]["type"] == "constant"
    assert r["trial"]["controllerImplementation"]["ctrl"] == [1.0]  # clamped to ctrlrange
    assert r["trial"]["metrics"]["peakControlFraction"] == 1.0
    assert r["trial"]["final"]["qpos"][0] > 0


def test_simulate_timeout_truncates():
    xml = "<mujoco><worldbody>" + "".join(
        f'<body pos="{i * 0.3} 0 1"><freejoint/><geom type="box" size=".1 .1 .1"/></body>' for i in range(30)
    ) + '<geom type="plane" size="10 10 .1"/></worldbody></mujoco>'
    r = simulate_impl(content=xml, steps=100_000, timeout_s=0.05)
    assert r["trial"]["truncated"] is True and r["trial"]["metrics"]["steps"] < 100_000


# ---------------------------------------------------------------- mjcf_to_x3d

def test_mjcf_to_x3d_arm_is_valid_x3d_with_losses_and_correct_pose():
    xml = compile_recipe(DEFAULT_RECIPE)
    r = mjcf_to_x3d_impl(content=xml, keyframe="home")
    v = r["validation"]
    assert v["xsd"]["valid"], v["xsd"]["errors"]
    assert v["semantic"]["errors"] == 0, v["semantic"]
    losses = {x["what"]: x["count"] for x in r["losses"]}
    assert losses["actuators not represented in X3D"] == 2
    assert losses["sensors not represented in X3D"] == 4
    # Pose: the lower body's X3D translation is MuJoCo's world position in Y-up.
    m = mujoco.MjModel.from_xml_string(xml)
    d = mujoco.MjData(m)
    mujoco.mj_resetDataKeyframe(m, d, mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_KEY, "home"))
    mujoco.mj_forward(m, d)
    from lxml import etree
    root = etree.fromstring(r["x3d"].encode())
    lower = root.find(".//Transform[@DEF='Body_lower']")
    got = [float(x) for x in lower.get("translation").split()]
    assert got == pytest.approx(mj_to_x3d(d.body("lower").xpos), abs=1e-8)
    # The output is itself a bridge scene: validate_scene recognises the snapshot profile.
    rep = validate_scene_impl(content=r["x3d"])
    assert rep["valid"] and rep["bridge"]["profile"] == "mjcf-snapshot/0"


def test_mjcf_to_x3d_all_primitive_types_and_inline_mesh():
    xml = """<mujoco model="zoo"><asset>
        <mesh name="tet" vertex="0 0 0  1 0 0  0 1 0  0 0 1"/></asset>
      <worldbody><geom type="plane" size="0 0 .1"/>
        <body name="b" pos="0 0 1" euler="0.3 0.2 0.1"><freejoint/>
          <geom type="box" size=".1 .2 .3"/><geom type="sphere" size=".1" pos=".5 0 0"/>
          <geom type="capsule" size=".05 .2" pos="-.5 0 0"/><geom type="cylinder" size=".05 .2" pos="0 .5 0"/>
          <geom type="ellipsoid" size=".1 .2 .3" pos="0 -.5 0"/><geom type="mesh" mesh="tet" pos="0 0 .5"/>
          <geom type="sphere" size=".1" rgba="1 0 0 0"/></body></worldbody></mujoco>"""
    r = mjcf_to_x3d_impl(content=xml)
    assert r["validation"]["xsd"]["valid"], r["validation"]["xsd"]["errors"]
    assert r["validation"]["semantic"]["errors"] == 0, r["validation"]["semantic"]
    x = r["x3d"]
    assert '<Box size="0.2 0.6 0.4"/>' in x  # half-sizes (x,y,z)_M -> full sizes in X3D (x, z, y)
    assert "<IndexedTriangleSet" in x and 'scale="0.1 0.3 0.2"' in x
    losses = {l["what"] for l in r["losses"]}
    assert "fully transparent geoms omitted" in losses and "infinite planes drawn as 20 m squares" in losses


# ---------------------------------------------------------------- validate_scene

def test_validate_scene_on_browser_sample_and_package():
    r = validate_scene_impl(path=str(SCENE))
    assert r["valid"], r
    assert r["bridge"]["profile"] == "contact-arm/1" and r["bridge"]["mjcfCompiles"]
    assert r["bridge"]["model"]["nu"] == 2
    p = validate_scene_impl(path=str(EDITED))
    assert p["valid"] and p["package"]["consistent"] and "mjcf/model.xml" in p["members"]


def test_validate_scene_catches_the_pre_fix_containerfield_bug():
    # Bridge 0.1 as delivered omitted containerField="metadata" (fixed in the bridge repo, a47dc57).
    old = SCENE.read_text().replace(' containerField="metadata"', "")
    r = validate_scene_impl(content=old)
    assert r["xsd"]["valid"] and not r["valid"]
    assert r["semantic"]["errors"] == 5 and r["semantic"]["codes"]["containerfield-unknown"] == 5


def test_validate_scene_rejects_inconsistent_package(tmp_path):
    core = _core(PACKAGE)
    core["mjcf/model.xml"] = core["mjcf/model.xml"].replace(b"<worldbody>", b'<worldbody><include file="/etc/passwd"/>')
    f = tmp_path / "bad.zip"
    f.write_bytes(_zip(core))
    rep = validate_scene_impl(path=str(f))
    assert rep["valid"] is False and "inconsistent" in rep["errors"][0]


# ---------------------------------------------------------------- hostile input

@pytest.mark.parametrize("bad, match", [
    ('<!DOCTYPE mujoco [<!ENTITY x SYSTEM "file:///etc/passwd">]><mujoco/>', "DTD"),
    ('<mujoco><include file="/etc/passwd"/></mujoco>', "include"),
    ('<mujoco><asset><mesh name="m" file="huge.stl"/></asset></mujoco>', "file"),
    ('<mujoco><extension><plugin plugin="mujoco.elasticity.cable"/></extension></mujoco>', "extension"),
    ('<mujoco><compiler meshdir="/"/></mujoco>', "meshdir"),
])
def test_mjcf_hostile_features_refused(bad, match):
    with pytest.raises(UnsafeInput, match=match):
        mjcf_to_x3d(bad)
    assert match.lower() in _err(simulate_impl, content=bad).lower()  # the tool refuses it too


def _err(fn, **kw):
    try:
        fn(**kw)
    except ValueError as exc:
        return str(exc)
    return "no error"


def test_body_count_limit():
    xml = "<mujoco><worldbody>" + "".join(f'<body pos="{i} 0 0"><geom size=".1"/></body>' for i in range(MAX_BODIES + 1)) \
          + "</worldbody></mujoco>"
    with pytest.raises(UnsafeInput, match="bodies"):
        mjcf_to_x3d(xml)


def _lying_package(declared: int = 100) -> bytes:
    core = _core(PACKAGE)
    core["manifest.json"] = core["manifest.json"] + b" " * 30_000_000
    data = bytearray(_zip(core))
    name = b"manifest.json"
    i = 0
    while (i := data.find(name, i + 1)) != -1:  # patch local (offset -8 from name) and central (-22) size fields
        if data[i - 30:i - 26] == b"PK\x03\x04":
            data[i - 8:i - 4] = declared.to_bytes(4, "little")
        if data[i - 46:i - 42] == b"PK\x01\x02":
            data[i - 22:i - 18] = declared.to_bytes(4, "little")
    return bytes(data)


def test_lying_zip_bomb_stops_at_the_cap():
    # The browser importer inflates this fully before rejecting (bridge THREAT-MODEL T11). Python's zipfile
    # reads only the declared 100 bytes, then fails the CRC: refused without inflating the 30 MB.
    with pytest.raises(UnsafeInput, match="header lies"):
        read_package(_lying_package())


def test_honest_zip_bomb_and_traversal_names():
    core = _core(PACKAGE)
    with pytest.raises(UnsafeInput, match="declares"):
        read_package(_zip({**core, "records/zeros.bin": b"\0" * 13_000_000}))
    ok = read_package(_zip({**core, "../../evil.sh": "echo owned", "/abs.txt": "x"}))
    assert ok["recipe"] == DEFAULT_RECIPE  # names are listed, never extracted


@pytest.mark.parametrize("edit, match", [
    (lambda x: x.replace("</Scene>", "<Script/></Scene>"), "Unsupported node"),
    (lambda x: x.replace("<Background ", "<Background backUrl='\"https://example.invalid/x.png\"' "), "external-resource"),
    (lambda x: x.replace("</Scene>", "<Transform>" * 70 + "</Transform>" * 70 + "</Scene>"), "nesting"),
    (lambda x: x.replace('name="upperMass_kg" value="0.65"', 'name="upperMass_kg" value="NaN"'), "finite"),
])
def test_hostile_scene_refused(edit, match):
    bad = edit(SCENE.read_text())
    assert bad != SCENE.read_text()
    with pytest.raises(ValueError, match=match):
        read_contact_arm_scene(bad)


def test_write_package_refuses_mismatched_scene():
    with pytest.raises(ValueError, match="differ"):
        write_package({**DEFAULT_RECIPE, "upperMass": 1.0}, DEFAULT_TARGET, SCENE.read_text(), {})
    with pytest.raises(ValueError, match="plain"):
        write_package(DEFAULT_RECIPE, DEFAULT_TARGET, SCENE.read_text(), {"../x.json": {}})


# ---------------------------------------------------------------- MCP surface

def test_tools_registered_on_the_server():
    from x3d_mcp import server
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert {"validate_scene", "mjcf_to_x3d", "simulate"} <= names


def test_stdio_round_trip():
    """Launch the real server over stdio and call simulate, as an MCP client would."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    server_py = Path(__file__).resolve().parent.parent / "src" / "server.py"

    async def run():
        params = StdioServerParameters(command=sys.executable, args=[str(server_py)])
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool("simulate", {"path": str(SCENE), "max_returned_samples": 3})
            return json.loads(res.content[0].text)

    out = asyncio.run(run())
    assert out["trial"]["metrics"]["steps"] == 2500 and len(out["trial"]["samples"]) == 3
