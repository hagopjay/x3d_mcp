"""Tests for the semantic validation pipeline.

Mirrors the 19-test inventory in
https://github.com/niknarra/x3d-mcp/blob/main/tests/test_semantic_check.py
(Nikhil Narra, Nicholas Polys -- Virginia Tech / Web3D Consortium).
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from x3d_mcp.validation.semantic import semantic_diagnostics, validate_semantic


def _wrap(scene_body: str, profile: str = "Immersive") -> str:
    """Wrap scene body XML in an X3D 4.1 document."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<X3D profile="{profile}" version="4.1">\n'
        f'  <Scene>{scene_body}</Scene>\n'
        f'</X3D>'
    )


# ---- Shape completeness ----

def test_shape_no_geometry():
    xml = _wrap("<Shape><Appearance><Material/></Appearance></Shape>")
    report = validate_semantic(xml)
    assert "shape-no-geometry" in report
    assert "Warning" in report or "warning" in report


def test_shape_no_appearance():
    xml = _wrap("<Shape><Box/></Shape>")
    report = validate_semantic(xml)
    assert "shape-no-appearance" in report


def test_complete_shape_no_warning():
    xml = _wrap("<Shape><Appearance><Material/></Appearance><Box/></Shape>")
    report = validate_semantic(xml)
    assert "shape-no-geometry" not in report
    assert "shape-no-appearance" not in report


# ---- Empty grouping nodes ----

def test_empty_transform():
    xml = _wrap("<Transform/>")
    report = validate_semantic(xml)
    assert "empty-group" in report


def test_transform_with_children_ok():
    xml = _wrap("<Transform><Shape><Box/></Shape></Transform>")
    report = validate_semantic(xml)
    assert "empty-group" not in report


# ---- DEF/USE consistency ----

def test_use_references_undefined_def():
    xml = _wrap('<Shape USE="GhostShape"/>')
    report = validate_semantic(xml)
    assert "use-undefined-def" in report
    assert "GhostShape" in report


def test_unused_def_info():
    xml = _wrap('<Shape DEF="Lonely"><Box/></Shape>')
    report = validate_semantic(xml)
    assert "unused-def" in report
    assert "Lonely" in report


def test_consistent_def_use():
    xml = _wrap(
        '<Shape DEF="Master"><Box/></Shape>'
        '<Transform><Shape USE="Master"/></Transform>'
    )
    report = validate_semantic(xml)
    assert "use-undefined-def" not in report
    assert "unused-def" not in report


# ---- Duplicate DEFs ----

def test_duplicate_def_names():
    xml = _wrap(
        '<Shape DEF="Twin"><Box/></Shape>'
        '<Shape DEF="Twin"><Sphere/></Shape>'
    )
    report = validate_semantic(xml)
    assert "duplicate-def" in report
    assert "Twin" in report


def test_unique_defs_ok():
    xml = _wrap(
        '<Shape DEF="A"><Box/></Shape>'
        '<Shape DEF="B"><Sphere/></Shape>'
    )
    report = validate_semantic(xml)
    assert "duplicate-def" not in report


# ---- ROUTE validity ----

def test_route_nonexistent_from_node():
    xml = _wrap(
        '<TimeSensor DEF="Clock" cycleInterval="2"/>'
        '<Transform DEF="Spinner"/>'
        '<ROUTE fromNode="GhostNode" fromField="fraction_changed" '
        'toNode="Spinner" toField="set_rotation"/>'
    )
    report = validate_semantic(xml)
    assert "route-missing-from-node" in report


def test_route_nonexistent_to_node():
    xml = _wrap(
        '<TimeSensor DEF="Clock" cycleInterval="2"/>'
        '<ROUTE fromNode="Clock" fromField="cycleTime" '
        'toNode="GhostNode" toField="set_fraction"/>'
    )
    report = validate_semantic(xml)
    assert "route-missing-to-node" in report


def test_route_invalid_field():
    xml = _wrap(
        '<TimeSensor DEF="Clock" cycleInterval="2"/>'
        '<Transform DEF="Spinner"><Shape><Box/></Shape></Transform>'
        '<ROUTE fromNode="Clock" fromField="totally_made_up_field" '
        'toNode="Spinner" toField="set_translation"/>'
    )
    report = validate_semantic(xml)
    assert "route-invalid-from-field" in report


def test_valid_route_no_error():
    xml = _wrap(
        '<TimeSensor DEF="Clock" cycleInterval="2" loop="true"/>'
        '<Transform DEF="Spinner"><Shape><Box/></Shape></Transform>'
        '<ROUTE fromNode="Clock" fromField="cycleTime" '
        'toNode="Spinner" toField="rotation"/>'
    )
    report = validate_semantic(xml)
    assert "route-missing-from-node" not in report
    assert "route-missing-to-node" not in report
    assert "route-invalid-from-field" not in report
    assert "route-invalid-to-field" not in report


# ---- Missing viewpoint ----

def test_no_viewpoint_info():
    xml = _wrap("<Shape><Box/></Shape>")
    report = validate_semantic(xml)
    assert "no-viewpoint" in report


def test_with_viewpoint_ok():
    xml = _wrap(
        '<Viewpoint position="0 0 10"/>'
        '<Shape><Appearance><Material/></Appearance><Box/></Shape>'
    )
    report = validate_semantic(xml)
    assert "no-viewpoint" not in report


# ---- Overall report shape ----

def test_clean_scene_structure():
    xml = _wrap(
        '<Viewpoint position="0 0 10"/>'
        '<Shape><Appearance><Material/></Appearance><Box/></Shape>'
    )
    report = validate_semantic(xml)
    assert "All Clear" in report


def test_multiple_issues_all_reported():
    xml = _wrap(
        '<Shape DEF="Twin"><Box/></Shape>'        # no appearance -> info
        '<Shape DEF="Twin"><Sphere/></Shape>'     # duplicate DEF -> error
        '<Shape><Appearance><Material/></Appearance></Shape>'  # no geometry -> warning
        '<Transform/>'                             # empty group -> warning
        '<Shape USE="GhostShape"/>'                # USE without DEF -> error
    )
    report = validate_semantic(xml)
    assert "duplicate-def" in report
    assert "shape-no-geometry" in report
    assert "empty-group" in report
    assert "use-undefined-def" in report
    assert "no-viewpoint" in report
    assert "## Errors" in report
    assert "## Warnings" in report
    assert "## Info" in report


def test_invalid_xml_source():
    report = validate_semantic("<broken")
    assert "Parse Error" in report


# ---- ROUTEs into dynamic interfaces (Script <field> + ProtoInstance) ----
# A Script's user-declared fields and a ProtoInstance's interface are not in
# X3DUOM, so the route-validity check must read them from the scene -- otherwise
# every valid ROUTE into a Script/proto field is false-flagged route-invalid.

