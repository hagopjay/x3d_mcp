"""Tests for the validation pipeline."""

import json
from pathlib import Path


from lxml import etree

from x3d_mcp.validation.validate import (BUNDLED_IMPORTS, SCHEMAS_DIR, XSD_PATH,
                                         validate_xml, validate_json)


def test_schema_references_resolve_to_bundled_files():
    # The web3d.org XSD imports the XML Signature schema from w3.org. The
    # bundled copy is unmodified, so validation maps that URL to a local file.
    xs = "{http://www.w3.org/2001/XMLSchema}"
    seen = [XSD_PATH]
    for path in seen:
        for ref in etree.parse(str(path)).iter(f"{xs}import", f"{xs}include"):
            location = ref.get("schemaLocation")
            local = SCHEMAS_DIR / BUNDLED_IMPORTS.get(location, location)
            assert local.is_file(), f"{path.name} refers to {location}"
            if local not in seen:
                seen.append(local)
    assert SCHEMAS_DIR / "xmldsig-core-schema.xsd" in seen


def test_valid_minimal_scene():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<X3D profile="Interchange" version="4.1">
  <Scene>
    <Shape>
      <Appearance>
        <Material/>
      </Appearance>
      <Box/>
    </Shape>
  </Scene>
</X3D>"""
    result = validate_xml(xml)
    assert result["valid"] is True
    assert result["errors"] == []


def test_valid_scene_with_xsi():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<X3D profile="Interchange" version="4.1"
     xmlns:xsd="https://www.w3.org/2001/XMLSchema-instance"
     xsd:noNamespaceSchemaLocation="https://www.web3d.org/specifications/x3d-4.0.xsd">
  <Scene>
    <Shape>
      <Box/>
    </Shape>
  </Scene>
</X3D>"""
    result = validate_xml(xml)
    assert result["valid"] is True


def test_invalid_unknown_node():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<X3D profile="Interchange" version="4.1">
  <Scene>
    <FakeNode/>
  </Scene>
</X3D>"""
    result = validate_xml(xml)
    assert result["valid"] is False
    assert any("FakeNode" in e for e in result["errors"])


def test_invalid_malformed_xml():
    result = validate_xml("<broken")
    assert result["valid"] is False
    assert len(result["errors"]) > 0


def test_invalid_missing_profile():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<X3D version="4.1">
  <Scene/>
</X3D>"""
    result = validate_xml(xml)
    # XSD requires profile attribute
    assert result["valid"] is False


FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _minimal_valid_json() -> str:
    """Canonical-shape minimal X3D JSON: encoding + Scene.-children populated.

    Note: `-geometry` and `-appearance` are SFNode containers (single object),
    not arrays. Web3D's HelloWorld.json shows the canonical shape.
    """
    return json.dumps({
        "X3D": {
            "encoding": "UTF-8",
            "@profile": "Interchange",
            "@version": "4.0",
            "Scene": {"-children": [{"Shape": {"-geometry": {"Box": {}}}}]},
        }
    })


def test_valid_json():
    result = validate_json(_minimal_valid_json())
    assert result["valid"] is True
    assert result["errors"] == []


def test_valid_canonical_helloworld():
    helloworld = (FIXTURES / "HelloWorld.json").read_text()
    result = validate_json(helloworld)
    assert result["valid"] is True, result["errors"][:5]


def test_invalid_json_parse():
    result = validate_json("{broken")
    assert result["valid"] is False
    assert "parse error" in result["errors"][0].lower()


def test_invalid_json_missing_x3d():
    result = validate_json('{"Scene": {}}')
    assert result["valid"] is False
    assert any("X3D" in e for e in result["errors"])


def test_invalid_json_missing_fields():
    result = validate_json('{"X3D": {}}')
    assert result["valid"] is False
    joined = " ".join(result["errors"])
    assert "@version" in joined
    assert "@profile" in joined
    assert "Scene" in joined
    assert "encoding" in joined


def test_invalid_json_misspelled_head():
    """Misspelled `head` -- John Carlson's example. Surface check missed this; schema catches it."""
    bad = json.dumps({"X3D": {
        "encoding": "UTF-8", "@profile": "Interchange", "@version": "4.0",
        "haed": {"meta": []},
        "Scene": {"-children": [{"Shape": {"-geometry": {"Box": {}}}}]},
    }})
    result = validate_json(bad)
    assert result["valid"] is False
    assert any("haed" in e for e in result["errors"])


def test_invalid_json_misspelled_meta():
    """Misspelled `meta` inside head."""
    bad = json.dumps({"X3D": {
        "encoding": "UTF-8", "@profile": "Interchange", "@version": "4.0",
        "head": {"mteta": []},
        "Scene": {"-children": [{"Shape": {"-geometry": {"Box": {}}}}]},
    }})
    result = validate_json(bad)
    assert result["valid"] is False
    assert any("mteta" in e for e in result["errors"])


