"""Tests for constraint validation, constraint specs and duplicate handling."""

import math

import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.model import CONSTRAINT_SPECS, Sketch
from shincad.sketch.plane import SketchPlane


@pytest.fixture()
def sketch() -> Sketch:
    s = Sketch(SketchPlane.named("top"))
    s.add_point(0.0, 0.0)   # pt1
    s.add_point(5.0, 0.0)   # pt2
    s.add_point(5.0, 5.0)   # pt3
    s.add_point(0.0, 5.0)   # pt4
    s.add_line("pt1", "pt2")  # ln1 bottom
    s.add_line("pt2", "pt3")  # ln2 right
    s.add_line("pt3", "pt4")  # ln3 top
    s.add_line("pt4", "pt1")  # ln4 left
    s.add_point(10.0, 0.0)  # pt5
    s.add_circle("pt5", 2.0)  # ci1
    s.add_point(6.0, 1.0)   # pt6 center of arc
    s.add_arc_3pt((7.0, 1.0), (6.0 + 1.0 * math.cos(math.pi / 4), 1.0 + 1.0 * math.sin(math.pi / 4)), (6.0, 2.0))  # ar1
    return s


def test_specs_labels_are_chinese() -> None:
    labels = {spec.label for spec in CONSTRAINT_SPECS.values()}
    assert all(any("\u4e00" <= ch <= "\u9fff" for ch in label) for label in labels)


def test_specs_expected_types() -> None:
    assert set(CONSTRAINT_SPECS) == {
        "edge_distance",
        "hdistance",
        "vdistance",
        "coincident",
        "point_on",
        "midpoint",
        "horizontal",
        "vertical",
        "parallel",
        "perpendicular",
        "tangent",
        "equal",
        "symmetric",
        "fixed",
        "distance",
        "angle",
        "radius",
        "diameter",
    }


def test_unknown_constraint_type(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="未知的約束型別"):
        sketch.add_constraint("glue", ["pt1", "pt2"])


def test_missing_reference(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="不存在"):
        sketch.add_constraint("coincident", ["pt1", "ptNope"])


def test_reference_may_not_be_constraint(sketch: Sketch) -> None:
    cid = sketch.add_constraint("fixed", ["pt1"])
    with pytest.raises(SketchError, match="不可指向另一個約束"):
        sketch.add_constraint("coincident", [cid, "pt2"])


@pytest.mark.parametrize(
    ("ctype", "refs"),
    [
        ("coincident", ["pt1"]),
        ("point_on", ["pt1", "pt2"]),
        ("midpoint", ["ln1", "pt1"]),
        ("horizontal", ["pt1", "pt2", "pt3"]),
        ("vertical", ["ln1", "ln2"]),
        ("parallel", ["pt1"]),
        ("perpendicular", ["pt1", "ln1"]),
        ("tangent", ["ln1"]),
        ("equal", ["pt1", "pt2"]),
        ("symmetric", ["pt1", "pt2"]),
        ("fixed", ["pt1", "pt2"]),
        ("distance", ["pt1"]),
        ("angle", ["pt1", "pt2"]),
        ("radius", ["pt1"]),
        ("diameter", ["ln1"]),
    ],
)
def test_wrong_signature_combinations(sketch: Sketch, ctype: str, refs: list[str]) -> None:
    with pytest.raises(SketchError, match="不支援這種組合"):
        sketch.add_constraint(ctype, refs)


def test_duplicate_constraint_rejected(sketch: Sketch) -> None:
    sketch.add_constraint("coincident", ["pt1", "pt2"])
    with pytest.raises(SketchError, match="重複約束"):
        sketch.add_constraint("coincident", ["pt2", "pt1"])


def test_distance_value_required_and_range(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="必須提供 value"):
        sketch.add_constraint("distance", ["pt1", "pt2"])
    with pytest.raises(SketchError, match="必須 ≥ 0.0"):
        sketch.add_constraint("distance", ["pt1", "pt2"], -1.0)
    cid = sketch.add_constraint("distance", ["pt1", "pt2"], 0.0)
    assert cid.startswith("cn")


