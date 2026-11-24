"""Tests for the Part rebuild engine (document.py rebuild paths)."""

from __future__ import annotations

import copy
import math
import uuid
from dataclasses import FrozenInstanceError

import cadquery
import pytest

import shincad.core  # noqa: F401  (import registers built-in feature types)
from shincad.core import features
from shincad.core.document import FeatureStatus, Part
from shincad.core.features import Feature, FeatureError, FeatureType, register_feature_type


def make_box(fid: str = "f1", dx: float = 10, dy: float = 10, dz: float = 10) -> Feature:
    return Feature(id=fid, type="box", name=f"box-{fid}", params={"dx": dx, "dy": dy, "dz": dz})


def make_cyl(
    fid: str = "c",
    radius: float = 2,
    height: float = 10,
    mode: str = "cut",
    center: dict | None = None,
) -> Feature:
    params = {"radius": radius, "height": height, "mode": mode}
    params.update(center or {})
    return Feature(id=fid, type="cylinder", name=f"cyl-{fid}", params=params)


@pytest.fixture
def register_test_type():
    """Register a temp feature type and pop it from the registry at teardown."""

    registered: list[str] = []

    def _register(build, name: str | None = None) -> str:
        feature_type = FeatureType(
            name=name or f"test_{uuid.uuid4().hex}",
            label="測試",
            schema={"type": "object", "properties": {}},
            build=build,
        )
        register_feature_type(feature_type, replace=True)
        registered.append(feature_type.name)
        return feature_type.name

    yield _register
    for name in registered:
        features._REGISTRY.pop(name, None)


def test_empty_part_rebuild():
    part = Part(id="p1", name="空")
    result = part.rebuild()
    assert part.shape is None
    assert result.shape is None
    assert result.statuses == {}
    assert result.ok
    assert result.errors == []


def test_single_box_rebuild_volume():
    part = Part(id="p1", name="單")
    part.features.append(make_box())
    result = part.rebuild()
    assert result.ok
    assert result.statuses["f1"] == FeatureStatus(state="ok")
    assert part.shape is not None
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)
    assert result.shape is part.shape


def test_box_then_cylinder_cut_volume():
    part = Part(id="p1", name="切")
    part.features.append(make_box("f1"))
    part.features.append(
        make_cyl("c", radius=2, height=10, mode="cut", center={"x": 5, "y": 5})
    )
    result = part.rebuild()
    assert result.ok
    assert math.isclose(part.shape.Volume(), 1000.0 - math.pi * 4 * 10, rel_tol=1e-6)


def test_params_drive_rebuild():
    part = Part(id="p1", name="參")
    part.params.set("width", 10)
    part.features.append(
        Feature(id="f1", type="box", name="b", params={"dx": "width", "dy": 10, "dz": 10})
    )
    part.rebuild()
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)
    part.params.set("width", 20)
    result = part.rebuild()
    assert result.ok
    assert math.isclose(part.shape.Volume(), 2000.0, rel_tol=1e-6)


def test_error_does_not_break_following_features():
    part = Part(id="p1", name="錯")
    part.features.append(
        Feature(id="f1", type="box", name="cut-no-base", params={"dx": 5, "dy": 5, "dz": 5, "mode": "cut"})
    )
    part.features.append(make_box("f2"))
    result = part.rebuild()
    assert not result.ok
    errors = result.errors
    assert [fid for fid, _ in errors] == ["f1"]
    assert "切除" in errors[0][1] or "cut" in errors[0][1]
    assert result.statuses["f2"].state == "ok"
    assert part.shape is not None
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)


def test_unknown_feature_type_reports_error():
    part = Part(id="p1", name="型")
    part.features.append(Feature(id="f1", type="no_such_type_xyz", name="谜", params={}))
    part.features.append(make_box("f2"))
    result = part.rebuild()
    assert not result.ok
    state = result.statuses["f1"]
    assert state.state == "error"
    assert state.message == "未知的特徵型別 'no_such_type_xyz'"
    assert result.statuses["f2"].state == "ok"
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)