def test_invalid_json_unknown_node_in_scene():
    """Unknown node name inside Scene.-children fails schema validation."""
    bad = json.dumps({"X3D": {
        "encoding": "UTF-8", "@profile": "Interchange", "@version": "4.0",
        "Scene": {"-children": [{"FakeNode": {}}]},
    }})
    result = validate_json(bad)
    assert result["valid"] is False


def test_invalid_json_wrong_version_type():
    """@version must be a string, not an integer."""
    bad = json.dumps({"X3D": {
        "encoding": "UTF-8", "@profile": "Interchange", "@version": 4,
        "Scene": {"-children": [{"Shape": {"-geometry": {"Box": {}}}}]},
    }})
    result = validate_json(bad)
    assert result["valid"] is False
    assert any("@version" in e or "version" in e for e in result["errors"])


def test_json_error_format_includes_path():
    """Error strings carry a 'path/to/field: message' shape so the LLM can act."""
    bad = json.dumps({"X3D": {
        "encoding": "UTF-8", "@profile": "Interchange", "@version": "4.0",
        "head": {"mteta": []},
        "Scene": {"-children": [{"Shape": {"-geometry": {"Box": {}}}}]},
    }})
    result = validate_json(bad)
    assert result["valid"] is False
    assert any(":" in e for e in result["errors"])
    assert any(e.startswith("X3D/head") or "head" in e for e in result["errors"])


def _scene_with(node_xml: str, version: str | None) -> str:
    version_attr = f' version="{version}"' if version is not None else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<X3D profile="Immersive"{version_attr}>
  <Scene>
    {node_xml}
  </Scene>
