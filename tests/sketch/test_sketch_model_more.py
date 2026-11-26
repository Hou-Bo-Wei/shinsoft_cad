"""Mutation-survival and coverage-gap tests for the sketch data model.

Complements test_sketch_model.py with boundary cases for radius tolerance
checks, remove_entity ordering semantics, serialization edge cases, and
plane normalization extremes.
"""

from __future__ import annotations

import math
import time

import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.model import Circle, Sketch
from shincad.sketch.plane import SketchPlane


def _from_dict_entities(entities: list, constraints: list | None = None) -> Sketch:
    d = Sketch(SketchPlane.named("top")).to_dict()
    d["entities"] = entities
    d["constraints"] = constraints if constraints is not None else []
    d["counters"] = {}
    d["plane"] = {"name": "top"}
    return Sketch.from_dict(d)


@pytest.mark.parametrize(
    "radius, match",
    [
        (0.0, "半徑必須大於 0，收到：0.0"),
        (-1.0, "半徑必須大於 0，收到：-1.0"),
        (float("nan"), "radius 必須是有限數值，收到：nan"),
        (float("inf"), "radius 必須是有限數值，收到：inf"),
    ],
)
def test_circle_dataclass_rejects_bad_radius(radius, match: str) -> None:
    with pytest.raises(SketchError, match=match):
        Circle("cX", "ptC", radius)


def test_circle_dataclass_rejects_bool_radius() -> None:
    with pytest.raises(SketchError, match="radius 必須是數字，收到：True"):
        Circle("cX", "ptC", True)


def test_from_dict_rejects_zero_radius_circle() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "circle", "id": "c1", "center": "pt1", "radius": 0.0, "construction": False},
    ]
    with pytest.raises(SketchError, match="entities\\[1\\] 無效：圓 c1 的半徑必須大於 0"):
        _from_dict_entities(entities)


def _add_arc_with_radii(sketch: Sketch, rs: float, re: float) -> str:
    center = sketch.add_point(0.0, 0.0)
    start = sketch.add_point(rs, 0.0)
    end = sketch.add_point(0.0, re)
    return sketch.add_arc(center, start, end)


def test_add_arc_radius_within_absolute_tolerance() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    assert _add_arc_with_radii(sketch, 2.0, 2.0 + 0.99e-6) == "ar1"


def test_add_arc_radius_beyond_absolute_tolerance() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(
        SketchError,
        match="半徑不一致：center→start 2、center→end 2\\.00000101（容差 1e-06）",
    ):
        _add_arc_with_radii(sketch, 2.0, 2.0 + 1.01e-6)


def test_add_arc_radius_relative_tolerance_at_1e7() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    arc_id = _add_arc_with_radii(sketch, 1e7, 1e7 + 0.009)
    assert sketch.get(arc_id) is not None


def test_add_arc_radius_relative_tolerance_exceeded() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="半徑不一致.*容差 0\\.01"):
        _add_arc_with_radii(sketch, 1e7, 1e7 + 0.011)


def test_add_arc_3pt_all_points_coincident_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="三點定弧的點不可重合"):
        sketch.add_arc_3pt((1.0, 0.0), (1.0, 0.0), (1.0, 0.0))


def test_add_arc_3pt_near_collinear_rejected() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="三點定弧不可共線"):
        sketch.add_arc_3pt((0.0, 0.0), (1.0, 1e-12), (2.0, 0.0))


def test_add_arc_3pt_accepts_flat_arc() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    arc_id, center_id, _start_id, _end_id = sketch.add_arc_3pt((0.0, 0.0), (1.0, 0.01), (2.0, 0.0))
    center = sketch.get(center_id)
    assert (center.x, center.y) == pytest.approx((1.0, -49.995), abs=1e-9)
    radius = math.hypot(1.0 - center.x, 0.01 - center.y)
    assert radius == pytest.approx(50.005, abs=1e-9)


