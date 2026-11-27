"""linear_pattern / circular_pattern / mirror feature types: analytic volumes, save/load, rebuild."""

from __future__ import annotations

import math

import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel.references import edge_line, edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

W, D, T = 100.0, 60.0, 10.0
AXIS_X = {"kind": "datum_axis", "name": "x"}
AXIS_Y = {"kind": "datum_axis", "name": "y"}
AXIS_Z = {"kind": "datum_axis", "name": "z"}
RIGHT = {"kind": "datum", "name": "right"}


def _session(width=W, depth=D, thickness=T, origin=(0.0, 0.0)):
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(origin[0], origin[1], origin[0] + width, origin[1] + depth)
    sk = session.execute(
        "feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    ).data["feature_id"]
    ex = session.execute(
        "feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sk, "depth": thickness}}
    ).data["feature_id"]
    return session, session.document.parts[0], part_id, ex


def _add(session, part_id, type_name, params, name=""):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})


def _ok(result):
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _top_face_ref(part, height=T):
    face = next(
        f for f in list_faces(part.shape)
        if f.normal and f.normal[2] > 0.9 and abs(f.center[2] - height) < 1e-6
    )
    return {"kind": "face", "selector": face_reference(part.shape, face.index)}


def _drill(session, part, part_id, point=(10.0, 10.0), diameter=6.0, **extra):
    params = {"face": _top_face_ref(part), "points": [list(point)], "diameter": diameter, "end": "through_all", **extra}
    return _ok(_add(session, part_id, "hole", params))


