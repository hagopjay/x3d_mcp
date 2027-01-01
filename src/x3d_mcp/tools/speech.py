"""Talking X3D heads from a sentence, through a local Glassvoice checkout."""

import asyncio
import json
import math
import os
import re
import shutil
from pathlib import Path

from lxml import etree
from x3d_mcp.mcp_compat import FastMCP, ToolError
from x3d_mcp.x3d_utils.source import _http_transport_active

# A Glassvoice checkout with the X3D pack unpacked in web/x3d. See docs/speech.md.
GLASSVOICE_ENV = "GLASSVOICE_DIR"
TIMEOUT_SECONDS = 180
SPEAKERS = ("jerry", "talia", "thomas", "elisabeth", "thomas_bass", "talia_warm")
STYLES = ("default", "happy", "sad", "confused", "whisper", "growl", "throat")
KINDS = ("take", "standalone", "guest")


class SpeechRefused(ToolError, ValueError):
    """A refusal whose message the client sees on mcp 1.x and 2.x."""


def _exporter() -> tuple[str, str]:
    root = os.environ.get(GLASSVOICE_ENV, "").strip()
    if not root:
        raise SpeechRefused(f"Set {GLASSVOICE_ENV} to a Glassvoice checkout that has the X3D pack in web/x3d. "
                            "See docs/speech.md.")
    script = Path(root).expanduser().resolve() / "web" / "x3d" / "speak.mjs"
    if not script.is_file():
        raise SpeechRefused(f"{script} not found. Unpack the X3D pack into the checkout's web folder.")
    node = shutil.which("node")
    if not node:
        raise SpeechRefused("Node 20 or later is needed on PATH to run the voice.")
    return node, str(script)


def _parse(xml: str) -> etree._Element:
    return etree.fromstring(xml.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True,
                                                                 load_dtd=False, huge_tree=True))


def _place(world: str, def_name: str, url: str, position: str, scale: float) -> str:
    """Return `world` with an Inline of the speech added at the end of its Scene and nothing else changed."""
    try:
        root = _parse(world)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise SpeechRefused(f"The world is not well-formed XML: {exc}") from exc
    if root.tag != "X3D" or root.find("Scene") is None:
        raise SpeechRefused("The world needs an X3D root with a Scene.")
    if any(el.get("DEF") == def_name for el in root.iter(etree.Element)):
        raise SpeechRefused(f"The world already has DEF='{def_name}'. Pick another name.")
    end = world.rfind("</Scene>")
    placed = world[:end] + _snippet(def_name, url, position, scale) + "\n" + world[end:] if end >= 0 else world
    if not any(el.get("DEF") == def_name for el in _parse(placed).find("Scene").iterchildren(etree.Element)):
        raise SpeechRefused("Could not find the end of the world's Scene.")
    return placed


def _snippet(def_name: str, url: str, position: str, scale: float) -> str:
    return (f"<Transform DEF='{def_name}' translation='{position}' scale='{scale:g} {scale:g} {scale:g}'>"
            f"<Inline url='\"{url}\"'/></Transform>")


def _numbers(position: str) -> str:
    try:
        values = [float(v) for v in position.replace(",", " ").split()]
    except ValueError:
        values = []
    if len(values) != 3 or not all(map(math.isfinite, values)):
        raise SpeechRefused("position must be three numbers, such as '0 1.6 0'.")
    return " ".join(f"{v:g}" for v in values)


async def _run(command: list[str]) -> dict:
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise SpeechRefused(f"The voice took longer than {TIMEOUT_SECONDS} s. Try a shorter sentence.") from exc
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise SpeechRefused("The voice failed: " + (err.decode("utf-8", "replace").strip()[-500:] or "no message"))
    try:
        return json.loads(out)
    except ValueError as exc:
        raise SpeechRefused("The voice gave no readable result.") from exc


