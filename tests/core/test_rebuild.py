"""Tests for the Part rebuild engine (document.py rebuild paths)."""

from __future__ import annotations

import copy
import math
import uuid
from dataclasses import FrozenInstanceError

import cadquery
import pytest

import shincad.core  # noqa: F401  (import registers built-in feature types)
import shincad.sketch  # noqa: F401  (import registers sketch/extrude feature types)
from shincad.core import features
from shincad.core.document import FeatureStatus, Part
from shincad.core.features import BuildContext, Feature, FeatureError, FeatureType, register_feature_type
from shincad.core.params import ParameterTable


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
    # sketch/extrude are official built-ins from shincad.sketch (registered on
    # package import), so the check still guards only against leftover test types.
    wave_u = {"sheet_metal", "edge_flange", "base_flange", "sketched_bend", "miter_flange", "hem", "closed_corner"}  # sheet-metal providers (Wave U)
    assert wave_u <= set(features._REGISTRY)
    # imported bodies, multibody editing and direct face editing (Wave AB), also lazily loaded
    wave_ab = {"imported_body", "combine", "move_body", "delete_body", "move_face", "offset_face", "delete_face", "split_body"}
    assert wave_ab <= set(features._REGISTRY)
    wave_ac = {"sketch3d", "structural_member", "weld_trim", "end_cap", "gusset"}  # 3D sketch and weldments
    assert wave_ac <= set(features._REGISTRY)
    wave_ad = {  # surfaces (曲面)
        "offset_surface", "fill_surface", "extend_surface", "knit_surface", "thicken", "surface_cut",
        "delete_surface_faces", "delete_surface", "extruded_surface", "revolved_surface", "swept_surface",
        "lofted_surface", "planar_surface", "trim_surface",
    }
    assert wave_ad <= set(features._REGISTRY)
    wave_ae = {"cosmetic_thread", "thread", "replace_face"}  # threads and 取代面
    assert wave_ae <= set(features._REGISTRY)
    wave_aj = {  # sheet-metal forming / convert / unfold / fold / profile flange and the mold tools
        "forming_tool", "convert_to_sheet_metal", "unfold", "fold", "edge_flange_profile", "shrink", "parting_line",
        "shut_off", "parting_surface", "tooling_split",
    }
    assert wave_aj <= set(features._REGISTRY)
    wave_ai = {"wrap", "split_line", "scale", "flex"}  # wrap, split line, scale, flex
    assert wave_ai <= set(features._REGISTRY)
    wave_am = {"mate_reference"}  # mate references on a part (assembly SmartMates)
    assert wave_am <= set(features._REGISTRY)
    assert set(features._REGISTRY) - wave_u - wave_ab - wave_ac - wave_ad - wave_ae - wave_aj - wave_ai - wave_am == {
        "box", "cylinder", "sketch", "extrude", "revolve", "ref_plane", "ref_axis",
        "fillet", "chamfer", "hole", "shell", "draft",
        "linear_pattern", "circular_pattern", "mirror", "sweep", "loft", "cpoint", "rpoint",
        "curve_pattern", "sketch_pattern", "dome", "rib",
    }


# ---------------------------------------------------------------------------
# BuildContext.upstream / produces_geometry (Task 4-1, spec section 1)
# ---------------------------------------------------------------------------


def test_rebuild_upstream_records_only_successful_predecessors(register_test_type):
    captures: dict[str, BuildContext] = {}

    def capture_build(ctx):
        captures[ctx.feature.id] = ctx
        return cadquery.Workplane("XY").box(10, 10, 10).val()

    probe = register_test_type(capture_build)
    part = Part(id="p1", name="上")
    part.features.append(make_box("f1"))
    part.features.append(make_cyl("c1", mode="cut", center={"x": 5, "y": 5}))
    part.rebuild()
    part.features.append(Feature(id="p1x", type=probe, name="探", params={}))
    part.features.append(make_box("f3", dx=1, dy=1, dz=1))
    part.features.append(make_box("f4", dx=1, dy=1, dz=1))  # same shape after cut
    part.features[1].suppressed = True  # only f1 stays successful before probe
    result = part.rebuild()
    assert result.ok
    assert result.statuses["p1x"].state == "ok"
    ctx = captures["p1x"]
    assert set(ctx.upstream) == {"f1"}  # c1 suppressed, f3/f4 come after
    record = ctx.upstream_feature("f1")
    assert record.type == "box"
    assert record.params == {"dx": 10, "dy": 10, "dz": 10}