def _boss(session, part, part_id, x0=5.0, y0=5.0, size=10.0, height=5.0):
    sketch = Sketch(SketchPlane.from_dict({"origin": [0, 0, T], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
    sketch.add_rectangle(x0, y0, x0 + size, y0 + size)
    sk = _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))
    return _ok(_add(session, part_id, "extrude", {"sketch": sk, "depth": height}))


def test_hole_pattern_4_by_3_matches_the_analytic_volume():
    session, part, part_id, _ = _session()
    hole = _drill(session, part, part_id)
    single = _vol(part)
    pid = _ok(
        _add(
            session, part_id, "linear_pattern",
            {"features": [hole], "direction": AXIS_X, "spacing": 25, "count": 4,
             "direction2": AXIS_Y, "spacing2": 20, "count2": 3},
        )
    )
    assert part.statuses[pid].state == "ok"
    assert _vol(part) == pytest.approx(W * D * T - 12 * math.pi * 9 * T, rel=1e-9)
    assert single > _vol(part)
    assert len(part.shape.Solids()) == 1
    assert part.features[-1].name == "線性複製排列1"


def test_pattern_follows_the_upstream_dimension_and_survives_save_and_load(tmp_path):
    session, part, part_id, extrude = _session()
    hole = _drill(session, part, part_id)
    _ok(_add(session, part_id, "linear_pattern", {"features": [hole], "direction": AXIS_X, "spacing": 20, "count": 4}))
    assert _vol(part) == pytest.approx(W * D * T - 4 * math.pi * 9 * T, rel=1e-9)
    # a thicker plate: the through hole and its copies still go all the way through
    session.execute("feature_edit", {"part_id": part_id, "feature_id": extrude, "params": {"depth": 14}})
    assert part.statuses[part.features[-1].id].state == "ok"
    expected = W * D * 14 - 4 * math.pi * 9 * 14
    assert _vol(part) == pytest.approx(expected, rel=1e-9)
    path = tmp_path / "p.shcad"
    save_document(session.document, path)
    loaded = load_document(path).parts[0]
    loaded.rebuild()
    assert measure_volume(loaded.shape).value == pytest.approx(expected, rel=1e-9)


def test_boss_pattern_adds_material_at_every_instance_and_skip_leaves_gaps():
    session, part, part_id, _ = _session()
    boss = _boss(session, part, part_id)
    base = _vol(part)
    first = _ok(_add(session, part_id, "linear_pattern", {"features": [boss], "direction": AXIS_X, "spacing": 30, "count": 3}))
    assert _vol(part) == pytest.approx(base + 2 * 500)
    session.execute("feature_delete", {"part_id": part_id, "feature_id": first})
    _ok(_add(session, part_id, "linear_pattern",
             {"features": [boss], "direction": AXIS_X, "spacing": 30, "count": 3, "skip": [[1]]}))
    assert _vol(part) == pytest.approx(base + 500)


def test_reverse_direction_and_plane_normal_direction():
    session, part, part_id, _ = _session()
    boss = _boss(session, part, part_id, x0=50.0)
    base = _vol(part)
    # +X copies would run off the plate end; reversed they stay on it
    reversed_id = _ok(
        _add(session, part_id, "linear_pattern",
             {"features": [boss], "direction": AXIS_X, "spacing": 20, "count": 2, "reverse": True})
    )
    assert _vol(part) == pytest.approx(base + 500)
    assert part.shape.BoundingBox().xmin == pytest.approx(0.0)
    session.execute("feature_delete", {"part_id": part_id, "feature_id": reversed_id})
    # the right plane (YZ) has the normal +X
    _ok(_add(session, part_id, "linear_pattern", {"features": [boss], "direction": RIGHT, "spacing": 20, "count": 2}))
    assert _vol(part) == pytest.approx(base + 500)


def test_direction_from_an_edge_and_from_a_reference_axis():
    session, part, part_id, _ = _session()
    hole = _drill(session, part, part_id)
    edge = next(
        e for e in list_edges(part.shape)
        if abs(e.length - W) < 1e-6 and abs(e.center[2] - T) < 1e-6 and abs(e.center[1]) < 1e-6
    )
    ref = {"kind": "edge", "selector": edge_reference(part.shape, edge.index)}
    along = edge_line(part.shape, edge.index)[1]  # an edge has no preferred sense: flip it to run into the plate
    pid = _ok(
        _add(session, part_id, "linear_pattern",
             {"features": [hole], "direction": ref, "spacing": 30, "count": 3, "reverse": along[0] < 0})
    )
    assert part.statuses[pid].state == "ok"
    assert _vol(part) == pytest.approx(W * D * T - 3 * math.pi * 9 * T, rel=1e-9)
    axis = _ok(_add(session, part_id, "ref_axis", {"mode": "edge", "edge": AXIS_Y}))
    second = _ok(
        _add(session, part_id, "linear_pattern",
             {"features": [hole], "direction": {"kind": "axis_feature", "feature": axis}, "spacing": 20, "count": 2})
    )
    assert part.statuses[second].state == "ok"


def test_patterns_of_cut_features_and_of_the_hole_wizard():
    session, part, part_id, _ = _session()
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(15, 15, 4)
    sk = _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))
    cut = _ok(_add(session, part_id, "extrude", {"sketch": sk, "mode": "cut", "end": "through_all_both"}))
    one = _vol(part)
    assert one == pytest.approx(W * D * T - math.pi * 16 * T)
    _ok(_add(session, part_id, "linear_pattern", {"features": [cut], "direction": AXIS_X, "spacing": 30, "count": 3}))
    assert _vol(part) == pytest.approx(W * D * T - 3 * math.pi * 16 * T, rel=1e-9)

    # counterbored holes from the wizard repeat with their steps
    session2, part2, pid2, _ = _session()
    params = {"face": _top_face_ref(part2), "points": [[10, 10]], "hole_type": "counterbore", "size": "M6",
              "end": "through_all"}
    hole = _ok(_add(session2, pid2, "hole", params))
    removed_each = W * D * T - _vol(part2)
    _ok(_add(session2, pid2, "linear_pattern", {"features": [hole], "direction": AXIS_Y, "spacing": 20, "count": 3}))
    assert _vol(part2) == pytest.approx(W * D * T - 3 * removed_each, rel=1e-9)


def _flange():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    part = session.document.parts[0]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(0, 0, 50)
    sk = _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))
    _ok(_add(session, part_id, "extrude", {"sketch": sk, "depth": 8}))
    hole = _ok(
        _add(session, part_id, "hole",
             {"face": _top_face_ref(part, 8.0), "points": [[35, 0]], "diameter": 8, "end": "through_all"})
    )
    return session, part, part_id, hole


def test_circular_pattern_of_a_flange_with_six_holes():
    session, part, part_id, hole = _flange()
    pid = _ok(_add(session, part_id, "circular_pattern", {"features": [hole], "axis": AXIS_Z, "count": 6}))
    assert part.statuses[pid].state == "ok"
    assert _vol(part) == pytest.approx(math.pi * 2500 * 8 - 6 * math.pi * 16 * 8, rel=1e-9)
    assert part.features[-1].name == "環狀複製排列1"


