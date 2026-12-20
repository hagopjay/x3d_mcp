"""X3D validation MCP tools.

Exposes validation pipeline as MCP tools.
"""

import asyncio
import functools
import json
import re
from collections import Counter
from x3d_mcp.mcp_compat import FastMCP

from x3d_mcp.validation.validate import validate_xml, validate_json
from x3d_mcp.validation.llm_schema import PRESETS, restricted_schema, schema_report
from x3d_mcp.validation.semantic import validate_semantic as _validate_semantic
from x3d_mcp.mcp_compat import Context
from x3d_mcp.validation.schematron import validate_schematron as _validate_schematron
from x3d_mcp.validation.autofix import autofix_containerfields
from x3d_mcp.validation.repair import repair_x3d as _repair_x3d
from x3d_mcp.validation.hints import gate as _hint_gate, repair_with_hints as _repair_with_hints
from x3d_mcp.tools.granular import _scene_for
from x3d_mcp.x3d_utils.source import load_x3d_source
from x3d_mcp.transfer.errors import BlobError
from x3d_mcp.transfer.outputs import (
    XML_TYPE, cap_items, clip, clip_deep, document_info, envelope, error_envelope, input_info,
    parse_mode, report_info,
)
from x3d_mcp.transfer.tooling import holds_input, require_blob_access, resolve_input, run_heavy


_SEM_ITEM = re.compile(r"- \*\*\[([^\]]+)\]\*\* (.*)")
_SEM_LEVELS = {"## Errors": "error", "## Warnings": "warning", "## Info": "info"}


def _semantic_summary(report: str) -> dict:
    """Counts and the first findings of a validate_semantic markdown report."""
    head = report.split("\n", 1)[0]
    if head.startswith(("# Semantic Check: Parse Error", "# Semantic Check: No Scene")):
        return {"ok": False, "error": clip(report.split("\n\n", 1)[-1])}
    findings, level = [], None
    for line in report.splitlines():
        if line in _SEM_LEVELS:
            level = _SEM_LEVELS[line]
            continue
        m = _SEM_ITEM.fullmatch(line)
        if m and level:
            findings.append({"level": level, "check": m.group(1), "message": clip(m.group(2))})
    by_level = Counter(f["level"] for f in findings)
    return {
        "ok": True,
        "errors": by_level["error"], "warnings": by_level["warning"], "infos": by_level["info"],
        "by_check": dict(Counter(f["check"] for f in findings).most_common()),
        **cap_items(findings, "findings"),
    }


