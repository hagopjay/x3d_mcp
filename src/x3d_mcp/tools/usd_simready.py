"""X3D <-> OpenUSD SimReady as a core path (docs/usd-simready.md).

  x3d_to_usd             an X3D scene -> a SimReady USD folder for NVIDIA Omniverse, Isaac Sim, Newton and MuJoCo; read
                         back and compared, judged by NVIDIA's own validator and dropped in MuJoCo when those are installed
  usd_to_x3d             any USD file -> an X3D 4.0 document with its physics, materials, animation and metadata
  usd_round_trip         X3D -> USD -> X3D -> USD in a scratch folder, compared at every step; writes nothing
  simready_check         NVIDIA's validator and the drop test on a USD asset that already exists
  simready_annotate_x3d  writes the facts SimReady asks for (author, licence, category, Wikidata code, masses, materials)
                         into the X3D file, so that they are stated once, at the source

The conversion needs the `usd` extra (usd-core and numpy). simready_annotate_x3d needs neither and is always there.
"""

import io
import json
import tempfile
import zipfile
from pathlib import Path

from x3d_mcp.mcp_compat import Context, FastMCP

from x3d_mcp.transfer.binary import resolve_bytes_input
from x3d_mcp.transfer.blobs import blob_enabled, get_config, get_store, transport_is_http
from x3d_mcp.transfer.tooling import run_heavy, tool_gate
from x3d_mcp.usd import usd_available

MAX_FILES, MAX_UNZIPPED = 2000, 2 << 30
HEAVY = 1 << 62                                                           # always off the event loop, one at a time


def _store(ctx, data: bytes, media_type: str, name: str) -> str:
    denied = tool_gate(ctx, get_config())
    if denied:
        raise ValueError(denied)
    return get_store().put(data, media_type=media_type, name=name)["blob_id"]


def _err(message) -> str:
    return json.dumps({"error": str(message)}, indent=2)


def _say(obj) -> str:
    from x3d_mcp.usd.cross import to_json
    return to_json(obj)


def _stdio() -> bool:
    return not (get_config().http or transport_is_http())


async def _x3d(content, path, blob_id, ctx):
    """(document, folder or None, file name)."""
    if content and content.strip():
        if (path or "").strip() or (blob_id or "").strip():
            raise ValueError("Provide exactly one of `content`, `path` or `blob_id`.")
        return content, None, ""
    data, _ = await resolve_bytes_input(path, blob_id, ctx)
    p = Path(path).expanduser().resolve() if (path or "").strip() else None
    return data, p.parent if p else None, p.name if p else ""


def _zip(folder: Path) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(folder))
    return out.getvalue()


def _unpack(data: bytes, folder: Path) -> Path:
    """A USD file, a usdz, or a zip of an asset folder, put where USD can open it. Returns the file to open."""
    if data[:4] != b"PK\x03\x04":
        ext = ".usda" if data[:5] == b"#usda" else ".usdc" if data[:8] == b"PXR-USDC" else ""
        if not ext:
            raise ValueError("not a USD file (usda, usdc or usdz) nor a zip of a USD folder")
        p = folder / f"asset{ext}"
        p.write_bytes(data)
        return p
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        items = [i for i in z.infolist() if not i.is_dir()]
        if items and items[0].filename.lower().endswith((".usd", ".usda", ".usdc")) and all(i.compress_type == zipfile.ZIP_STORED for i in items):
            p = folder / "asset.usdz"
            p.write_bytes(data)
            return p
        if len(items) > MAX_FILES or sum(i.file_size for i in items) > MAX_UNZIPPED:
            raise ValueError("the zip holds too much")
        tops, left = [], MAX_UNZIPPED
        for i in items:
            q = (folder / i.filename).resolve()
            if not q.is_relative_to(folder.resolve()) or (i.external_attr >> 28) == 0xA:
                raise ValueError(f"the zip holds an unsafe path: {i.filename[:80]!r}")
            q.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as src, open(q, "wb") as dst:
                while chunk := src.read(1 << 20):
                    left -= len(chunk)
                    if left < 0:
                        raise ValueError("the zip holds too much")
                    dst.write(chunk)
            if q.suffix.lower() in (".usd", ".usda", ".usdc", ".usdz") and not q.stem.endswith("-stage"):
                tops.append(q)
    if not tops:
        raise ValueError("the zip holds no USD file")
    return min(tops, key=lambda q: (len(q.relative_to(folder.resolve()).parts), len(q.name), q.name))


