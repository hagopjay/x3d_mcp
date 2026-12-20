"""Six checks written from the misses of blind court 4 (x3d.loom flywheel/court-4/RESULTS.md, "The 17 misses").

These are the mistakes on that list that a file alone can state. Court 4 is a seen set, so on it they are a fix
confirmation and nothing more; in court 5's provenance table every check here is labelled `misses`, against the
`grid` label of the checks in model_checks.py, so that a later court can say which source of rules gained what.

Left out on purpose: one face wound the other way on a closed mesh (court 4 b/05). A check that compared the
direction of shared edges fired on 18 meshes in 1,685 real scenes and none of those was verified as a defect, so it
is not in the kernel. An Inline url that names no file (b/16) is already `url-unresolved` when the kernel is given
the scene's folder. Five colours on five faces with colorPerVertex TRUE (b/06) cannot be told from five colours on
five vertices when the counts are equal.

Each check takes the Scene element (or any ancestor of it) and returns Diagnostics.
"""
from __future__ import annotations

import re

from x3d_mcp.validation.data_checks import _defs, _diag, _tag

_DRAG = {"PlaneSensor", "CylinderSensor", "SphereSensor"}
_PLACES = {"translation", "set_translation", "position", "set_position", "center", "set_center"}
_BINDABLE = {"Viewpoint", "OrthoViewpoint", "GeoViewpoint", "NavigationInfo", "Background", "TextureBackground", "Fog"}
_PRESSED = {"TouchSensor", "PlaneSensor", "CylinderSensor", "SphereSensor", "GeoTouchSensor"}
_USE_MAY_CARRY = {"USE", "containerField", "class", "id", "style"}
_BROWSER_KEY = re.compile(r"(?:[=!]==?|\bcase)\s*(3[7-9]|40)\b|\b(3[7-9]|40)\s*[=!]==?")


def _route_els(scene):
    return [r for r in scene.iter() if _tag(r) == "ROUTE"]


def check_hit_point_as_position(scene) -> list:
    """A drag sensor's trackPoint_changed is where the pointer hits the sensor's surface. Routed to a translation it
    snaps the object's centre to the pointer. translation_changed (or rotation_changed) is the drag itself."""
    out, defs = [], _defs(scene)
    for r in _route_els(scene):
        src = defs.get(r.get("fromNode"))
        if src is None or _tag(src) not in _DRAG or r.get("fromField") != "trackPoint_changed":
            continue
        if r.get("toField") in _PLACES and _tag(src) == "PlaneSensor":
            out.append(_diag("warning", "drag-hit-point-as-position", r,
                             f"sends {r.get('fromNode')}.trackPoint_changed to {r.get('toNode')}.{r.get('toField')}. "
                             f"trackPoint_changed is the point the pointer hits, so the object's centre jumps to the pointer "
                             f"when the drag starts. translation_changed is the distance dragged, and is what moves an object."))
    return out


def check_action_key_codes(scene) -> list:
    """KeySensor actionKeyPress and actionKeyRelease send the X3D action-key numbers, 1 to 20 (19775-1 21.4.1,
    table 21.2: HOME 13 ... UP 17, DOWN 18, LEFT 19, RIGHT 20). 37 to 40 are a web browser's arrow-key codes."""
    out, defs = [], _defs(scene)
    for r in _route_els(scene):
        src, dst = defs.get(r.get("fromNode")), defs.get(r.get("toNode"))
        if src is None or dst is None or _tag(src) != "KeySensor" or _tag(dst) != "Script":
            continue
        if r.get("fromField") not in ("actionKeyPress", "actionKeyRelease"):
            continue
        code = " ".join([dst.text or ""] + [c.tail or "" for c in dst] + [dst.get("url") or ""])
        found = sorted({int(a or b) for a, b in _BROWSER_KEY.findall(code)})
        if found:
            out.append(_diag("warning", "action-key-code", dst,
                             f"receives {r.get('fromNode')}.{r.get('fromField')} and compares it with "
                             f"{', '.join(str(n) for n in found)}. Those are a web browser's arrow-key codes. X3D action keys "
                             f"are numbered 1 to 20: UP 17, DOWN 18, LEFT 19, RIGHT 20."))
    seen, unique = set(), []
    for d in out:                                                     # one finding per Script, however many ROUTEs
        key = (d.check, d.message)
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def check_follower_jump(scene) -> list:
    """On a chaser or damper, set_value sets the output at once and set_destination is the target it moves towards
    (19775-1 39.2). A ROUTE into set_value, with none into set_destination, makes the follower follow nothing: its
    output jumps with the input."""
    out, defs, routes = [], _defs(scene), _route_els(scene)
    aimed = {r.get("toNode") for r in routes if r.get("toField") in ("set_destination", "destination")}
    for r in routes:
        dst = defs.get(r.get("toNode"))
        if dst is None or not _tag(dst).endswith(("Chaser", "Damper")) or r.get("toField") not in ("set_value", "value"):
            continue
        if r.get("toNode") in aimed:
            continue
        out.append(_diag("warning", "follower-jumps", r,
                         f"sends {r.get('fromNode')}.{r.get('fromField')} to {r.get('toNode')}.set_value, and nothing is "
                         f"routed to its set_destination. set_value moves the {_tag(dst)}'s output at once, with no glide. "
                         f"Route the target to set_destination."))
    return out