def test_circular_pattern_about_a_cylindrical_face_and_partial_angle():
    session, part, part_id, hole = _flange()
    side = next(
        f for f in list_faces(part.shape)
        if f.surface_type == "cylinder" and abs(f.center[0]) < 1e-6 and abs(f.center[1]) < 1e-6
    )
    axis = {"kind": "face", "selector": face_reference(part.shape, side.index)}
    pid = _ok(
        _add(session, part_id, "circular_pattern",
             {"features": [hole], "axis": axis, "count": 4, "angle": 90, "equal_spacing": True})
    )
    assert part.statuses[pid].state == "ok"
    assert _vol(part) == pytest.approx(math.pi * 2500 * 8 - 4 * math.pi * 16 * 8, rel=1e-9)


def test_mirror_a_boss_about_the_right_plane():
    session, part, part_id, _ = _session(origin=(-50.0, -30.0))
    boss = _boss(session, part, part_id, x0=10.0, y0=-5.0)
    base = _vol(part)
    pid = _ok(_add(session, part_id, "mirror", {"features": [boss], "plane": RIGHT}))
    assert part.statuses[pid].state == "ok"
    assert _vol(part) == pytest.approx(base + 500)
    assert part.features[-1].name == "鏡射1"
    # the copy sits at x = -20 .. -10
    cut = part.shape.intersect(
        __import__("cadquery").Workplane("XY").box(10, 10, 5, centered=False).translate((-20, -5, T)).val()
    )
    assert cut.Volume() == pytest.approx(500, rel=1e-6)


def test_mirror_bodies_merged_and_separate():
    session, part, part_id, _ = _session()  # the plate touches the right plane at x = 0
    merged = _ok(_add(session, part_id, "mirror", {"target": "bodies", "plane": RIGHT}))
    assert _vol(part) == pytest.approx(2 * W * D * T)
    assert len(part.shape.Solids()) == 1
    session.execute("feature_delete", {"part_id": part_id, "feature_id": merged})
    _ok(_add(session, part_id, "mirror", {"target": "bodies", "merge": False, "plane": RIGHT}))
    assert len(part.shape.Solids()) == 2
    assert _vol(part) == pytest.approx(2 * W * D * T)


def test_linear_pattern_of_bodies():
    session, part, part_id, _ = _session()
    _ok(_add(session, part_id, "linear_pattern",
             {"target": "bodies", "direction": AXIS_X, "spacing": 150, "count": 3, "merge": False}))
    assert len(part.shape.Solids()) == 3
    assert _vol(part) == pytest.approx(3 * W * D * T)


def test_two_features_are_repeated_together_boss_then_its_hole():
    session, part, part_id, _ = _session()
    boss = _boss(session, part, part_id, x0=5.0, y0=5.0, size=20.0, height=5.0)
    face = next(
        f for f in list_faces(part.shape)
        if f.normal and f.normal[2] > 0.9 and abs(f.center[2] - T - 5) < 1e-6
    )
    hole = _ok(
        _add(session, part_id, "hole",
             {"face": {"kind": "face", "selector": face_reference(part.shape, face.index)},
              "points": [[15, 15]], "diameter": 6, "end": "through_all"})
    )
    one = _vol(part)
    _ok(_add(session, part_id, "linear_pattern", {"features": [boss, hole], "direction": AXIS_X, "spacing": 40, "count": 2}))
    assert _vol(part) == pytest.approx(one + (400 * 5 - math.pi * 9 * (5 + T)), rel=1e-9)


