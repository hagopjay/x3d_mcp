"""The core path, in one call each way:

    to_usd(x3d, out_dir)    X3D  -> SimReady USD folder, read back, compared, judged by NVIDIA's validator, dropped in MuJoCo
    to_x3d(usd, out_dir)    USD  -> X3D 4.0 document and its pictures, compared
    round_trip(x3d)         X3D  -> USD -> X3D -> USD, compared at every step
    annotate(x3d, facts)    writes missing SimReady facts into the X3D itself, so that they are stated once, at the source
"""
from __future__ import annotations

import gzip
import json
import re
import tempfile
from pathlib import Path

from x3d_mcp.usd.compare import compare, summary

FACTS = ("author", "asset_license", "category", "qcode", "asset_type")
NAMES = {"license": "asset_license", "creator": "author", "wikidata": "qcode", "type": "asset_type"}


def text_of(data) -> str | bytes:
    """X3D in XML, whatever came: XML, gzip'd XML (.x3dz) or the JSON encoding."""
    raw = data.encode() if isinstance(data, str) else bytes(data)
    if raw[:2] == b"\x1f\x8b":
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
            raw = f.read(1 << 30)
            if f.read(1):
                raise ValueError("the compressed document unfolds to more than 1 GB")
    if b"\0" in raw[:400]:
        raw = raw.decode("utf-16", "replace").encode()
    start = raw.lstrip(b"\xef\xbb\xbf \t\r\n")[:1]
    if start == b"{":
        from x3d_mcp.x3d_utils.json2xml import json_to_xml
        return json_to_xml(raw.decode("utf-8-sig"))
    if start != b"<":
        raise ValueError("not X3D in its XML or JSON encoding (convert ClassicVRML first)")
    return raw


def clean_facts(facts) -> dict:
    out = {}
    for k, v in (facts or {}).items():
        k = NAMES.get(k, k)
        if k not in (*FACTS, "asset_name", "description"):
            raise ValueError(f"unknown fact {k!r}; known: {', '.join(FACTS)}, asset_name, description")
        if v is None or not str(v).strip():
            continue
        out[k] = str(v).strip()
    if "qcode" in out and not re.fullmatch(r"Q[0-9]+", out["qcode"]):
        raise ValueError(f"qcode {out['qcode']!r} is not a Wikidata Q-code such as Q1420 (motor car)")
    return out


def to_usd(data, out_dir, *, base_dir=None, source="", name="", facts=None, colors="auto", forward=None, only="", kind="auto", mass=None, density=None,
           collider="auto", max_pieces=16, friction=None, restitution=None, animation=True, runtimes=True, stage=True, usdz=False, thumbnail=True,
           overwrite=False, check=True, trial=True, profile_version="auto", details=False, now=None) -> dict:
    from x3d_mcp.usd.complete import complete
    from x3d_mcp.usd.judge import PROFILE, SCENERY, judge
    from x3d_mcp.usd.usd_in import read_usd
    from x3d_mcp.usd.usd_out import write_usd
    from x3d_mcp.usd.x3d_in import read_x3d

    given = clean_facts(facts)
    asset = read_x3d(text_of(data), base_dir, name=name, source=source, colors=colors, forward=forward, only=only, animation=animation)
    asset.facts.update(given)
    complete(asset, kind=kind, mass=mass, density=density, collider=collider, max_pieces=max_pieces, friction=friction, restitution=restitution)
    rep = write_usd(asset, out_dir, name=name, runtimes=runtimes, stage=stage, thumbnail=thumbnail, overwrite=overwrite, now=now)
    back = read_usd(rep["usd"])
    kept = compare(asset, back)
    out = {"usd": rep["usd"], "folder": rep["folder"], **({"stage": rep["stage"]} if "stage" in rep else {}),
           **{k: rep[k] for k in ("default_prim", "bodies", "moving_bodies", "joints", "colliders", "mass_kg", "meshes", "triangles", "materials", "textures", "runtimes", "bytes")},
           "size_m": [round(h - low, 6) for low, h in zip(*rep["bounds"])],
           "mass_from": sorted({b.mass_source for b in asset.bodies if b.mass_source}), "repaired": rep["repaired"],
           "read_back": {"agrees": kept["same"], "checks": f"{kept['passed']} of {kept['of']}", "changed": kept["changed"][:20]},
           "missing_facts": rep["missing_facts"], "assumed": asset.assumed, "not_carried": asset.lost, "notes": rep["notes"]}
    if usdz:
        out["usdz"] = _usdz(rep["usd"], overwrite)
    if check:
        out["simready"] = judge(rep["usd"], profile=PROFILE if rep["moving_bodies"] else SCENERY[0], version=profile_version if rep["moving_bodies"] else SCENERY[1])
    if trial:
        from x3d_mcp.usd.trial import drop
        out["trial"] = drop(back)
    if details:
        out["checks"] = kept["checks"]
    out["next"] = _next(out)
    return out