def test_angle_value_range_exclusive(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="> 0.0"):
        sketch.add_constraint("angle", ["ln1", "ln2"], 0.0)
    with pytest.raises(SketchError, match="< 180.0"):
        sketch.add_constraint("angle", ["ln1", "ln2"], 180.0)
    with pytest.raises(SketchError, match="< 180.0"):
        sketch.add_constraint("angle", ["ln1", "ln2"], 1234.0)
    cid = sketch.add_constraint("angle", ["ln1", "ln2"], 90.0)
    assert cid.startswith("cn")


def test_radius_and_diameter_positive(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="> 0.0"):
        sketch.add_constraint("radius", ["ci1"], 0.0)
    with pytest.raises(SketchError, match="> 0.0"):
        sketch.add_constraint("diameter", ["ci1"], -3.0)
    assert sketch.add_constraint("radius", ["ci1"], 5.0).startswith("cn")
    assert sketch.add_constraint("diameter", ["ar1"], 10.0).startswith("cn")


def test_value_provided_where_not_needed(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="不需要 value"):
        sketch.add_constraint("coincident", ["pt1", "pt2"], 3.0)
    with pytest.raises(SketchError, match="不需要 value"):
        sketch.add_constraint("fixed", ["pt1"], 0.0)


def test_tangent_cannot_be_same_entity(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="不可相同"):
        sketch.add_constraint("tangent", ["ci1", "ci1"])


def test_tangent_accepts_all_pairs(sketch: Sketch) -> None:
    lines = [ln.id for ln in sketch.lines]
    circles = [ci.id for ci in sketch.circles]
    arcs = [ar.id for ar in sketch.arcs]
    assert sketch.add_constraint("tangent", [lines[0], arcs[0]]).startswith("cn")
    assert sketch.add_constraint("tangent", [lines[0], circles[0]]).startswith("cn")
    assert sketch.add_constraint("tangent", [arcs[0], lines[1]]).startswith("cn")
    # reversed order of an existing tangent pair is treated as duplicate (order-insensitive)
    assert sketch.add_constraint("tangent", [arcs[0], circles[0]]).startswith("cn")
    with pytest.raises(SketchError, match="重複約束"):
        sketch.add_constraint("tangent", [circles[0], arcs[0]])


def test_radius_and_diameter_accept_circle_and_arc(sketch: Sketch) -> None:
    for ctype in ("radius", "diameter"):
        assert sketch.add_constraint(ctype, [sketch.circles[0].id], 4.0).startswith("cn")
        assert sketch.add_constraint(ctype, [sketch.arcs[0].id], 8.0).startswith("cn")


def test_equal_accepts_line_line_and_circle_pairs(sketch: Sketch) -> None:
    lines = [ln.id for ln in sketch.lines]
    assert sketch.add_constraint("equal", [lines[0], lines[1]]).startswith("cn")
    assert sketch.add_constraint("equal", [sketch.circles[0].id, sketch.arcs[0].id]).startswith("cn")


def test_symmetric_three_refs(sketch: Sketch) -> None:
    assert sketch.add_constraint("symmetric", ["pt1", "pt4", "ln2"]).startswith("cn")
    with pytest.raises(SketchError, match="不支援"):
        sketch.add_constraint("symmetric", ["pt1", "pt4", "pt3"])


def test_horizontal_vertical_point_pair(sketch: Sketch) -> None:
    assert sketch.add_constraint("horizontal", ["pt2", "pt3"]).startswith("cn")
    assert sketch.add_constraint("vertical", ["pt1", "pt2"]).startswith("cn")
    # ln1 bottom is already horizontal via its endpoints coordinates but the model
    # accepts the line-only signature too
    assert sketch.add_constraint("horizontal", [sketch.lines[1].id]).startswith("cn")


def test_point_on_accepts_line_circle_arc(sketch: Sketch) -> None:
    assert sketch.add_constraint("point_on", ["pt3", "ln1"]).startswith("cn")
    assert sketch.add_constraint("point_on", ["pt2", sketch.circles[0].id]).startswith("cn")
    assert sketch.add_constraint("point_on", ["pt1", sketch.arcs[0].id]).startswith("cn")