def _unit_arc_sketch() -> tuple:
    sketch = Sketch(SketchPlane.named("top"))
    center = sketch.add_point(0.0, 0.0)
    start = sketch.add_point(1.0, 0.0)
    end = sketch.add_point(0.0, 1.0)
    sketch.add_arc(center, start, end)
    return sketch, center, start, end


def _start_end_equal_arc_sketch() -> tuple:
    sketch = Sketch(SketchPlane.named("top"))
    center = sketch.add_point(0.0, 0.0)
    start = sketch.add_point(1.0, 0.0)
    end = sketch.add_point(1.0, 0.0)
    sketch.add_arc(center, start, end)
    return sketch, center, start, end


def test_move_point_arc_end_within_absolute_tolerance() -> None:
    sketch, _c, _s, end = _unit_arc_sketch()
    sketch.move_point(end, 0.0, 0.9999995)
    assert (sketch.get(end).x, sketch.get(end).y) == (0.0, 0.9999995)


def test_move_point_arc_end_beyond_absolute_tolerance_keeps_coords() -> None:
    sketch, _c, _s, end = _unit_arc_sketch()
    with pytest.raises(
        SketchError,
        match="移動 pt3 到 \\(0\\.0, 0\\.9999985\\) 會破壞弧 ar1 的半徑一致性（1 vs 0\\.9999985，容差 1e-06）",
    ):
        sketch.move_point(end, 0.0, 0.9999985)
    assert (sketch.get(end).x, sketch.get(end).y) == (0.0, 1.0)


def _big_arc_sketch() -> tuple:
    sketch = Sketch(SketchPlane.named("top"))
    center = sketch.add_point(0.0, 0.0)
    start = sketch.add_point(2e6, 0.0)
    end = sketch.add_point(0.0, 2e6)
    sketch.add_arc(center, start, end)
    return sketch, center, start, end


def test_move_point_arc_end_within_relative_tolerance() -> None:
    sketch, _c, _s, end = _big_arc_sketch()
    sketch.move_point(end, 0.0, 2e6 - 0.0005)
    assert sketch.get(end).y == 1999999.9995


def test_move_point_arc_end_beyond_relative_tolerance_keeps_coords() -> None:
    sketch, _c, _s, end = _big_arc_sketch()
    with pytest.raises(
        SketchError,
        match="移動 pt3 到 \\(0\\.0, 1999999\\.9975\\) 會破壞弧 ar1 的半徑一致性（2000000 vs 2000000，容差 0\\.002）",
    ):
        sketch.move_point(end, 0.0, 2e6 - 0.0025)
    assert (sketch.get(end).x, sketch.get(end).y) == (0.0, 2e6)


def test_move_point_arc_center_to_start_rejected_with_message() -> None:
    sketch, center, _s, _e = _start_end_equal_arc_sketch()
    with pytest.raises(
        SketchError,
        match="移動 pt1 到 \\(1\\.0, 0\\.0\\) 會使弧 ar1 半徑變成 0；請改用約束求解",
    ):
        sketch.move_point(center, 1.0, 0.0)


def test_move_point_arc_center_rejected_keeps_coords() -> None:
    sketch, center, _s, _e = _start_end_equal_arc_sketch()
    with pytest.raises(SketchError):
        sketch.move_point(center, 1.0, 0.0)
    assert (sketch.get(center).x, sketch.get(center).y) == (0.0, 0.0)