def _next(r) -> list:
    """What is left to do, most important first."""
    out = []
    if r["missing_facts"]:
        out.append(f"SimReady wants {', '.join(r['missing_facts'])}; the file does not say. Ask the author, then call simready_annotate_x3d (or pass facts). Never invent them.")
    if any("mass" in x or "density 1000" in x for x in r["assumed"] if "to weigh" in x):
        out.append("The mass is an estimate. State it: <MetadataDouble name=\"massKg\"/> in a part's MetadataSet, or pass mass.")
    s = r.get("simready") or {}
    if s.get("passed") is False:
        if not r["moving_bodies"]:
            out.append("Nothing here moves, so it was judged as scenery; pass kind=dynamic if it should move.")
        out.append("NVIDIA's validator names what blocks it under simready.blocking.")
    elif s.get("available") is False:
        out.append("Not judged by NVIDIA's validator: " + s["why"])
    if (r.get("trial") or {}).get("ok") is False:
        out.append("The drop test failed; see trial.")
    return out


def _usdz(usd, overwrite) -> str:
    from pxr import Sdf, UsdUtils
    p = Path(usd)
    out = p.parent.parent / f"{p.stem}.usdz"
    if out.exists() and not overwrite:
        raise FileExistsError(f"{out} exists; pass overwrite=true to replace it")
    if not UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath(str(p)), str(out)):
        raise ValueError("the usdz package could not be written")
    return str(out)


def to_x3d(usd, out_dir=None, *, name="", embed=False, simulate=False, overwrite=False, animation=True, variants=None, within=None):
    """(document text, pictures, report). With out_dir, also written: <out_dir>/<name>.x3d and <out_dir>/textures/."""
    from x3d_mcp.usd.usd_in import read_usd
    from x3d_mcp.usd.x3d_in import read_x3d
    from x3d_mcp.usd.x3d_out import write_x3d

    asset = read_usd(usd, animation=animation, variants=variants, within=within)
    if not any(True for _ in asset.parts()) and not asset.bodies:
        raise ValueError("the USD draws nothing X3D can hold" + ("; not carried: " + "; ".join(asset.lost[:4]) if asset.lost else ""))
    name = re.sub(r"[^\w.-]+", "_", name or Path(usd).stem) or "asset"
    text, files = write_x3d(asset, embed=embed, texture_dir=f"{name}-textures", simulate=simulate)
    with tempfile.TemporaryDirectory(prefix="x3d-back-") as d:            # judge the document as a reader will meet it: from disk
        _save(Path(d), name, text, files)
        back = read_x3d(text, d, source=f"{name}.x3d")
    kept = compare(asset, back)
    report = {"bodies": len(asset.bodies), "joints": len(asset.joints), "triangles": sum(len(p.mesh.tris) for _, _, p, _ in asset.parts()),
              "materials": len(asset.materials()), "textures": len(files), "bytes": len(text.encode()),
              "read_back": {"agrees": kept["same"], "checks": f"{kept['passed']} of {kept['of']}", "changed": kept["changed"][:20]},
              "assumed": asset.assumed, "not_carried": list(dict.fromkeys(asset.lost + back.lost))}
    if out_dir is not None:
        out = Path(out_dir).expanduser().resolve()
        doc = out / f"{name}.x3d"
        if doc.exists() and not overwrite:
            raise FileExistsError(f"{doc} exists; pass overwrite=true to replace it")
        out.mkdir(parents=True, exist_ok=True)
        _save(out, name, text, files)
        report["x3d"] = str(doc)
    return text, files, report


