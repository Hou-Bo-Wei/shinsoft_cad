"""Wave AH: document units (parse / format round trips), document properties and their commands."""

from __future__ import annotations

import math

import pytest

from shincad.core import doc_props
from shincad.core.document import Document
from shincad.core.features import get_feature_type
from shincad.core.fileio import load_document, save_document
from shincad.core.params import ParameterTable
from shincad.core.session import Session
from shincad.core.units import (
    MMGS,
    DocUnits,
    UnitError,
    format_angle,
    format_area,
    format_length,
    format_mass,
    format_volume,
    param_kind,
    parse_angle,
    parse_length,
    parse_mass,
    parse_quantity,
)

IPS = DocUnits.preset("IPS", length_decimals=3)


def test_presets_and_labels():
    assert DocUnits.preset("MMGS") == MMGS
    assert (IPS.length, IPS.angle, IPS.mass) == ("in", "deg", "lb")
    assert DocUnits.preset("CGS").length == "cm" and DocUnits.preset("MKS").mass == "kg"
    assert "英吋" in IPS.description
    with pytest.raises(UnitError):
        DocUnits.preset("XYZ")
    with pytest.raises(UnitError):
        DocUnits(length_decimals=12)


def test_changing_a_unit_makes_the_system_custom_and_back():
    custom = MMGS.with_changes(length="in")
    assert custom.system == "自訂" and custom.length == "in" and custom.mass == "g"
    assert custom.with_changes(mass="lb").system == "IPS"
    assert MMGS.with_changes(system="IPS").length == "in"


@pytest.mark.parametrize("text,expected", [("25.4", 25.4), ("1in", 25.4), ("1 in", 25.4), ('2"', 50.8), ("1/2in", 12.7), ("1 1/2in", 38.1), ("1ft", 304.8), ("3cm", 30.0), ("0.5m", 500.0), ("-2mm", -2.0), ("1e1", 10.0)])
def test_parse_length_in_mmgs(text, expected):
    assert parse_length(text, MMGS) == pytest.approx(expected)


def test_bare_numbers_are_in_the_document_unit():
    assert parse_length("25.4", IPS) == pytest.approx(645.16)
    assert parse_length("1in", IPS) == pytest.approx(25.4)
    assert parse_length("25.4mm", IPS) == pytest.approx(25.4)
    assert parse_length("2", DocUnits.preset("CGS")) == pytest.approx(20.0)
    assert parse_angle("90", IPS) == 90.0 and parse_angle("1.5707963267948966rad") == pytest.approx(90.0)
    assert parse_mass("2lb") == pytest.approx(907.18474) and parse_mass("3", IPS) == pytest.approx(3 * 453.59237)


def test_round_trip_through_every_unit_system():
    for system in ("MMGS", "CGS", "MKS", "IPS"):
        units = DocUnits.preset(system, length_decimals=6, angle_decimals=6, mass_decimals=6)
        for value in (0.0, 1.0, 25.4, 123.456, -7.5, 1000.0):
            assert parse_length(format_length(value, units), units) == pytest.approx(value, abs=1e-4 + abs(value) * 1e-6)
            assert parse_length(format_length(value, units, unit=True), units) == pytest.approx(value, abs=1e-4 + abs(value) * 1e-6)
            assert parse_mass(format_mass(value, units), units) == pytest.approx(value, abs=1e-3)
        assert parse_angle(format_angle(33.5, units), units) == pytest.approx(33.5)


def test_format_uses_decimals_and_trims():
    assert format_length(25.4, IPS) == "1"
    assert format_length(25.4, IPS, unit=True) == "1 in"
    assert format_length(10.0, MMGS) == "10"
    assert format_length(10.0, MMGS, decimals=3, trim=False) == "10.000"
    assert format_length(1 / 3, MMGS) == "0.33"
    assert format_length(-0.0001, MMGS) == "0"
    assert format_angle(90, MMGS, unit=True) == "90°"
    assert format_angle(180, MMGS.with_changes(angle="rad"), decimals=4, unit=True) == "3.1416 rad"
    assert format_mass(1000, DocUnits.preset("MKS"), unit=True) == "1 kg"
    assert format_area(645.16, IPS) == "1 in²" and format_volume(16387.064, IPS) == "1 in³"


def test_bad_text_has_chinese_messages():
    for text in ("", "abc", "1/0in", "5kg", "2 foo"):
        with pytest.raises(ValueError):
            parse_length(text, MMGS)
    with pytest.raises(UnitError, match="質量單位"):
        parse_length("5kg", MMGS)
    with pytest.raises(UnitError, match="分母"):
        parse_length("1/0in", MMGS)


