"""Tests for the sketch data model: entities, creation, mutation, serialization."""

from __future__ import annotations

import math
from typing import Any

import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.model import CONSTRAINT_SPECS, Circle, Point, Sketch
from shincad.sketch.plane import SketchPlane


def test_entities_view_is_snapshot_safe_for_iteration() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, _a, _b = sketch.add_line_xy(0.0, 0.0, 4.0, 0.0)
    l2, _c, _d = sketch.add_line_xy(9.0, 9.0, 9.5, 9.5)
    ids = list(sketch.entities)
    assert len(ids) == 6
    for eid in ids:
        if eid in sketch.entities:
            sketch.remove_entity(eid, remove_orphan_points=False)
    assert len(sketch.entities) == 0


def test_points_snapshot_independent_of_mutation() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p1 = sketch.add_point(0.0, 0.0)
    pts = sketch.points
    assert isinstance(pts, list)
    pts.append(sketch.points[0])
    assert len(sketch.points) == 1
    assert sketch.points[0].id == p1


def test_constraints_snapshot_independent_of_mutation() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, a, b = sketch.add_line_xy(0.0, 0.0, 4.0, 0.0)
    sketch.add_constraint("fixed", [a])
    snapshot = sketch.constraints
    assert isinstance(snapshot, list)
    snapshot.append(snapshot[0])
    assert len(sketch.constraints) == 1


def test_entities_view_rejects_setitem() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_point(0.0, 0.0)
    with pytest.raises(TypeError):
        sketch.entities["ptFake"] = Point("ptFake", 0.0, 0.0)  # type: ignore[index]


def test_constraint_specs_readonly() -> None:
    with pytest.raises(TypeError):
        CONSTRAINT_SPECS["_probe"] = CONSTRAINT_SPECS["fixed"]  # type: ignore[index]


def test_add_point_and_readback() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    pid = sketch.add_point(1.5, -2.0)
    point = sketch.get(pid)
    assert point.x == 1.5
    assert point.y == -2.0
    assert len(sketch.points) == 1


def test_add_point_rejects_non_finite() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="有限"):
        sketch.add_point(float("nan"), 0.0)
    with pytest.raises(SketchError, match="數字"):
        sketch.add_point(0.0, "x")  # type: ignore[arg-type]
    assert len(sketch.entities) == 0


def test_add_point_rejects_bool() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="數字"):
        sketch.add_point(True, 0.0)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "entry",
    [
        "add_point",
        "add_circle",
        "add_rectangle",
        "set_move",
        "constraint_value",
        "point_ctor",
        "circle_ctor",
        "sketch_plane_origin",
        "plane_to_3d",
        "plane_from_dict",
        "sketch_from_dict_plane",
        "sketch_from_dict_entity",
        "sketch_from_dict_constraint",
    ],
)
def test_overflow_becomes_sketch_error(entry: str) -> None:
    _overflow_call(entry)