def _forty_lines_sketch() -> Sketch:
    sketch = Sketch(SketchPlane.named("top"))
    for i in range(40):
        y = float(i % 2)
        x1 = float(i // 2 * 3)
        sketch.add_line_xy(x1, y, x1 + 1.0, y)
    return sketch


def test_remove_entity_ln2_with_orphans_deterministic() -> None:
    sketch = _forty_lines_sketch()
    removed = sketch.remove_entity("ln2", remove_orphan_points=True)
    assert removed == ["ln2", "pt3", "pt4"]
    assert list(sketch.entities)[:6] == ["pt1", "pt2", "ln1", "pt5", "pt6", "ln3"]
    assert list(sketch.entities)[-4:] == ["ln39", "pt79", "pt80", "ln40"]


def test_remove_entity_ln11_mid_list() -> None:
    sketch = _forty_lines_sketch()
    removed = sketch.remove_entity("ln11", remove_orphan_points=True)
    assert removed == ["ln11", "pt21", "pt22"]


def test_remove_entity_cascade_cycle_shared_vertices() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(0.0, 0.0, 1.0, 0.0)
    sketch.add_line_xy(1.0, 0.0, 2.0, 1.0)
    sketch.add_line_xy(0.0, 0.0, 2.0, 1.0)
    removed = sketch.remove_entity("ln1", remove_orphan_points=True)
    assert removed == ["ln1", "pt1", "pt2"]
    assert set(sketch.entities) == {"pt3", "pt4", "ln2", "pt5", "pt6", "ln3"}


def test_remove_entity_from_dict_nonalphabetical_insertion() -> None:
    entities = [
        {"kind": "point", "id": "pt2", "x": 4.0, "y": 0.0},
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "line", "id": "ln1", "p1": "pt1", "p2": "pt2", "construction": False},
    ]
    sketch = _from_dict_entities(entities)
    assert list(sketch.entities) == ["pt2", "pt1", "ln1"]
    removed = sketch.remove_entity("ln1", remove_orphan_points=True)
    assert removed == ["ln1", "pt2", "pt1"]


def test_remove_entity_cascade_circle_and_arc_via_center() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "point", "id": "pt2", "x": 1.0, "y": 0.0},
        {"kind": "point", "id": "pt3", "x": 0.0, "y": 1.0},
        {"kind": "circle", "id": "c1", "center": "pt1", "radius": 1.0, "construction": False},
        {"kind": "arc", "id": "ar1", "center": "pt1", "start": "pt2", "end": "pt3", "construction": False},
    ]
    sketch = _from_dict_entities(entities)
    removed = sketch.remove_entity("pt1", remove_orphan_points=True)
    assert removed == ["pt1", "c1", "ar1", "pt2", "pt3"]
    assert list(sketch.entities) == []


def test_from_dict_entity_unknown_mixed_type_keys() -> None:
    entity = {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0}
    entity[1] = "x"
    entity["a"] = 2
    with pytest.raises(SketchError, match="entities\\[0\\] 有未知鍵：\\['1', 'a'\\]"):
        _from_dict_entities([entity])


def test_from_dict_entity_missing_keys_with_mixed_types() -> None:
    entity = {"kind": "point", 3: 1, 9: 2}
    with pytest.raises(SketchError, match="entities\\[0\\] 缺少鍵：\\['id', 'x', 'y'\\]"):
        _from_dict_entities([entity])


def test_from_dict_constraint_unknown_mixed_type_keys() -> None:
    entities = [{"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0}]
    constraint = {"id": "cn1", "type": "fixed", "refs": ["pt1"], "value": None}
    constraint[5] = 9
    constraint["zz"] = 1
    with pytest.raises(SketchError, match="constraints\\[0\\] 有未知鍵：\\['5', 'zz'\\]"):
        _from_dict_entities(entities, [constraint])


def test_from_dict_top_level_unknown_mixed_type_keys() -> None:
    data = Sketch(SketchPlane.named("top")).to_dict()
    data[77] = "a"
    data["xx"] = 1
    with pytest.raises(SketchError, match="草圖資料有未知鍵：\\['77', 'xx'\\]"):
        Sketch.from_dict(data)


def test_from_dict_overlong_id_suffix_rejected() -> None:
    entity = {"kind": "point", "id": "pt" + "9" * 4301, "x": 0.0, "y": 0.0}
    with pytest.raises(SketchError, match="的後綴數字過長，無法解析"):
        _from_dict_entities([entity])


def test_add_point_rejects_unrepresentable_x() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="x 必須是有限數值，收到：<int 無法顯示>"):
        sketch.add_point(10**5000, 0.0)


def test_add_point_rejects_unrepresentable_y() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError, match="y 必須是有限數值，收到：<int 無法顯示>"):
        sketch.add_point(0.0, 10**5000)


