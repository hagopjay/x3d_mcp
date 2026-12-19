"""ifc_ids_check: an IDS run on a small IFC built here, plus planted faults that must change the verdict."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

ifcopenshell = pytest.importorskip("ifcopenshell")
pytest.importorskip("ifctester")
import ifcopenshell.api as api  # noqa: E402

from mcp_compat import FastMCP, call_tool, tool_content  # noqa: E402
from tools import ifc_ids  # noqa: E402


def model(tmp_path, rating_missing=False) -> Path:
    f = ifcopenshell.file(schema="IFC4")
    proj = api.run("root.create_entity", f, ifc_class="IfcProject", name="P")
    api.run("unit.assign_unit", f)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="S")
    api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
    conc = api.run("material.add_material", f, name="Concrete")
    for i in range(3):
        w = api.run("root.create_entity", f, ifc_class="IfcWall", name=f"Wall {i}")
        api.run("spatial.assign_container", f, products=[w], relating_structure=site)
        api.run("material.assign_material", f, products=[w], material=conc)
        ps = api.run("pset.add_pset", f, product=w, name="Pset_WallCommon")
        props = {"IsExternal": True}
        if not (rating_missing and i == 1):
            props["FireRating"] = "2h"
        api.run("pset.edit_pset", f, pset=ps, properties=props)
    p = tmp_path / ("missing.ifc" if rating_missing else "ok.ifc")
    f.write(str(p))
    return p


def ids_xml(entity="IFCWALL") -> str:
    from ifctester import ids
    s = ids.Ids(title="walls")
    a = ids.Specification(name="Walls are fire rated", ifcVersion=["IFC4"])
    a.applicability.append(ids.Entity(name=entity))
    a.requirements.append(ids.Property(propertySet="Pset_WallCommon", baseName="FireRating", dataType="IFCLABEL"))
    b = ids.Specification(name="Walls have a material", ifcVersion=["IFC4"])
    b.applicability.append(ids.Entity(name=entity))
    b.requirements.append(ids.Material())
    s.specifications += [a, b]
    return s.to_string()


def test_model_that_meets_the_ids_passes(tmp_path):
    r = ifc_ids.check(str(model(tmp_path)), ids_xml())
    assert r["verdict"] == "pass"
    assert [(s["applicable"], s["passed"]) for s in r["specifications"]] == [(3, 3), (3, 3)]


def test_missing_property_fails_with_the_element_named(tmp_path):
    r = ifc_ids.check(str(model(tmp_path, rating_missing=True)), ids_xml())
    assert r["verdict"] == "fail"
    rated = r["specifications"][0]
    assert rated["failed"] == 1 and rated["failures"][0]["name"] == "Wall 1"
    assert rated["failures"][0]["guid"] and rated["failures"][0]["class"] == "IfcWall"
    assert r["specifications"][1]["status"] == "pass"


def test_misspelled_entity_is_vacuous_not_pass(tmp_path):
    r = ifc_ids.check(str(model(tmp_path, rating_missing=True)), ids_xml(entity="IFCWALLX"))
    assert r["verdict"] == "vacuous"
    assert {s["status"] for s in r["specifications"]} == {"vacuous"}
    assert all(s["applicable"] == 0 for s in r["specifications"])


def test_malformed_ids_is_reported_as_such(tmp_path):
    bad = ids_xml().replace("<specifications>", "<specificationz>", 1)
    r = ifc_ids.check(str(model(tmp_path)), bad)
    assert r["verdict"] == "ids-invalid" and r["error"]


def test_tool_round_trip(tmp_path):
    srv = FastMCP("t")
    ifc_ids.register(srv)
    p = tmp_path / "w.ids"
    p.write_text(ids_xml())
    out = asyncio.run(call_tool(srv, "ifc_ids_check", {"ifc_path": str(model(tmp_path, True)), "ids_path": str(p)}))
    r = json.loads(tool_content(out)[0].text)
    assert r["verdict"] == "fail" and r["specifications"][0]["failures_total"] == 1
    out = asyncio.run(call_tool(srv, "ifc_ids_check", {"ifc_path": "x.ifc"}))
    assert "exactly one" in json.loads(tool_content(out)[0].text)["error"]