def _save(folder, name, text, files):
    for k, v in files.items():
        p = folder / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(v)
    (folder / f"{name}.x3d").write_text(text, encoding="utf-8")


def round_trip(data, *, base_dir=None, source="", facts=None, **options) -> dict:
    """X3D -> USD -> X3D -> USD in a scratch folder. `there` compares the first reading with the first USD, `back` that USD
    with the X3D made from it, and `again` the first reading with the USD made from that X3D."""
    from x3d_mcp.usd.complete import complete
    from x3d_mcp.usd.usd_in import read_usd
    from x3d_mcp.usd.usd_out import write_usd
    from x3d_mcp.usd.x3d_in import read_x3d
    from x3d_mcp.usd.x3d_out import write_x3d

    read = {k: options.pop(k) for k in ("colors", "forward", "only", "animation") if k in options}
    a = read_x3d(text_of(data), base_dir, source=source, **read)
    a.facts.update(clean_facts(facts))
    complete(a, **options)
    with tempfile.TemporaryDirectory(prefix="x3d-usd-") as d:
        one = read_usd(write_usd(a, Path(d) / "1", thumbnail=False, runtimes=False)["usd"])
        text, files = write_x3d(one)
        _save(Path(d) / "2", "back", text, files) if files else None
        two = read_x3d(text, Path(d) / "2" if files else None, source=f"{a.name}.x3d", name=a.name)
        complete(two)
        three = read_usd(write_usd(two, Path(d) / "3", thumbnail=False, runtimes=False)["usd"])
        steps = {"there": compare(a, one), "back": compare(one, two), "again": compare(a, three)}
    say = lambda c: {"agrees": c["same"], "checks": f"{c['passed']} of {c['of']}", "changed": c["changed"][:20]}  # noqa: E731
    return {"agrees": all(c["same"] for c in steps.values()), **{k: say(c) for k, c in steps.items()},
            "assumed": a.assumed, "not_carried": a.lost, "summary": summary(steps["again"])}


# ----------------------------------------------------------------------------------- facts at the source
META = {"author": "creator", "asset_license": "license", "category": "simready:category", "qcode": "simready:qcode", "asset_type": "simready:asset_type",
        "asset_name": "title", "description": "description"}
SAME = {"author": ("creator", "author", "dc.creator"), "asset_license": ("license", "rights", "dc.rights"), "category": ("simready:category", "category"),
        "qcode": ("simready:qcode", "wikidata", "qcode")}