@pytest.mark.parametrize(
    "params, message",
    [
        ({"features": ["nope"], "direction": AXIS_X, "spacing": 10, "count": 2}, "找不到上游特徵"),
        ({"direction": AXIS_X, "spacing": 10, "count": 2}, "features"),
        ({"features": ["@hole"], "direction": AXIS_X, "spacing": 10, "count": 1}, "至少要 2"),
        ({"features": ["@hole"], "direction": AXIS_X, "spacing": 10, "count": 3, "skip": [[0, 0]]}, "原件"),
        ({"features": ["@hole"], "direction": AXIS_X, "spacing": 10, "count": 3, "count2": 2}, "direction2"),
        ({"features": ["@hole"], "direction": AXIS_X, "spacing": -5, "count": 3}, "正數"),
        (
            {"features": ["@hole"], "direction": AXIS_X, "spacing": 10, "count": 2, "direction2": AXIS_X,
             "spacing2": 5, "count2": 2},
            "平行",
        ),
        ({"features": ["@sketch"], "direction": AXIS_X, "spacing": 10, "count": 2}, "沒有產生實體"),
    ],
)
def test_pattern_errors_are_clear(params, message):
    session, part, part_id, _ = _session()
    hole = _drill(session, part, part_id)
    substitute = {"@hole": hole, "@sketch": part.features[0].id}
    if "features" in params:
        params = {**params, "features": [substitute.get(i, i) for i in params["features"]]}
    result = _add(session, part_id, "linear_pattern", params)
    assert result.ok, result.message
    assert result.data["state"] == "error"
    assert message in result.data["message"]


def test_a_boss_copy_off_the_plate_is_reported():
    session, part, part_id, _ = _session()
    boss = _boss(session, part, part_id, x0=85.0)
    result = _add(session, part_id, "linear_pattern", {"features": [boss], "direction": AXIS_X, "spacing": 30, "count": 2})
    assert result.data["state"] == "error"
    assert "不相連" in result.data["message"]


def test_a_cut_pattern_that_misses_the_material_is_reported():
    session, part, part_id, _ = _session()
    hole = _drill(session, part, part_id)
    result = _add(session, part_id, "linear_pattern", {"features": [hole], "direction": AXIS_X, "spacing": 500, "count": 2})
    assert result.data["state"] == "error"
    assert "沒有改變實體" in result.data["message"]


def test_a_suppressed_source_feature_is_explained():
    session, part, part_id, _ = _session()
    hole = _drill(session, part, part_id)
    pid = _ok(_add(session, part_id, "linear_pattern", {"features": [hole], "direction": AXIS_X, "spacing": 20, "count": 2}))
    session.execute("feature_suppress", {"part_id": part_id, "feature_id": hole, "suppressed": True})
    assert part.statuses[pid].state == "error"
    assert "已被抑制" in part.statuses[pid].message


def test_circular_pattern_errors():
    session, part, part_id, hole = _flange()
    low = _add(session, part_id, "circular_pattern", {"features": [hole], "axis": AXIS_Z, "count": 1})
    assert low.data["state"] == "error" and "至少要 2" in low.data["message"]
    session.execute("feature_delete", {"part_id": part_id, "feature_id": low.data["feature_id"]})
    skip = _add(session, part_id, "circular_pattern", {"features": [hole], "axis": AXIS_Z, "count": 3, "skip": [3]})
    assert skip.data["state"] == "error" and "超出範圍" in skip.data["message"]


def test_pattern_feature_types_are_documented_for_the_assistant():
    from shincad.core.features import get_feature_type

    for name in ("linear_pattern", "circular_pattern", "mirror"):
        feature_type = get_feature_type(name)
        assert feature_type.description
        for key, prop in feature_type.schema["properties"].items():
            assert prop.get("description"), f"{name}.{key} has no description"


def test_feature_for_face_finds_the_feature_that_made_it():
    from shincad.core.pattern_features import feature_for_face

    session, part, part_id, extrude = _session()
    boss = _boss(session, part, part_id)
    hole = _drill(session, part, part_id, point=(60.0, 30.0))
    faces = list_faces(part.shape)
    boss_top = next(f for f in faces if f.normal and f.normal[2] > 0.9 and abs(f.center[2] - T - 5) < 1e-6)
    plate_bottom = next(f for f in faces if f.normal and f.normal[2] < -0.9)
    wall = next(f for f in faces if f.surface_type == "cylinder")
    assert feature_for_face(part, boss_top.index) == boss
    assert feature_for_face(part, plate_bottom.index) == extrude
    assert feature_for_face(part, wall.index) == hole
    assert feature_for_face(part, 999) is None
    # a form open for the hole sees the shape before it: only earlier features are candidates
    before = part.shape_before(hole)
    top = next(f for f in list_faces(before) if f.normal and f.normal[2] > 0.9 and abs(f.center[2] - T) < 1e-6)
    assert feature_for_face(part, top.index, before, hole) == extrude