def _overflow_call(entry: str) -> None:
    big = 10**400
    negative = -(10**400)
    string_big = float("1e400")
    assert isinstance(string_big, float)
    if entry == "add_point":
        sketch = Sketch(SketchPlane.named("top"))
        with pytest.raises(SketchError, match="有限"):
            sketch.add_point(big, 0.0)
        with pytest.raises(SketchError, match="有限"):
            sketch.add_point(0.0, negative)
        with pytest.raises(SketchError, match="數字"):
            sketch.add_point("1e400", 0.0)  # type: ignore[arg-type]
        assert len(sketch.entities) == 0
    elif entry == "add_circle":
        sketch = Sketch(SketchPlane.named("top"))
        center = sketch.add_point(0.0, 0.0)
        with pytest.raises(SketchError, match="有限"):
            sketch.add_circle(center, big)
        assert len(sketch.entities) == 1
    elif entry == "add_rectangle":
        sketch = Sketch(SketchPlane.named("top"))
        with pytest.raises(SketchError, match="有限"):
            sketch.add_rectangle(0.0, 0.0, big, 10.0)
        with pytest.raises(SketchError, match="有限"):
            sketch.add_rectangle(0.0, 0.0, 10.0, negative)
        assert len(sketch.entities) == 0
    elif entry == "set_move":
        sketch = Sketch(SketchPlane.named("top"))
        pid = sketch.add_point(0.0, 0.0)
        with pytest.raises(SketchError, match="有限"):
            sketch.move_point(pid, big, 0.0)
        assert sketch.get(pid).x == 0.0
    elif entry == "constraint_value":
        sketch = Sketch(SketchPlane.named("top"))
        p1 = sketch.add_point(0.0, 0.0)
        p2 = sketch.add_point(3.0, 0.0)
        line = sketch.add_line(p1, p2)
        with pytest.raises(SketchError, match="有限"):
            sketch.add_constraint("distance", [p2, line], value=big)
        with pytest.raises(SketchError, match="有限"):
            sketch.add_constraint("distance", [p2, line], value=float("1e400"))
        assert sketch.constraints == []
    elif entry == "point_ctor":
        with pytest.raises(SketchError, match="有限"):
            Point(id="ptX", x=10**400, y=0.0)
    elif entry == "circle_ctor":
        with pytest.raises(SketchError, match="有限"):
            Circle(id="ciX", center="ptX", radius=10**400)
    elif entry == "sketch_plane_origin":
        with pytest.raises(SketchError, match="有限"):
            SketchPlane(origin=(10**400, 0.0, 0.0))
        with pytest.raises(SketchError, match="有限"):
            SketchPlane(x_dir=(10**400, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        with pytest.raises(SketchError, match="有限"):
            SketchPlane(y_dir=(10**400, 0.0, 0.0), x_dir=(1.0, 0.0, 0.0))
    elif entry == "plane_to_3d":
        plane = SketchPlane.named("top")
        with pytest.raises(SketchError, match="有限"):
            plane.to_3d(10**400, 0.0)
        with pytest.raises(SketchError, match="有限"):
            plane.to_3d(0.0, -(10**400))
        with pytest.raises(SketchError, match="數字"):
            plane.to_3d("1e400", 0.0)  # type: ignore[arg-type]
    elif entry == "plane_from_dict":
        with pytest.raises(SketchError, match="有限"):
            SketchPlane.from_dict({"origin": [10**400, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]})
        with pytest.raises(SketchError, match="數字"):
            SketchPlane.from_dict({"origin": ["1e400", 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]})
    elif entry == "sketch_from_dict_plane":
        data = {
            "version": 1,
            "name": "s",
            "plane": {"origin": [10**400, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]},
            "entities": [],
            "constraints": [],
            "counters": {},
        }
        with pytest.raises(SketchError, match="有限"):
            Sketch.from_dict(data)
    elif entry == "sketch_from_dict_entity":
        data = {
            "version": 1,
            "name": "s",
            "plane": {"name": "top"},
            "entities": [{"kind": "point", "id": "pt1", "x": 10**400, "y": 0.0}],
            "constraints": [],
            "counters": {"pt": 1},
        }
        with pytest.raises(SketchError, match="有限"):
            Sketch.from_dict(data)
    elif entry == "sketch_from_dict_constraint":
        data = {
            "version": 1,
            "name": "s",
            "plane": {"name": "top"},
            "entities": [
                {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
                {"kind": "point", "id": "pt2", "x": 3.0, "y": 0.0},
                {"kind": "line", "id": "ln1", "p1": "pt1", "p2": "pt2", "construction": False},
            ],
            "constraints": [{"id": "cn1", "type": "distance", "refs": ["pt2", "ln1"], "value": 10**400}],
            "counters": {"pt": 2, "ln": 1, "cn": 1},
        }
        with pytest.raises(SketchError, match="有限"):
            Sketch.from_dict(data)


def test_add_line_requires_existing_point() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    pid = sketch.add_point(0.0, 0.0)
    with pytest.raises(SketchError, match="不存在"):
        sketch.add_line(pid, "ptNope")
    assert len(sketch.entities) == 1


def test_add_line_requires_point_kind() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p1 = sketch.add_point(0.0, 0.0)
    p2 = sketch.add_point(5.0, 0.0)
    line = sketch.get(sketch.add_line(p1, p2))
    with pytest.raises(SketchError, match="需要 Point"):
        sketch.add_line(p1, line.id)  # type: ignore[arg-type]


def test_add_same_point_line_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    pid = sketch.add_point(1.0, 1.0)
    with pytest.raises(SketchError, match="兩端點不可相同"):
        sketch.add_line(pid, pid)


def test_add_line_xy() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    line_id, p1, p2 = sketch.add_line_xy(-1.0, 2.0, 3.0, 4.0)
    line = sketch.get(line_id)
    assert getattr(sketch.get(p1), "x") == -1.0
    assert getattr(sketch.get(p2), "y") == 4.0
    assert line.p1 == p1
    assert line.p2 == p2


def test_add_circle_rejects_bad_radius() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="半徑必須大於 0"):
        sketch.add_circle_xy(0.0, 0.0, -1.0)
    with pytest.raises(SketchError, match="半徑必須大於 0"):
        sketch.add_circle_xy(0.0, 0.0, 0.0)
    with pytest.raises(SketchError, match="有限"):
        sketch.add_circle_xy(0.0, 0.0, float("inf"))


def test_add_circle_xy() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    circle_id, center_id = sketch.add_circle_xy(2.0, 3.0, 4.0)
    circle = sketch.get(circle_id)
    assert circle.center == center_id
    assert circle.radius == 4.0


def test_add_arc_radius_mismatch_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p1 = sketch.add_point(0.0, 0.0)
    p2 = sketch.add_point(2.0, 0.0)
    p3 = sketch.add_point(2.0, 0.1)
    center = sketch.add_point(1.0, 0.0)
    with pytest.raises(SketchError, match="半徑不一致"):
        sketch.add_arc(center, p1, p3)


def test_add_arc_start_equals_end_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p1 = sketch.add_point(0.0, 0.0)
    p2 = sketch.add_point(2.0, 0.0)
    center = sketch.add_point(1.0, 0.0)
    with pytest.raises(SketchError, match="start"):
        sketch.add_arc(center, p1, p1)


def test_add_arc_center_coincides_with_start() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p1 = sketch.add_point(1.0, 0.0)
    p2 = sketch.add_point(1.0, 1.0)
    with pytest.raises(SketchError, match="圓心與起點不可重合"):
        sketch.add_arc(p1, p1, p2)


def test_add_arc_roundtrip() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    c1 = sketch.add_point(1.0, 0.0)
    s1 = sketch.add_point(0.0, 0.0)
    e1 = sketch.add_point(2.0, 0.0)
    arc_id = sketch.add_arc(c1, s1, e1)
    arc = sketch.get(arc_id)
    assert (arc.center, arc.start, arc.end) == (c1, s1, e1)


def test_add_arc_3pt_maintains_order_for_ccw_input() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    arc_id, center_id, start_id, end_id = sketch.add_arc_3pt((0.0, 0.0), (1.0, -1.0), (2.0, 0.0))
    assert (sketch.get(start_id).x, sketch.get(start_id).y) == (0.0, 0.0)
    assert (sketch.get(end_id).x, sketch.get(end_id).y) == (2.0, 0.0)
    assert (sketch.get(center_id).x, sketch.get(center_id).y) == (1.0, 0.0)
    # mid point is not registered as an entity
    assert not any(
        e.x == 1.0 and e.y == -1.0 for e in sketch.points
    )


def test_add_arc_3pt_swaps_for_clockwise_input() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    arc_id, center_id, start_id, end_id = sketch.add_arc_3pt((0.0, 0.0), (1.0, 1.0), (2.0, 0.0))
    assert (sketch.get(start_id).x, sketch.get(start_id).y) == (2.0, 0.0)
    assert (sketch.get(end_id).x, sketch.get(end_id).y) == (0.0, 0.0)
    center = sketch.get(center_id)
    assert (center.x, center.y) == (1.0, 0.0)


def test_add_arc_3pt_same_result_either_input_order() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    ids_a = sketch.add_arc_3pt((0.0, 0.0), (1.0, 1.0), (2.0, 0.0))
    ids_b = sketch.add_arc_3pt((2.0, 0.0), (1.0, 1.0), (0.0, 0.0))
    start_a, end_a = sketch.get(ids_a[2]), sketch.get(ids_a[3])
    start_b, end_b = sketch.get(ids_b[2]), sketch.get(ids_b[3])
    assert (start_a.x, start_a.y) == (start_b.x, start_b.y)
    assert (end_a.x, end_a.y) == (end_b.x, end_b.y)


def test_add_arc_3pt_collinear_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="共線"):
        sketch.add_arc_3pt((0.0, 0.0), (5.0, 5.0), (10.0, 10.0))


def test_add_arc_3pt_coincident_points_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="重合"):
        sketch.add_arc_3pt((0.0, 0.0), (0.0, 0.0), (10.0, 0.0))