def test_build_returning_non_shape_is_error(register_test_type):
    def none_build(ctx):
        return None

    def dict_build(ctx):
        return {"not": "a shape"}

    none_type = register_test_type(none_build)
    dict_type = register_test_type(dict_build)
    part = Part(id="p1", name="非")
    part.features.append(make_box("f1"))
    part.features.append(Feature(id="f2", type=none_type, name="無", params={}))
    part.features.append(Feature(id="f3", type=dict_type, name="字", params={}))
    part.features.append(make_cyl("k", mode="cut", center={"x": 5, "y": 5}))
    result = part.rebuild()
    assert [fid for fid, _ in result.errors] == ["f2", "f3"]
    assert result.statuses["f2"].message == "特徵未回傳有效的實體"
    assert result.statuses["f3"].message == "特徵未回傳有效的實體"
    assert result.statuses["f1"].state == "ok"
    assert result.statuses["k"].state == "ok"
    assert math.isclose(part.shape.Volume(), 1000.0 - math.pi * 4 * 10, rel_tol=1e-6)


def test_build_cannot_mutate_feature_params(register_test_type):
    build_calls: list[int] = []

    def mutating_build(ctx):
        build_calls.append(1)
        # Nested and top-level params must be deep-copied before build.
        ctx.feature.params["nested"]["k"] = 1
        ctx.feature.params["x"] = 99
        return cadquery.Workplane("XY").box(10, 10, 10).val()

    type_name = register_test_type(mutating_build)
    part = Part(id="p1", name="護")
    part.features.append(
        Feature(id="f1", type=type_name, name="改", params={"nested": {"k": 0}})
    )
    before = copy.deepcopy(part.features[0].params)
    result = part.rebuild()
    assert build_calls, "the registered test type must actually be built"
    assert result.statuses["f1"].state == "ok"
    assert part.features[0].params == before


def test_rollback_zero_builds_nothing(register_test_type):
    built_ids: list[str] = []

    def counting_build(ctx):
        built_ids.append(ctx.feature.id)
        return cadquery.Workplane("XY").box(10, 10, 10).val()

    type_name = register_test_type(counting_build)
    part = Part(id="p1", name="零")
    part.features.append(Feature(id="f1", type=type_name, name="數", params={}))
    part.rebuild()
    assert built_ids == ["f1"]  # the type is registered and actually built
    part.set_rollback(0)
    result = part.rebuild()
    assert built_ids == ["f1"]  # rebuild=0 built nothing extra
    assert result.statuses["f1"] == FeatureStatus(state="rolled_back")
    assert result.ok
    assert part.shape is None


def test_early_shape_survives_later_feature_failures(register_test_type):
    """A failed feature must not clear the shape built by earlier features."""

    def featureerror_build(ctx):
        raise FeatureError("失敗：FeatureError")

    def runtimeerror_build(ctx):
        raise RuntimeError("runtime boom")

    def none_build(ctx):
        return None

    fe_type = register_test_type(featureerror_build, name="test_fe_fail")
    re_type = register_test_type(runtimeerror_build, name="test_re_fail")
    none_type = register_test_type(none_build, name="test_none_return")
    part = Part(id="p1", name="續")
    box_vol = 1000.0
    part.features.append(make_box("f1"))  # base shape built first
    part.features.append(Feature(id="e1", type=fe_type, name="FE", params={}))
    part.features.append(Feature(id="e2", type=re_type, name="RE", params={}))
    part.features.append(
        Feature(id="e3", type="肯定沒有註冊的型別-xyz", name="UK", params={})
    )
    part.features.append(Feature(id="e4", type=none_type, name="None", params={}))
    result = part.rebuild()
    # All four failing kinds: error state, feature-specific message retained.
    for fid in ("e1", "e2", "e3", "e4"):
        assert result.statuses[fid].state == "error"
    assert "失敗：FeatureError" in result.statuses["e1"].message
    assert result.statuses["e2"].message.startswith("internal error: ")
    assert result.statuses["e3"].message == "未知的特徵型別 '肯定沒有註冊的型別-xyz'"
    assert result.statuses["e4"].message == "特徵未回傳有效的實體"
    # The early box shape survives every failure mode.
    assert part.shape is not None
    assert math.isclose(part.shape.Volume(), box_vol, rel_tol=1e-6)
    # Features after the failures are still built: the cylinder adds volume.
    cyl_vol = math.pi * 4 * 10
    part.features.append(make_cyl("last", mode="add", center={"x": 5, "y": 5, "z": 10}))
    result = part.rebuild()
    assert result.statuses["last"].state == "ok"
    assert math.isclose(part.shape.Volume(), box_vol + cyl_vol, rel_tol=1e-6)