async def _speak(text, out_dir, name, speaker, style, rate, kind, world_path, position, scale, overwrite) -> dict:
    if _http_transport_active():
        raise SpeechRefused("speak_x3d is disabled over HTTP. Use local stdio.")
    text = text.strip()
    if not 0 < len(text) <= 280:
        raise SpeechRefused("text must have 1 to 280 characters.")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", name):
        raise SpeechRefused("name may use letters, digits, _ and -, and starts with a letter or _.")
    if name.lower() in ("glasshead", "glasshead-guest"):
        raise SpeechRefused(f"name '{name}' is taken by the shared head file.")
    for label, value, allowed in (("speaker", speaker, SPEAKERS), ("style", style, STYLES), ("kind", kind, KINDS)):
        if value not in allowed:
            raise SpeechRefused(f"{label} must be one of {', '.join(allowed)}.")
    if not 0.72 <= rate <= 1.38:
        raise SpeechRefused("rate must be between 0.72 and 1.38.")
    if not (math.isfinite(scale) and scale > 0):
        raise SpeechRefused("scale must be a positive number.")
    position = _numbers(position)

    placed = None
    if world_path:
        world_file = Path(world_path).expanduser().resolve()
        if out_dir and Path(out_dir).expanduser().resolve() != world_file.parent:
            raise SpeechRefused("With world_path the files go next to the world, so its relative links keep working. "
                                "Leave out_dir empty.")
        kind, folder = "guest", world_file.parent
        try:
            world = world_file.read_bytes().decode("utf-8")  # bytes, so line endings survive
        except (OSError, UnicodeDecodeError) as exc:
            raise SpeechRefused(f"Could not read the world as UTF-8 text: {exc}") from exc
        placed = folder / f"{world_file.stem}-{name}.x3d"
        placed_text = _place(world, f"Talker_{name}", f"{name}.x3d", position, scale)
    elif out_dir:
        folder = Path(out_dir).expanduser().resolve()
    else:
        raise SpeechRefused("Give out_dir, or world_path to add the head to a world.")
    taken = [str(p) for p in (folder / f"{name}.x3d", placed) if p and p.exists()]
    if taken and not overwrite:
        raise SpeechRefused(f"Already there: {', '.join(taken)}. Pick another name or set overwrite.")

    node, script = _exporter()
    result = await _run([node, script, f"--text={text}", f"--out={folder}", f"--name={name}", f"--speaker={speaker}",
                         f"--style={style}", f"--rate={rate}", f"--kind={kind}"])
    if placed:
        placed.write_bytes(placed_text.encode("utf-8"))
        result["world_file"] = str(placed)
    elif kind == "guest":
        result["snippet"] = _snippet(f"Talker_{name}", f"{name}.x3d", position, scale)
    if kind == "guest":
        result["placement"] = ("At scale 1 the head is life size in a world measured in metres. It faces +Z. position is "
                               "inside the head; the bust reaches 0.24 m below it and the crown 0.16 m above.")
    result["play"] = "Open it in an X3D browser with HAnim displacers, such as X_ITE, and click the head."
    return result


def register(mcp: FastMCP):
    @mcp.tool()
    async def speak_x3d(
        text: str,
        out_dir: str = "",
        name: str = "speech",
        speaker: str = "jerry",
        style: str = "default",
        rate: float = 0.86,
        kind: str = "take",
        world_path: str = "",
        position: str = "0 1.6 0",
        scale: float = 1.0,
        overwrite: bool = False,
    ) -> str:
        """Turn a sentence into a glass X3D head that says it, optionally inside a world you already have.

        Glassvoice simulates the breath, vocal folds, tongue and lips; the result
        is an HAnim head with keyframed displacers and the matching sound. Files
        are written to disk and the answer is JSON with their paths, the length
        and the phonemes, never the scene itself. English text. Local stdio only.
        Requires Node and a GLASSVOICE_DIR checkout with the X3D pack.

        Args:
            text: What to say, up to 280 characters.
            out_dir: Folder for the files. Leave empty with world_path.
            name: File name without extension.
            speaker: jerry, talia, thomas, elisabeth, thomas_bass or talia_warm.
            style: default, happy, sad, confused, whisper, growl or throat.
            rate: Speed, 0.72 to 1.38.
            kind: "take" (small file plus a shared head file, with camera and
                  lights), "standalone" (one file of about 23 MB) or "guest"
                  (no camera or lights, with a snippet to paste into a world).
            world_path: X3D XML file to add the head to. A copy named
                  <world>-<name>.x3d is written next to it; the original stays as it is.
            position: Where the head goes in that world, "x y z" in its units.
            scale: Size of the head in that world. 1 is life size in metres.
            overwrite: Replace files of the same name.
        """
        return json.dumps(await _speak(text, out_dir, name, speaker, style, rate, kind, world_path, position,
                                       scale, overwrite), indent=2, ensure_ascii=False)
