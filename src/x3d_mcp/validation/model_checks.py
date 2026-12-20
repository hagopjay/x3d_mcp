"""Checks read straight from the X3D object model: a value outside its stated range, a value not in its list, and
a node switched off for good.

The X3D Unified Object Model gives every field its type, and for many fields a range (minInclusive, maxInclusive,
minExclusive, maxExclusive) or a closed list of values. The XSD enforces those for single numbers and single
tokens. It does not enforce them where the value is a vector or an array: `attenuation='-1 0 0'`,
`skyAngle='-1'`, `weight='0 1 1'`, `colorIndex='-2'` and `matchCriterion='SOMETIMES'` all pass the schema.

Where these came from: no test set. They were written for blind court 5 from the grid of mistake classes in
x3d.loom `flywheel/court-5/grid`, which lists every field of every node where the object model states a range or
a list, and probes each one with a wrong file and its corrected twin. The probe found 48 range fields and 6 list
fields that both the schema and the semantic checks let through.

The same probe found that of the 136 fields named enabled, on, visible or load, the kernel noticed a false that
nothing in the file can turn true on five. `check_switched_off` covers enabled, on and load on every node that has
them, as a note: a page that hosts the scene can still switch the node on from outside, and in 1,685 real scenes
that is what most such nodes are for. Two things the probe also found are left out on purpose. A visible='false'
is often meant. And a sensor that no ROUTE leaves looks dead from the file, but 2,069 of the TouchSensors in those
real scenes have no ROUTE and are listened to by the page; from the file alone that is not a mistake.

Each check takes the Scene element (or any ancestor of it) and returns Diagnostics.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

from lxml import etree

from x3d_mcp.validation.data_checks import _diag, _tag, _urls
from x3d_mcp.validation.inert_checks import SENSORS, _has_is, _into, _level, _routes

_MODEL = Path(__file__).resolve().parent / "schemas" / "X3dUnifiedObjectModel-4.0.xml"
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_COLOUR = {"SFColor", "MFColor", "SFColorRGBA", "MFColorRGBA"}        # colour-out-of-range already reports these
_NO_NUMBERS = {"SFString", "MFString", "SFBool", "MFBool", "SFNode", "MFNode", "SFImage", "MFImage"}
_SWITCHES = {"enabled": "does nothing", "on": "stays dark", "load": "is never loaded"}
_ANGLE_TOPS = (math.pi / 2, math.pi, 2 * math.pi)
# The object model states one range for the whole field. Where the standard's prose bounds only some of the
# numbers, the others are left alone: a ClipPlane's fourth number is a distance (19775-1 12.4.5), not part of
# the unit normal.
_ONLY_FIRST = {("ClipPlane", "plane"): (3, 4)}                         # (numbers judged, numbers per value)


def _float(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def _tables():
    """(ranges, lists, switches): node -> field -> (lo, lo_open, hi, hi_open, type); node -> field ->
    (type, tokens); node -> the fields among enabled, on, load that it has."""
    ranges, lists, switches = {}, {}, {}
    root = etree.parse(str(_MODEL)).getroot()
    for node in root.find("ConcreteNodes"):
        for f in node.iter("field"):
            if f.get("type") == "SFBool" and f.get("accessType") == "inputOutput" and f.get("name") in _SWITCHES:
                switches.setdefault(node.get("name"), set()).add(f.get("name"))
    for node in root.find("ConcreteNodes"):
        name = node.get("name")
        for f in node.iter("field"):
            ftype, fname = f.get("type"), f.get("name")
            if f.get("accessType") not in ("inputOutput", "initializeOnly"):
                continue
            lo, lox = _float(f.get("minInclusive")), _float(f.get("minExclusive"))
            hi, hix = _float(f.get("maxInclusive")), _float(f.get("maxExclusive"))
            if ftype not in _NO_NUMBERS | _COLOUR and any(v is not None for v in (lo, lox, hi, hix)):
                ranges.setdefault(name, {})[fname] = (lo if lo is not None else lox, lo is None and lox is not None,
                                                      hi if hi is not None else hix, hi is None and hix is not None, ftype)
            values = [e.get("value") for e in f.findall("enumeration")]
            if values and f.get("additionalEnumerationValuesAllowed") != "true" and ftype in ("SFString", "MFString"):
                tokens = set()
                for v in values:
                    tokens.update(re.findall(r'"([^"]*)"', v) if ftype == "MFString" else [v])
                lists.setdefault(name, {})[fname] = (ftype, tokens)
    return ranges, lists, switches


def _own_angle_unit(scene) -> bool:
    root = scene.getroottree().getroot()
    return any(_tag(u) == "unit" and (u.get("category") or "").lower() == "angle" for u in root.iter())


def _says(lo, lo_open, hi, hi_open) -> str:
    parts = []
    if lo is not None:
        parts.append(f"{'greater than' if lo_open else 'at least'} {lo:g}")
    if hi is not None:
        parts.append(f"{'less than' if hi_open else 'at most'} {hi:g}")
    return " and ".join(parts)


def check_field_ranges(scene) -> list:
    """A number in a vector or array field lies outside the range the standard states for that field. A single
    out-of-range number is the schema's to refuse; this reports the fields the schema cannot judge, and the single
    numbers too, so that the finding names the field and its range in plain words."""
    ranges = _tables()[0]
    own_angles = _own_angle_unit(scene)
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE"):
            continue
        for field, (lo, lo_open, hi, hi_open, ftype) in ranges.get(_tag(el), {}).items():
            raw = el.get(field)
            if raw is None:
                continue
            if own_angles and hi is not None and any(abs(hi - t) < 1e-3 for t in _ANGLE_TOPS):
                continue                                              # the file measures angles its own way
            nums = [float(x) for x in _NUMBER.findall(raw)]
            if (_tag(el), field) in _ONLY_FIRST:
                judged, width = _ONLY_FIRST[(_tag(el), field)]
                nums = [x for i, x in enumerate(nums) if i % width < judged]
            bad = [x for x in nums if (lo is not None and (x <= lo if lo_open else x < lo))
                   or (hi is not None and (x >= hi if hi_open else x > hi))]
            if not bad:
                continue
            unit_box = lo == -1 and hi == 1 and ftype not in ("SFFloat", "SFDouble", "MFFloat", "MFDouble")
            shown = ", ".join(f"{x:g}" for x in bad[:3]) + (" ..." if len(bad) > 3 else "")
            out.append(_diag("info" if unit_box else "warning", "field-out-of-range", el,
                             f"has {field} with {shown}, but the standard states that every number in {field} is "
                             f"{_says(lo, lo_open, hi, hi_open)}. A browser may clamp it, ignore the field or draw "
                             f"something else."))
    return out


def check_field_lists(scene) -> list:
    """A string field that takes one of a closed list of values holds a value that is not in the list."""
    lists = _tables()[1]
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE"):
            continue
        for field, (ftype, tokens) in lists.get(_tag(el), {}).items():
            raw = el.get(field)
            if raw is None or not raw.strip():
                continue
            given = re.findall(r'"([^"]*)"', raw) if ftype == "MFString" and '"' in raw else [raw.strip()]
            bad = [g for g in given if g not in tokens]
            if not bad:
                continue
            flat = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
            low = {flat(t): t for t in tokens}
            hint = next((f" Did you mean {low[flat(b)]!r}? Values are matched letter for letter." for b in bad if flat(b) in low), "")
            out.append(_diag("warning", "field-value-not-listed", el,
                             f"has {field} {', '.join(repr(b) for b in bad[:3])}, which is not one of the values the "
                             f"standard lists for it ({', '.join(sorted(tokens)[:8])}{' ...' if len(tokens) > 8 else ''}).{hint}"))
    return out


def _in_prototype(el) -> bool:
    return any(_tag(a) in ("ProtoBody", "ProtoInterface", "field", "fieldValue") for a in el.iterancestors())


def check_switched_off(scene) -> list:
    """A node written with enabled, on or load false, in a file where no ROUTE ever sends that field a value, is
    off for the life of the scene. Pointing sensors and Inline have their own, more specific findings."""
    switches = _tables()[2]
    routes, out = _routes(scene), []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE") or _has_is(el) or _in_prototype(el):
            continue
        tag = _tag(el)
        for field in sorted(switches.get(tag, ())):
            if (el.get(field) or "").strip().lower() != "false":
                continue
            if (tag in SENSORS and field == "enabled") or (tag == "Inline" and field == "load"):
                continue                                              # sensor-disabled-never-enabled, inline-never-loads
            name = el.get("DEF")
            if name and any(t == name and tf == field for _, _, t, tf in routes):
                continue
            out.append(_diag("info", "switched-off-for-good", el,
                             f"is written with {field}='false' and nothing in this file ROUTEs a value to its {field} "
                             f"field, so it {_SWITCHES[field]} unless a script outside this file switches it on. If "
                             f"that is not meant, remove {field}='false' or ROUTE a true to set_{field}."))
    return out


# Two fields of one node that name the low and the high end of one thing. Only pairs where the standard gives the
# order a meaning are here. Left out on purpose: Arc2D startAngle and endAngle (an arc may wrap), a joint's stops
# and HAnimMotion's frames (low above high can be meant), and stopTime before startTime (legal: it is ignored).
_LOW_HIGH = {
    "Disk2D": [("innerRadius", "outerRadius", "the hole is wider than the disk, so what is drawn is not defined")],
    "Sound": [("minFront", "maxFront", "the full-volume region reaches past the region where the sound is heard at all"),
              ("minBack", "maxBack", "the full-volume region reaches past the region where the sound is heard at all")],
    "SpatialSound": [("coneInnerAngle", "coneOuterAngle", "the full-volume cone is wider than the cone outside which the sound is quietest")],
    "Analyser": [("minDecibels", "maxDecibels", "the analyser's range is empty, which Web Audio refuses")],
    "Delay": [("delayTime", "maxDelayTime", "the delay asked for is longer than the longest delay the node allows")],
    "PointProperties": [("pointSizeMinValue", "pointSizeMaxValue", "no point size satisfies both limits")],
    "TextureProjector": [("nearDistance", "farDistance", "nothing lies between the two planes, so nothing is projected")],
    "TextureProjectorParallel": [("nearDistance", "farDistance", "nothing lies between the two planes, so nothing is projected")],
}


def _one(el, field):
    found = _NUMBER.findall(el.get(field) or "")
    return float(found[0]) if len(found) == 1 else None


@lru_cache(maxsize=1)
def _defaults():
    """node -> field -> the default the object model states, where it is a single number."""
    out = {}
    for node in etree.parse(str(_MODEL)).getroot().find("ConcreteNodes"):
        for f in node.iter("field"):
            v = _float(f.get("default"))
            if v is not None:
                out.setdefault(node.get("name"), {})[f.get("name")] = v
    return out


def _one_or_default(el, field):
    """The value in force: the one written, or the default when the field is left out. A relation between two
    fields holds between their values whether or not both were written (blind court 5, s/fault-15: a
    pointSizeMinValue of 5 with the maximum left at its default 1)."""
    if el.get(field) is not None:
        return _one(el, field)
    return _defaults().get(_tag(el), {}).get(field)


def check_low_above_high(scene) -> list:
    """Two fields name the low and the high end of one range, and the low one is written above the high one."""
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE") or _tag(el) not in _LOW_HIGH:
            continue
        for low, high, why in _LOW_HIGH[_tag(el)]:
            if el.get(low) is None and el.get(high) is None:
                continue
            a, b = _one_or_default(el, low), _one_or_default(el, high)
            if a is None or b is None or a <= b:
                continue
            if low == "nearDistance" and (a <= 0 or b <= 0):
                continue                                              # -1 means automatic
            out.append(_diag("warning", "low-above-high", el,
                             f"has {low}={a:g} above {high}={b:g}"
                             f"{'' if el.get(low) is not None and el.get(high) is not None else ' (one of them is the default)'}: "
                             f"{why}. Swap them if they were written the wrong way round, or set the other one too."))
    return out


def check_angles_rise(scene) -> list:
    """A Background's skyAngle and groundAngle list where each colour band ends, counted from the pole. The
    standard requires them in non-decreasing order (19775-1 24.4.1); a list that goes down has no drawing."""
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE") or _tag(el) not in ("Background", "TextureBackground"):
            continue
        for field in ("skyAngle", "groundAngle"):
            v = [float(x) for x in _NUMBER.findall(el.get(field) or "")]
            if any(b < a for a, b in zip(v, v[1:])):
                out.append(_diag("warning", "background-angles-not-rising", el,
                                 f"has {field} {' '.join(f'{x:g}' for x in v[:6])}, which goes down. The angles must rise "
                                 f"from the pole outwards, one for each colour band after the first."))
    return out


# ------------------------------------------------------------------ addresses, time and bindable nodes
# Third pass of the court 5 grid: the classes "address", "time" and "bindable". Each mistake below can be read
# from the file alone.
_IMAGE = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "ktx2", "ktx", "dds", "avif", "tif", "tiff", "hdr", "exr"}
_MOVIE = {"mp4", "webm", "ogv", "mov", "mpg", "mpeg", "avi", "m4v", "mkv"}
_AUDIO = {"wav", "mp3", "ogg", "oga", "flac", "aac", "m4a", "mid", "midi", "opus", "aiff"}
_SCENE = {"x3d", "x3dv", "x3db", "x3dz", "x3dvz", "x3dj", "wrl", "wrz", "gltf", "glb", "json", "ply", "stl", "obj"}
_CODE = {"js", "mjs", "es", "class", "jar"}
_SHADER = {"glsl", "vert", "frag", "vs", "fs", "wgsl", "vp", "fp", "geom", "comp", "shader"}
_VOLUME = {"nrrd", "raw", "vol", "dcm", "dicom", "nii"}
_KINDS = {"an image": _IMAGE, "a movie": _MOVIE, "a sound": _AUDIO, "a scene": _SCENE, "a script": _CODE,
          "a shader": _SHADER, "a volume": _VOLUME}
_BACK_URLS = ("backUrl", "bottomUrl", "frontUrl", "leftUrl", "rightUrl", "topUrl")
# node -> (url fields, kinds it can load, what it loads). SVG is left out everywhere: it is an image and a scene.
_URL_KIND = {
    "ImageTexture": (("url",), _IMAGE | _MOVIE, "an image"),
    "ImageCubeMapTexture": (("url",), _IMAGE, "an image"),
    "ImageTexture3D": (("url",), _IMAGE | _VOLUME, "a volume or image"),
    "Background": (_BACK_URLS, _IMAGE, "an image"),
    "MovieTexture": (("url",), _MOVIE | _AUDIO | {"gif"}, "a movie or sound"),
    "AudioClip": (("url",), _AUDIO | _MOVIE, "a sound"),
    "BufferAudioSource": (("url",), _AUDIO | _MOVIE, "a sound"),
    "Inline": (("url",), _SCENE, "a scene"),
    "GeoLOD": (("rootUrl", "child1Url", "child2Url", "child3Url", "child4Url"), _SCENE, "a scene"),
    "Script": (("url",), _CODE, "a script"),
    "ShaderPart": (("url",), _SHADER | {"txt"}, "a shader"),
    "ShaderProgram": (("url",), _SHADER | {"txt"}, "a shader"),
}
_EPOCH_RECENT = 1.5e9          # 14 July 2017 as X3D time; a literal time below it is long past


def _extension(url: str):
    u = url.strip()
    if not u or re.match(r"(?i)(data|ecmascript|javascript|vrmlscript|blob):", u) or "\n" in u:
        return None
    u = re.split(r"[?#]", u, maxsplit=1)[0]
    m = re.search(r"\.([A-Za-z0-9]{1,6})$", u)
    return m.group(1).lower() if m else None


def check_url_kind(scene) -> list:
    """Every address a node gives names a file of a kind the node cannot load: an ImageTexture pointed at a scene,
    an Inline pointed at a picture, an AudioClip pointed at an image. Judged from the file extension only, and only
    when every address in the list has an extension that is known and belongs to another kind."""
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE") or _tag(el) not in _URL_KIND or _has_is(el):
            continue
        fields, ok, what = _URL_KIND[_tag(el)]
        for field in fields:
            urls = _urls(el.get(field) or "")
            exts = [_extension(u) for u in urls]
            if not urls or any(e is None or e in ok or e == "svg" for e in exts):
                continue
            named = [next((k for k, v in _KINDS.items() if e in v), None) for e in exts]
            if any(n is None for n in named):
                continue                                              # an extension this table does not know
            out.append(_diag("warning", "url-wrong-kind", el,
                             f"has {field} {' '.join(repr(u) for u in urls[:3])}, which by its extension is {named[0]}, "
                             f"but a {_tag(el)} loads {what}. Nothing will load. Give it {what} file, or use the node "
                             f"that loads {named[0]}."))
    return out


@lru_cache(maxsize=1)
def _clocks():
    """node -> True when it has a loop field, for every node with startTime and stopTime except TimeSensor
    (plays_checks covers that one, and asks first whether anything listens to it)."""
    out = {}
    for node in etree.parse(str(_MODEL)).getroot().find("ConcreteNodes"):
        names = {f.get("name") for f in node.iter("field")}
        if {"startTime", "stopTime"} <= names and node.get("name") != "TimeSensor":
            out[node.get("name")] = "loop" in names
    return out


def check_media_clocks(scene) -> list:
    """startTime, stopTime, pauseTime and resumeTime are absolute times, seconds since 1970, on every
    time-dependent node (19775-1 8.2.4), not only on TimeSensor. A small literal reads like a delay and is not
    one: a sound with stopTime='5' was stopped in 1970 and never plays."""
    out, routes, clocks = [], _routes(scene), _clocks()
    lvl = _level(scene)
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE") or _tag(el) not in clocks or _has_is(el):
            continue
        if (el.get("enabled") or "true").strip().lower() == "false":
            continue
        name, tag = el.get("DEF"), _tag(el)
        st, sp, pt, rt = (_one(el, k) or 0.0 for k in ("startTime", "stopTime", "pauseTime", "resumeTime"))
        loop = (el.get("loop") or "false").strip().lower() == "true"
        if 0 < sp < _EPOCH_RECENT and sp > st and not _into(routes, name, {"startTime", "stopTime", "enabled"}):
            out.append(_diag(lvl, "clock-stopped-in-past", el,
                             f"has stopTime {sp:g} later than startTime {st:g}. Both are seconds after 1 January 1970, so "
                             f"this {tag} was stopped long before the file loads and never plays. Leave stopTime at 0, and "
                             f"ROUTE a time to set_stopTime when it should stop."))
        elif 0 < pt < _EPOCH_RECENT and pt > rt and not _into(routes, name, {"pauseTime", "resumeTime", "enabled"}):
            out.append(_diag(lvl, "clock-paused-forever", el,
                             f"has pauseTime {pt:g} later than resumeTime {rt:g}. Both are seconds after 1 January 1970, so "
                             f"this {tag} is paused as soon as it starts and nothing resumes it. Leave pauseTime at 0, and "
                             f"ROUTE a time to set_pauseTime when it should pause."))
        elif (clocks[tag] and not loop and 0 < st < _EPOCH_RECENT
              and not _into(routes, name, {"startTime", "stopTime", "enabled", "loop"})):
            out.append(_diag(lvl, "clock-start-in-past", el,
                             f"has loop false and startTime {st:g}, which is {st:g} seconds after 1 January 1970, not a delay "
                             f"of {st:g} seconds. Its one play ended long before the file loads. ROUTE a time (for example a "
                             f"TouchSensor touchTime) to set_startTime, or set loop='true'."))
    return out


def check_refresh_limit(scene) -> list:
    """autoRefresh is the wait between reloads and autoRefreshTimeLimit is when reloading stops (0 means never).
    A limit shorter than the wait stops the reloading before the first reload."""
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or el.get("USE") or el.get("autoRefresh") is None:
            continue
        every, limit = _one(el, "autoRefresh"), _one(el, "autoRefreshTimeLimit")
        if limit is None and el.get("autoRefreshTimeLimit") is None:
            limit = 3600.0                                            # the default
        if every and limit and 0 < limit < every:
            out.append(_diag("warning", "refresh-limit-below-interval", el,
                             f"has autoRefresh {every:g} s and autoRefreshTimeLimit {limit:g} s: reloading stops before the "
                             f"first reload, so the file is never refreshed. Raise the limit, or set it to 0 for no limit."))
    return out


_STACKS = {"Background": "background", "TextureBackground": "background", "Fog": "fog", "NavigationInfo": "navigation"}


def check_never_bound(scene) -> list:
    """Only the first Background, Fog or NavigationInfo in a file is bound when it loads (19775-1 7.2.2). A later
    one shows only when something binds it. Reported as a note where no ROUTE reaches its set_bind and it has no
    DEF a page could find it by: then nothing in the file or outside it can bind it. Viewpoints are left alone,
    because a browser lists them for the user to pick."""
    out, routes, seen = [], _routes(scene), set()
    for el in scene.iter():
        if not isinstance(el.tag, str) or _tag(el) not in _STACKS:
            continue
        if any(_tag(a) in ("ProtoDeclare", "ProtoBody", "ExternProtoDeclare", "Switch", "LOD") for a in el.iterancestors()):
            continue
        parent = el.getparent()
        if parent is not None and _tag(parent).endswith("Viewpoint"):
            continue                                                  # X3D 4.0: a Viewpoint's own navigationInfo
        stack = _STACKS[_tag(el)]
        if stack not in seen:
            seen.add(stack)
            continue
        if el.get("USE") or el.get("DEF") or _has_is(el):
            continue
        out.append(_diag("info", "bindable-never-bound", el,
                         f"is not the first {stack} node in the file, has no DEF and no ROUTE to set_bind: only the first "
                         f"one is bound when the file loads, so this one is never used. Remove the earlier one, or give "
                         f"this one a DEF and bind it."))
    return out


MODEL_CHECKS = [check_field_ranges, check_field_lists, check_switched_off, check_low_above_high, check_angles_rise,
                check_url_kind, check_media_clocks, check_refresh_limit, check_never_bound]