def test_rolled_back_takes_priority_over_suppressed(register_test_type):
    """rollback bar has priority: suppressed features below the bar report
    ``rolled_back``, matching the current implementation order (bar checked
    before suppression in Part.rebuild)."""

    def counting_build(ctx):
        return cadquery.Workplane("XY").box(10, 10, 10).val()

    type_name = register_test_type(counting_build, name="test_rb_priority")
    part = Part(id="p1", name="棒抑")
    part.features.append(make_box("f1"))
    part.features.append(Feature(id="g1", type=type_name, name="抑", params={}))
    part.features[1].suppressed = True
    part.set_rollback(1)  # bar right after f1, so g1 is below the bar
    result = part.rebuild()
    assert result.statuses["f1"].state == "ok"
    assert result.statuses["g1"].state == "rolled_back"
    assert result.ok


def test_unexpected_exception_is_internal_error(register_test_type):
    def crashing_build(ctx):
        raise RuntimeError("boom")

    name = register_test_type(crashing_build)
    part = Part(id="p1", name="炸")
    part.features.append(Feature(id="f1", type=name, name="炸彈", params={}))
    part.features.append(make_box("f2"))
    result = part.rebuild()
    assert not result.ok
    state = result.statuses["f1"]
    assert state.state == "error"
    assert state.message.startswith("internal error: ")
    assert "boom" in state.message
    assert [fid for fid, _ in result.errors] == ["f1"]
    assert result.statuses["f2"].state == "ok"
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)


def test_repeated_rebuild_is_stable():
    part = Part(id="p1", name="穩")
    part.params.set("width", 10)
    part.features.append(
        Feature(id="f1", type="box", name="b", params={"dx": "width", "dy": 10, "dz": 10})
    )
    part.features.append(make_cyl("c", radius=2, height=10, mode="cut", center={"x": 5, "y": 5}))
    snapshot = part.to_dict()
    volumes = []
    for _ in range(3):
        result = part.rebuild()
        assert result.ok
        volumes.append(part.shape.Volume())
        assert part.to_dict() == snapshot
    assert all(math.isclose(v, 1000.0 - math.pi * 4 * 10, rel_tol=1e-6) for v in volumes)


def test_rebuild_result_statuses_are_isolated_copy():
    part = Part(id="p1", name="拷")
    part.features.append(make_box("f1"))
    result = part.rebuild()
    assert result.statuses is not part.statuses
    assert result.statuses == part.statuses
    result.statuses["f1"] = FeatureStatus(state="error", message="scribbled")
    assert part.statuses["f1"].state == "ok"
    with pytest.raises(FrozenInstanceError, match="cannot assign"):
        part.statuses["f1"].state = "error"  # type: ignore[misc]
    assert result.shape is part.shape