def check_bind_on_release(scene) -> list:
    """A pointing sensor's isActive is TRUE on press and FALSE on release. Routed to set_bind, the press binds the
    node and the release unbinds it again, so the view (or sky, or fog) flashes and falls back."""
    out, defs = [], _defs(scene)
    for r in _route_els(scene):
        src, dst = defs.get(r.get("fromNode")), defs.get(r.get("toNode"))
        if src is None or dst is None or _tag(src) not in _PRESSED or _tag(dst) not in _BINDABLE:
            continue
        if r.get("fromField") == "isActive" and r.get("toField") in ("set_bind", "bind"):
            out.append(_diag("warning", "bind-on-release", r,
                             f"sends {r.get('fromNode')}.isActive to {r.get('toNode')}.set_bind. isActive is FALSE on "
                             f"release, which unbinds the {_tag(dst)} again as soon as the button is let go. Send a TRUE only: "
                             f"route touchTime through a TimeTrigger and BooleanTrigger, or filter isActive with a BooleanFilter."))
    return out


def check_use_with_fields(scene) -> list:
    """A USE is the same node again, not a copy. Any other field written on the USE element is ignored
    (19775-3 4.3.2), so `<Transform USE='Leg' translation='2 0 0'/>` does not move the second leg."""
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or not el.get("USE") or _tag(el) in ("ROUTE", "IS", "connect"):
            continue
        extra = sorted(a for a in el.attrib if a not in _USE_MAY_CARRY and not a.startswith("{") and a != "DEF")
        if _tag(el) == "ProtoInstance":
            extra = [a for a in extra if a != "name"]                 # a ProtoInstance USE names its prototype
        if extra:
            out.append(_diag("warning", "use-with-fields", el,
                             f"is a USE of '{el.get('USE')}' and also writes {', '.join(extra[:4])}. A USE is the same node "
                             f"again and every other field on it is ignored. To place a second copy somewhere else, put the "
                             f"USE inside a new Transform that carries the {extra[0]}."))
    return out


def check_set_entry_as_metadata(scene) -> list:
    """A MetadataSet's entries go in its value field. A child Metadata node takes containerField 'metadata' by
    default, which makes it metadata about the set and not one of its entries."""
    out = []
    for el in scene.iter():
        if not isinstance(el.tag, str) or _tag(el) != "MetadataSet" or el.get("USE"):
            continue
        kids = [c for c in el if isinstance(c.tag, str) and _tag(c).startswith("Metadata")]
        entries = [c for c in kids if c.get("containerField") == "value"]
        for c in kids:
            if entries and (c.get("containerField") or "metadata") == "metadata":
                out.append(_diag("warning", "set-entry-as-metadata", c,
                                 f"sits in a MetadataSet beside {len(entries)} entr{'y' if len(entries) == 1 else 'ies'} with "
                                 f"containerField='value', but is itself "
                                 f"{'given containerField=metadata' if c.get('containerField') else 'left at the default containerField, metadata'}. "
                                 f"That makes it metadata about the set, and a reader of the set's values will not find "
                                 f"'{c.get('name') or ''}'. Write containerField='value'."))
    return out


COURT4_CHECKS = [check_hit_point_as_position, check_action_key_codes, check_follower_jump, check_bind_on_release,
                 check_use_with_fields, check_set_entry_as_metadata]