def register(mcp: FastMCP):

    @mcp.tool()
    @holds_input
    async def validate_x3d(content: str = "", encoding: str = "xml", path: str = "",
                           blob_id: str = "", return_mode: str = "full",
                           strict_json: bool = False, ctx: Context = None) -> str:
        """Validate X3D against the XSD schema for its declared version (inline content, a file path OR a stored blob).

        XML is checked against the schema matching the document's `version`
        attribute: 4.0 (ratified) or 4.1 (draft, the default when no version is
        given). A node that exists only in a later version (EnvironmentLight,
        GaussianSplats, HAnimPose, ...) is named in `notes` with the version
        that has it. JSON is checked against the X3D 4.0 JSON Schema.

        Args:
            content: The X3D content string to validate (inline).
            encoding: Content encoding - "xml" or "json".
            strict_json: Apply the unmodified 4.0 schema. By default, allow the
                4.1 version label and NavigationInfo.type MFString arrays.
            path: Path to an X3D file to validate instead of inline content.
                  Provide exactly one of `content`, `path` or `blob_id`.
            blob_id: Id of a stored blob holding the document (a large scene is uploaded
                  once, then named here instead of pasted).
            return_mode: "full" (default) returns the whole report. "summary" returns
                  JSON: valid, error count, the first errors (clipped) and the input digest.
                  "blob" also stores the full report and returns its blob_id.
        """
        try:
            mode = parse_mode(return_mode)
            text, label = await resolve_input(content, path, blob_id, ctx)
            if mode == "blob":
                require_blob_access(ctx)
        except ValueError as exc:
            return json.dumps({"valid": False, "errors": [str(exc)]}, indent=2)
        if encoding == "xml":
            result = await run_heavy(validate_xml, text, size=len(text))
        elif encoding == "json":
            result = await run_heavy(functools.partial(validate_json, strict=strict_json), text, size=len(text))
        else:
            result = {"valid": False, "errors": [f"Unsupported encoding: {encoding}"]}
        if mode == "full":
            return json.dumps(result, indent=2)
        body = {"valid": result["valid"], "schema_version": result.get("schema_version"),
                "error_count": len(result.get("errors", [])),
                **cap_items([clip(e) for e in result.get("errors", [])], "errors"),
                **cap_items([clip(n) for n in result.get("notes", [])], "notes")}
        for key in ("checked", "verdict"):          # set when libxml2's size limits stopped the check (validation.oversize)
            if key in result:
                body[key] = result[key]
        if mode == "blob":
            body["report"] = report_info(json.dumps(result, indent=2), "application/json")
        inp = await run_heavy(input_info, text, blob_id, size=len(text))
        return envelope(mode, label, input=inp, **body)

    @mcp.tool()
    def x3d_json_schema(nodes: str = "", preset: str = "", lean: bool = True) -> str:
        """A node-restricted X3D 4.0 JSON Schema for constrained decoding or structured output.

        The full Web3D schema is about 500 KB; a model rarely needs more than a few dozen nodes. Name the
        vocabulary and get a schema that allows only those scene nodes (plus head, meta, ROUTE and the
        other structural definitions), keeps the field typing, and has the NavigationInfo.type fix.
        Documents that satisfy it also pass validate_x3d with encoding="json".

        Args:
            nodes: Comma-separated scene node names, e.g. "Transform,Shape,Box,Material".
            preset: "starter" (12 nodes) or "animated" (19 nodes), added to `nodes`.
            lean: Drop @class/@id/@style, IS, metadata, defaults and comments (about 40% smaller).
        """
        names = [n.strip() for n in nodes.split(",") if n.strip()]
        if preset:
            if preset not in PRESETS:
                return json.dumps({"error": f"unknown preset '{preset}'; presets: {', '.join(PRESETS)}"})
            names += PRESETS[preset]
        if not names:
            return json.dumps({"error": f"name a vocabulary: nodes=\"Transform,Shape,Box\" or preset in {list(PRESETS)}; "
                                        "the unrestricted schema is about 500 KB"})
        try:
            schema = restricted_schema(sorted(set(names)), lean=lean)
        except ValueError as exc:
            return json.dumps({"error": str(exc)})
        return json.dumps({"report": schema_report(schema), "nodes": sorted(set(names)), "schema": schema})

    @mcp.tool()
    def validate_current_scene(ctx: Context = None) -> str:
        """Validate the current granular (in-memory) scene -- BOTH schema and semantic.

        Runs the XSD check for the scene's declared version and the semantic checks (containerField, USE-order,
        ROUTEs, Shape completeness, ...) on the scene built via create_node/add_child,
        so granular-mode authoring gets the same safety net as content-based tools.
        """
        xml_content = _scene_for(ctx).to_xml()
        schema = validate_xml(xml_content)
        semantic = _validate_semantic(xml_content)
        return (
            "## Schema (XSD)\n```json\n"
            + json.dumps(schema, indent=2)
            + "\n```\n\n"
            + semantic
        )

    @mcp.tool()
    @holds_input
    async def validate_semantic(content: str = "", path: str = "", blob_id: str = "",
                                return_mode: str = "full", ctx: Context = None) -> str:
        """Run semantic checks on X3D beyond XSD schema validation (content, path OR a stored blob).

        Detects authoring issues XSD cannot catch and that silently break rendering:
        nodes outside the declared profile and component statements (X_ITE refuses
        such scenes; the fix lists the component statements to add),
        wrong/defaulted containerField (with the correct field suggested), a second
        node in a single-node (SFNode) field such as Appearance.material,
        USE-before-DEF ordering, ROUTE field/type/access-type problems, Shapes
        without geometry, empty grouping nodes, duplicate DEFs, missing
        Viewpoints, and URL portability issues. Returns a markdown report.

        Args:
            content: The X3D XML content string to check (inline).
            path: Path to an X3D file to check instead of inline content.
                  Provide exactly one of `content`, `path` or `blob_id`.
            blob_id: Id of a stored blob holding the document.
            return_mode: "full" (default) returns the markdown report. "summary" returns
                  JSON: error, warning and info counts, counts per check, and the first
                  findings. "blob" also stores the full report and returns its blob_id.
        """
        try:
            mode = parse_mode(return_mode)
            text, label = await resolve_input(content, path, blob_id, ctx)
            if mode == "blob":
                require_blob_access(ctx)
        except ValueError as exc:
            return f"# Semantic Check: Input Error\n\n{exc}"
        report = await run_heavy(_validate_semantic, text, size=len(text))
        if mode == "full":
            return report
        body = _semantic_summary(report)
        if mode == "blob":
            body["report"] = report_info(report, "text/markdown")
        inp = await run_heavy(input_info, text, blob_id, size=len(text))
        return envelope(mode, label, input=inp, **body)

    @mcp.tool()
    async def validate_schematron(content: str = "", path: str = "") -> str:
        """Run additional Web3D Schematron QA on inline XML or a file via local stdio.

        Opt in with the xslt extra and X3D_SCHEMATRON_XSLT on the server.
        Each run can use several GiB of memory and take a minute. Returns JSON
        counts and up to 50 findings, ordered by severity. Review alongside
        validate_x3d and validate_semantic. Setup failures return an error.
        """
        try:
            text = await asyncio.to_thread(load_x3d_source, content, path)
            report = await asyncio.to_thread(_validate_schematron, text)
        except ValueError as exc:
            report = {"error": str(exc)}
        return json.dumps(report, indent=2)

    @mcp.tool()
    @holds_input
    async def autofix_x3d(content: str = "", path: str = "", blob_id: str = "",
                          return_mode: str = "full", ctx: Context = None) -> str:
        """Auto-correct containerField mistakes and return the FIXED X3D document.

        The companion to validate_semantic's containerField check: instead of only
        naming the right field, it rewrites it -- e.g. a texture defaulted to
        'texture' under a PhysicalMaterial becomes containerField='baseTexture', and
        an HAnimHumanoid skeleton root becomes containerField='skeleton'. Only
        containerField attributes are touched; no node is moved, added, or removed.

        Returns JSON {fixed, changes, unfixable}. `fixed` is the corrected document
        -- use it directly. Each change flags `ambiguous` (several fields accept the
        node) with the `alternatives`, so override the chosen slot if needed.
        `unfixable` lists nodes whose parent accepts no such type (a real misplacement,
        not just a label). Does NOT reorder USE-before-DEF (that's structural).

        Args:
            content: The X3D XML content string to fix (inline).
            path: Path to an X3D file to fix instead of inline content.
                  Provide exactly one of `content`, `path` or `blob_id`.
            blob_id: Id of a stored blob holding the document.
            return_mode: "full" (default) returns {fixed, changes, unfixable}. "summary"
                  returns JSON without `fixed`: the fixed document's sha256, size and node
                  counts, plus changes and unfixable. "blob" also stores the fixed document
                  and returns its blob_id.
        """
        try:
            mode = parse_mode(return_mode)
            text, label = await resolve_input(content, path, blob_id, ctx)
            if mode == "blob":
                require_blob_access(ctx)
        except ValueError as exc:
            return json.dumps({"error": str(exc)}, indent=2)
        result = await run_heavy(autofix_containerfields, text, size=len(text))
        if mode == "full":
            return json.dumps(result, indent=2)
        if result.get("error"):
            return error_envelope(mode, result["error"], label)
        try:
            doc = await run_heavy(document_info, result["fixed"], XML_TYPE, mode == "blob",
                                  size=len(result["fixed"]))
        except BlobError as exc:
            return error_envelope(mode, f"the result could not be stored: {exc}", label)
        inp = await run_heavy(input_info, text, blob_id, size=len(text))
        return envelope(mode, label, ok=True, input=inp, document=doc,
                        **cap_items(clip_deep(result["changes"]), "changes"),
                        **cap_items(clip_deep(result["unfixable"]), "unfixable"))

    @mcp.tool()
    @holds_input
    async def repair_x3d(content: str = "", path: str = "", blob_id: str = "",
                         return_mode: str = "full", ctx: Context = None) -> str:
        """Apply the fixes validate_x3d and validate_semantic name, and return the FIXED document.

        One call instead of a read-diagnose-edit loop. In order: containerField
        corrections (as autofix_x3d); a missing profile or version; a version raised
        to the lowest X3D version that has every node used (a 4.0 document using
        EnvironmentLight becomes 4.1 -- content is never removed); a DEF moved
        ahead of the sibling node whose USE precedes it; the <component>
        statements the profile check asks for, added to <head> or raised in level;
        the DOCTYPE and noNamespaceSchemaLocation updated to match; the https
        XMLSchema-instance namespace x3d.py writes replaced by the correct one.

        Returns JSON {fixed, changes, unfixable, remaining}. `changes` lists each
        edit with its kind (containerField, def-order, profile, version, component,
        xsi, doctype), old and new value, and reason -- read it and revert any edit
        you disagree with. `unfixable` names what needs a human decision (a USE
        before its DEF that no sibling move fixes, nodes in a parent that accepts
        no such type, unknown nodes).
        `remaining` is the re-validation of `fixed`: schema_valid, schema_errors,
        profile_ok. If remaining.schema_valid is false, the errors are structural;
        fix them by hand, then validate again.

        Args:
            content: The X3D XML content string to repair (inline).
            path: Path to an X3D file to repair instead of inline content.
                  Provide exactly one of `content`, `path` or `blob_id`.
            blob_id: Id of a stored blob holding the document.
            return_mode: "full" (default) returns {fixed, changes, unfixable, remaining}.
                  "summary" returns JSON without `fixed`: its sha256, size and node counts,
                  changes, unfixable and a compact `remaining`. "blob" also stores the fixed
                  document and returns its blob_id.
        """
        try:
            mode = parse_mode(return_mode)
            text, label = await resolve_input(content, path, blob_id, ctx)
            if mode == "blob":
                require_blob_access(ctx)
        except ValueError as exc:
            return json.dumps({"error": str(exc)}, indent=2)
        result = await run_heavy(_repair_x3d, text, size=len(text))
        if mode == "full":
            return json.dumps(result, indent=2)
        if result.get("error"):
            return error_envelope(mode, result["error"], label)
        remaining = result.get("remaining", {})
        errors = remaining.get("schema_errors", [])
        try:
            doc = await run_heavy(document_info, result["fixed"], XML_TYPE, mode == "blob",
                                  size=len(result["fixed"]))
        except BlobError as exc:
            return error_envelope(mode, f"the result could not be stored: {exc}", label)
        inp = await run_heavy(input_info, text, blob_id, size=len(text))
        return envelope(
            mode, label, ok=True, input=inp, document=doc,
            **cap_items(clip_deep(result["changes"]), "changes"),
            **cap_items(clip_deep(result["unfixable"]), "unfixable"),
            remaining={"schema_valid": remaining.get("schema_valid"),
                       "profile_ok": remaining.get("profile_ok"),
                       "unfixable": remaining.get("unfixable"),
                       "schema_error_count": len(errors),
                       **cap_items([clip(e) for e in errors], "schema_errors")})

    @mcp.tool()
    @holds_input
    async def exact_fix_hints(content: str = "", path: str = "", blob_id: str = "",
                              apply: bool = False, ctx: Context = None) -> str:
        """Validate X3D XML and return one structured, mechanically applicable fix per error.

        Where validate_x3d says "Element 'Box': This element is not expected", this says
        where a Box may go and the edit that puts it there. Each hint is
        {rule, source, error_index, node, parent, field, line, path, message,
        allowed_parents / allowed_children / allowed_values, suggested_fix, confidence},
        drawn from X3DUOM field ranges (acceptableNodeTypes), the XSD-verified containment
        table, and the XSD message (enumeration sets, facet bounds). `suggested_fix` is
        an edit: op (set_attribute, remove_attribute, rename_attribute, rename_element,
        move, wrap, remove_element, insert_element, add_components, swap_def_use) plus
        arguments, with element paths as XPath; `message` says it in words.

        The check is the XSD for the document's version, then (once that passes) the
        error-level semantic checks: containerField, ROUTE endpoints, USE before DEF,
        profile components. Returns JSON {valid, stage, errors, hints}.

        Args:
            content: The X3D XML content string (inline).
            path: Path to an X3D file instead of inline content.
                  Provide exactly one of `content`, `path` or `blob_id`.
            blob_id: Id of a stored blob holding the document.
            apply: When true, also apply the suggested fixes one at a time, re-checking after
                  each, and return {fixed, valid_after, applied, remaining_errors} as well.
                  These edits can move, wrap, rename or (rarely) remove a node: read `applied`.
        """
        try:
            text, _label = await resolve_input(content, path, blob_id, ctx)
        except ValueError as exc:
            return json.dumps({"valid": False, "errors": [str(exc)]}, indent=2)
        result = await run_heavy(_hint_gate, text, size=len(text))
        if apply and not result["valid"]:
            more = await run_heavy(_repair_with_hints, text, size=len(text))
            result.update(fixed=more["fixed"], valid_after=more["valid"], applied=more["applied"],
                          remaining_errors=more["remaining_errors"])
        return json.dumps(result, indent=2)