def test_suppressed_feature_state_and_shape():
    part = Part(id="p1", name="抑")
    part.features.append(make_box("f1"))
    part.features.append(
        make_cyl("c", mode="add", center={"x": 5, "y": 5, "z": 10})
    )
    part.features[1].suppressed = True
    result = part.rebuild()
    assert result.ok  # suppressed is not an error
    assert result.statuses["c"] == FeatureStatus(state="suppressed")
    assert result.statuses["f1"].state == "ok"
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)
    # Unsuppress -> the feature applies again.
    part.features[1].suppressed = False
    result = part.rebuild()
    assert result.statuses["c"].state == "ok"
    assert math.isclose(part.shape.Volume(), 1000.0 + math.pi * 4 * 10, rel_tol=1e-6)


def test_rollback_bar_states():
    part = Part(id="p1", name="棒")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c", radius=2, height=10, mode="add"))
    part.set_rollback(1)
    result = part.rebuild()
    assert result.statuses["f1"].state == "ok"
    assert result.statuses["c"].state == "rolled_back"
    assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=1e-6)
    assert part.rollback == 1


def test_set_rollback_out_of_range_and_full():
    part = Part(id="p1", name="棒")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c"))
    with pytest.raises(ValueError, match="out of range"):
        part.set_rollback(3)
    with pytest.raises(ValueError, match="out of range"):
        part.set_rollback(-1)
    part.set_rollback(2)
    assert part.rollback is None
    part.set_rollback(None)
    assert part.rollback is None


def test_insert_without_rollback_appends():
    part = Part(id="p1", name="插")
    part.features.append(make_box("f1"))
    part.insert_feature(make_cyl("c", mode="add"), None)
    assert [f.id for f in part.features] == ["f1", "c"]
    assert part.rollback is None


def test_insert_with_rollback_moves_bar():
    part = Part(id="p1", name="插棒")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c"))
    part.set_rollback(1)
    part.insert_feature(make_box("f3", dx=1, dy=1, dz=1), None)
    assert [f.id for f in part.features] == ["f1", "f3", "c"]
    assert part.rollback == 2
    # Explicit index below the bar shifts it too.
    part.insert_feature(make_box("f4", dx=1, dy=1, dz=1), 0)
    assert [f.id for f in part.features] == ["f4", "f1", "f3", "c"]
    assert part.rollback == 3
    # Explicit index above the bar leaves the bar alone.
    part.insert_feature(make_box("f5", dx=1, dy=1, dz=1), 3)
    assert part.rollback == 3
    assert [f.id for f in part.features] == ["f4", "f1", "f3", "f5", "c"]
    # New features above the bar stay active (not rolled back).
    result = part.rebuild()
    assert result.statuses["f4"].state == "ok"
    assert result.statuses["f5"].state == "rolled_back"
    assert result.statuses["c"].state == "rolled_back"


def test_insert_explicit_index_at_rollback_does_not_shift_bar():
    part = Part(id="p1", name="插")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("x", mode="add"))
    part.set_rollback(1)
    assert part.rollback == 1
    part.insert_feature(make_box("c", dx=1, dy=1, dz=1), 1)
    assert [f.id for f in part.features] == ["f1", "c", "x"]
    assert part.rollback == 1
    result = part.rebuild()
    assert result.statuses["f1"].state == "ok"
    assert result.statuses["c"].state == "rolled_back"


def test_insert_feature_rejects_non_feature_and_bad_index():
    part = Part(id="p1", name="型")
    part.features.append(make_box("f1"))
    snapshot = [f.id for f in part.features]
    with pytest.raises(TypeError, match="expects a Feature"):
        part.insert_feature("notafeature")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="index must be an integer"):
        part.insert_feature(make_box("c"), True)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="index must be an integer"):
        part.insert_feature(make_box("c"), "0")  # type: ignore[arg-type]
    with pytest.raises(IndexError, match="out of range"):
        part.insert_feature(make_box("c"), 2)
    with pytest.raises(IndexError, match="out of range"):
        part.insert_feature(make_box("c"), -1)
    with pytest.raises(TypeError, match="index must be an integer"):
        part.insert_feature(make_box("c"), -1.5)  # type: ignore[arg-type]
    assert [f.id for f in part.features] == snapshot