def test_rebuild_upstream_record_is_a_copy(register_test_type):
    captures: list[BuildContext] = []

    def mutating_probe(ctx):
        captures.append(ctx)
        record = ctx.upstream_feature("f1")
        record.params["dx"] = 999
        record.name = "改過的"
        return cadquery.Workplane("XY").box(1, 1, 1).val()

    probe = register_test_type(mutating_probe)
    part = Part(id="p1", name="副")
    part.features.append(make_box("f1"))
    part.features.append(Feature(id="p1x", type=probe, name="改", params={}))
    result = part.rebuild()
    assert result.ok
    assert result.statuses["p1x"].state == "ok"
    # The handed-out record is a copy: not the document's Feature object, and
    # the document record was never touched by the mutation.
    record = captures[0].upstream_feature("f1")
    assert record is not part.features[0]
    assert part.features[0].name == "box-f1"
    assert part.features[0].params == {"dx": 10, "dy": 10, "dz": 10}


def test_rebuild_upstream_feature_missing_id_message(register_test_type):
    def probe_build(ctx):
        ctx.upstream_feature("不存在")
        return cadquery.Workplane("XY").box(1, 1, 1).val()

    probe = register_test_type(probe_build)
    part = Part(id="p1", name="缺")
    part.features.append(Feature(id="f1", type=probe, name="查", params={}))
    result = part.rebuild()
    assert result.statuses["f1"].state == "error"
    assert "找不到上游特徵 '不存在'" in result.statuses["f1"].message


def test_upstream_feature_returns_deep_copies_each_time(register_test_type):
    captures: list[BuildContext] = []

    def mutating_probe(ctx):
        captures.append(ctx)
        record = ctx.upstream_feature("f1")
        record.params["nested"] = {"deep": [1]}
        record.params["dx"] = 999
        return cadquery.Workplane("XY").box(1, 1, 1).val()

    probe = register_test_type(mutating_probe, name="test_deep_probe")
    part = Part(id="p1", name="deepcopy")
    part.features.append(make_box("f1"))
    part.features.append(Feature(id="p1x", type=probe, name="probe", params={}))
    result = part.rebuild()
    assert result.ok
    assert result.statuses["p1x"].state == "ok"

    # the document feature record was never touched
    assert part.features[0].params["dx"] == 10
    assert "nested" not in part.features[0].params


def test_produces_geometry_false_keeps_shape_none(register_test_type):
    builds: list[BuildContext] = []

    def data_build(ctx):
        builds.append(ctx)
        return {"recorded": True}

    data_type = FeatureType(
        name="test_data",
        label="資料",
        schema={"type": "object", "properties": {}},
        build=data_build,
        produces_geometry=False,
    )
    register_feature_type(data_type, replace=True)
    try:
        part = Part(id="p1", name="紀")
        part.features.append(Feature(id="d1", type="test_data", name="紀錄", params={}))
        result = part.rebuild()
        assert result.ok
        assert result.statuses["d1"] == FeatureStatus(state="ok")
        assert part.shape is None  # no geometry type ran; nothing to build
        assert [fid for fid, _ in result.errors] == []
    finally:
        features._REGISTRY.pop("test_data", None)


def test_produces_geometry_none_return_is_still_error(register_test_type):
    none_type = register_test_type(lambda ctx: None, name="test_none_geom")
    part = Part(id="p1", name="實")
    part.features.append(Feature(id="n1", type=none_type, name="空", params={}))
    result = part.rebuild()
    assert result.statuses["n1"].state == "error"
    assert result.statuses["n1"].message == "特徵未回傳有效的實體"
    assert part.shape is None