def test_add_constraint_avoids_entity_id_collision() -> None:
    entities = [{"kind": "point", "id": "cn1", "x": 0.0, "y": 0.0}]
    sketch = _from_dict_entities(entities)
    constraint_id = sketch.add_constraint("fixed", ["cn1"])
    assert constraint_id == "cn2"
    assert [c.id for c in sketch.constraints] == ["cn2"]


def test_from_dict_constraint_id_colliding_entity_id_rejected() -> None:
    entities = [{"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0}]
    constraints = [{"id": "pt1", "type": "fixed", "refs": ["pt1"], "value": None}]
    with pytest.raises(SketchError, match="constraints\\[0\\] 的 id「pt1」與圖元 id 重複"):
        _from_dict_entities(entities, constraints)


def test_from_dict_duplicate_constraint_id_rejected() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "point", "id": "pt2", "x": 1.0, "y": 0.0},
    ]
    first = {"id": "cnX", "type": "fixed", "refs": ["pt1"], "value": None}
    second = {"id": "cnX", "type": "fixed", "refs": ["pt2"], "value": None}
    with pytest.raises(SketchError, match="constraints\\[1\\] 的 id「cnX」重複"):
        _from_dict_entities(entities, [first, second])


def test_from_dict_arc_radius_mismatch_wrapped() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "point", "id": "pt2", "x": 1.0, "y": 0.0},
        {"kind": "point", "id": "pt3", "x": 0.0, "y": 1.5},
        {"kind": "arc", "id": "ar1", "center": "pt1", "start": "pt2", "end": "pt3", "construction": False},
    ]
    with pytest.raises(
        SketchError,
        match="entities\\[3\\] 無效：弧 ar1 的半徑不一致：center→start 1、center→end 1\\.5（容差 1e-06）",
    ):
        _from_dict_entities(entities)


def test_from_dict_entity_reference_non_point_rejected_for_line() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "point", "id": "pt2", "x": 1.0, "y": 0.0},
        {"kind": "line", "id": "ln1", "p1": "pt1", "p2": "pt2", "construction": False},
        {"kind": "line", "id": "ln2", "p1": "pt1", "p2": "ln1", "construction": False},
    ]
    with pytest.raises(SketchError, match="entities\\[3\\]（ln2）的參考「ln1」必須是 Point，實際是 line"):
        _from_dict_entities(entities)


def test_from_dict_entity_reference_non_point_rejected_for_circle() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "point", "id": "ln9", "x": 1.0, "y": 0.0},
        {"kind": "line", "id": "ln1", "p1": "pt1", "p2": "ln9", "construction": False},
        {"kind": "circle", "id": "c2", "center": "ln1", "radius": 1.0, "construction": False},
    ]
    with pytest.raises(SketchError, match="entities\\[3\\]（c2）的參考「ln1」必須是 Point，實際是 line"):
        _from_dict_entities(entities)


def test_from_dict_entity_reference_non_point_rejected_for_arc() -> None:
    entities = [
        {"kind": "point", "id": "pt1", "x": 0.0, "y": 0.0},
        {"kind": "point", "id": "pt2", "x": 1.0, "y": 0.0},
        {"kind": "line", "id": "ln1", "p1": "pt1", "p2": "pt2", "construction": False},
        {"kind": "arc", "id": "ar1", "center": "ln1", "start": "pt1", "end": "pt2", "construction": False},
    ]
    with pytest.raises(SketchError, match="entities\\[3\\]（ar1）的參考「ln1」必須是 Point，實際是 line"):
        _from_dict_entities(entities)