def test_expressions_go_to_the_evaluator():
    params = ParameterTable({"width": 20.0})
    evaluate = lambda text: float(params.evaluate(text))  # noqa: E731
    assert parse_length("width/2", IPS, evaluate) == pytest.approx(10.0)  # parameters hold mm already
    assert parse_length("1+1", IPS, evaluate) == pytest.approx(2 * 25.4)  # pure arithmetic is in document units
    assert parse_quantity("2*3", "angle", MMGS, evaluate) == 6.0
    with pytest.raises(ValueError):
        parse_length("width/", IPS, evaluate)


def test_param_kind_from_schemas():
    extrude = get_feature_type("extrude").schema["properties"]
    assert param_kind("depth", extrude["depth"]) == "length"
    assert param_kind("angle", {"type": ["number", "string"], "description": "角度"}) == "angle"
    assert param_kind("x", {"type": "number", "description": "最小角落 X 座標"}) == "length"
    assert param_kind("count", {"type": "integer", "description": "個數"}) is None
    assert param_kind("mode", {"type": "string", "enum": ["add"], "description": "mm"}) is None
    assert param_kind("k_factor", {"type": "number", "description": "K 係數"}) is None
    revolve = get_feature_type("revolve").schema["properties"]
    assert param_kind("angle", revolve["angle"]) == "angle"


# -- document properties ----------------------------------------------------------------------


def test_properties_default_and_apply_changes():
    document = Document()
    assert doc_props.get_properties(document).is_default and document.props == {}
    updated = doc_props.apply_changes(doc_props.get_properties(document), {"units": {"system": "IPS"}, "standard": {"name": "CNS"}, "grid": {"snap": True, "spacing": 5}})
    assert updated.units.length == "in" and updated.standard.arrow_style == "closed" and updated.grid.snap and updated.grid.spacing == 5
    with pytest.raises(ValueError):
        doc_props.apply_changes(updated, {"standard": {"text_height": 0.01}})
    with pytest.raises(ValueError):
        doc_props.apply_changes(updated, {"units": {"length": "furlong"}})
    with pytest.raises(ValueError):
        doc_props.apply_changes(updated, {"grid": {"colour": "red"}})


def test_properties_commands_roundtrip_and_do_not_touch_undo(tmp_path):
    document = Document(name="p")
    session = Session(document)
    assert session.execute("part_create", {"name": "A"}).ok
    undo_depth = len(session.history())
    result = session.execute("document_properties_set", {"units": {"system": "IPS", "length_decimals": 4}, "grid": {"visible": True}})
    assert result.ok, result.message
    assert result.data["units"]["length"] == "in" and result.data["units"]["length_decimals"] == 4
    assert len(session.history()) == undo_depth  # display state: no undo entry
    got = session.execute("document_properties_get", {})
    assert got.data["units"]["system"] == "IPS" and got.data["grid"]["visible"] is True
    bad = session.execute("document_properties_set", {"units": {"length": "furlong"}})
    assert not bad.ok
    assert doc_props.get_properties(document).units.length == "in"  # untouched by the failed call
    assert not session.execute("document_properties_set", {}).ok
    path = tmp_path / "p.shcad"
    save_document(document, path)
    loaded = load_document(path)
    assert doc_props.units_of(loaded).length == "in" and doc_props.get_properties(loaded).grid.visible
    assert "props" in document.to_dict(with_view=True) and "props" not in document.to_dict()


def test_default_properties_leave_the_file_unchanged(tmp_path):
    document = Document(name="q")
    Session(document).execute("part_create", {"name": "A"})
    assert "props" not in document.to_dict(with_view=True)
    session = Session(document)
    session.execute("document_properties_set", {"units": {"system": "IPS"}})
    session.execute("document_properties_set", {"units": {"system": "MMGS"}})
    assert document.props == {}


def test_snapshots_keep_the_properties_through_undo():
    document = Document()
    session = Session(document)
    session.execute("part_create", {"name": "A"})
    session.execute("document_properties_set", {"units": {"system": "CGS"}})
    session.execute("part_create", {"name": "B"})
    assert session.undo()
    assert doc_props.units_of(document).length == "cm"


def test_damaged_properties_fall_back_to_defaults():
    document = Document.from_dict({"name": "x", "props": {"units": {"length": "furlong"}, "standard": 5, "grid": {"spacing": -1}}})
    props = doc_props.get_properties(document)
    assert props.units == MMGS and props.grid.spacing == 10.0
    assert math.isclose(props.standard.text_height, 3.5)