</X3D>"""


def test_version_40_uses_40_schema():
    result = validate_xml(_scene_with("<Shape><Box/></Shape>", "4.0"))
    assert result["valid"] is True
    assert result["schema_version"] == "4.0"
    assert "notes" not in result


def test_version_41_uses_41_schema():
    result = validate_xml(_scene_with("<Shape><Box/></Shape>", "4.1"))
    assert result["valid"] is True
    assert result["schema_version"] == "4.1"


def test_41_only_node_rejected_under_40_with_hint():
    # EnvironmentLight exists only in the X3D 4.1 draft.
    result = validate_xml(_scene_with('<EnvironmentLight intensity="0.4"/>', "4.0"))
    assert result["valid"] is False
    assert result["schema_version"] == "4.0"
    assert any("EnvironmentLight" in e for e in result["errors"])
    assert any("added in X3D 4.1" in n for n in result["notes"])


def test_41_only_node_accepted_under_41():
    result = validate_xml(_scene_with('<EnvironmentLight intensity="0.4"/>', "4.1"))
    assert result["valid"] is True
    assert result["schema_version"] == "4.1"


def test_version_override_argument_wins():
    xml = _scene_with('<EnvironmentLight intensity="0.4"/>', "4.0")
    assert validate_xml(xml, version="4.1")["valid"] is True


def test_missing_version_defaults_to_41_with_note():
    result = validate_xml(_scene_with("<Shape><Box/></Shape>", None))
    assert result["schema_version"] == "4.1"
    assert any("No version attribute" in n for n in result["notes"])


def test_legacy_33_validated_against_40_with_note():
    result = validate_xml(_scene_with("<Shape><Box/></Shape>", "3.3"))
    assert result["valid"] is True
    assert result["schema_version"] == "4.0"
    assert any("X3D 3.3" in n for n in result["notes"])


def test_unknown_version_falls_back_with_note():
    result = validate_xml(_scene_with("<Shape><Box/></Shape>", "9.9"))
    assert result["schema_version"] == "4.1"
    assert any("Unknown version" in n for n in result["notes"])


_GEOLOD = ("<GeoLOD geoSystem='&quot;GD&quot; &quot;WE&quot;' center='37.2 -80.4 630' "
           "range='200' child1Url='&quot;a.x3d&quot;'>"
           "<Group containerField='rootNode'><Shape><Box/></Shape></Group></GeoLOD>")


def test_geolod_missing_child_error_gets_content_model_hint():
    doc = ('<X3D profile="Immersive" version="4.0"><head>'
           '<component name="Geospatial" level="1"/></head>'
           f'<Scene>{_GEOLOD}</Scene></X3D>')
    res = validate_xml(doc)
    assert res["valid"] is False
    assert any("Missing child element" in e and "GeoLOD" in e for e in res["errors"])
    hint = next(n for n in res["notes"] if n.startswith("GeoLOD at line"))
    assert "GeoOrigin" in hint and "rootUrl" in hint
    assert "geoCoords='37.2 -80.4 630'" in hint        # taken from the GeoLOD's center


def test_geolod_with_geoorigin_validates_without_hint():
    doc = ('<X3D profile="Immersive" version="4.0"><head>'
           '<component name="Geospatial" level="1"/></head><Scene>'
           + _GEOLOD.replace("</GeoLOD>",
                             "<GeoOrigin containerField='geoOrigin' geoCoords='37.2 -80.4 630'/></GeoLOD>")
           + '</Scene></X3D>')
    res = validate_xml(doc)
    assert res["valid"] is True
    assert "notes" not in res


def test_strip_xsi_recognizes_standard_namespace_only_on_root():
    from lxml import etree
    from x3d_mcp.validation.validate import _strip_xsi
    node = etree.XML('<X3D xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                     'xsi:noNamespaceSchemaLocation="scene.xsd" profile="Full"/>')
    _strip_xsi(node)
    assert dict(node.attrib) == {"profile": "Full"}


# ---- libxml2 internal error on long list values ----
# The X3D 4.1 SFColor pattern rejects in-range values written with a mantissa
# above 1, such as 7.89723e-005. When one follows about 15 colors in an MFColor
# list, libxml2 raises "Internal error in XML Schema validation" instead of
# reporting the mismatch (NIST Interpolators/ColorInterpolator/keys1000.x3d).

def _color_interpolator(colors: list[str]) -> str:
    keys = " ".join(str(i / max(len(colors) - 1, 1)) for i in range(len(colors)))
    return ('<X3D profile="Interchange" version="4.1"><Scene>'
            f'<ColorInterpolator key="{keys}" keyValue="{" ".join(colors)}"/>'
            '</Scene></X3D>')


def test_long_mfcolor_mismatch_is_reported_not_raised():
    colors = ["0.998027 0.998027 0.00197335"] * 40 + ["0.9 0.9 7.89723e-005"]
    result = validate_xml(_color_interpolator(colors))
    assert result["valid"] is False
    assert any("keyValue" in e and "7.89723e-005" in e for e in result["errors"])
    assert "pieces" in result["notes"][0]


def test_long_valid_mfcolor_takes_the_normal_path():
    colors = [f"{i / 1000:.6f} 0.5 {1 - i / 1000:.6f}" for i in range(1000)]
    result = validate_xml(_color_interpolator(colors))
    assert result["valid"] is True and result["errors"] == []


def test_piecewise_check_still_reports_other_errors():
    colors = ["0.5 0.5 0.5"] * 40 + ["0.9 0.9 7.8e-5"]
    xml = _color_interpolator(colors).replace("</Scene>", '<TimeSensor loop="maybe"/></Scene>')
    result = validate_xml(xml)
    assert result["valid"] is False
    assert "notes" in result                                   # took the piecewise path
    assert any("loop" in e for e in result["errors"])          # not an SFBool
    assert any("keyValue" in e for e in result["errors"])


def test_schema_that_cannot_run_is_a_failure(monkeypatch):
    from lxml import etree
    from x3d_mcp.validation import validate as v

    class Broken:
        error_log = []
        def validate(self, doc):
            raise etree.XMLSchemaValidateError("Internal error in XML Schema validation.")

    monkeypatch.setattr(v, "_get_schema", lambda *a, **k: Broken())
    colors = ["0.5 0.5 0.5"] * 40
    result = v.validate_xml(_color_interpolator(colors))
    assert result["valid"] is False
    assert "could not run" in result["errors"][0]


def test_retry_checks_nested_color_and_preserves_matrix_tuples():
    # Color is legal under PointSet, but cannot be probed as a child of Scene.
    # The 9-number matrices are legal and must not be split into 12-number pieces.
    matrices = "1 0 0 0 1 0 0 0 1 " * 5
    colors = "0.5 0.5 0.5 " * 40 + "0.9 0.9 7.8e-5"
    xml = (
        '<X3D profile="Full" version="4.1"><Scene>'
        f'<Shape><PointSet><Color color="{colors}"/></PointSet></Shape>'
        '<Shape><IndexedFaceSet>'
        f'<Matrix3VertexAttribute name="matrix" value="{matrices}"/>'
        '</IndexedFaceSet></Shape></Scene></X3D>'
    )
    assert validate_xml(xml.replace("7.8e-5", "0.000078"))["valid"] is True
    result = validate_xml(xml)
    assert result["valid"] is False
    assert any("color" in e and "7.8e-5" in e for e in result["errors"])
    assert not any("Matrix3VertexAttribute" in e for e in result["errors"])


def test_successful_pieces_cannot_certify_the_original_document(monkeypatch):
    from x3d_mcp.validation import validate as v

    class FailsOnWholeDocument:
        error_log = []
        calls = 0

        def validate(self, doc):
            self.calls += 1
            node = doc.find(".//ColorInterpolator")
            if node is not None and len(node.get("keyValue", "").split()) > 36:
                raise v.etree.XMLSchemaValidateError("Internal error in XML Schema validation.")
            return True

    schema = FailsOnWholeDocument()
    monkeypatch.setattr(v, "_get_schema", lambda *a, **k: schema)
    xml = _color_interpolator(["0.5 0.5 0.5"] * 40)
    result = v.validate_xml(xml)
    assert result["valid"] is False
    assert "could not run" in result["errors"][0]

    schema.calls = 0
    monkeypatch.setattr(v, "_MAX_PROBES", 2)
    result = v.validate_xml(xml)
    assert result["valid"] is False
    assert schema.calls == 4  # original, two pieces and the shortened document
    assert any("Stopped after 2 pieces" in note for note in result["notes"])