def annotate(data, facts=None, *, forward="", colorspace="", thumbnail="", masses=None, materials=None, labels=None):
    """(document, list of changes). Only what is named is written; a fact that is already there is replaced and reported.

    masses: {DEF: kilograms}; materials: {DEF of a part or Appearance: material word}; labels: {DEF: {taxonomy: [words]}}."""
    from lxml import etree

    root = _keep(data)
    tag = lambda e: etree.QName(e).localname if isinstance(e.tag, str) else ""  # noqa: E731
    scene = next((e for e in root.iter() if tag(e) == "Scene"), None)
    if scene is None:
        raise ValueError("not an X3D XML document: it needs an <X3D> root with a <Scene>")
    ns = root.tag[:-len(tag(root))]
    head = next((e for e in root if tag(e) == "head"), None)
    if head is None:
        head = etree.Element(ns + "head")
        root.insert(0, head)
        head.tail = "\n"
    done = []

    def meta(name, value, also=()):
        for m in head:
            if tag(m) == "meta" and (m.get("name") or "").strip().lower() in (name.lower(), *also):
                if (m.get("content") or "").strip() == value:
                    return
                if (m.get("content") or "").strip():
                    done.append(f"{m.get('name')}: {m.get('content')!r} replaced by {value!r}")
                else:
                    done.append(f"{m.get('name')}: {value!r}")
                m.set("content", value)
                return
        m = etree.SubElement(head, ns + "meta")
        m.set("name", name)
        m.set("content", value)
        m.tail = "\n"
        done.append(f"{name}: {value!r}")

    for k, v in clean_facts(facts).items():
        meta(META[k], v, SAME.get(k, ()))
    if forward:
        if not re.fullmatch(r"[+-]?[XYZxyz]|(\s*[-+.\deE]+){3}\s*", forward):
            raise ValueError("forward must be an axis such as +Z or three numbers")
        meta("simready:forward", forward.strip())
    if colorspace:
        if colorspace not in ("srgb", "linear"):
            raise ValueError("colorspace must be srgb or linear")
        meta("simready:colorspace", colorspace)
    if thumbnail:
        meta("Image", thumbnail)
    defs = {}
    for e in scene.iter():
        if isinstance(e.tag, str) and e.get("DEF"):
            defs.setdefault(e.get("DEF"), e)

    def node(name):
        if name not in defs:
            raise ValueError(f"no node with DEF {name!r}; there are: {', '.join(list(defs)[:30])}")
        return defs[name]

    def put(owner, set_name, kind, name, value):
        held = [c for c in owner if isinstance(c.tag, str) and tag(c).startswith("Metadata")]
        wrap = next((c for c in held if tag(c) == "MetadataSet" and c.get("name") == "simready"), None)
        s = next((c for c in (*held, *(wrap if wrap is not None else ())) if tag(c) == "MetadataSet" and (c.get("name") or "") == set_name), None)
        if s is None:
            s = etree.Element(ns + "MetadataSet")
            s.set("containerField", "metadata")
            s.set("name", set_name)
            if not held:
                owner.insert(0, s)
            else:                                                        # the field holds one node: what is there and this go into a set
                if wrap is None:
                    wrap = etree.Element(ns + "MetadataSet")
                    wrap.set("containerField", "metadata")
                    wrap.set("name", "simready")
                    owner.insert(list(owner).index(held[0]), wrap)
                    for c in held:
                        c.set("containerField", "value")
                        wrap.append(c)
                s.set("containerField", "value")
                wrap.append(s)
        m = next((c for c in s if c.get("name") == name), None)
        if m is None:
            m = etree.SubElement(s, ns + kind)
            m.set("containerField", "value")
            m.set("name", name)
        was = m.get("value")
        m.set("value", value)
        done.append(f"{owner.get('DEF')}: {name} = {value}" + (f" (was {was})" if was not in (None, value) else ""))

    for d, kg in (masses or {}).items():
        if not float(kg) > 0:
            raise ValueError(f"mass of {d} must be a positive number of kilograms")
        e = node(d)
        if tag(e) == "RigidBody":
            done.append(f"{d}: mass = {float(kg):g}" + (f" (was {e.get('mass')})" if e.get("mass") else ""))
            e.set("mass", f"{float(kg):g}")
        else:
            old = next((m for m in e.iter() if isinstance(m.tag, str) and tag(m) in ("MetadataDouble", "MetadataFloat") and m.get("name") == "massKg"), None)
            if old is not None and old.getparent().getparent() is e:
                done.append(f"{d}: massKg = {float(kg):g} (was {old.get('value')})")
                old.set("value", f"{float(kg):g}")
            else:
                put(e, "simready:part", "MetadataDouble", "massKg", f"{float(kg):g}")
    esc = lambda v: " ".join('"' + str(x).replace("\\", "\\\\").replace('"', '\\"') + '"' for x in ([v] if isinstance(v, str) else v))  # noqa: E731
    for d, word in (materials or {}).items():
        put(node(d), "semantics:labels", "MetadataString", "material", esc(word))
    for d, taxes in (labels or {}).items():
        for t, words in taxes.items():
            put(node(d), "semantics:labels", "MetadataString", t, esc(words))
    tree = root.getroottree()
    doc = etree.tostring(tree, encoding="unicode", doctype=tree.docinfo.doctype or None)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + doc + ("" if doc.endswith("\n") else "\n"), done


def _keep(text):
    """Parse for editing: comments and spacing stay."""
    from x3d_mcp.usd.x3d_doc import parse
    raw = text_of(text)
    return parse(raw if isinstance(raw, bytes) else raw.encode())


def to_json(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=lambda x: x.tolist() if hasattr(x, "tolist") else str(x))