def test_from_dict_counters_backfill_and_then_new_ids() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(0.0, 0.0, 1.0, 0.0)
    sketch.add_line_xy(2.0, 0.0, 3.0, 0.0)
    data = sketch.to_dict()
    data["counters"] = {}
    sketch2 = Sketch.from_dict(data)
    assert sketch2.to_dict()["counters"] == {"pt": 4, "ln": 2}
    assert sketch2.add_line_xy(5.0, 5.0, 6.0, 6.0)[0] == "ln3"
    assert sketch2.add_point(9.0, 9.0) == "pt7"


def test_to_dict_counters_track_kinds() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(0.0, 0.0, 1.0, 0.0)
    sketch.add_line_xy(2.0, 0.0, 3.0, 0.0)
    assert sketch.to_dict()["counters"] == {"pt": 4, "ln": 2}


def test_remove_entity_ids_never_reused() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    pt1 = sketch.add_point(0.0, 0.0)
    pt2 = sketch.add_point(1.0, 0.0)
    sketch.remove_entity(pt1, remove_orphan_points=False)
    sketch.remove_entity(pt2, remove_orphan_points=False)
    pt3 = sketch.add_point(2.0, 2.0)
    line1, _a, _b = sketch.add_line_xy(0.0, 0.0, 1.0, 1.0)
    sketch.remove_entity(line1, remove_orphan_points=False)
    line2, _c, _d = sketch.add_line_xy(0.0, 0.0, 2.0, 2.0)
    assert (pt1, pt2, pt3) == ("pt1", "pt2", "pt3")
    assert (line1, line2) == ("ln1", "ln2")
    # pt3 was freshly minted despite pt1/pt2 being deleted earlier
    assert pt3 in {p.id for p in sketch.points}
    assert {p.id for p in sketch.points} == {"pt3", "pt4", "pt5", "pt6", "pt7"}
    assert {l.id for l in sketch.lines} == {"ln2"}


def test_iterating_entities_items_while_removing_lines() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_line_xy(0.0, 0.0, 4.0, 0.0)
    sketch.add_line_xy(9.0, 9.0, 9.5, 9.5)
    removed = []
    for entity_id, entity in sketch.entities.items():
        if entity.kind == "line":
            removed.extend(sketch.remove_entity(entity_id, remove_orphan_points=False))
    assert removed == ["ln1", "ln2"]
    assert list(sketch.entities) == ["pt1", "pt2", "pt3", "pt4"]


def test_add_lines_performance_3000() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    start = time.perf_counter()
    for i in range(3000):
        sketch.add_line_xy(float(i), 0.0, float(i) + 0.5, 1.0)
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0


def test_add_lines_performance_6000() -> None:
    sketch = Sketch(SketchPlane.named("top"))
    start = time.perf_counter()
    for i in range(6000):
        sketch.add_line_xy(float(i), 0.0, float(i) + 0.5, 1.0)
    elapsed = time.perf_counter() - start
    assert elapsed < 2.5


def test_plane_both_axes_huge_values_normalized() -> None:
    plane = SketchPlane(x_dir=(1e155, 0.0, 0.0), y_dir=(0.0, 1e155, 0.0))
    assert plane.x_dir == (1.0, 0.0, 0.0)
    assert plane.y_dir == (0.0, 1.0, 0.0)
    assert plane.normal == (0.0, 0.0, 1.0)


def test_plane_named_to_3d_returns_expected_point() -> None:
    plane = SketchPlane.named("top")
    assert plane.to_3d(3.0, 4.0) == (3.0, 4.0, 0.0)


def test_plane_to_3d_overflow_rejected_with_message() -> None:
    plane = SketchPlane(x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0), origin=(1.5e308, 0.0, 0.0))
    with pytest.raises(
        SketchError,
        match="to_3d 結果不是有限數值，收到 x=1e\\+308, y=0\\.0",
    ):
        plane.to_3d(1e308, 0.0)