def test_upstream_excludes_errored_and_rolled_back_features(register_test_type):
    captures: list[BuildContext] = []

    def capture_build(ctx):
        captures.append(ctx)
        return cadquery.Workplane("XY").box(1, 1, 1).val()

    def failing_build(ctx):
        raise FeatureError("刻意失敗")

    probe = register_test_type(capture_build, name="test_up_probe")
    breaker = register_test_type(failing_build, name="test_up_breaker")
    rollback_probe = register_test_type(capture_build, name="test_up_probe2")
    part = Part(id="p1", name="濾")
    part.features.append(make_box("f1"))
    part.features.append(Feature(id="bad", type=breaker, name="壞", params={}))
    part.features.append(make_box("after_bad", dx=1, dy=1, dz=1))
    part.features.append(Feature(id="probe", type=probe, name="探", params={}))
    part.features.append(make_box("tail", dx=1, dy=1, dz=1))
    part.set_rollback(4)  # "tail" is rolled back, nothing else
    result = part.rebuild()
    assert result.statuses["bad"].state == "error"
    assert result.statuses["tail"].state == "rolled_back"
    assert result.statuses["probe"].state == "ok"
    # f1 (success) and after_bad (success) are upstream; bad is not in the map
    # and upstream_feature() reports it as missing.
    assert set(captures[0].upstream) == {"f1", "after_bad"}
    with pytest.raises(FeatureError, match="找不到上游特徵 'bad'"):
        captures[0].upstream_feature("bad")


def test_build_context_legacy_call_still_works():
    """BuildContext(table, feature, shape) without upstream, as before Task 4-1."""
    table = ParameterTable()
    feature = make_box("f1")
    ctx = BuildContext(table, feature, None)
    assert ctx.shape is None
    assert ctx.upstream == {}
    with pytest.raises(FeatureError, match="找不到上游特徵"):
        ctx.upstream_feature("anything")
    old_style = BuildContext(table, feature, None, None)
    assert old_style.upstream == {}


def test_missing_upstream_message_says_why(register_test_type):
    """Rebuild explains why a referenced feature id is not available (t41b-5)."""
    captures: dict[str, BuildContext] = {}

    def probe_build(ctx):
        captures[ctx.feature.id] = ctx
        return cadquery.Workplane("XY").box(1, 1, 1).val()

    def failing_build(ctx):
        raise FeatureError("刻意失敗")

    probe = register_test_type(probe_build, name="test_why_probe")
    breaker = register_test_type(failing_build, name="test_why_breaker")
    part = Part(id="p1", name="why")
    part.features.append(make_box("f1"))
    part.features.append(Feature(id="bad", type=breaker, name="壞", params={}))
    part.features.append(make_box("after_bad", dx=1, dy=1, dz=1))
    part.features[2].suppressed = True
    part.features.append(Feature(id="probe_pre_bad", type=probe, name="探A", params={}))
    part.features.append(make_box("tail", dx=1, dy=1, dz=1))
    part.set_rollback(4)  # "tail" (index 5) is behind the rollback bar
    result = part.rebuild()
    assert result.statuses["probe_pre_bad"].state == "ok"
    assert result.statuses["tail"].state == "rolled_back"
    ctx = captures["probe_pre_bad"]

    # nonexistent id (fallback message: id not in the feature list)
    with pytest.raises(FeatureError, match="不存在、不是先前的特徵"):
        ctx.upstream_feature("Ghost")
    # a feature behind the rollback bar (tail index 5, rollback 4)
    with pytest.raises(FeatureError, match="在回溯棒之後"):
        ctx.upstream_feature("tail")
    # suppressed features are skipped too
    with pytest.raises(FeatureError, match="已被抑制"):
        ctx.upstream_feature("after_bad")
    # a feature that failed to build
    with pytest.raises(FeatureError, match="本身建構失敗"):
        ctx.upstream_feature("bad")

    # a future feature, after the current one, with no rollback bar involved
    future = Part(id="p2", name="future")
    future.features.append(Feature(id="f1", type=probe, name="探B", params={}))
    future.features.append(make_box("later", dx=1, dy=1, dz=1))
    future.rebuild()
    fut_ctx = captures["f1"]
    with pytest.raises(FeatureError, match="排在本特徵之後"):
        fut_ctx.upstream_feature("later")


def _rectangle_sketch_dict() -> dict:
    from shincad.sketch.model import Sketch, SketchPlane

    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 4, 4)
    return sketch.to_dict()


def _sketch_feature(fid: str, sketch_dict: dict | None = None) -> Feature:
    return Feature(
        id=fid,
        type="sketch",
        name=f"sk-{fid}",
        params={"sketch": sketch_dict or _rectangle_sketch_dict()},
    )


def _extrude_feature(fid: str, sketch_id: str, depth: float = 3.0) -> Feature:
    return Feature(
        id=fid,
        type="extrude",
        name=f"ex-{fid}",
        params={"sketch": sketch_id, "depth": depth},
    )