def test_route_to_script_declared_field_is_valid():
    xml = _wrap(
        '<TimeSensor DEF="T" cycleInterval="2" loop="true"/>'
        '<Script DEF="S" directOutput="true">'
        '<field name="arrived" type="SFTime" accessType="inputOnly"/></Script>'
        '<ROUTE fromNode="T" fromField="cycleTime" toNode="S" toField="arrived"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report   # 'arrived' is a declared field


def test_route_to_protoinstance_interface_field_is_valid():
    xml = _wrap(
        '<ProtoDeclare name="Mover"><ProtoInterface>'
        '<field name="set_time" type="SFTime" accessType="inputOnly"/>'
        '</ProtoInterface><ProtoBody><Transform/></ProtoBody></ProtoDeclare>'
        '<TimeSensor DEF="T" cycleInterval="2"/>'
        '<Mover DEF="M"/>'
        '<ROUTE fromNode="T" fromField="cycleTime" toNode="M" toField="set_time"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report   # 'set_time' is in the interface


_NAV_PROTO = (
    '<ProtoDeclare name="NavProto"><ProtoInterface>'
    '<field accessType="outputOnly" name="isBound" type="SFBool"/>'
    '<field accessType="inputOutput" name="type" type="MFString" value=\'"EXAMINE"\'/>'
    '</ProtoInterface><ProtoBody><NavigationInfo/></ProtoBody></ProtoDeclare>'
)


def test_route_from_xml_protoinstance_field_is_valid():
    # The XML encoding writes an instance as <ProtoInstance name="...">, so the
    # interface must be found by the name attribute, not the element tag.
    # Reduced from NIST BindableNodes/NavigationInfo/default_binding_proto.x3d.
    xml = _wrap(
        _NAV_PROTO
        + '<ProtoInstance DEF="NAV1" name="NavProto"/>'
        '<Script DEF="S"><field name="printType1" type="SFBool" accessType="inputOnly"/></Script>'
        '<ROUTE fromNode="NAV1" fromField="isBound" toNode="S" toField="printType1"/>')
    report = validate_semantic(xml)
    assert "route-invalid-from-field" not in report
    assert "route-type-mismatch" not in report


def test_route_to_xml_protoinstance_inputoutput_alias_is_valid():
    xml = _wrap(
        _NAV_PROTO
        + '<ProtoInstance DEF="NAV1" name="NavProto"/>'
        '<Script DEF="S"><field name="out" type="MFString" accessType="outputOnly"/></Script>'
        '<ROUTE fromNode="S" fromField="out" toNode="NAV1" toField="set_type"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report


def test_route_to_missing_xml_protoinstance_field_still_flagged():
    xml = _wrap(
        _NAV_PROTO
        + '<ProtoInstance DEF="NAV1" name="NavProto"/>'
        '<Script DEF="S"><field name="printType1" type="SFBool" accessType="inputOnly"/></Script>'
        '<ROUTE fromNode="NAV1" fromField="isBoundTypo" toNode="S" toField="printType1"/>')
    report = validate_semantic(xml)
    assert "route-invalid-from-field" in report


def test_route_xml_protoinstance_type_and_access_still_checked():
    xml = _wrap(
        _NAV_PROTO
        + '<ProtoInstance DEF="NAV1" name="NavProto"/>'
        '<Script DEF="S"><field name="t" type="SFTime" accessType="inputOnly"/></Script>'
        '<ROUTE fromNode="NAV1" fromField="isBound" toNode="S" toField="t"/>'
        '<TimeSensor DEF="T"/>'
        '<ROUTE fromNode="T" fromField="isActive" toNode="NAV1" toField="isBound"/>')
    report = validate_semantic(xml)
    assert "route-type-mismatch" in report       # SFBool -> SFTime
    assert "route-wrong-access-type" in report   # outputOnly isBound as destination


def test_route_unresolvable_extern_proto_skips_only_that_side():
    # An ExternProtoDeclare with no declared fields cannot be resolved here, so
    # its side is not guessed at -- but the known side is still checked.
    xml = _wrap(
        '<ExternProtoDeclare name="Far" url=\'"far.x3d#Far"\'/>'
        '<ProtoInstance DEF="F" name="Far"/>'
        '<TimeSensor DEF="T"/>'
        '<ROUTE fromNode="T" fromField="cycleTime" toNode="F" toField="anything"/>'
        '<ROUTE fromNode="T" fromField="noSuchField" toNode="F" toField="anything"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report
    assert "fromField='noSuchField'" in report


def test_route_nested_proto_scope_is_respected():
    # A prototype declared inside a ProtoBody is local to it (ISO 19775-1 4.4.4);
    # a same-named nested declaration must not replace the scene-level one.
    xml = _wrap(
        '<ProtoDeclare name="A"><ProtoInterface>'
        '<field name="go" type="SFTime" accessType="inputOnly"/></ProtoInterface>'
        '<ProtoBody><Group>'
        '<ProtoDeclare name="A"><ProtoInterface>'
        '<field name="other" type="SFBool" accessType="inputOnly"/></ProtoInterface>'
        '<ProtoBody><Group/></ProtoBody></ProtoDeclare>'
        '</Group></ProtoBody></ProtoDeclare>'
        '<ProtoInstance DEF="I" name="A"/>'
        '<TimeSensor DEF="T"/>'
        '<ROUTE fromNode="T" fromField="cycleTime" toNode="I" toField="go"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report


def test_route_missing_proto_is_reported_once_and_other_endpoint_checked():
    xml = _wrap(
        '<ProtoInstance DEF="I" name="Typo"/>'
        '<TimeSensor DEF="T"/>'
        '<ROUTE fromNode="I" fromField="any" toNode="T" toField="bad"/>'
        '<ROUTE fromNode="T" fromField="cycleTime" toNode="I" toField="any"/>')
    report = validate_semantic(xml)
    assert report.count("route-undefined-prototype") == 1
    assert "Typo" in report
    assert "route-invalid-to-field" in report


def test_route_proto_declaration_outside_scope_or_after_instance_is_unavailable():
    body = (
        '<ProtoInstance name="NavProto" DEF="I"/><TimeSensor DEF="T"/>'
        '<ROUTE fromNode="I" fromField="isBound" toNode="T" toField="set_enabled"/>')
    local = ('<ProtoDeclare name="Wrapper"><ProtoBody><Group>' + _NAV_PROTO
             + '</Group></ProtoBody></ProtoDeclare>')
    for scene in (local + body, body + _NAV_PROTO):
        assert "route-undefined-prototype" in validate_semantic(_wrap(scene))


def test_route_cannot_cross_prototype_def_boundaries():
    xml = _wrap(
        _NAV_PROTO + '<TimeSensor DEF="Outer"/>'
        '<ProtoDeclare name="Wrapper"><ProtoBody>'
        '<ProtoInstance name="NavProto" DEF="Inner"/>'
        '<ROUTE fromNode="Inner" fromField="isBound" toNode="Outer" toField="enabled"/>'
        '</ProtoBody></ProtoDeclare>'
        '<ROUTE fromNode="Inner" fromField="isBound" toNode="Outer" toField="enabled"/>')
    report = validate_semantic(xml)
    # a DEF that exists only in another name scope is reported as route-out-of-scope, naming that scope
    assert "route-out-of-scope" in report


def test_route_instance_binds_before_later_nested_shadow_and_alias_works():
    # Both ROUTEs follow the nested declaration. Only the second instance uses it.
    xml = _wrap(
        _NAV_PROTO + '<ProtoDeclare name="Wrapper"><ProtoBody><Group>'
        '<ProtoInstance DEF="A" name="NavProto"/>'
        + _NAV_PROTO.replace('name="type"', 'name="other"')
        + '<ProtoInstance DEF="B" name="NavProto"/>'
        '<Script DEF="S"><field name="inbox" type="MFString" accessType="inputOnly"/></Script>'
        '<ROUTE fromNode="A" fromField="type_changed" toNode="S" toField="inbox"/>'
        '<ROUTE fromNode="B" fromField="other_changed" toNode="S" toField="inbox"/>'
        '</Group></ProtoBody></ProtoDeclare>')
    assert "route-" not in validate_semantic(xml)


def test_namespaced_route_checks_declared_proto_fields():
    xml = _wrap(
        _NAV_PROTO + '<ProtoInstance DEF="I" name="NavProto"/>'
        '<TimeSensor DEF="T"/>'
        '<ROUTE fromNode="I" fromField="typo" toNode="T" toField="enabled"/>')
    xml = xml.replace('<X3D ', '<X3D xmlns="urn:example:x3d" ')
    assert "route-invalid-from-field" in validate_semantic(xml)


def test_route_requires_prior_endpoint_definitions():
    xml = _wrap(
        _NAV_PROTO + '<TimeSensor DEF="T"/>'
        '<ROUTE fromNode="I" fromField="isBound" toNode="T" toField="enabled"/>'
        '<ProtoInstance DEF="I" name="NavProto"/>')
    assert "route-before-def" in validate_semantic(xml)     # the DEF exists, but after the ROUTE


def test_route_to_truly_missing_script_field_still_flagged():
    xml = _wrap(
        '<TimeSensor DEF="T" cycleInterval="2"/>'
        '<Script DEF="S"><field name="arrived" type="SFTime" accessType="inputOnly"/></Script>'
        '<ROUTE fromNode="T" fromField="cycleTime" toNode="S" toField="nonexistent"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" in report        # a real typo is still caught


@pytest.mark.parametrize("shader", ["ComposedShader", "PackagedShader", "ShaderProgram"])
def test_route_to_shader_declared_field_is_valid(shader):
    # A shader's <field>s are its uniforms; animating one by ROUTE is the
    # standard way to drive GPU effects declaratively.
    xml = _wrap(
        '<TimeSensor DEF="T" cycleInterval="4" loop="true"/>'
        '<ScalarInterpolator DEF="SI" key="0 1" keyValue="0 1"/>'
        '<Shape><Appearance><Material/>'
        f'<{shader} DEF="S" language="GLSL">'
        '<field name="glow" type="SFFloat" accessType="inputOutput" value="0"/>'
        f'</{shader}></Appearance><Sphere/></Shape>'
        '<ROUTE fromNode="T" fromField="fraction_changed" toNode="SI" toField="set_fraction"/>'
        '<ROUTE fromNode="SI" fromField="value_changed" toNode="S" toField="glow"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report   # 'glow' is a declared uniform


def test_route_to_missing_shader_field_still_flagged():
    xml = _wrap(
        '<TimeSensor DEF="T" cycleInterval="4" loop="true"/>'
        '<Shape><Appearance><Material/>'
        '<ComposedShader DEF="S" language="GLSL">'
        '<field name="glow" type="SFFloat" accessType="inputOutput" value="0"/>'
        '</ComposedShader></Appearance><Sphere/></Shape>'
        '<ROUTE fromNode="T" fromField="fraction_changed" toNode="S" toField="glw"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" in report        # a typo is still caught


# ---- Naming conventions (X3D Scene Authoring Hints) ----
# Periods break ClassicVRML ROUTE syntax; hyphens become subtraction
# operators in generated identifiers. x3d.py's NMTOKEN check catches
# periods on the construction path only and accepts hyphens everywhere,
# so this Level-4 check is the sole guard covering raw-XML editing.

def test_def_with_period_warned():
    report = validate_semantic(_wrap('<Transform DEF="my.name"><Shape/></Transform>'))
    assert "naming-convention" in report
    assert "ClassicVRML ROUTE" in report


def test_def_with_hyphen_warned():
    report = validate_semantic(_wrap('<Transform DEF="my-name"><Shape/></Transform>'))
    assert "naming-convention" in report
    assert "subtraction" in report


def test_use_and_name_attrs_also_checked():
    report = validate_semantic(_wrap(
        '<Transform DEF="Ok"><Shape/></Transform>'
        '<Transform USE="bad-ref"/>'))
    assert "naming-convention" in report

    report2 = validate_semantic(_wrap(
        '<HAnimHumanoid name="humanoid.1" containerField="children"/>'))
    assert "naming-convention" in report2


def test_leading_digit_is_error():
    report = validate_semantic(_wrap('<Transform DEF="3start"><Shape/></Transform>'))
    assert "naming-convention" in report
    assert "starts with a digit" in report


def _naming_errors(report: str) -> list[str]:
    errors = report.split("## Errors", 1)[1].split("## ", 1)[0] if "## Errors" in report else ""
    return [line for line in errors.splitlines() if "naming-convention" in line]


def test_cad_and_metadata_names_may_contain_spaces():
    # CAD and Metadata nodes type 'name' as plain SFString (X3DUOM 4.1, X3D
    # Scene Authoring Hints "name typing"), so spaces are legal there.
    # Reduced from NIST STEP/CTC03/NistCtc03Asme1Ap242Spri.x3d.
    report = validate_semantic(_wrap(
        '<CADAssembly name="NIST PMI CTC 03"><CADPart name="NIST PMI CTC 03 ASME1">'
        '<CADFace name="1 face"/></CADPart></CADAssembly>'
        '<WorldInfo><MetadataString name="part number" value=\'"A1"\'/></WorldInfo>',
        profile="Full"))
    assert _naming_errors(report) == []
    assert "contains whitespace" not in report
    assert "starts with a digit" not in report


def test_digit_leading_nmtoken_is_a_portability_warning():
    # XML 1.0 section 2.3 permits a digit at the start of an Nmtoken.
    from x3d_mcp.validation.validate import validate_xml

    xml = _wrap('<HAnimHumanoid name="1person"/>'
                '<ProtoDeclare name="2parts"><ProtoBody><Group/></ProtoBody></ProtoDeclare>',
                profile="Full")
    assert validate_xml(xml)["valid"]
    report = validate_semantic(xml)
    assert not _naming_errors(report)
    assert report.count("starts with a digit") == 2


def test_digit_leading_ids_and_references_remain_errors():
    report = validate_semantic(_wrap('<Group DEF="1A"/><Group USE="1A"/>'))
    errors = _naming_errors(report)
    assert len(errors) == 2
    assert all("starts with a digit" in line for line in errors)


def test_nmtoken_names_still_reject_spaces():
    report = validate_semantic(_wrap(
        '<HAnimHumanoid name="my humanoid" containerField="children"/>'
        '<ProtoDeclare name="Has Space"><ProtoBody><Group/></ProtoBody></ProtoDeclare>',
        profile="Full"))
    errors = _naming_errors(report)
    assert any("HAnimHumanoid" in e for e in errors)
    assert any("ProtoDeclare" in e for e in errors)


def test_same_name_value_checked_per_element_typing():
    # A value first seen on a free-text CADPart name must still be checked when
    # it reappears on an NMTOKEN-typed HAnimHumanoid name.
    report = validate_semantic(_wrap(
        '<CADPart name="two words"/>'
        '<HAnimHumanoid name="two words" containerField="children"/>',
        profile="Full"))
    errors = _naming_errors(report)
    assert len(errors) == 1 and "HAnimHumanoid" in errors[0]


def test_cad_names_still_get_period_and_hyphen_warnings():
    report = validate_semantic(_wrap('<CADPart name="part-1.a"/>', profile="Full"))
    assert "subtraction" in report and "ClassicVRML ROUTE" in report


def test_clean_names_not_flagged():
    report = validate_semantic(_wrap(
        '<Transform DEF="CamelCaseName"><Shape>'
        '<Appearance><Material/></Appearance><Box/></Shape></Transform>'
        '<Viewpoint description="v"/>'))
    assert "naming-convention" not in report


# A `name` the object model types as a plain SFString is a free-text label, not an XML name: the four CAD
# product-structure nodes and the six metadata nodes. Found by x3d.loom x3d.engineering/ifc-truss (28 Nov 2026):
# a truss of 33 CADParts that the X3D 4.0 schema accepts drew 34 whitespace errors from this check.

def test_cad_and_metadata_names_are_free_text():
    report = validate_semantic(_wrap(
        '<CADAssembly name="Court canopy truss"><CADPart name="Column -4/1">'
        '<MetadataSet containerField="metadata" name="IFC property set">'
        '<MetadataString containerField="value" name="dc.title" value=\'"x"\'/>'
        '<MetadataString containerField="value" name="3rd-party id" value=\'"y"\'/></MetadataSet>'
        '<CADFace name="BC1 body"><Shape containerField="shape"><Appearance><Material/></Appearance><Box/></Shape></CADFace>'
        '</CADPart></CADAssembly><CADLayer name="Level 1"/>', profile="Full"))
    assert _naming_errors(report) == []        # no ID/NMTOKEN errors; period and hyphen warnings remain


def test_free_text_name_nodes_are_exactly_the_ten_the_object_model_names():
    from x3d_mcp.x3d_utils.x3duom import get_x3duom
    assert get_x3duom().get_free_text_name_nodes() == frozenset({
        "CADAssembly", "CADFace", "CADLayer", "CADPart", "MetadataBoolean", "MetadataDouble",
        "MetadataFloat", "MetadataInteger", "MetadataSet", "MetadataString"})


def test_nmtoken_names_and_every_def_are_still_checked():
    # HAnimJoint name is SFString restricted to xs:NMTOKEN in the object model: whitespace stays an error
    report = validate_semantic(_wrap('<HAnimHumanoid name="h"><HAnimJoint name="l hip" containerField="skeleton"/></HAnimHumanoid>'))
    assert "naming-convention" in report and "contains whitespace" in report
    # a DEF on a CAD node is an XML ID like any other
    report = validate_semantic(_wrap('<CADPart DEF="my part" name="fine label"/>', profile="Full"))
    assert "naming-convention" in report and "DEF='my part'" in report and "name='fine label'" not in report
    # a field declaration's name is an NMTOKEN
    report = validate_semantic(_wrap(
        '<ProtoDeclare name="P"><ProtoInterface><field name="my.field" type="SFFloat" accessType="inputOutput" value="0"/>'
        '</ProtoInterface><ProtoBody><Group/></ProtoBody></ProtoDeclare>'))
    assert "naming-convention" in report and "my.field" in report


# ---- ROUTE-aware unused-DEF ----

def test_routed_def_is_not_reported_unused():
    xml = _wrap(
        '<TimeSensor DEF="Clock" cycleInterval="2" loop="true"/>'
        '<OrientationInterpolator DEF="Spin" key="0 1" keyValue="0 1 0 0 0 1 0 3.14"/>'
        '<Transform DEF="Spinner"><Shape><Box/></Shape></Transform>'
        '<ROUTE fromNode="Clock" fromField="fraction_changed" '
        'toNode="Spin" toField="set_fraction"/>'
        '<ROUTE fromNode="Spin" fromField="value_changed" '
        'toNode="Spinner" toField="set_rotation"/>'
    )
    report = validate_semantic(xml)
    assert "unused-def" not in report


def test_unrouted_def_still_reported_beside_routed_ones():
    xml = _wrap(
        '<TimeSensor DEF="Clock" cycleInterval="2" loop="true"/>'
        '<Transform DEF="Spinner"><Shape><Box/></Shape></Transform>'
        '<Transform DEF="Lonely"><Shape><Box/></Shape></Transform>'
        '<ROUTE fromNode="Clock" fromField="cycleTime" '
        'toNode="Spinner" toField="rotation"/>'
    )
    report = validate_semantic(xml)
    assert "unused-def" in report
    assert "Lonely" in report
    assert "'Clock'" not in report
    assert "'Spinner'" not in report


def test_exported_def_is_not_reported_unused():
    xml = _wrap(
        '<Transform DEF="Shared"><Shape><Box/></Shape></Transform>'
        '<EXPORT localDEF="Shared" AS="SharedOut"/>'
    )
    assert "unused-def" not in validate_semantic(xml)


def test_shape_use_reference_is_not_incomplete():
    """A <Shape USE='x'/> reuses the DEF'd Shape; it must not be reported as
    missing geometry or appearance (a chess board of USEd tiles produced 62
    warnings before this)."""
    src = _wrap(
        "<Shape DEF='Tile'><Appearance><Material/></Appearance><Box size='1 0.1 1'/></Shape>"
        + "".join(f"<Transform translation='{i} 0 0'><Shape USE='Tile'/></Transform>"
                  for i in range(1, 8))
    )
    report = validate_semantic(src)
    assert "shape-no-geometry" not in report
    assert "shape-no-appearance" not in report


def test_shape_with_def_and_no_geometry_still_reported():
    src = _wrap("<Shape DEF='Empty'><Appearance><Material/></Appearance></Shape>")
    assert "shape-no-geometry" in validate_semantic(src)


# ---- MF tuple counts (the XSD pattern accepts "1 2 34 5 6" as two SFVec3f) ----

def test_tuple_count_split_digits():
    xml = _wrap('<Shape><IndexedLineSet coordIndex="0 1 -1"><Coordinate point="1 2 34 5 6"/></IndexedLineSet></Shape>')
    assert "tuple-count" in validate_semantic(xml)


def test_tuple_count_whole_tuples_ok():
    xml = _wrap('<Shape><IndexedLineSet coordIndex="0 1 -1"><Coordinate point="1 2 3, 4 5 6"/></IndexedLineSet></Shape>'
                '<OrientationInterpolator key="0 1" keyValue="0 1 0 0 0 1 0 3.14"/>')
    assert "tuple-count" not in validate_semantic(xml)


# ---- GaussianSplats (X3D 4.1 draft) ----

def _splats(**attrs) -> str:
    base = {
        "positions": "0 0 0 1 1 1",
        "scales": "0.1 0.1 0.1 0.2 0.2 0.2",
        "orientations": "0 0 0 1 0 0 0.707107 0.707107",
        "opacities": "0.5 1",
        "sphericalHarmonicsDegree0Coef0": "0.5 0.5 0.5 1 0 0",
    }
    base.update(attrs)
    body = " ".join(f'{k}="{v}"' for k, v in base.items() if v is not None)
    return _wrap(f'<Viewpoint/><GaussianSplats DEF="Splats" {body}/>')


def test_gaussian_splats_consistent_ok():
    report = validate_semantic(_splats())
    for check in ("splat-", "tuple-count"):
        assert check not in report, report


def test_gaussian_splats_array_length_mismatch():
    report = validate_semantic(_splats(opacities="0.5 1 0.25"))
    assert "splat-array-length" in report and "opacities holds 3 splats" in report


def test_gaussian_splats_split_digit_positions():
    assert "tuple-count" in validate_semantic(_splats(positions="0 0 0 11 1"))


def test_gaussian_splats_log_scales():
    assert "splat-scale-space" in validate_semantic(_splats(scales="-2.3 -2.3 -2.3 -1.6 -1.6 -1.6"))


def test_gaussian_splats_logit_opacity():
    assert "splat-opacity-space" in validate_semantic(_splats(opacities="2.2 -4.6"))


def test_gaussian_splats_partial_sh_degree():
    report = validate_semantic(_splats(sphericalHarmonicsDegree1Coef0="0 0 0 0 0 0",
                                       sphericalHarmonicsDegree1Coef1="0 0 0 0 0 0"))
    assert "splat-sh-partial" in report and "sphericalHarmonicsDegree1Coef2" in report


def test_gaussian_splats_zero_quaternion():
    assert "splat-quaternion-norm" in validate_semantic(_splats(orientations="0 0 0 0 0 0 0 1"))


def _many_splats(quat: str, n: int = 120) -> str:
    return _splats(positions=" ".join(f"{i} 0 0" for i in range(n)), scales=" ".join(["0.1 0.1 0.1"] * n),
                   orientations=" ".join([quat] * n), opacities=" ".join(["0.5"] * n),
                   sphericalHarmonicsDegree0Coef0=" ".join(["0.5 0.5 0.5"] * n))


def test_gaussian_splats_quaternion_order_wxyz():
    assert "splat-quaternion-order" in validate_semantic(_many_splats("0.99 0.1 0.05 0.02"))


def test_gaussian_splats_quaternion_order_xyzw_ok():
    assert "splat-quaternion-order" not in validate_semantic(_many_splats("0.1 0.05 0.02 0.99"))


def test_gaussian_splats_quaternion_order_needs_enough_splats():
    assert "splat-quaternion-order" not in validate_semantic(_many_splats("0.99 0.1 0.05 0.02", n=10))


def test_gaussian_splats_no_base_colour():
    assert "splat-no-color" in validate_semantic(_splats(sphericalHarmonicsDegree0Coef0=None))


def test_attribute_over_10_mb_parses():
    # libxml2 refuses one attribute over 10,000,000 bytes unless huge_tree is set;
    # a GaussianSplats node passes that at about 18,000 SH degree 3 splats.
    xml = _wrap(f'<Viewpoint/><WorldInfo title="big" info=\'"{"x" * 10_500_000}"\'/>')
    report = validate_semantic(xml)
    assert "Parse Error" not in report


# ---- Routes that can never fire ----

_TOGGLE = (
    '<Shape><Box/></Shape><TouchSensor DEF="Touch"/>'
    '<BooleanToggle DEF="Toggle"/><BooleanFilter DEF="Filter"/>'
    '<IntegerTrigger DEF="Trigger" integerKey="0"/><Switch DEF="Pick" whichChoice="0"><Group/></Switch>'
    '<ROUTE fromNode="Touch" fromField="isActive" toNode="Toggle" toField="set_boolean"/>'
    '<ROUTE fromNode="Toggle" fromField="toggle_changed" toNode="Filter" toField="set_boolean"/>'
    '<ROUTE fromNode="Filter" fromField="{field}" toNode="Trigger" toField="set_boolean"/>'
    '<ROUTE fromNode="Trigger" fromField="triggerValue" toNode="Pick" toField="set_whichChoice"/>'
)


def _toggle(field: str, version: str = "4.1") -> str:
    return _wrap(_TOGGLE.format(field=field)).replace('version="4.1"', f'version="{version}"')


def test_input_false_into_integer_trigger_never_fires():
    assert "route-never-fires" in validate_semantic(_toggle("inputFalse"))


def test_input_negate_into_integer_trigger_ok():
    assert "route-never-fires" not in validate_semantic(_toggle("inputNegate"))


def test_input_false_into_integer_trigger_ok_in_3_3():
    # X3D 3.3 browsers (X_ITE for files declared <= 3.3) trigger on any set_boolean value.
    assert "route-never-fires" not in validate_semantic(_toggle("inputFalse", version="3.3"))


# ---- Regression: false positives found auditing the X3DJSONLD example mirror ----
# (audit: research/x3d-archive-audit). ProtoInstance is a stand-in for any node,
# Metadata* nodes are X3DMetadataObject via AdditionalInheritance, and a
# <ProtoInstance name="P"> exposes the interface of ProtoDeclare P.

_PROTO = ('<ProtoDeclare name="MyBox"><ProtoInterface>'
          '<field name="set_go" type="SFBool" accessType="inputOnly"/>'
          '<field name="done" type="SFBool" accessType="outputOnly"/>'
          '<field name="size" type="SFVec3f" accessType="inputOutput" value="1 1 1"/>'
          '</ProtoInterface><ProtoBody><Shape><Box/></Shape></ProtoBody></ProtoDeclare>')


def test_protoinstance_is_accepted_wherever_a_node_goes():
    xml = _wrap(_PROTO + '<Transform><ProtoInstance DEF="PI" name="MyBox"/></Transform>')
    assert "containerfield-type-mismatch" not in validate_semantic(xml)


def test_protoinstance_accepted_in_layer_children_and_shape_appearance():
    xml = _wrap(_PROTO + '<LayerSet activeLayer="1" order="0 1"><Layer>'
                '<ProtoInstance name="MyBox"/></Layer></LayerSet>')
    assert "containerfield-type-mismatch" not in validate_semantic(xml)


def test_route_to_and_from_protoinstance_element_form_is_valid():
    xml = _wrap(_PROTO + '<ProtoInstance DEF="PI" name="MyBox"/>'
                '<BooleanFilter DEF="BF"/><BooleanToggle DEF="BT"/>'
                '<ROUTE fromNode="BF" fromField="inputTrue" toNode="PI" toField="set_go"/>'
                '<ROUTE fromNode="PI" fromField="done" toNode="BT" toField="set_boolean"/>'
                '<ROUTE fromNode="BF" fromField="inputTrue" toNode="PI" toField="size"/>')
    report = validate_semantic(xml)
    assert "route-invalid-to-field" not in report
    assert "route-invalid-from-field" not in report


def test_route_to_protoinstance_missing_field_still_flagged():
    xml = _wrap(_PROTO + '<ProtoInstance DEF="PI" name="MyBox"/><BooleanFilter DEF="BF"/>'
                '<ROUTE fromNode="BF" fromField="inputTrue" toNode="PI" toField="nope"/>')
    assert "route-invalid-to-field" in validate_semantic(xml)


def test_route_to_protoinstance_with_unknown_proto_not_flagged():
    # ExternProto/unresolvable interface: cannot know the fields, so stay quiet.
    xml = _wrap('<ProtoInstance DEF="PI" name="NotDeclaredHere"/><BooleanFilter DEF="BF"/>'
                '<ROUTE fromNode="BF" fromField="inputTrue" toNode="PI" toField="whatever"/>')
    assert "route-invalid" not in validate_semantic(xml)


@pytest.mark.parametrize("meta", ["MetadataString", "MetadataInteger", "MetadataFloat",
                                  "MetadataDouble", "MetadataBoolean", "MetadataSet"])
def test_metadata_nodes_are_x3dmetadataobject(meta):
    xml = _wrap(f'<WorldInfo><{meta} containerField="metadata" name="m"/></WorldInfo>')
    assert "containerfield-type-mismatch" not in validate_semantic(xml)


def test_metadataset_value_accepts_nested_metadata():
    xml = _wrap('<WorldInfo><MetadataSet containerField="metadata" name="outer">'
                '<MetadataString containerField="value" name="s" value="&quot;x&quot;"/>'
                '<MetadataSet containerField="value" name="inner"/></MetadataSet></WorldInfo>')
    assert "containerfield-type-mismatch" not in validate_semantic(xml)


def test_real_containerfield_mismatch_still_flagged():
    xml = _wrap('<Shape><Box containerField="appearance"/></Shape>')   # Box is not an appearance
    assert "containerfield-type-mismatch" in validate_semantic(xml)


# ---- RigidBodyPhysics ----

def _rbc(inner: str, attrs: str = "") -> str:
    return _wrap(f"<RigidBodyCollection {attrs}>{inner}</RigidBodyCollection>")


def _joint(kind: str = "BallJoint", b1: str = "B1", b2: str = "B2", attrs: str = "") -> str:
    return (f"<{kind} DEF='J' {attrs}>"
            f"<RigidBody USE='{b1}' containerField='body1'/>"
            f"<RigidBody USE='{b2}' containerField='body2'/></{kind}>")


_TWO_BODIES = "<RigidBody DEF='B1'/><RigidBody DEF='B2'/>"


def _checks(report: str) -> set[str]:
    return set(re.findall(r"\*\*\[(physics-[a-z-]+)\]\*\*", report))


def test_physics_clean_scene_passes():
    report = validate_semantic(_rbc(_TWO_BODIES + _joint(
        "SingleAxisHingeJoint", attrs="axis='0 0 1'")))
    assert not _checks(report)


@pytest.mark.parametrize("mass", ["-2", "0"])
def test_physics_nonpositive_mass_is_an_error(mass):
    assert "physics-mass" in _checks(validate_semantic(
        _rbc(f"<RigidBody DEF='B1' mass='{mass}'/>")))


def test_physics_zero_mass_ok_when_fixed():
    assert "physics-mass" not in _checks(validate_semantic(
        _rbc("<RigidBody DEF='B1' mass='0' fixed='true'/>")))


def test_physics_negative_mass_is_an_error_even_when_fixed():
    assert "physics-mass" in _checks(validate_semantic(
        _rbc("<RigidBody DEF='B1' mass='-1' fixed='true'/>")))


@pytest.mark.parametrize("kind,attr", [
    ("SingleAxisHingeJoint", "axis"), ("SliderJoint", "axis"),
    ("UniversalJoint", "axis1"), ("DoubleAxisHingeJoint", "axis2"),
])
def test_physics_zero_length_joint_axis(kind, attr):
    report = validate_semantic(_rbc(_TWO_BODIES + _joint(kind, attrs=f"{attr}='0 0 0'")))
    assert "physics-zero-axis" in _checks(report)


def test_physics_zero_axis_body_orientation():
    assert "physics-zero-axis" in _checks(validate_semantic(
        _rbc("<RigidBody DEF='B1' orientation='0 0 0 1.5'/>")))


def test_physics_joint_missing_body_is_a_warning():
    report = validate_semantic(_rbc(
        "<RigidBody DEF='B1'/><BallJoint><RigidBody USE='B1' containerField='body1'/></BallJoint>"))
    assert "physics-joint-body" in _checks(report)
    assert "body2" in report


def test_physics_joint_same_body_is_an_error():
    report = validate_semantic(_rbc(_TWO_BODIES + _joint(b2="B1")))
    assert "to itself" in report and "physics-joint-body" in _checks(report)


def test_physics_joint_body_of_wrong_type():
    report = validate_semantic(_rbc(
        "<RigidBody DEF='B1'/><CollisionCollection DEF='CC' containerField='collider'/>"
        + _joint(b2="CC")))
    assert "not a RigidBody" in report


def test_physics_joint_body_in_another_collection():
    report = validate_semantic(_wrap(
        "<RigidBodyCollection><RigidBody DEF='BX'/></RigidBodyCollection>"
        f"<RigidBodyCollection><RigidBody DEF='B1'/>{_joint(b2='BX')}</RigidBodyCollection>"))
    assert "physics-joint-cross-collection" in _checks(report)


def test_physics_body_and_joint_outside_a_collection():
    report = validate_semantic(_wrap(
        "<RigidBody DEF='B1'/><RigidBody DEF='B2'/>" + _joint()))
    checks = _checks(report)
    assert "physics-not-in-collection" in checks
    assert report.count("is not a child of a RigidBodyCollection") == 3


@pytest.mark.parametrize("attr,value", [
    ("mass", "nan"), ("position", "0 inf 0"), ("linearVelocity", "1 -Infinity 0"),
])
def test_physics_non_finite_field(attr, value):
    report = validate_semantic(_rbc(f"<RigidBody DEF='B1' {attr}='{value}'/>"))
    assert "physics-non-finite" in _checks(report)


def test_physics_non_finite_in_collection_attribute():
    assert "physics-non-finite" in _checks(validate_semantic(
        _rbc("<RigidBody DEF='B1'/>", attrs="gravity='0 nan 0'")))


# ---- Spec value checks found by the data-spine mutation sweep (spine-mut v1) ----

def test_undeclared_proto_instance_flagged():
    assert "proto-undeclared" in validate_semantic(_wrap('<ProtoInstance name="Nowhere"/>'))


def test_declared_and_extern_protos_not_flagged():
    xml = _wrap(_PROTO + '<ExternProtoDeclare name="Far" url=\'"far.x3d#Far"\'/>'
                '<ProtoInstance name="MyBox"/><ProtoInstance name="Far"/>')
    assert "proto-undeclared" not in validate_semantic(xml)


def test_zero_axis_rotation_flagged_only_with_an_angle():
    assert "rotation-zero-axis" in validate_semantic(_wrap('<Transform rotation="0 0 0 1.57"><Group/></Transform>'))
    assert "rotation-zero-axis" not in validate_semantic(_wrap('<Transform rotation="0 0 0 0"><Group/></Transform>'))
    assert "rotation-zero-axis" not in validate_semantic(_wrap('<Transform rotation="0 1 0 1.57"><Group/></Transform>'))


def test_cycle_interval_zero_is_a_warning():
    report = validate_semantic(_wrap('<TimeSensor cycleInterval="0"/>'))
    assert "cycle-interval-zero" in report and "## Errors" not in report


@pytest.mark.parametrize("geom", ['<Box size="-1 2 2"/>', '<Sphere radius="0"/>',
                                  '<Cylinder height="-2"/>', '<Cone bottomRadius="-1"/>'])
def test_non_positive_sizes_flagged(geom):
    assert "value-out-of-range" in validate_semantic(_wrap(f'<Shape>{geom}</Shape>'))


def test_positive_sizes_ok():
    assert "value-out-of-range" not in validate_semantic(_wrap('<Shape><Box size="1 2 3"/></Shape><Shape><Sphere radius="0.5"/></Shape>'))


@pytest.mark.parametrize("node", ['<Fog fogType="CLOUDY"/>', '<NavigationInfo transitionType=\'"WARP"\'/>',
                                  '<Shape><Text string=\'"a"\'><FontStyle justify=\'"CENTRE"\'/></Text></Shape>',
                                  '<TextureProperties boundaryModeS="WRAP"/>'])
def test_bad_enum_flagged(node):
    assert "enum-invalid" in validate_semantic(_wrap(node))


def test_good_enums_ok():
    xml = _wrap('<Fog fogType="EXPONENTIAL"/><NavigationInfo transitionType=\'"ANIMATE" "LINEAR"\'/>'
                '<Shape><Text string=\'"a"\'><FontStyle justify=\'"MIDDLE" "MIDDLE"\' style="BOLD"/></Text></Shape>')
    assert "enum-invalid" not in validate_semantic(xml)


def test_coord_index_past_end_flagged():
    xml = _wrap('<Shape><IndexedFaceSet coordIndex="0 1 3 -1"><Coordinate point="0 0 0 1 0 0 0 1 0"/>'
                '</IndexedFaceSet></Shape>')
    assert "index-out-of-range" in validate_semantic(xml)


def test_coord_index_in_range_and_used_coordinate_ok():
    xml = _wrap('<Shape><IndexedFaceSet coordIndex="0 1 2 -1"><Coordinate DEF="C" point="0 0 0 1 0 0 0 1 0"/>'
                '</IndexedFaceSet></Shape><Shape><IndexedLineSet coordIndex="2 0 -1"><Coordinate USE="C"/>'
                '</IndexedLineSet></Shape>')
    assert "index-out-of-range" not in validate_semantic(xml)


def test_triangle_set_index_cannot_use_minus_one():
    xml = _wrap('<Shape><IndexedTriangleSet index="0 1 -1"><Coordinate point="0 0 0 1 0 0 0 1 0"/>'
                '</IndexedTriangleSet></Shape>')
    assert "index-out-of-range" in validate_semantic(xml)


def test_interpolator_keys_out_of_order_flagged():
    # the pattern found in 13 archive H-Anim files: "0 0.76 0.8 0.82 0.87 0.86 1"
    xml = _wrap('<OrientationInterpolator key="0 0.87 0.86 1" keyValue="0 1 0 0 0 1 0 1 0 1 0 2 0 1 0 3"/>')
    assert "interpolator-key-order" in validate_semantic(xml)


def test_interpolator_repeated_keys_ok():
    xml = _wrap('<ScalarInterpolator key="0 0.5 0.5 1" keyValue="0 1 2 3"/>')
    assert "interpolator-key-order" not in validate_semantic(xml)


# ---- spine-mut v2 blind spots: attribute indices and tied array counts ----

@pytest.mark.parametrize("ifs", [
    '<IndexedFaceSet coordIndex="0 1 2 -1" texCoordIndex="0 1 7 -1"><Coordinate point="0 0 0 1 0 0 0 1 0"/>'
    '<TextureCoordinate point="0 0 1 0 0 1"/></IndexedFaceSet>',
    '<IndexedFaceSet colorPerVertex="false" coordIndex="0 1 2 -1" colorIndex="4"><Coordinate point="0 0 0 1 0 0 0 1 0"/>'
    '<Color color="1 0 0"/></IndexedFaceSet>',
    '<IndexedFaceSet coordIndex="0 1 2 -1" normalIndex="0 0 9 -1"><Coordinate point="0 0 0 1 0 0 0 1 0"/>'
    '<Normal vector="0 0 1"/></IndexedFaceSet>',
])
def test_attribute_index_past_end_flagged(ifs):
    assert "index-out-of-range" in validate_semantic(_wrap(f"<Shape>{ifs}</Shape>"))


def test_attribute_indices_in_range_ok():
    xml = _wrap('<Shape><IndexedFaceSet coordIndex="0 1 2 -1" texCoordIndex="0 1 2 -1" colorIndex="0 0 1 -1" '
                'normalIndex="0 0 0 -1"><Coordinate point="0 0 0 1 0 0 0 1 0"/><TextureCoordinate point="0 0 1 0 0 1"/>'
                '<ColorRGBA color="1 0 0 1 0 1 0 1"/><Normal vector="0 0 1"/></IndexedFaceSet></Shape>'
                '<Shape><IndexedLineSet coordIndex="0 1 -1" colorIndex="0 0 -1"><Coordinate point="0 0 0 1 0 0"/>'
                '<Color DEF="K" color="1 1 1"/></IndexedLineSet></Shape>')
    assert "index-out-of-range" not in validate_semantic(xml)


@pytest.mark.parametrize("node", [
    '<Shape><ElevationGrid xDimension="3" zDimension="3" height="0 0 0 0 1 0 0 0"/></Shape>',
    '<Shape><IndexedTriangleSet index="0 1 2 0"><Coordinate point="0 0 0 1 0 0 0 1 0"/></IndexedTriangleSet></Shape>',
    '<Background skyAngle="0.8 1.4" skyColor="0 0 1 0.5 0.5 1"/>',
    '<Background groundAngle="1.5" groundColor="0.2 0.2 0.2"/>',
    '<Background skyAngle="1.2" skyColor="0 0 1"/>',
])
def test_tied_array_counts_flagged(node):
    assert "array-count" in validate_semantic(_wrap(node))


def test_tied_array_counts_ok():
    xml = _wrap('<Shape><ElevationGrid xDimension="2" zDimension="2" height="0 1 1 0"/></Shape>'
                '<Shape><IndexedTriangleSet index="0 1 2"><Coordinate point="0 0 0 1 0 0 0 1 0"/></IndexedTriangleSet></Shape>'
                '<Background skyAngle="0.8 1.4" skyColor="0 0 1 0.5 0.5 1 1 1 1" groundAngle="1.5" '
                'groundColor="0.1 0.1 0.1 0.2 0.2 0.2"/><Background/>')
    assert "array-count" not in validate_semantic(xml)


def test_lod_range_decreasing_flagged():
    assert "lod-range-order" in validate_semantic(_wrap(
        '<LOD range="50 10"><Shape><Box/></Shape><Shape><Sphere/></Shape><Group/></LOD>'))


def test_lod_range_increasing_ok():
    assert "lod-range-order" not in validate_semantic(_wrap(
        '<LOD range="10 50"><Shape><Box/></Shape><Shape><Sphere/></Shape><Group/></LOD>'))


def test_extra_sky_colours_only_warn():
    report = validate_semantic(_wrap('<Background skyColor="0 0 1 0.5 0.5 1 1 1 1"/>'))
    assert "array-count-extra" in report and "[array-count]" not in report


def test_per_face_minus_one_tolerated():
    xml = _wrap('<Shape><IndexedFaceSet normalPerVertex="false" coordIndex="0 1 2 -1" normalIndex="0 -1">'
                '<Coordinate point="0 0 0 1 0 0 0 1 0"/><Normal vector="0 0 1"/></IndexedFaceSet></Shape>')
    assert "index-out-of-range" not in validate_semantic(xml)


# ---- ROUTE order and scope, colour range, HAnim names ----

_CLOCK = "<TimeSensor DEF='T' loop='true'/>"
_SPIN = "<ScalarInterpolator DEF='I' key='0 1' keyValue='0 1'/>"
_ROUTE = "<ROUTE fromNode='T' fromField='fraction_changed' toNode='I' toField='set_fraction'/>"


def test_route_after_its_nodes_passes():
    report = validate_semantic(_wrap(_CLOCK + _SPIN + _ROUTE))
    assert "route-before-def" not in report and "route-out-of-scope" not in report


def test_route_before_its_nodes_flagged():
    report = validate_semantic(_wrap(_ROUTE + _CLOCK + _SPIN))
    assert "route-before-def" in report and "fromNode='T' comes before DEF='T'" in report


def test_route_before_one_node_flags_only_that_node():
    report = validate_semantic(_wrap(_CLOCK + _ROUTE + _SPIN))
    assert "toNode='I' comes before" in report and "fromNode='T' comes before" not in report


def test_route_inside_a_proto_body_uses_its_own_order():
    body = f"<ProtoDeclare name='P'><ProtoBody>{_CLOCK}{_SPIN}{_ROUTE}</ProtoBody></ProtoDeclare>"
    assert "route-before-def" not in validate_semantic(_wrap(body))
    body = f"<ProtoDeclare name='P'><ProtoBody>{_ROUTE}{_CLOCK}{_SPIN}</ProtoBody></ProtoDeclare>"
    report = validate_semantic(_wrap(body))
    assert "route-before-def" in report and "ProtoDeclare 'P'" in report


def test_route_cannot_reach_into_a_proto_body():
    body = f"<ProtoDeclare name='P'><ProtoBody>{_CLOCK}</ProtoBody></ProtoDeclare>{_SPIN}{_ROUTE}"
    report = validate_semantic(_wrap(body))
    assert "route-out-of-scope" in report and "route-missing-from-node" not in report


def test_route_to_an_imported_name_is_not_missing():
    body = ("<Inline DEF='In' url='\"a.x3d\"'/><IMPORT inlineDEF='In' importedDEF='T' AS='T2'/>" + _SPIN +
            "<ROUTE fromNode='T2' fromField='fraction_changed' toNode='I' toField='set_fraction'/>")
    report = validate_semantic(_wrap(body))
    assert "route-missing-from-node" not in report and "route-before-def" not in report


def test_route_before_its_import_flagged():
    body = (_SPIN + "<ROUTE fromNode='T2' fromField='fraction_changed' toNode='I' toField='set_fraction'/>"
            "<Inline DEF='In' url='\"a.x3d\"'/><IMPORT inlineDEF='In' importedDEF='T' AS='T2'/>")
    assert "route-before-def" in validate_semantic(_wrap(body))


@pytest.mark.parametrize("body", [
    "<Shape><Appearance><Material diffuseColor='0.2 0.4 1'/></Appearance><Box/></Shape>",
    "<Background skyColor='0 0 0 0.1 0.2 1' skyAngle='1'/>",
    "<Shape><PointSet><ColorRGBA color='1 0 0 0.5 0 1 0 1'/><Coordinate point='0 0 0 1 0 0'/></PointSet></Shape>",
])
def test_colours_in_range_pass(body):
    assert "colour-out-of-range" not in validate_semantic(_wrap(body))


@pytest.mark.parametrize("body,expect", [
    # '1.5' reads as '1.' and '.5' at a tuple boundary, so the XSD accepts it
    ("<Shape><PointSet><Color color='0.5 0.5 1.5 0.5 0.5 0.5 0.5 0.5 0.5'/>"
     "<Coordinate point='0 0 0 1 0 0 0 1 0'/></PointSet></Shape>", "colour 1 of 3 is '0.5 0.5 1.5'"),
    # MFColor allows a sign, so a negative component passes the XSD
    ("<Background skyColor='0 0 0 -0.2 0.5 0.5' skyAngle='1'/>", "colour 2 of 2"),
    # an exponent: 0.5e1 is 5
    ("<Shape><Appearance><Material diffuseColor='0.5e1 0 0'/></Appearance><Box/></Shape>", "'5 0 0'"),
    ("<Script DEF='S'><field name='c' type='SFColor' accessType='initializeOnly' value='2 0 0'/></Script>",
     "Script field 'c'"),
    ("<ProtoDeclare name='P'><ProtoInterface><field name='c' type='SFColor' accessType='inputOutput' "
     "value='1 0 0'/></ProtoInterface><ProtoBody><Group/></ProtoBody></ProtoDeclare>"
     "<ProtoInstance name='P'><fieldValue name='c' value='3 0 0'/></ProtoInstance>", "fieldValue 'c'"),
])
def test_colours_out_of_range_flagged(body, expect):
    report = validate_semantic(_wrap(body))
    assert "colour-out-of-range" in report and expect in report


def _humanoid(joints: str, version: str = "") -> str:
    v = f" version='{version}'" if version else ""
    return (f"<HAnimHumanoid name='h'{v}><HAnimJoint DEF='hanim_humanoid_root' name='humanoid_root' "
            f"containerField='skeleton'>{joints}</HAnimJoint></HAnimHumanoid>")


def test_hanim2_standard_names_pass():
    body = _humanoid("<HAnimJoint DEF='a' name='l_radiocarpal'/><HAnimSegment DEF='s' name='l_carpal'/>")
    report = validate_semantic(_wrap(body))
    assert "hanim-joint-name" not in report and "hanim-segment-name" not in report


def test_hanim1_alias_in_hanim2_humanoid_warned_with_the_new_name():
    report = validate_semantic(_wrap(_humanoid("<HAnimJoint DEF='a' name='l_wrist'/>")))
    assert "hanim-joint-name" in report and "'l_radiocarpal'" in report and "## Warnings" in report


def test_hanim_prefix_and_case_variants_name_the_fix():
    body = _humanoid("<HAnimJoint DEF='a' name='hanim_l_shoulder'/><HAnimJoint DEF='b' name='HumanoidRoot'/>")
    report = validate_semantic(_wrap(body))
    assert "Rename it to 'l_shoulder'" in report and "Rename it to 'humanoid_root'" in report


def test_hanim_other_names_are_summed_up_once_per_humanoid():
    body = _humanoid("<HAnimJoint DEF='a' name='tail_1'/><HAnimJoint DEF='b' name='tail_2'/>"
                     "<HAnimSegment DEF='s' name='left_cheek'/>")
    report = validate_semantic(_wrap(body))
    assert report.count("hanim-joint-name") == 1 and "2 joint names outside the" in report
    assert "tail_1, tail_2" in report
    assert "1 segment name outside the" in report and "## Info" in report


def test_hanim_names_skipped_for_hanim1_in_x3d3():
    doc = _wrap(_humanoid("<HAnimJoint DEF='a' name='l_wrist'/>")).replace('version="4.1"', 'version="3.3"')
    assert "hanim-joint-name" not in validate_semantic(doc)
    doc = _wrap(_humanoid("<HAnimJoint DEF='a' name='l_wrist'/>", "2.0")).replace('version="4.1"', 'version="3.3"')
    assert "hanim-joint-name" in validate_semantic(doc)


# ---- An SFNode field holds one node (sfnode-multiple) ----
# The XSD content models do not count children per field: every "valid" case below passes validate_xml.

_SFNODE_FAULTS = {
    "two Material in one Appearance":
        "<Shape><Appearance><Material/><Material diffuseColor='1 0 0'/></Appearance><Box/></Shape>",
    "a Material and a USE of it":
        "<Shape><Appearance><Material DEF='M'/><Material USE='M'/></Appearance><Box/></Shape>",
    "two Coordinate in one IndexedFaceSet":
        "<Shape><IndexedFaceSet coordIndex='0 1 2 -1'><Coordinate point='0 0 0 1 0 0 0 1 0'/>"
        "<Coordinate point='0 0 0 1 0 0 0 1 1'/></IndexedFaceSet></Shape>",
    "two textures in Appearance.texture":
        "<Shape><Appearance><ImageTexture url='\"a.png\"'/><ImageTexture url='\"b.png\"'/></Appearance><Box/></Shape>",
    "two baseTexture on a PhysicalMaterial":
        "<Shape><Appearance><PhysicalMaterial><ImageTexture containerField='baseTexture' url='\"a.png\"'/>"
        "<ImageTexture containerField='baseTexture' url='\"b.png\"'/></PhysicalMaterial></Appearance><Box/></Shape>",
    "two proxy shapes in a Collision":
        "<Collision><Shape containerField='proxy'><Box/></Shape><Shape containerField='proxy'><Sphere/></Shape></Collision>",
    "two sources in a Sound":
        "<Sound><AudioClip url='\"a.wav\"'/><AudioClip url='\"b.wav\"'/></Sound>",
}

_SFNODE_CLEAN = {
    "one node in each of two fields":
        "<Shape><Appearance><Material/><Material containerField='backMaterial'/></Appearance><Box/></Shape>",
    "baseTexture and normalTexture":
        "<Shape><Appearance><PhysicalMaterial><ImageTexture containerField='baseTexture' url='\"a.png\"'/>"
        "<ImageTexture containerField='normalTexture' url='\"b.png\"'/></PhysicalMaterial></Appearance><Box/></Shape>",
    "an MFNode field with several nodes":
        "<Shape><Appearance><MultiTexture><ImageTexture url='\"a.png\"'/><ImageTexture url='\"b.png\"'/>"
        "</MultiTexture></Appearance><Box/></Shape>",
    "MetadataSet values":
        "<Transform><MetadataSet name='s'><MetadataString containerField='value' name='a'/>"
        "<MetadataString containerField='value' name='b'/></MetadataSet></Transform>",
    "coord, color, normal and texCoord together":
        "<Shape><IndexedFaceSet coordIndex='0 1 2 -1'><Coordinate point='0 0 0 1 0 0 0 1 0'/>"
        "<Color color='1 0 0 0 1 0 0 0 1'/><Normal vector='0 0 1 0 0 1 0 0 1'/>"
        "<TextureCoordinate point='0 0 1 0 0 1'/></IndexedFaceSet></Shape>",
    "a proxy beside children":
        "<Collision><Shape containerField='proxy'><Box/></Shape><Shape><Sphere/></Shape><Shape><Cone/></Shape></Collision>",
}


@pytest.mark.parametrize("name", sorted(_SFNODE_FAULTS))
def test_sfnode_multiple_flagged_where_the_xsd_passes(name):
    from x3d_mcp.validation.validate import validate_xml
    xml = _wrap(_SFNODE_FAULTS[name], profile="Full")
    assert validate_xml(xml)["valid"], "the point of the check: the schema accepts this"
    report = validate_semantic(xml)
    assert report.count("[sfnode-multiple]") == 1 and "## Errors" in report


@pytest.mark.parametrize("name", sorted(_SFNODE_CLEAN))
def test_sfnode_multiple_silent_on_legal_scenes(name):
    assert "sfnode-multiple" not in validate_semantic(_wrap(_SFNODE_CLEAN[name], profile="Full"))


def test_sfnode_multiple_reports_each_extra_child_and_names_the_first():
    body = ("<Shape><Appearance><Material DEF='Keep'/><Material DEF='Extra1'/><Material DEF='Extra2'/>"
            "</Appearance><Box/></Shape>")
    report = validate_semantic(_wrap(body))
    assert report.count("[sfnode-multiple]") == 2
    assert "Appearance.material is an SFNode field" in report and "DEF='Keep'" in report


def test_sfnode_multiple_leaves_a_wrong_containerfield_to_its_own_check():
    # two bare Metadata nodes default to containerField 'value', which a Transform does not have
    report = validate_semantic(_wrap("<Transform><MetadataString name='a'/><MetadataString name='b'/></Transform>"))
    assert "containerfield-unknown" in report and "sfnode-multiple" not in report


# geo-coordinate-range ------------------------------------------------------------------------------

def _geo(body: str) -> str:
    return ("<X3D profile='Full' version='4.0'><Scene>" + body + "</Scene></X3D>")


@pytest.mark.parametrize("body, level, needle", [
    ("<GeoLocation geoCoords='137 30 0'/>", "error", "look swapped"),                       # lon lat written as lat lon
    ("<GeoLocation geoSystem='\"GD\" \"WE\"' geoCoords='-95.5 200 0'/>", "error", "latitude -95.5"),
    ("<GeoViewpoint position='29.98 231.13 100'/>", "warning", "longitude value(s) outside"),
    ("<GeoLocation geoSystem='\"GD\" \"longitude_first\"' geoCoords='31.13 137 0'/>", "error", "longitude_first"),
    ("<Shape><IndexedLineSet coordIndex='0 1 -1'><GeoCoordinate point='29.9 31.1 0 120 31.1 0'/></IndexedLineSet></Shape>", "error", "1 latitude"),
])
def test_geo_coordinate_out_of_range(body, level, needle):
    hits = [d for d in semantic_diagnostics(_geo(body)) if d.check == "geo-coordinate-range"]
    assert len(hits) == 1 and hits[0].level == level and needle in hits[0].message, [d.message for d in hits]


@pytest.mark.parametrize("body", [
    "<GeoLocation geoCoords='29.9792 31.1342 60'/>",
    "<GeoLocation geoSystem='\"GD\" \"longitude_first\"' geoCoords='137 30 0'/>",          # legal once the order is declared
    "<GeoLocation geoSystem='\"UTM\" \"Z36\"' geoCoords='3318000 326000 60'/>",              # not geodetic: left alone
    "<GeoLocation geoSystem='\"GC\"' geoCoords='4700000 2800000 3200000'/>",
    "<GeoViewpoint position='-90 180 0'/>",
])
def test_geo_coordinate_in_range_is_quiet(body):
    assert [d for d in semantic_diagnostics(_geo(body)) if d.check == "geo-coordinate-range"] == []


# ---- IndexedFaceSet coordIndex health (ISO/IEC 19775-1 13.3.6) ----
# The XSD types coordIndex as an int array and Coordinate.point as floats,
# and checks no relation between them: both fault fixtures below pass
# validate_xml (measured, valid: True). A bad index renders corrupt or blank
# depending on the player, so this Level-4 check is the only guard.

def test_coordindex_out_of_range_error():
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 3 -1'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-out-of-range" in report
    assert "3 point" in report          # message quotes the real counts


def test_coordindex_in_range_clean():
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 2 -1'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-" not in report


def test_coordindex_trailing_separator_optional():
    # The spec: "The last face may be (but does not have to be) followed by
    # a -1 index." A separator-free all-distinct list is a legal single face.
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 2'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-" not in report


def test_coordindex_negative_index_error():
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 -2 2 -1'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-out-of-range" in report


def test_coordindex_empty_warned():
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-empty" in report


def test_coordindex_no_coordinate_node_error():
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 2 -1'/></Shape>"))
    assert "coordindex-out-of-range" in report


def test_coordindex_use_coordinate_resolved():
    # The out-of-range defect must be caught through a <Coordinate USE=.../>.
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 2 -1'>"
        "<Coordinate DEF='Pts' point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"
        "<Shape><IndexedFaceSet coordIndex='0 1 5 -1'>"
        "<Coordinate USE='Pts'/></IndexedFaceSet></Shape>"))
    assert "coordindex-out-of-range" in report


def test_coordindex_missing_separator_warned():
    # Repeated indices with no -1 anywhere mean concatenated faces: a single
    # valid polygon never revisits a vertex.
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 2 0 2 3'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0 1 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-missing-separator" in report


def test_coordindex_degenerate_face_error():
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 1 -1'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-degenerate-face" in report

    report2 = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet coordIndex='0 1 -1'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert "coordindex-degenerate-face" in report2


def test_coordindex_use_ifs_skipped():
    # A USE'd IndexedFaceSet reuses the DEF'd node wholesale; only the DEF
    # site is checked, and a healthy DEF produces no coordindex diagnostics.
    report = validate_semantic(_wrap(
        "<Shape><IndexedFaceSet DEF='Mesh' coordIndex='0 1 2 -1'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"
        "<Shape><IndexedFaceSet USE='Mesh'/></Shape>"))
    assert "coordindex-" not in report


def test_coordindex_dynamic_fields_are_indeterminate():
    for body in (
        "<IndexedFaceSet coordIndex='0 1 2'><ProtoInstance name='Coords' containerField='coord'/></IndexedFaceSet>",
        "<IndexedFaceSet coordIndex='0 1 2'><IS><connect nodeField='coord' protoField='c'/></IS></IndexedFaceSet>",
        "<IndexedFaceSet><IS><connect nodeField='coordIndex' protoField='indices'/></IS></IndexedFaceSet>",
        "<IndexedFaceSet coordIndex='0 1 2'><Coordinate><IS><connect nodeField='point' protoField='points'/></IS></Coordinate></IndexedFaceSet>",
    ):
        assert "coordindex-" not in validate_semantic(_wrap("<Shape>" + body + "</Shape>"))


def test_coordindex_still_checks_known_faces_with_dynamic_points():
    xml = _wrap("<Shape><IndexedFaceSet coordIndex='0 1 1 -1'>"
                "<ProtoInstance name='Points' containerField='coord'/>"
                "</IndexedFaceSet></Shape>")
    result = validate_semantic(xml)
    assert "coordindex-out-of-range" not in result
    assert "coordindex-degenerate-face" in result


def test_coordindex_repeats_are_per_face_and_bounded():
    indices = "0 1 2 1 -1 " * 1000 + "0 1 2 -1 0 2 1 -1"
    result = validate_semantic(_wrap(
        f"<Shape><IndexedFaceSet coordIndex='{indices}'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert result.count("coordindex-repeated-index") == 1
    assert "1000 faces" in result and "0, 1, 2" in result
    assert "coordindex-missing-separator" not in result
    assert len(result) < 1500


def test_coordindex_degenerate_diagnostics_are_bounded():
    indices = "0 0 1 -1 " * 500
    result = validate_semantic(_wrap(
        f"<Shape><IndexedFaceSet coordIndex='{indices}'>"
        "<Coordinate point='0 0 0 1 0 0 0 1 0'/></IndexedFaceSet></Shape>"))
    assert result.count("coordindex-degenerate-face") == 1
    assert "500 faces" in result and len(result) < 1500


def test_coordindex_respects_proto_scopes():
    coord = "<Coordinate DEF='C' point='0 0 0 1 0 0 0 1 0'/>"
    xml = _wrap(f"<Shape><IndexedFaceSet coordIndex='0 1 2'>{coord}</IndexedFaceSet></Shape>"
                "<ProtoDeclare name='P'><ProtoBody><Shape><PointSet>"
                "<Coordinate DEF='C' point='0 0 0'/></PointSet></Shape></ProtoBody></ProtoDeclare>"
                "<Shape><IndexedFaceSet coordIndex='0 1 2'><Coordinate USE='C'/>"
                "</IndexedFaceSet></Shape>")
    assert "coordindex-out-of-range" not in validate_semantic(xml)


def test_coordindex_namespaced_face_and_invalid_negative():
    result = validate_semantic("<Scene xmlns='urn:test'><Shape><IndexedFaceSet coordIndex='0,1,-2,-1'>"
                               "<CoordinateDouble point='0 0 0, 1 0 0, 0 1 0'/>"
                               "</IndexedFaceSet></Shape></Scene>")
    assert "coordindex-out-of-range" in result


def test_coordindex_runtime_routes_do_not_imply_empty_mesh():
    xml = _wrap("<Shape><IndexedFaceSet DEF='Mesh'><Coordinate DEF='C'/></IndexedFaceSet></Shape>"
                "<Shape><IndexedFaceSet coordIndex='0 1 2'><Coordinate USE='C'/></IndexedFaceSet></Shape>"
                "<ROUTE fromNode='Script' fromField='points' toNode='C' toField='point'/>"
                "<ROUTE fromNode='Script' fromField='indices' toNode='Mesh' toField='set_coordIndex'/>")
    assert "coordindex-" not in validate_semantic(xml)


def test_name_on_element_without_declared_name_field_is_only_warned():
    # Transform declares no 'name' field, so its typing can't be confirmed:
    # whitespace is reported as a warning, not as a schema-fact error.
    report = validate_semantic(_wrap('<Transform name="a b"><Shape/></Transform>'))
    assert _naming_errors(report) == []
    assert "contains whitespace" in report


# ---- Enumeration values renamed in X3D 4.1 ----

_TEXTURED = ("<Viewpoint description='v'/><Shape><Appearance><MultiTexture {mt}>"
             "<ImageTexture url='\"a.png\"'/></MultiTexture></Appearance>"
             "<IndexedFaceSet coordIndex='0 1 2 -1'><Coordinate point='0 0 0 1 0 0 0 1 0'/>"
             "<TextureCoordinateGenerator mode='{mode}'/></IndexedFaceSet></Shape>")


def _versioned(body: str, version: str) -> str:
    return _wrap(body).replace('version="4.1"', f'version="{version}"')


def test_old_spellings_in_41_scene_get_warnings_with_new_spelling():
    report = validate_semantic(_wrap(_TEXTURED.format(
        mt="mode='\"MODULATE2X\" \"SELECTARG1\"' function='\"ALPHAREPLICATE\"'", mode="SPHERE-REFLECT")))
    assert report.count("[renamed-enum-value]") == 4
    for old, new in [("MODULATE2X", "MODULATE_2X"), ("SELECTARG1", "SELECT_ARG1"),
                     ("ALPHAREPLICATE", "ALPHA_REPLICATE"), ("SPHERE-REFLECT", "SPHERE_REFLECT")]:
        assert f"'{old}' is the X3D 3.0-4.0 spelling. X3D 4.1 renames it '{new}'." in report
    assert "## Warnings" in report


def test_old_spellings_in_40_scene_are_info_with_migration_hint():
    report = validate_semantic(_versioned(_TEXTURED.format(mt="mode='\"MODULATE\"'", mode="COORD-EYE"), "4.0"))
    assert "'COORD-EYE' is correct for X3D 4.0, but X3D 4.1 renames it 'COORD_EYE'" in report
    assert "## Warnings" not in report or "renamed-enum-value" not in report.split("## Info")[0]


def test_new_spelling_in_33_scene_warns():
    report = validate_semantic(_versioned(_TEXTURED.format(mt="mode='\"ADD_SIGNED\"'", mode="SPHERE"), "3.3"))
    assert "'ADD_SIGNED' is the X3D 4.1 spelling. X3D 3.3 uses 'ADDSIGNED'." in report


def test_current_spellings_need_no_hint():
    report = validate_semantic(_wrap(_TEXTURED.format(mt="mode='\"MODULATE_2X\"'", mode="CAMERA_SPACE_NORMAL")))
    assert "renamed-enum-value" not in report