def test_add_arc_3pt_passes_through_mid() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    arc_id, center_id, start_id, end_id = sketch.add_arc_3pt((0.0, 0.0), (1.0, 1.0), (2.0, 0.0))
    center = sketch.get(center_id)
    radius = math.hypot(1.0 - center.x, 1.0 - center.y)
    # mid point should be equidistant from the computed center
    assert abs((center.x - 1.0) ** 2 + (center.y - 1.0) ** 2 - radius**2) < 1e-9
    arc = sketch.get(arc_id)
    assert _angle_in_sweep(sketch, arc, 1.0, 1.0)


def test_add_arc_3pt_diameter_mid_below() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    ids = sketch.add_arc_3pt((0.0, 0.0), (1.0, -1.0), (2.0, 0.0))
    arc = sketch.get(ids[0])
    center = sketch.get(ids[1])
    radius = math.hypot(1.0 - center.x, 1.0 - center.y)
    assert abs((center.x - 1.0) ** 2 + (center.y + 1.0) ** 2 - radius**2) < 1e-9
    assert _angle_in_sweep(sketch, arc, 1.0, -1.0)


def _angle_in_sweep(sketch: Sketch, arc, px: float, py: float) -> bool:
    c = sketch.get(arc.center)
    a_s = math.atan2(sketch.get(arc.start).y - c.y, sketch.get(arc.start).x - c.x) % (2.0 * math.pi)
    a_e = math.atan2(sketch.get(arc.end).y - c.y, sketch.get(arc.end).x - c.x) % (2.0 * math.pi)
    a_m = math.atan2(py - c.y, px - c.x) % (2.0 * math.pi)
    sweep = (a_e - a_s) % (2.0 * math.pi)
    offset = (a_m - a_s) % (2.0 * math.pi)
    return offset <= sweep


def test_add_rectangle_shared_corners_and_constraints() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    rect = sketch.add_rectangle(0.0, 0.0, 20.0, 10.0)
    assert sketch.get(rect.bottom).p1 == rect.p1
    assert sketch.get(rect.bottom).p2 == rect.p2
    assert sketch.get(rect.right).p1 == rect.p2
    assert sketch.get(rect.right).p2 == rect.p3
    assert len(sketch.constraints) == 4
    types = sorted(c.type for c in sketch.constraints)
    assert types == ["horizontal", "horizontal", "vertical", "vertical"]


def test_add_rectangle_normalized_corners() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    rect = sketch.add_rectangle(20.0, 10.0, 0.0, 0.0)
    assert (sketch.get(rect.p1).x, sketch.get(rect.p1).y) == (0.0, 0.0)
    assert (sketch.get(rect.p3).x, sketch.get(rect.p3).y) == (20.0, 10.0)


def test_add_rectangle_zero_width_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="寬與高"):
        sketch.add_rectangle(0.0, 0.0, 0.0, 10.0)
    with pytest.raises(SketchError, match="寬與高"):
        sketch.add_rectangle(0.0, 0.0, 10.0, 0.0)


def test_rectangle_construction_flag_propagates() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    rect = sketch.add_rectangle(0.0, 0.0, 10.0, 10.0, construction=True)
    assert sketch.get(rect.bottom).construction is True


def test_new_id_prefix_validation() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="prefix"):
        sketch.new_id("pt\n")
    with pytest.raises(SketchError, match="prefix"):
        sketch.new_id("pt1")
    with pytest.raises(SketchError, match="prefix"):
        sketch.new_id("")
    assert sketch.new_id("pt") == "pt1"