def test_insert_duplicate_id_raises():
    part = Part(id="p1", name="重")
    part.features.append(make_box("f1"))
    with pytest.raises(ValueError, match="duplicate feature id"):
        part.insert_feature(make_box("f1"))


def test_remove_feature_updates_rollback_and_returns():
    part = Part(id="p1", name="刪")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c", mode="add"))
    part.set_rollback(1)
    assert part.rollback == 1
    # Removing a feature before the bar decrements the bar.
    removed = part.remove_feature("f1")
    assert removed.id == "f1"
    assert [f.id for f in part.features] == ["c"]
    assert part.rollback == 0
    # Removing a feature at/after the bar leaves the bar value intact.
    part.features.append(make_box("f3", dx=1, dy=1, dz=1))
    part.remove_feature("f3")  # index 1 >= bar 0
    assert [f.id for f in part.features] == ["c"]
    assert part.rollback == 0
    with pytest.raises(KeyError, match="f1"):
        part.remove_feature("f1")


def test_remove_feature_normalizes_rollback_at_end():
    part = Part(id="p1", name="正")
    part.features.append(make_box("f1"))
    part.features.append(make_box("c", dx=1, dy=1, dz=1))
    part.set_rollback(2)
    assert part.rollback is None
    # Simulate a stale bar left directly on the part.
    part.rollback = 1
    part.remove_feature("c")
    assert part.rollback is None
    assert part.to_dict()["rollback"] is None


def test_move_feature_reorders_but_keeps_rollback():
    part = Part(id="p1", name="移")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c", mode="add"))
    part.features.append(make_box("f3", dx=1, dy=1, dz=1))
    part.set_rollback(1)
    part.move_feature("f1", 2)
    assert [f.id for f in part.features] == ["c", "f3", "f1"]
    assert part.rollback == 1
    with pytest.raises(IndexError, match="out of range"):
        part.move_feature("f1", 3)
    with pytest.raises(IndexError, match="out of range"):
        part.move_feature("f1", -1)
    with pytest.raises(KeyError, match="missing"):
        part.move_feature("missing", 0)
    # Non-integer new_index is a TypeError, not IndexError (C8); a bool is an
    # int subclass but is still rejected, matching insert_feature.
    for bad in (True, "1", 1.0):
        with pytest.raises(TypeError, match="new_index must be an integer"):
            part.move_feature("c", bad)


def test_find_and_index_of():
    part = Part(id="p1", name="查")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c"))
    found = part.find("c")
    assert found.type == "cylinder"
    assert part.index_of("f1") == 0
    assert part.index_of("c") == 1
    with pytest.raises(KeyError, match="nope"):
        part.find("nope")
    with pytest.raises(KeyError, match="nope"):
        part.index_of("nope")


def test_set_rollback_type_validation():
    part = Part(id="p1", name="型")
    part.features.append(make_box("f1"))
    with pytest.raises(ValueError, match="integer"):
        part.set_rollback(True)
    with pytest.raises(ValueError, match="integer"):
        part.set_rollback("1")  # type: ignore[arg-type]


def test_summary_of_rebuilt_part():
    part = Part(id="p1", name="摘")
    assert part.summary() is None
    part.features.append(make_box("f1"))
    part.rebuild()
    info = part.summary()
    assert info is not None
    assert math.isclose(info["volume"], 1000.0, rel_tol=1e-6)
    bb = info["bbox"]
    assert bb["min"] == [0.0, 0.0, 0.0]
    assert all(math.isclose(v, 10.0, rel_tol=1e-6) for v in bb["max"])


def test_rebuild_statuses_order_matches_features():
    part = Part(id="p1", name="序")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c", mode="add"))
    result = part.rebuild()
    assert list(result.statuses.keys()) == ["f1", "c"]


def test_registry_has_only_builtin_types_after_all_tests():
    assert set(features._REGISTRY) == {"box", "cylinder"}
