"""speak_x3d: refusals and file handling with a stand-in voice, plus one real run when GLASSVOICE_DIR is set."""

import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest
from x3d_mcp.mcp_compat import FastMCP
from x3d_mcp.tools import speech

WORLD = ("<?xml version='1.0' encoding='UTF-8'?>\r\n<X3D profile='Immersive' version='4.0'>\r\n  <Scene>\r\n"
         "    <!-- café -->\r\n    <Transform DEF='Plinth'><Shape><Box/></Shape></Transform>\r\n  </Scene>\r\n</X3D>\r\n")
STAND_IN = """import fs from "node:fs";
const a = Object.fromEntries(process.argv.slice(2).map((s) => { const i = s.indexOf("="); return [s.slice(2, i), s.slice(i + 1)]; }));
if (a.text === "fail") { console.error("no such sound"); process.exit(1); }
fs.mkdirSync(a.out, { recursive: true });
fs.writeFileSync(`${a.out}/${a.name}.x3d`, "<X3D/>");
console.log(JSON.stringify({ file: `${a.out}/${a.name}.x3d`, args: a }));
"""
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")


def _call(**kwargs):
    mcp = FastMCP("speech-test")
    speech.register(mcp)
    return json.loads(asyncio.run(mcp._tool_manager.get_tool("speak_x3d").fn(**{"text": "Hello.", **kwargs})))


@pytest.fixture
def stand_in(monkeypatch, tmp_path):
    folder = tmp_path / "glassvoice" / "web" / "x3d"
    folder.mkdir(parents=True)
    (folder / "speak.mjs").write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setenv(speech.GLASSVOICE_ENV, str(tmp_path / "glassvoice"))
    return tmp_path


@pytest.mark.parametrize("transport", ["HTTP", "streamable-http"])
def test_disabled_over_http(monkeypatch, tmp_path, transport):
    monkeypatch.setenv("MCP_TRANSPORT", transport)
    with pytest.raises(ValueError, match="disabled over HTTP"):
        _call(out_dir=str(tmp_path))


def test_missing_setup_says_what_to_do(monkeypatch, tmp_path):
    monkeypatch.delenv(speech.GLASSVOICE_ENV, raising=False)
    with pytest.raises(ValueError, match=speech.GLASSVOICE_ENV):
        _call(out_dir=str(tmp_path))
    monkeypatch.setenv(speech.GLASSVOICE_ENV, str(tmp_path))
    with pytest.raises(ValueError, match="speak.mjs not found"):
        _call(out_dir=str(tmp_path))


@pytest.mark.parametrize("bad, message", [
    ({"text": "  "}, "1 to 280"), ({"text": "a" * 281}, "1 to 280"), ({"name": "../up"}, "name may use"),
    ({"name": "GlassHead"}, "taken"), ({"speaker": "bob"}, "speaker must"), ({"style": "loud"}, "style must"),
    ({"kind": "film"}, "kind must"), ({"rate": 2}, "rate must"), ({"rate": float("nan")}, "rate must"),
    ({"scale": 0}, "scale must"), ({"position": "1 2"}, "three numbers"),
    ({"position": "0 0 0'/><Script"}, "three numbers"), ({"out_dir": ""}, "Give out_dir"),
])
def test_bad_input_is_refused(stand_in, bad, message):
    with pytest.raises(ValueError, match=message):
        _call(**{"out_dir": str(stand_in / "out"), **bad})
    assert not (stand_in / "out").exists()


@needs_node
def test_text_reaches_the_voice_unchanged_and_files_are_kept(stand_in):
    text = "--out=/tmp \"$HOME\" & <b>it's</b> café"
    result = _call(text=text, out_dir=str(stand_in / "out"), kind="guest")
    assert result["args"]["text"] == text and result["args"]["kind"] == "guest"
    assert "<Inline url='\"speech.x3d\"'/>" in result["snippet"]
    with pytest.raises(ValueError, match="Already there"):
        _call(out_dir=str(stand_in / "out"))
    assert _call(out_dir=str(stand_in / "out"), overwrite=True)["file"] == result["file"]
    with pytest.raises(ValueError, match="no such sound"):
        _call(text="fail", out_dir=str(stand_in / "other"))


@needs_node
def test_world_copy_gains_one_inline_and_the_original_is_untouched(stand_in):
    world = stand_in / "room.x3d"
    world.write_bytes(WORLD.encode())
    result = _call(world_path=str(world), name="greeting", position="1, 2 -3", scale=2)
    added = ("<Transform DEF='Talker_greeting' translation='1 2 -3' scale='2 2 2'>"
             "<Inline url='\"greeting.x3d\"'/></Transform>\n")
    assert Path(result["world_file"]) == stand_in / "room-greeting.x3d"
    assert (stand_in / "room-greeting.x3d").read_bytes().decode() == WORLD.replace("</Scene>", added + "</Scene>")
    assert world.read_bytes() == WORLD.encode() and result["args"]["kind"] == "guest"
    with pytest.raises(ValueError, match="already has DEF"):
        _call(world_path=str(stand_in / "room-greeting.x3d"), name="greeting", overwrite=True)
    with pytest.raises(ValueError, match="next to the world"):
        _call(world_path=str(world), out_dir=str(stand_in / "out"))


@pytest.mark.parametrize("xml", ["<X3D><Scene>", "<html/>", "<X3D><Scene/></X3D>",
                                 "<X3D><Scene><Group/></Scene ><!-- </Scene> --></X3D>"])
def test_unusable_world_is_refused_before_the_voice_runs(stand_in, xml):
    (stand_in / "bad.x3d").write_text(xml, encoding="utf-8")
    with pytest.raises(ValueError, match="well-formed|X3D root|end of the world"):
        _call(world_path=str(stand_in / "bad.x3d"))
    assert not (stand_in / "speech.x3d").exists()


@needs_node
@pytest.mark.skipif(not os.getenv(speech.GLASSVOICE_ENV), reason="Glassvoice is not configured")
def test_real_voice_makes_valid_x3d(tmp_path):
    from x3d_mcp.tools import validate_tool
    mcp = FastMCP("speech-validate")
    validate_tool.register(mcp)

    def check(tool, path):
        return asyncio.run(mcp._tool_manager.get_tool(tool).fn(path=str(path)))

    world = tmp_path / "room.x3d"
    world.write_text(WORLD, encoding="utf-8")
    result = _call(text="It's alive & <well>.", world_path=str(world), style="happy")
    assert result["seconds"] > 0.5 and result["phonemes"]
    for path in (result["file"], result["world_file"], *result["shared_files"]):
        assert json.loads(check("validate_x3d", path))["valid"], path
        assert "Found 0 error(s)" in check("validate_semantic", path), path