def test_new_id_failure_does_not_consume_counter() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.new_id("pt")
    with pytest.raises(SketchError, match="prefix"):
        sketch.new_id("bad ")
    assert sketch.new_id("pt") == "pt2"


@pytest.mark.parametrize(
    "fail_call,match",
    [
        (lambda s: s.add_point(float("nan"), 0.0), "有限"),
        (lambda s: s.add_circle("ptNope", 1.0), "不存在"),
        (lambda s: s.add_line_xy(0.0, 0.0, float("nan"), 0.0), "有限"),
        (lambda s: s.add_circle_xy(1.0, 1.0, 0.0), "半徑必須大於 0"),
    ],
)
def test_failed_creation_keeps_to_dict_unchanged(fail_call, match: str) -> None:
    sketch = Sketch(SketchPlane.named("top"))
    before = sketch.to_dict()
    with pytest.raises(SketchError, match=match):
        fail_call(sketch)
    assert sketch.to_dict() == before


def test_failed_arc_creation_keeps_to_dict_unchanged() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p1 = sketch.add_point(0.0, 0.0)
    p2 = sketch.add_point(2.0, 0.0)
    center = sketch.add_point(1.0, 0.0)
    p3 = sketch.add_point(2.0, 0.1)
    before = sketch.to_dict()
    with pytest.raises(SketchError, match="半徑不一致"):
        sketch.add_arc(center, p1, p3)
    assert sketch.to_dict() == before
    with pytest.raises(SketchError, match="兩端點"):
        sketch.add_line(p1, p1)
    assert sketch.to_dict() == before


def test_failed_composite_creation_keeps_to_dict_unchanged() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    before = sketch.to_dict()
    # 三點角度太小使圓心座標溢出成非有限值：前兩點已取號，失敗後也必須回復
    with pytest.raises(SketchError, match="有限"):
        sketch.add_arc_3pt((0.0, 0.0), (5e149, 1e150), (1e150, 0.0))
    assert sketch.to_dict() == before
    with pytest.raises(SketchError, match="寬與高"):
        sketch.add_rectangle(0.0, 0.0, 10.0, 0.0)
    assert sketch.to_dict() == before
    with pytest.raises(SketchError, match="不存在"):
        sketch.add_constraint("horizontal", ["ptNope"])
    assert sketch.to_dict() == before


def test_successful_creation_still_advances_counters() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(0.0, 0.0, 3.0, 0.0)
    sketch.add_circle_xy(5.0, 5.0, 1.0)
    assert sketch.to_dict()["counters"] == {"pt": 3, "ln": 1, "ci": 1}
    assert sketch.add_point(9.0, 9.0) == "pt4"


def test_id_not_reused_after_delete() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    first = sketch.add_point(0.0, 0.0)
    sketch.remove_entity(first)
    second = sketch.add_point(0.0, 0.0)
    third = sketch.add_point(1.0, 1.0)
    assert first not in (second, third)
    assert second != third


def test_counters_backfilled_after_load() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_point(0.0, 0.0)
    sketch.add_point(1.0, 1.0)
    data = sketch.to_dict()
    sketch2 = Sketch.from_dict(data)
    assert sketch2.add_point(1.0, 1.0) == "pt3"


@pytest.fixture()
def rectangle_sketch() -> Sketch:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0.0, 0.0, 20.0, 10.0)
    return sketch