def test_extrude_missing_sketch_message_says_why():
    """The real extrude feature reports why its sketch is unavailable (t41c)."""
    from shincad.core.features import get_feature_type

    break_cause: list[str] = ["二次"]

    def break_sketch(ctx) -> None:
        # the sketch feature builds fine by itself; we break it to force errors
        raise FeatureError(f"刻意失敗：{break_cause[0]}")

    extrude_ft = get_feature_type("extrude")
    sketch_ft = get_feature_type("sketch")

    # 1) sketch suppressed -> 已被抑制
    part = Part(id="p1", name="壓")
    part.features.append(_sketch_feature("sk1"))
    part.features.append(_extrude_feature("ex1", "sk1"))
    part.features[0].suppressed = True
    result = part.rebuild()
    assert result.statuses["ex1"].state == "error"
    assert "已被抑制" in result.statuses["ex1"].message
    assert part.shape is None
    part.features[0].suppressed = False

    # sketch failed first so later cases share this part
    sketch_broken = FeatureType(
        name="sketch",
        label=sketch_ft.label,
        schema=sketch_ft.schema,
        build=break_sketch,
        produces_geometry=False,
    )
    register_feature_type(sketch_broken, replace=True)
    try:
        # 2) sketch build failed -> 本身建構失敗（…），detail reaches the message
        result = part.rebuild()
        assert result.statuses["sk1"].state == "error"
        assert result.statuses["ex1"].state == "error"
        assert "刻意失敗：二次" in result.statuses["ex1"].message
        exp = result.statuses["ex1"].message
        assert "本身建構失敗" in exp
    finally:
        register_feature_type(sketch_ft, replace=True)

    # 3) sketch behind the rollback bar -> 在回溯棒之後
    #    (the extrude stays active only when it comes before the sketch)
    bar = Part(id="p2", name="棒")
    bar.features.append(_extrude_feature("ex2", "sk2"))
    bar.features.append(_sketch_feature("sk2"))
    bar.set_rollback(1)
    result = bar.rebuild()
    assert result.statuses["sk2"].state == "rolled_back"
    assert result.statuses["ex2"].state == "error"
    assert "在回溯棒之後" in result.statuses["ex2"].message

    # 4) sketch after the extrude -> 排在本特徵之後
    reordered = Part(id="p3", name="序")
    reordered.features.append(_extrude_feature("ex3", "sk3"))
    reordered.features.append(_sketch_feature("sk3"))
    result = reordered.rebuild()
    assert result.statuses["ex3"].state == "error"
    assert "排在本特徵之後" in result.statuses["ex3"].message

    # 5) sketch id does not exist -> fallback
    ghost = Part(id="p4", name="無")
    ghost.features.append(_extrude_feature("ex4", "ghost_sk"))
    result = ghost.rebuild()
    assert result.statuses["ex4"].state == "error"
    assert "不存在、不是先前的特徵" in result.statuses["ex4"].message

    # sanity: with everything fine the extrude builds off the sketch
    ok_part = Part(id="p5", name="好")
    ok_part.features.append(_sketch_feature("sk5"))
    ok_part.features.append(_extrude_feature("ex5", "sk5"))
    result = ok_part.rebuild()
    assert result.ok
    assert result.statuses["ex5"].state == "ok"
    assert ok_part.shape is not None
    assert math.isclose(ok_part.shape.Volume(), 4 * 4 * 3.0, rel_tol=1e-6)


# ---------------------------------------------------------------------------
# upstream records are isolated between features
# ---------------------------------------------------------------------------


def _unit_solid() -> cadquery.Shape:
    return cadquery.Workplane("XY").box(1, 1, 1).val()


def _nested_probe(fid: str, type_name: str) -> Feature:
    return Feature(id=fid, type=type_name, name=fid, params={})


