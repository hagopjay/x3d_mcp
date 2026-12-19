"""IDS: check an IFC model against buildingSMART Information Delivery Specification requirements.

  ifc_ids_check   an .ifc file and an .ids (file or XML) -> per specification: applicable, passed, failed,
                  and for each failure the element's GlobalId, class, Name and ifctester's reason

IfcOpenShell's ifctester does the checking; this tool adds two things a bare pass/fail hides:

- **A vacuous pass is not a pass.** An optional specification (IDS's default, minOccurs 0) that applies to
  nothing (a misspelled entity name, a class the model does not use, a version filter) passes in ifctester. Here its status is
  `vacuous`, and the overall verdict is not `pass` while one exists.
- **The IDS is checked against its XSD first.** A malformed IDS is reported as such, not as a model that
  meets it.

Needs the optional `ifc` extra (ifcopenshell, ifctester). Without it the tool says so.
"""

import json
from pathlib import Path

from mcp_compat import FastMCP

_MAX_FAILURES = 20


def _deps():
    try:
        import ifcopenshell  # noqa: F401
        from ifctester import ids  # noqa: F401
    except ImportError as e:
        raise RuntimeError(f"needs ifcopenshell and ifctester (pip install 'x3d-mcp[ifc]'): {e}") from e


def check(ifc_path: str, ids_xml: str, max_failures: int = _MAX_FAILURES) -> dict:
    """Run every specification of ids_xml on the model at ifc_path."""
    _deps()
    import ifcopenshell
    from ifctester import ids

    try:
        spec = ids.from_string(ids_xml, validate=True)
    except Exception as e:  # noqa: BLE001 - xmlschema raises its own types; the message is what helps
        return {"verdict": "ids-invalid", "error": f"{type(e).__name__}: {str(e)[:600]}"}
    model = ifcopenshell.open(ifc_path)
    spec.validate(model)
    rows = []
    for s in spec.specifications:
        applicable = list(s.applicable_entities)
        failed = list(s.failed_entities)
        lo, hi = s.minOccurs, s.maxOccurs
        card = "prohibited" if str(hi) == "0" else "required" if int(lo or 0) >= 1 else "optional"
        if not applicable and card == "optional" and s.status:
            status = "vacuous"  # IDS's default: passes because it applies to nothing
        else:
            status = "pass" if s.status else "fail"
        reasons = []
        for req in s.requirements:
            for f in getattr(req, "failures", []) or []:
                el = f.get("element")
                reasons.append({"guid": getattr(el, "GlobalId", None), "class": el.is_a() if el is not None else None,
                                "name": getattr(el, "Name", None), "facet": type(req).__name__,
                                "reason": f.get("reason")})
        rows.append({"name": s.name, "cardinality": card, "status": status, "applicable": len(applicable),
                     "failed": len(failed), "passed": len(applicable) - len(failed),
                     "failures": reasons[:max_failures], "failures_total": len(reasons)})
    st = {r["status"] for r in rows}
    verdict = "fail" if "fail" in st else "vacuous" if "vacuous" in st else "pass"
    return {"verdict": verdict, "schema": model.schema, "title": spec.info.get("title"),
            "specifications": rows,
            "note": "vacuous = an optional specification that applies to no element: check its applicability"
            if "vacuous" in st else None}


def register(mcp: FastMCP):

    @mcp.tool()
    def ifc_ids_check(ifc_path: str, ids_path: str = "", ids_xml: str = "", max_failures: int = _MAX_FAILURES) -> str:
        """Check an IFC model against an IDS (buildingSMART Information Delivery Specification).

        Returns JSON: a verdict (pass, fail, vacuous or ids-invalid) and, per specification, how many
        elements it applies to, how many pass, and each failure's GlobalId, class, Name and reason.
        `vacuous` means a specification applied to nothing, which IDS and ifctester count as a pass:
        usually a misspelled entity or a class the model lacks. Fix the IDS or the model before trusting it.

        Args:
            ifc_path: The .ifc file on this machine.
            ids_path: The .ids file, or give the XML in ids_xml instead.
            ids_xml: IDS XML text.
            max_failures: Failures listed per specification (the total is always given).
        """
        if bool(ids_path) == bool(ids_xml):
            return json.dumps({"error": "give exactly one of ids_path or ids_xml"}, indent=2)
        try:
            xml = Path(ids_path).expanduser().read_text(encoding="utf-8") if ids_path else ids_xml
            if not Path(ifc_path).expanduser().is_file():
                return json.dumps({"error": f"no such file: {ifc_path}"}, indent=2)
            return json.dumps(check(str(Path(ifc_path).expanduser()), xml, max_failures), indent=2, default=str)
        except (RuntimeError, OSError) as e:
            return json.dumps({"error": str(e)}, indent=2)