def register(mcp: FastMCP):

    @mcp.tool(structured_output=False)
    async def simready_annotate_x3d(content: str = "", path: str = "", blob_id: str = "", author: str = "", license: str = "", category: str = "",
                                    qcode: str = "", asset_type: str = "", forward: str = "", colorspace: str = "", thumbnail: str = "",
                                    masses: dict | None = None, materials: dict | None = None, labels: dict | None = None, out_path: str = "",
                                    ctx: Context = None) -> str:
        """Write the facts SimReady asks for into an X3D file, so that every USD made from it carries them.

        Only what you pass is written; nothing is guessed. Ask the author for what you do not know: never invent a
        licence, an author or a mass. A value that was there before is replaced and named in `changes`.

        Args:
            content / path / blob_id: the X3D document (XML), exactly one.
            author, license, category: free text, e.g. "Example Studio", "CC-BY-4.0", "sports car".
            qcode: the Wikidata code of the kind of thing, e.g. Q1420 (motor car). Look it up on wikidata.org.
            asset_type: optional, e.g. "vehicle".
            forward: the X3D axis the thing faces: +Z (the default elsewhere), +X, -Z ... or three numbers.
            colorspace: "srgb" or "linear": how the colour numbers in this file are meant. Set srgb when a PhysicalMaterial's
                baseColor was copied from a colour picker or a web hex value and looks too pale in Omniverse.
            thumbnail: path of a picture beside the file.
            masses: {DEF: kilograms}, for parts or RigidBody nodes. Part masses are summed into the body's.
            materials: {DEF of a part or Appearance: word}, e.g. {"Wheel_FL": "rubber"}; density and sensor look follow from it.
            labels: {DEF: {taxonomy: [words]}}, e.g. {"Wheel_FL": {"class": ["wheel"], "wikidata_qcode": ["Q446"]}}.
            out_path: stdio only: write the document here instead of returning it.
        """
        try:
            from x3d_mcp.usd.cross import annotate
            data, _, _ = await _x3d(content, path, blob_id, ctx)
            facts = {"author": author, "asset_license": license, "category": category, "qcode": qcode, "asset_type": asset_type}
            doc, changes = await run_heavy(annotate, data, facts, forward=forward, colorspace=colorspace, thumbnail=thumbnail, masses=masses,
                                           materials=materials, labels=labels, size=len(data))
            out = {"changes": changes or ["nothing to change"]}
            if out_path:
                if not _stdio():
                    return _err("out_path is for the stdio transport only")
                p = Path(out_path).expanduser().resolve()
                p.write_text(doc, encoding="utf-8")
                out["written"] = str(p)
            elif len(doc) > 100_000 and blob_enabled():
                out["blob_id"] = _store(ctx, doc.encode(), "model/x3d+xml", "annotated.x3d")
            elif len(doc) > 1_000_000:
                return _err("the document is large: pass out_path")
            else:
                out["document"] = doc
        except Exception as exc:  # parse errors and bad values are answers, not crashes
            return _err(exc)
        return _say(out)

    if not usd_available():
        return

    @mcp.tool(structured_output=False)
    async def x3d_to_usd(content: str = "", path: str = "", blob_id: str = "", out_dir: str = "", name: str = "", facts: dict | None = None,
                         forward: str = "", colors: str = "auto", only: str = "", kind: str = "auto", mass: float = 0, density: float = 0,
                         collider: str = "auto", max_pieces: int = 16, friction: float = -1, animation: bool = True, usdz: bool = False,
                         overwrite: bool = False, check: bool = True, trial: bool = True, profile_version: str = "auto", ctx: Context = None) -> str:
        """Turn an X3D scene into a SimReady USD asset for NVIDIA Omniverse and Isaac Sim, and prove it.

        Writes <out_dir>/<name>/<name>.usd (+Z up, metres, kilograms) with triangle meshes, UsdPreviewSurface and OpenPBR
        materials, rigid bodies, masses, inertias, convex colliders, friction, joints, labels, provenance, a thumbnail and one
        switch each for PhysX, Newton and MuJoCo, plus <name>-stage.usda with a floor and light to press play in. The USD is then
        read back by separate code and compared with the X3D, judged by NVIDIA's simready-validate (strictest Robotics-Prop
        profile it passes) and dropped on a floor in MuJoCo, when those are installed.

        READ THE ANSWER: `assumed` lists everything the file did not say and was filled in (a guessed mass is named there),
        `not_carried` what USD cannot hold, `missing_facts` what only the author can state, `next` what to do about it.
        Put facts in the X3D with simready_annotate_x3d rather than passing them here each time.

        Args:
            content / path / blob_id: the X3D document (XML, .x3dz or JSON), exactly one. Pictures and Inlines are found beside `path`.
            out_dir: stdio: the folder to write into (default: a folder "usd" beside `path`). Over HTTP the asset comes back as a zip blob.
            facts: {"author", "asset_license", "category", "qcode", "asset_type"} for facts the file does not carry.
            forward: the X3D axis the thing faces when the file does not say, e.g. "+X". Default +Z.
            colors: auto, srgb or linear: how the file's colour numbers are meant (auto: PhysicalMaterial linear, Material sRGB).
            only: DEF of one node to convert out of a larger scene.
            kind: auto, dynamic, kinematic or static, when the file has no RigidBody.
            mass, density: kilograms or kg/m3 for a single body whose file states none (0: not given).
            collider: auto, hull, compound, box, mesh (static bodies only) or none, for bodies that state no collision shape.
            friction: 0 or more to set it for every contact (-1: what the file says).
            profile_version: auto, or one of NVIDIA's Robotics-Prop versions such as 5.0.0.
        """
        try:
            from x3d_mcp.usd.cross import to_usd
            data, base, source = await _x3d(content, path, blob_id, ctx)
            options = dict(source=source, name=name, facts=facts, colors=colors, forward=forward or None, only=only, kind=kind, mass=mass or None,
                           density=density or None, collider=collider, max_pieces=max(1, min(int(max_pieces), 64)), friction=None if friction < 0 else friction,
                           animation=animation, usdz=usdz, check=check, trial=trial, profile_version=profile_version)
            if _stdio():
                if not out_dir and base is None:
                    return _err("out_dir is needed when the scene is not a file")
                return _say(await run_heavy(to_usd, data, Path(out_dir) if out_dir else base / "usd", base_dir=base, overwrite=overwrite, size=HEAVY, **options))
            if out_dir:
                return _err("out_dir is for the stdio transport only; over HTTP the asset comes back as a zip blob")
            if not blob_enabled():
                return _err("over HTTP this tool needs the blob store (docs/transfer-layer.md)")
            denied = tool_gate(ctx, get_config())                         # before the work, not after it
            if denied:
                return _err(denied)
            with tempfile.TemporaryDirectory(prefix="x3d-usd-") as d:
                r = await run_heavy(to_usd, data, d, size=HEAVY, **options)
                r = {k: v for k, v in r.items() if k not in ("folder", "stage")}
                r["usd"] = str(Path(r["usd"]).relative_to(Path(d).resolve()))
                r.pop("usdz", None)
                r["blob_id"] = _store(ctx, _zip(Path(d)), "application/zip", f"{Path(r['usd']).stem}.zip")
        except Exception as exc:
            return _err(exc)
        return _say(r)

    async def _usd_file(path, blob_id, ctx, folder):
        if (path or "").strip():
            if not _stdio():
                raise ValueError("path is for the stdio transport only; upload the file and pass its blob_id")
            if (blob_id or "").strip():
                raise ValueError("Provide exactly one of `path` or `blob_id`.")
            p = Path(path).expanduser().resolve()
            if not p.is_file():
                raise ValueError(f"file not found: {p}")
            return p
        data, _ = await resolve_bytes_input("", blob_id, ctx)
        return _unpack(data, Path(folder))

    @mcp.tool(structured_output=False)
    async def usd_to_x3d(path: str = "", blob_id: str = "", out_dir: str = "", name: str = "", embed_textures: bool = False, simulate: bool = False,
                         overwrite: bool = False, animation: bool = True, variants: dict | None = None, ctx: Context = None) -> str:
        """Turn a USD asset (.usd, .usda, .usdc, .usdz; from Omniverse, Isaac Sim, Blender ...) into an X3D 4.0 document.

        Any units and up axis are converted to X3D's metres and +Y up. Meshes, primitives, UsdPreviewSurface materials and
        pictures, rigid bodies, masses, inertias, colliders, joints and drives (RigidBodyPhysics), Xform animation, cameras,
        labels and provenance are carried; `not_carried` names the rest. The document is read back and compared before it is
        returned. Then run validate_x3d and validate_semantic on it, and render it.

        Args:
            path / blob_id: the USD file, exactly one (blob: a USD file or a zip of its folder).
            out_dir: stdio: folder for <name>.x3d and its pictures. Without it, the document is returned with its pictures embedded.
            embed_textures: put pictures into the document as data URIs.
            simulate: let an X3D browser run the physics when the scene loads (the asset has no floor and will fall).
            variants: {variant set: choice} on the default prim.
        """
        try:
            from x3d_mcp.usd.cross import to_x3d
            with tempfile.TemporaryDirectory(prefix="usd-in-") as d:
                usd = await _usd_file(path, blob_id, ctx, d)
                if out_dir and not _stdio():
                    return _err("out_dir is for the stdio transport only")
                name = name or (Path(path).stem if path else usd.stem)
                text, _, report = await run_heavy(to_x3d, usd, out_dir or None, name=name, embed=embed_textures or not out_dir, simulate=simulate,
                                                  overwrite=overwrite, animation=animation, variants=variants, within=None if path else d, size=HEAVY)
            if not out_dir:
                if len(text) > 100_000 and blob_enabled():
                    report["blob_id"] = _store(ctx, text.encode(), "model/x3d+xml", f"{name}.x3d")
                elif len(text) > 1_000_000:
                    return _err("the document is large: pass out_dir")
                else:
                    report["document"] = text
        except Exception as exc:
            return _err(exc)
        return _say(report)

    @mcp.tool(structured_output=False)
    async def usd_round_trip(content: str = "", path: str = "", blob_id: str = "", facts: dict | None = None, forward: str = "", colors: str = "auto",
                             only: str = "", kind: str = "auto", mass: float = 0, collider: str = "auto", ctx: Context = None) -> str:
        """Measure what an X3D scene keeps on the way to USD and back: X3D -> USD -> X3D -> USD, compared at every step.

        Compares sizes, surface area and its distribution, masses, centres of mass, inertias, collision shapes, friction,
        joints with limits and drives, materials and picture bytes, labels, metadata, provenance, views and motion. Every
        difference is listed with both values. Nothing is written. Options are those of x3d_to_usd.
        """
        try:
            from x3d_mcp.usd.cross import round_trip
            data, base, source = await _x3d(content, path, blob_id, ctx)
            return _say(await run_heavy(round_trip, data, base_dir=base, source=source, facts=facts, forward=forward or None, colors=colors, only=only,
                                        kind=kind, mass=mass or None, collider=collider, size=HEAVY))
        except Exception as exc:
            return _err(exc)

    @mcp.tool(structured_output=False)
    async def simready_check(path: str = "", blob_id: str = "", profile: str = "auto", version: str = "auto", trial: bool = True,
                             ctx: Context = None) -> str:
        """Judge a USD asset that already exists: NVIDIA's simready-validate, and a drop test in MuJoCo.

        `simready.blocking` names each unmet requirement and where it fails. version "auto" gives the strictest Robotics-Prop
        version that passes. When the validator is not installed the answer says so and is not a verdict.

        Args:
            path / blob_id: the USD file (blob: a USD file or a zip of its folder), exactly one.
            profile, version: a profile of NVIDIA's SimReady Foundation, e.g. Robotics-Prop 5.0.0. auto: Robotics-Prop for things
                that move; Material 1.0.0 (units, looks, packaging) for fixed scenery, which has no profile of its own.
            trial: also build the asset in MuJoCo from the USD alone and drop it on a floor.
        """
        try:
            from x3d_mcp.usd.judge import PROFILE, SCENERY, judge
            from x3d_mcp.usd.trial import drop
            from x3d_mcp.usd.usd_in import read_usd

            def work(usd):
                asset = read_usd(usd, animation=False, within=None if path else d)
                still = profile == "auto" and not any(b.kind != "static" for b in asset.bodies)
                which = SCENERY if still else (PROFILE if profile == "auto" else profile, version)
                out = {"simready": judge(usd, profile=which[0], version=which[1])}
                if trial:
                    out["trial"] = drop(asset)
                return out

            with tempfile.TemporaryDirectory(prefix="usd-in-") as d:
                return _say(await run_heavy(work, await _usd_file(path, blob_id, ctx, d), size=HEAVY))
        except Exception as exc:
            return _err(exc)