@pytest.mark.parametrize(
    "tamper",
    [
        lambda ctx: ctx.upstream_feature("f1").params.update(dx=999),
        lambda ctx: ctx.upstream["f1"].params.update(dx=999),
        lambda ctx: ctx.upstream.get("f1").params.update(dx=999),
        lambda ctx: [record.params.update(dx=999) for record in ctx.upstream.values()],
        lambda ctx: [record.params.update(dx=999) for _, record in ctx.upstream.items()],
        lambda ctx: dict(ctx.upstream)["f1"].params.update(dx=999),
    ],
    ids=["upstream_feature", "getitem", "get", "values", "items", "dict-copy"],
)
def test_upstream_changes_are_invisible_to_everyone_else(register_test_type, tamper):
    seen: list[tuple] = []

    def tampering_build(ctx):
        tamper(ctx)
        seen.append(("same", ctx.upstream_feature("f1").params["dx"], ctx.upstream["f1"].params["dx"]))
        return _unit_solid()

    def reading_build(ctx):
        seen.append(("later", ctx.upstream_feature("f1").params["dx"], ctx.upstream["f1"].params["dx"]))
        return _unit_solid()

    part = Part(id="p1", name="隔")
    part.features.append(make_box("f1"))
    part.features.append(_nested_probe("t", register_test_type(tampering_build)))
    part.features.append(_nested_probe("r", register_test_type(reading_build)))
    result = part.rebuild()
    assert result.ok, result.errors
    assert seen == [("same", 10, 10), ("later", 10, 10)]
    assert part.features[0].params["dx"] == 10


def test_upstream_mapping_rejects_assignment(register_test_type):
    def assigning_build(ctx):
        ctx.upstream["f1"] = ctx.feature
        return _unit_solid()

    part = Part(id="p1", name="唯")
    part.features.append(make_box("f1"))
    part.features.append(_nested_probe("t", register_test_type(assigning_build)))
    result = part.rebuild()
    assert result.statuses["t"].state == "error"
    assert "does not support item assignment" in result.statuses["t"].message


def test_upstream_record_ignores_what_its_own_build_changed(register_test_type):
    def self_modifying_build(ctx):
        ctx.feature.params["nested"]["values"].append("added by build")
        ctx.feature.params["extra"] = True
        return _unit_solid()

    seen: list[dict] = []

    def reading_build(ctx):
        seen.append(ctx.upstream_feature("m").params)
        return _unit_solid()

    modifier = register_test_type(self_modifying_build)
    part = Part(id="p1", name="自")
    part.features.append(
        Feature(id="m", type=modifier, name="m", params={"nested": {"values": []}})
    )
    part.features.append(_nested_probe("r", register_test_type(reading_build)))
    assert part.rebuild().ok
    assert seen == [{"nested": {"values": []}}]


def test_upstream_record_is_a_snapshot_of_the_rebuild(register_test_type):
    captures: list[BuildContext] = []

    def capture_build(ctx):
        captures.append(ctx)
        return _unit_solid()

    part = Part(id="p1", name="快")
    part.features.append(make_box("f1"))
    part.features.append(_nested_probe("c", register_test_type(capture_build)))
    part.rebuild()
    part.features[0].params["dx"] = 77
    assert captures[0].upstream_feature("f1").params["dx"] == 10


def test_later_extrude_survives_an_earlier_feature_tampering_with_its_sketch(register_test_type):
    def tampering_build(ctx):
        ctx.upstream["s1"].params["sketch"] = {"tampered": True}
        return ctx.shape

    part = Part(id="p1", name="拉")
    part.features.append(_sketch_feature("s1"))
    part.features.append(_extrude_feature("e1", "s1", depth=5.0))
    part.features.append(_nested_probe("m", register_test_type(tampering_build)))
    part.features.append(_extrude_feature("e2", "s1", depth=7.0))
    result = part.rebuild()
    assert result.ok, result.errors
    assert math.isclose(part.shape.Volume(), 4 * 4 * 7.0, rel_tol=1e-6)


# ---------------------------------------------------------------------------
# why an upstream feature is unavailable
# ---------------------------------------------------------------------------


def _crashing_build(ctx):
    raise RuntimeError("kernel exploded")


@pytest.mark.parametrize(
    ("build", "type_override", "expected"),
    [
        (_crashing_build, None, "internal error: kernel exploded"),
        (lambda ctx: None, None, "特徵未回傳有效的實體"),
        (None, "no_such_type_xyz", "未知的特徵型別 'no_such_type_xyz'"),
    ],
    ids=["internal-error", "missing-shape", "unknown-type"],
)
def test_upstream_reason_names_every_kind_of_failure(
    register_test_type, build, type_override, expected
):
    type_name = type_override or register_test_type(build)
    part = Part(id="p1", name="因")
    part.features.append(Feature(id="bad", type=type_name, name="壞", params={}))
    part.features.append(_extrude_feature("e1", "bad"))
    result = part.rebuild()
    assert expected in result.statuses["bad"].message
    message = result.statuses["e1"].message
    assert "本身建構失敗" in message
    assert expected in message