def test_set_construction_toggle(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    line_id = sketch.lines[0].id
    sketch.set_construction(line_id, True)
    assert sketch.get(line_id).construction is True
    sketch.set_construction(line_id, False)
    assert sketch.get(line_id).construction is False


def test_set_construction_point_rejected(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    with pytest.raises(SketchError, match="不支援建構屬性"):
        sketch.set_construction(sketch.points[0].id, True)


def test_move_point(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    pid = sketch.points[0].id
    sketch.move_point(pid, 5.5, -1.0)
    point = sketch.get(pid)
    assert (point.x, point.y) == (5.5, -1.0)


def test_move_point_rejects_line(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    with pytest.raises(SketchError, match="只能移動 Point"):
        sketch.move_point(sketch.lines[0].id, 1.0, 2.0)


def test_move_point_rejects_damaging_arc(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    arc_id, center_id, start_id, end_id = sketch.add_arc_3pt((0.0, 30.0), (5.0, 35.0), (10.0, 30.0))
    with pytest.raises(SketchError, match="改用約束求解"):
        sketch.move_point(start_id, 0.0, 31.0)
    arc = sketch.get(arc_id)
    assert (sketch.get(arc.center).x, sketch.get(arc.center).y) == (5.0, 30.0)
    moved = sketch.get(arc.start)
    assert (moved.x, moved.y) == (10.0, 30.0)


def test_move_point_along_radius_allowed() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    arc_id, center_id, start_id, end_id = sketch.add_arc_3pt((0.0, 0.0), (1.0, 1.0), (2.0, 0.0))
    center = sketch.get(center_id)
    radius = math.hypot(0.0 - center.x, 0.0 - center.y)
    angle = math.pi - 0.3
    sketch.move_point(start_id, center.x + radius * math.cos(angle), center.y + radius * math.sin(angle))
    moved = sketch.get(start_id)
    assert abs(math.hypot(moved.x - center.x, moved.y - center.y) - radius) < 1e-12


def test_set_constraint_value(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    cid = sketch.add_constraint("distance", [sketch.points[0].id, sketch.points[2].id], 5.0)
    sketch.set_constraint_value(cid, 7.0)
    assert next(c for c in sketch.constraints if c.id == cid).value == 7.0


def test_set_constraint_horiz_rejected(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    cid = next(c for c in sketch.constraints if c.type == "horizontal").id
    with pytest.raises(SketchError, match="不接受 value"):
        sketch.set_constraint_value(cid, 3.0)


def test_set_constraint_value_range_then_no_change(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    cid = sketch.add_constraint("distance", [sketch.points[0].id, sketch.points[1].id], 5.0)
    with pytest.raises(SketchError, match="≥ 0"):
        sketch.set_constraint_value(cid, -1.0)
    assert next(c for c in sketch.constraints if c.id == cid).value == 5.0


def test_remove_entity_cascade_and_orphans() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    line_id, p1, p2 = sketch.add_line_xy(0.0, 0.0, 5.0, 0.0)
    removed = sketch.remove_entity(line_id)
    assert removed == [line_id, p1, p2]
    assert len(sketch.entities) == 0


def test_remove_entity_shared_point_kept() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, a, b = sketch.add_line_xy(0.0, 0.0, 5.0, 0.0)
    tip = sketch.add_point(5.0, 5.0)
    l2 = sketch.add_line(b, tip)
    removed = sketch.remove_entity(l1)
    assert removed == [l1, a]
    assert sketch.get(b) is not None
    assert sketch.get(tip) is not None
    assert set(sketch.entities) == {b, tip, l2}


def test_remove_entity_constraint_between_endpoints_keeps_points() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, a, b = sketch.add_line_xy(0.0, 0.0, 5.0, 0.0)
    cid = sketch.add_constraint("distance", [a, b], 5.0)
    removed = sketch.remove_entity(l1)
    assert removed == [l1]
    assert cid in {c.id for c in sketch.constraints}
    assert sketch.get(a) is not None
    assert sketch.get(b) is not None


def test_remove_entity_point_ref_of_removed_constraint_kept() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, a, b = sketch.add_line_xy(1.0, 1.0, 3.0, 1.0)
    e = sketch.add_point(9.0, 9.0)
    cn1 = sketch.add_constraint("fixed", [a])
    cn2 = sketch.add_constraint("distance", [e, l1], 5.0)
    removed = sketch.remove_entity(l1)
    assert removed == [l1, "cn2", b]
    assert cn1 in {c.id for c in sketch.constraints}
    assert sketch.get(a) is not None
    assert sketch.get(e) is not None


def test_remove_entity_orphan_order_deterministic_across_hash_seeds() -> None:
    import json
    import os
    import subprocess
    import sys

    lines = [
        "import json",
        "from shincad.sketch.model import Sketch",
        "from shincad.sketch.plane import SketchPlane",
        "s = Sketch(SketchPlane.named('top'))",
        "removed_targets = []",
        "for i in range(40):",
        "    y = float(i % 2)",
        "    x1 = float(i // 2 * 3)",
        "    l, p1, p2 = s.add_line_xy(x1, y, x1 + 2.0, y)",
        "    if i % 5 == 1:",
        "        removed_targets.append(l)",
        "s.add_constraint('fixed', [s.lines[0].p1])",
        "removed = [s.remove_entity(t) for t in removed_targets]",
        "flat = [ eid for chunk in removed for eid in chunk ]",
        "remaining = list(s.entities)",
        "print(json.dumps({'flat': flat, 'remaining': remaining}))",
    ]
    code = "\n".join(lines)

    sketch = Sketch(SketchPlane.named("top"))
    removed_targets = []
    for i in range(40):
        y = float(i % 2)
        x1 = float(i // 2 * 3)
        l, p1, p2 = sketch.add_line_xy(x1, y, x1 + 2.0, y)
        if i % 5 == 1:
            removed_targets.append(l)
    sketch.add_constraint("fixed", [sketch.lines[0].p1])
    removed = [sketch.remove_entity(t) for t in removed_targets]
    flat = [eid for chunk in removed for eid in chunk]
    remaining = list(sketch.entities)
    assert len(removed_targets) == 8
    assert len(flat) > 12
    assert len(remaining) > 12
    expected = {"flat": flat, "remaining": remaining}
    outputs = []
    for seed in ("1", "2", "3"):
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        outputs.append(json.loads(proc.stdout))
    assert all(out == expected for out in outputs)


def test_remove_entity_point_referenced_by_constraint_kept() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, a, b = sketch.add_line_xy(0.0, 0.0, 5.0, 0.0)
    sketch.add_constraint("fixed", [a])
    removed = sketch.remove_entity(l1)
    assert set(removed) == {l1, b}
    assert sketch.get(a) is not None


def test_remove_entity_keep_orphans(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    target = sketch.lines[0].id
    removed = sketch.remove_entity(target, remove_orphan_points=False)
    assert removed[:1] == [target]
    assert "cn1" in removed
    assert len(sketch.points) == 4


def test_remove_entity_cascades_constraints(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    assert sketch.remove_entity(sketch.lines[1].id) is not None
    assert len(sketch.constraints) == 3


def test_remove_entity_not_found(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    with pytest.raises(SketchError, match="找不到"):
        sketch.remove_entity("pt999")


def test_point_ids_of_all_kinds() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    p = sketch.add_point(1.0, 2.0)
    l_id, a, b = sketch.add_line_xy(0.0, 0.0, 4.0, 0.0)
    c_center = sketch.add_point(10.0, 0.0)
    ci = sketch.add_circle(c_center, 1.5)
    arc_id, arc_c, arc_s, arc_e = sketch.add_arc_3pt((20.0, 0.0), (21.0, 1.0), (22.0, 0.0))
    assert sketch.point_ids_of(p) == [p]
    assert sketch.point_ids_of(l_id) == [a, b]
    assert sketch.point_ids_of(ci) == [c_center]
    assert sketch.point_ids_of(arc_id) == [arc_c, arc_s, arc_e]


def test_point_ids_of_missing_id_raises() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="找不到圖元"):
        sketch.point_ids_of("pt999")


def test_constraints_of_filters_in_order() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    l1, a, b = sketch.add_line_xy(0.0, 0.0, 5.0, 0.0)
    cn1 = sketch.add_constraint("fixed", [a])
    cn2 = sketch.add_constraint("fixed", [b])
    cn3 = sketch.add_constraint("distance", [a, b], 5.0)
    other, o1, o2 = sketch.add_line_xy(9.0, 9.0, 9.5, 9.5)
    cn4 = sketch.add_constraint("fixed", [o1])
    assert [c.id for c in sketch.constraints_of(l1)] == []
    assert [c.id for c in sketch.constraints_of(a)] == [cn1, cn3]
    assert [c.id for c in sketch.constraints_of(b)] == [cn2, cn3]
    assert [c.id for c in sketch.constraints_of(other)] == []
    assert [c.id for c in sketch.constraints_of(o1)] == [cn4]


def test_constraints_of_missing_id_raises() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="找不到圖元"):
        sketch.constraints_of("ln999")


def test_remove_constraint(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    target = sketch.constraints[0].id
    sketch.remove_constraint(target)
    assert all(c.id != target for c in sketch.constraints)
    with pytest.raises(SketchError, match="找不到"):
        sketch.remove_constraint(target)


def test_entities_view_readonly(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    with pytest.raises(TypeError):
        sketch.entities["pt9"] = sketch.points[0]  # type: ignore[index]


def test_sketch_requires_sketchplane() -> None:
    with pytest.raises(SketchError, match="SketchPlane"):
        Sketch("top")  # type: ignore[arg-type]


def test_sketch_bad_name() -> None:
    with pytest.raises(SketchError, match="name"):
        Sketch(SketchPlane.named("top"), "")


def test_bounding_box_empty_and_simple() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    assert sketch.bounding_box() is None
    sketch.add_rectangle(-2.0, -3.0, 20.0, 10.0)
    assert sketch.bounding_box() == (-2.0, -3.0, 20.0, 10.0)


def test_bounding_box_circle() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(3.0, 4.0, 2.0)
    assert sketch.bounding_box() == (1.0, 2.0, 5.0, 6.0)


def test_bounding_box_arc_across_quadrants() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_arc_3pt((3.0, 4.0), (1.0, 6.0), (-1.0, 4.0))
    xmin, ymin, xmax, ymax = sketch.bounding_box()  # type: ignore[misc]
    # upper semicircle centered at (1, 4): top at y=6, no left/right quadrant extrema
    assert xmin == -1.0
    assert xmax == 3.0
    assert ymax == pytest.approx(6.0, abs=1e-9)
    assert ymin == pytest.approx(4.0, abs=1e-9)


def test_bounding_box_arc_to_south() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_arc_3pt((3.0, 4.0), (1.0, 2.0), (-1.0, 4.0))
    xmin, ymin, _, _ = sketch.bounding_box()  # type: ignore[misc]
    assert ymin == pytest.approx(2.0, abs=1e-9)


def test_bounding_box_arc_sweeping_right_quadrant() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    # quarter arc from (4,1) through (1+sqrt(2)/..., ...) using quarter circle center (1,1) r=3
    r = 3.0
    cx, cy = 1.0, 1.0
    sketch.add_arc_3pt((cx + r, cy), (cx + r * math.cos(math.pi / 4), cy + r * math.sin(math.pi / 4)), (cx, cy + r))
    xmin, ymin, xmax, ymax = sketch.bounding_box()  # type: ignore[misc]
    assert xmax == pytest.approx(cx + r, abs=1e-9)
    assert ymax == pytest.approx(cy + r, abs=1e-9)
    assert xmin == pytest.approx(cx, abs=1e-9)
    assert ymin == pytest.approx(cy, abs=1e-9)


def test_arc_extremes_quarter_arc_third_quadrant() -> None:
    from shincad.sketch.model import _arc_extremes

    got = _arc_extremes((0.0, 0.0), (-1.0, 0.0), (0.0, -1.0))
    assert got == pytest.approx((-1.0, -1.0, 0.0, 0.0), abs=1e-9)


def test_arc_extremes_each_quarter_quadrant() -> None:
    from shincad.sketch.model import _arc_extremes

    r, cx, cy = 2.0, 5.0, -3.0
    m = r * math.cos(math.pi / 4.0)
    quarter = [
        ((cx, cy), (cx + r, cy), (cx + m, cy + m), (cx, cy + r), (cx, cy, cx + r, cy + r)),
        ((cx, cy), (cx, cy + r), (cx - m, cy + m), (cx - r, cy), (cx - r, cy, cx, cy + r)),
        ((cx, cy), (cx - r, cy), (cx - m, cy - m), (cx, cy - r), (cx - r, cy - r, cx, cy)),
        ((cx, cy), (cx, cy - r), (cx + m, cy - m), (cx + r, cy), (cx, cy - r, cx + r, cy)),
    ]
    for center, start, mid, end, expected in quarter:
        got = _arc_extremes(center, start, end)
        assert got == pytest.approx(expected, abs=1e-9), (start, end)


def test_arc_extremes_multi_quadrant_and_over_180() -> None:
    from shincad.sketch.model import _arc_extremes

    # from 90° CCW through 180° to 270° (semicircle): swept tangents only 180°
    cx, cy, r = 1.0, 1.0, 4.0
    start = (cx, cy + r)
    end = (cx, cy - r)
    got = _arc_extremes((cx, cy), start, end)
    assert got == pytest.approx((cx - r, cy - r, cx, cy + r), abs=1e-9)

    # 45° CCW -> 315° (270° sweep, never reaches 0°): xmax from endpoint cos45
    start = (cx + r * math.cos(math.pi / 4.0), cy + r * math.sin(math.pi / 4.0))
    end = (cx + r * math.cos(-math.pi / 4.0), cy + r * math.sin(-math.pi / 4.0))
    got = _arc_extremes((cx, cy), start, end)
    assert got == pytest.approx((cx - r, cy - r, cx + r * math.cos(math.pi / 4.0), cy + r), abs=1e-9)

    # tiny arc fully inside one quadrant: extremes are just endpoints
    got = _arc_extremes((0.0, 0.0), (2.0, 1.0), (2.0, 1.2))
    assert got == pytest.approx((2.0, 1.0, 2.0, 1.2), abs=1e-9)


def test_arc_extremes_endpoint_on_extremum_angle() -> None:
    from shincad.sketch.model import _arc_extremes

    # sweep 0° -> 180°: both horizontal extrema via quadrants, endpoints exactly at them
    got = _arc_extremes((0.0, 0.0), (3.0, 0.0), (-3.0, 0.0))
    assert got == pytest.approx((-3.0, 0.0, 3.0, 3.0), abs=1e-12)

    # sweep just short of 270° but never reaching 270°: px at 270° not included
    got = _arc_extremes((0.0, 0.0), (1.0, 0.0), (0.0, -1.0 + 1e-9))
    assert got[1] == pytest.approx(math.sin(-math.pi / 2.0 + 2e-9), abs=1e-6)


def test_arc_extremes_random_matches_exact_formula() -> None:
    from shincad.sketch.model import _arc_extremes

    def exact_bbox(cx: float, cy: float, r: float, a0: float, sweep: float):
        xs = [cx + r * math.cos(a0), cx + r * math.cos(a0 + sweep)]
        ys = [cy + r * math.sin(a0), cy + r * math.sin(a0 + sweep)]
        for k in range(4):
            angle = k * math.pi / 2.0
            delta = (angle - a0) % (2.0 * math.pi)
            if delta <= sweep + 1e-12:
                xs.append(cx + r * math.cos(angle))
                ys.append(cy + r * math.sin(angle))
        return (min(xs), min(ys), max(xs), max(ys))

    random = __import__("random").Random(20261125)
    for _ in range(300):
        cx, cy = random.uniform(-10.0, 10.0), random.uniform(-10.0, 10.0)
        r = random.uniform(0.5, 5.0)
        a0 = random.uniform(0.0, 2.0 * math.pi)
        sweep = random.uniform(0.05, 2.0 * math.pi)
        start = (cx + r * math.cos(a0), cy + r * math.sin(a0))
        end = (cx + r * math.cos(a0 + sweep), cy + r * math.sin(a0 + sweep))
        got = _arc_extremes((cx, cy), start, end)
        expected = exact_bbox(cx, cy, r, a0, sweep)
        assert got == pytest.approx(expected, abs=1e-9), (cx, cy, r, a0, sweep)
    # compare against dense 1° sampling too, at looser tolerance
    for _ in range(60):
        cx, cy = random.uniform(-10.0, 10.0), random.uniform(-10.0, 10.0)
        r = random.uniform(0.5, 1.0)
        a0 = random.uniform(0.0, 2.0 * math.pi)
        sweep = random.uniform(0.05, 2.0 * math.pi)
        start = (cx + r * math.cos(a0), cy + r * math.sin(a0))
        end = (cx + r * math.cos(a0 + sweep), cy + r * math.sin(a0 + sweep))
        got = _arc_extremes((cx, cy), start, end)
        xs, ys = [], []
        for k in range(3601):
            ang = a0 + sweep * k / 3600.0
            xs.append(cx + r * math.cos(ang))
            ys.append(cy + r * math.sin(ang))
        sampled = (min(xs), min(ys), max(xs), max(ys))
        assert got == pytest.approx(sampled, abs=1e-3), (cx, cy, r, a0, sweep)


def test_roundtrip_equality(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    sketch.add_circle_xy(5.0, 5.0, 2.0)
    sketch.add_arc_3pt((0.0, 20.0), (5.0, 25.0), (10.0, 20.0))
    sketch.add_constraint("distance", [sketch.points[0].id, sketch.points[2].id], 20.0)
    data = sketch.to_dict()
    assert Sketch.from_dict(data).to_dict() == data


def test_roundtrip_custom_plane(rectangle_sketch: Sketch) -> None:
    sketch = Sketch(SketchPlane(origin=(1.0, 2.0, 3.0), x_dir=(0.0, 0.0, 1.0), y_dir=(0.0, -1.0, 0.0)))
    sketch.add_rectangle(0.0, 0.0, 5.0, 5.0)
    data = sketch.to_dict()
    assert Sketch.from_dict(data).to_dict() == data


def test_from_dict_requires_object() -> None:
    with pytest.raises(SketchError, match="必須是物件"):
        Sketch.from_dict([])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "mutator,match",
    [
        (lambda d: d.pop("counters"), "缺少"),
        (lambda d: d.pop("plane"), "缺少"),
        (lambda d: d.__setitem__("extra", 1), "未知鍵"),
        (lambda d: d.__setitem__("version", 2), "版本"),
        (lambda d: d.__setitem__("version", True), "版本"),
        (lambda d: d.__setitem__("name", ""), "name"),
        (lambda d: d.__setitem__("entities", "x"), "list"),
        (lambda d: d.__setitem__("constraints", "x"), "list"),
        (lambda d: d.__setitem__("counters", {"pt": -1}), "非負"),
        (lambda d: d.__setitem__("counters", {"pt": True}), "非負"),
        (lambda d: d.__setitem__("counters", {"bad\n": 1}), "前綴"),
    ],
)
def test_from_dict_top_level_errors(mutator, match: str, rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    data = sketch.to_dict()
    mutator(data)
    with pytest.raises(SketchError, match=match):
        Sketch.from_dict(data)


def _mutate_entity(snapshot: dict, index: int, key: str, value) -> dict:
    data = dict(snapshot)
    data["entities"] = [dict(e) for e in snapshot["entities"]]
    data["entities"][index][key] = value
    return data


def test_from_dict_duplicate_entity_id(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["entities"].append(dict(data["entities"][0]))
    with pytest.raises(SketchError, match="重複"):
        Sketch.from_dict(data)


def test_from_dict_unknown_entity_kind(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["entities"].append({"kind": "hyperbola", "id": "sp1"})
    with pytest.raises(SketchError, match="kind"):
        Sketch.from_dict(data)


def test_from_dict_entity_missing_key(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    broken = dict(data["entities"][0])
    del broken["x"]
    data["entities"].append(broken)
    with pytest.raises(SketchError, match="缺少"):
        Sketch.from_dict(data)


def test_from_dict_entity_unknown_key(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    broken = dict(data["entities"][0])
    broken["junk"] = 1
    data["entities"].append(broken)
    with pytest.raises(SketchError, match="未知鍵"):
        Sketch.from_dict(data)


def test_from_dict_entity_dangling_ref(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    entity_line = [e for e in data["entities"] if e["kind"] == "line"][0]
    entity_line["p1"] = "pt000"
    with pytest.raises(SketchError, match="不存在"):
        Sketch.from_dict(data)


def test_from_dict_arc_inconsistent_half_radius(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["entities"].append({"kind": "point", "id": "ptC", "x": 0.0, "y": 0.0})
    data["entities"].append({"kind": "point", "id": "ptS", "x": 1.0, "y": 0.0})
    data["entities"].append({"kind": "point", "id": "ptE", "x": 0.5, "y": 0.8})
    data["entities"].append(
        {"kind": "arc", "id": "arX", "center": "ptC", "start": "ptS", "end": "ptE", "construction": False}
    )
    with pytest.raises(SketchError, match="半徑不一致"):
        Sketch.from_dict(data)


def test_from_dict_arc_inconsistent_same_point(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["entities"].append({"kind": "point", "id": "ptX", "x": 0.5, "y": 0.5})
    data["entities"].append(
        {"kind": "arc", "id": "arX", "center": "ptX", "start": "ptX", "end": "ptX", "construction": False}
    )
    with pytest.raises(SketchError, match="start 與 end 不可是同一點"):
        Sketch.from_dict(data)


def test_from_dict_bad_constraint(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["constraints"].append({"id": "cnX", "type": "radius", "refs": ["pt1"], "value": 1.0})
    with pytest.raises(SketchError, match=r"constraints\[4\]"):
        Sketch.from_dict(data)


def test_from_dict_constraint_missing_value_key(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["constraints"].append({"id": "cnX", "type": "distance", "refs": ["pt1", "pt2"]})
    with pytest.raises(SketchError, match="缺少"):
        Sketch.from_dict(data)


def test_from_dict_counter_mismatch(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["counters"]["pt"] = 1
    sketch2 = Sketch.from_dict(data)
    # existing ids max suffix is 4, backfill wins
    assert sketch2.add_point(99.0, 99.0) == "pt5"


def test_from_dict_no_suffix_ids_use_scan(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["counters"]["pt"] = 0
    sketch2 = Sketch.from_dict(data)
    assert sketch2.add_point(99.0, 99.0) == "pt5"


def test_from_dict_missing_counters_rejected(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data.pop("counters", None)
    with pytest.raises(SketchError, match="缺少鍵：\\['counters'\\]"):
        Sketch.from_dict(data)


def test_from_dict_counters_zero_backfills_from_ids(rectangle_sketch: Sketch) -> None:
    data = rectangle_sketch.to_dict()
    data["counters"] = {}
    sketch2 = Sketch.from_dict(data)
    assert sketch2.add_point(99.0, 99.0) == "pt5"
    assert sketch2.add_line_xy(2.0, 2.0, 3.0, 3.0)[0] == "ln5"


def test_copy_deep_independence(rectangle_sketch: Sketch) -> None:
    sketch = rectangle_sketch
    clone = sketch.copy()
    sketch.move_point(sketch.points[0].id, 99.0, 99.0)
    assert sketch.get(sketch.points[0].id).x == 99.0
    clone_point = clone.get(sketch.points[0].id)
    assert (clone_point.x, clone_point.y) == (0.0, 0.0)