def test_midpoint_point_line(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="不支援"):
        sketch.add_constraint("midpoint", ["pt3", sketch.circles[0].id])
    assert sketch.add_constraint("midpoint", ["pt3", sketch.lines[0].id]).startswith("cn")


def test_refs_not_string(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="refs"):
        sketch.add_constraint("fixed", "pt1")  # type: ignore[arg-type]


def test_refs_empty(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="至少需要一個參考"):
        sketch.add_constraint("fixed", [])


def test_constraint_refs_nonexistent_id_string_value(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="非空字串"):
        sketch.add_constraint("fixed", [""])


def test_constraint_ids_are_sequential(sketch: Sketch) -> None:
    first = sketch.add_constraint("fixed", ["pt1"])
    second = sketch.add_constraint("fixed", ["pt2"])
    assert first == "cn1"
    assert second == "cn2"


def test_set_constraint_value_unknown_id(sketch: Sketch) -> None:
    with pytest.raises(SketchError, match="找不到約束"):
        sketch.set_constraint_value("cnNope", 1.0)


def test_set_constraint_value_rejects_non_required(sketch: Sketch) -> None:
    cid = sketch.add_constraint("fixed", ["pt1"])
    with pytest.raises(SketchError, match="不接受 value"):
        sketch.set_constraint_value(cid, 1.0)


def test_set_constraint_value_updates(sketch: Sketch) -> None:
    cid = sketch.add_constraint("distance", ["pt1", "pt2"], 3.0)
    sketch.set_constraint_value(cid, 4.5)
    assert next(c for c in sketch.constraints if c.id == cid).value == 4.5


@pytest.mark.parametrize(
    ("ctype", "refs", "value"),
    [
        ("coincident", ["pt1", "pt1"], None),
        ("horizontal", ["pt1", "pt1"], None),
        ("vertical", ["pt1", "pt1"], None),
        ("parallel", ["ln1", "ln1"], None),
        ("perpendicular", ["ln1", "ln1"], None),
        ("equal", ["ln1", "ln1"], None),
        ("equal", ["ci1", "ci1"], None),
        ("symmetric", ["pt1", "pt1", "ln1"], None),
        ("distance", ["pt1", "pt1"], 5.0),
        ("angle", ["ln1", "ln1"], 90.0),
    ],
)
def test_duplicate_refs_rejected(
    sketch: Sketch, ctype: str, refs: list[str], value: float | None
) -> None:
    with pytest.raises(SketchError, match="參考不可重複"):
        if value is None:
            sketch.add_constraint(ctype, refs)
        else:
            sketch.add_constraint(ctype, refs, value)


def test_duplicate_refs_rejected_via_from_dict(sketch: Sketch) -> None:
    data = sketch.to_dict()
    data["constraints"].append({"id": "cnX", "type": "parallel", "refs": ["ln1", "ln1"], "value": None})
    with pytest.raises(SketchError, match="參考不可重複"):
        Sketch.from_dict(data)


def test_inclusive_value_max_boundary(
    sketch: Sketch, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dataclasses

    from shincad.sketch import model as model_mod

    spec = dataclasses.replace(
        CONSTRAINT_SPECS["distance"], value_max=10.0, max_exclusive=False
    )
    monkeypatch.setattr(model_mod, "CONSTRAINT_SPECS", {"distance": spec})
    assert model_mod.CONSTRAINT_SPECS["distance"].max_exclusive is False

    sketch.add_constraint("distance", ["pt1", "pt2"], value=10.0)
    cid = sketch.constraints[0].id
    sketch.set_constraint_value(cid, 0.0)
    sketch.set_constraint_value(cid, 10.0)
    with pytest.raises(SketchError, match="≤ 10"):
        sketch.set_constraint_value(cid, 10.5)

    other = Sketch(SketchPlane.named("top"))
    q1 = other.add_point(0.0, 0.0)
    q2 = other.add_point(6.0, 6.0)
    q3 = other.add_point(7.0, 0.0)
    other.add_constraint("distance", [q1, q2], value=10.0)
    with pytest.raises(SketchError, match="≤ 10"):
        other.add_constraint("distance", [q1, q3], value=10.5)

