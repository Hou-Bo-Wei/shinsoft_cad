import math

import cadquery
import pytest

import shincad.core  # noqa: F401  (import triggers register_builtin_features)
from shincad.core.feature_types import _build_box, _BOX_SCHEMA, _CYLINDER_SCHEMA, register_builtin_features
from shincad.core.features import (
    BuildContext,
    Feature,
    FeatureError,
    FeatureType,
    get_feature_type,
    list_feature_types,
    register_feature_type,
)
from shincad.core.params import ParameterTable


def table(**values) -> ParameterTable:
    t = ParameterTable()
    for name, value in values.items():
        t.set(name, value)
    return t


def test_builtin_registered_on_import():
    names = [ft.name for ft in list_feature_types()]
    # other tests may register temporary feature types into the global
    # registry, so only the relative order of the builtins is guaranteed here
    builtins = [n for n in names if n in ("box", "cylinder")]
    assert builtins == ["box", "cylinder"]
    register_builtin_features()
    register_builtin_features()
    names_after = [ft.name for ft in list_feature_types()]
    assert [n for n in names_after if n in ("box", "cylinder")] == ["box", "cylinder"]
    labels = {ft.name: ft.label for ft in list_feature_types()}
    assert labels["box"] == "方塊"
    assert labels["cylinder"] == "圓柱"


def test_box_build_volume():
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params={"dx": 10, "dy": 20, "dz": 30})
    shape = ft.build(BuildContext(table(), feature, None))
    assert math.isclose(shape.Volume(), 6000.0, rel_tol=1e-6)


def test_box_defaults_position_zero():
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params={"dx": 2, "dy": 2, "dz": 2})
    shape = ft.build(BuildContext(table(), feature, None))
    bb = shape.BoundingBox()
    assert math.isclose(bb.xmin, 0.0, abs_tol=1e-6)
    assert math.isclose(bb.zmax, 2.0, abs_tol=1e-6)


def test_box_cylindrical_add_volume():
    box_ft = get_feature_type("box")
    cyl_ft = get_feature_type("cylinder")
    base = Feature(id="b", type="box", name="基", params={"dx": 10, "dy": 10, "dz": 10})
    box = box_ft.build(BuildContext(table(), base, None))
    cyl = Feature(
        id="c",
        type="cylinder",
        name="柱",
        params={"radius": 2, "height": 10, "x": 5, "y": 5, "z": 10},
    )
    result = cyl_ft.build(BuildContext(table(), cyl, box))
    expected = 1000.0 + math.pi * 4 * 10
    assert math.isclose(result.Volume(), expected, rel_tol=1e-6)


def test_box_cut_cylinder_volume():
    box_ft = get_feature_type("box")
    cyl_ft = get_feature_type("cylinder")
    base = Feature(id="b", type="box", name="基", params={"dx": 10, "dy": 10, "dz": 10})
    box = box_ft.build(BuildContext(table(), base, None))
    cyl = Feature(
        id="c", type="cylinder", name="柱", params={"radius": 2, "height": 10, "x": 5, "y": 5, "mode": "cut"}
    )
    result = cyl_ft.build(BuildContext(table(), cyl, box))
    expected = 1000.0 - math.pi * 4 * 10
    assert math.isclose(result.Volume(), expected, rel_tol=1e-6)


def test_box_build_is_side_effect_free():
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params={"dx": 10, "dy": 10, "dz": 10})
    snapshot = feature.to_dict()
    base = ft.build(BuildContext(table(), feature, None))
    assert feature.to_dict() == snapshot

    ctx = BuildContext(table(), feature, base)
    shape2 = ft.build(ctx)
    assert ctx.feature.to_dict() == snapshot
    assert ctx.shape is base
    assert math.isclose(shape2.Volume(), base.Volume(), rel_tol=1e-9)
    assert math.isclose(shape2.Volume(), 1000.0, rel_tol=1e-6)


def test_cylinder_build_is_side_effect_free():
    ft = get_feature_type("cylinder")
    box_ft = get_feature_type("box")
    base_feature = Feature(id="b", type="box", name="基", params={"dx": 10, "dy": 10, "dz": 10})
    base = box_ft.build(BuildContext(table(), base_feature, None))
    feature = Feature(
        id="c1", type="cylinder", name="柱", params={"radius": 2, "height": 5, "x": 5, "y": 5, "z": 10}
    )
    snapshot = feature.to_dict()

    ctx = BuildContext(table(), feature, base)
    shape1 = ft.build(ctx)
    shape2 = ft.build(ctx)
    assert ctx.feature.to_dict() == snapshot
    assert "mode" not in ctx.feature.params
    assert ctx.shape is base
    assert math.isclose(shape1.Volume(), shape2.Volume(), rel_tol=1e-12)
    # cylinder stacked on top of the 10x10x10 base, no overlap
    assert math.isclose(shape1.Volume(), 1000.0 + math.pi * 4 * 5, rel_tol=1e-6)


def test_box_build_translates_tiny_offset():
    ft = get_feature_type("box")
    feature = Feature(
        id="f1", type="box", name="方塊", params={"dx": 2, "dy": 2, "dz": 2, "x": 1e-5}
    )
    shape = ft.build(BuildContext(table(), feature, None))
    bb = shape.BoundingBox()
    assert math.isclose(bb.xmin, 1e-5, abs_tol=1e-9)


def test_builtin_build_uses_own_schema_even_after_replacement():
    original = get_feature_type("box")
    try:

        def impostor_build(ctx):
            raise AssertionError("impostor build must not be called")

        impostor = FeatureType(
            name="box",
            label="假方塊",
            schema={"type": "object", "properties": {}, "required": ["deadbeef"]},
            build=impostor_build,
        )
        register_feature_type(impostor, replace=True)
        assert get_feature_type("box") is impostor
        # the builtin build function still validates with its own schema
        feature = Feature(id="f1", type="box", name="方塊", params={"dx": 5, "dy": 5, "dz": 5})
        shape = _build_box(BuildContext(table(), feature, None))
        assert math.isclose(shape.Volume(), 125.0, rel_tol=1e-6)
    finally:
        register_feature_type(original, replace=True)
    assert get_feature_type("box") is original
    assert _BOX_SCHEMA["required"] == ["dx", "dy", "dz"]
    assert _CYLINDER_SCHEMA["required"] == ["radius", "height"]


def test_cut_away_everything_raises():
    box_ft = get_feature_type("box")
    base = Feature(id="b", type="box", name="基", params={"dx": 5, "dy": 5, "dz": 5})
    box = box_ft.build(BuildContext(table(), base, None))
    cutter = Feature(
        id="c", type="box", name="刀", params={"dx": 50, "dy": 50, "dz": 50, "x": -5, "y": -5, "z": -5, "mode": "cut"}
    )
    with pytest.raises(FeatureError, match="切除失敗"):
        box_ft.build(BuildContext(table(), cutter, box))


def test_cut_without_base_raises():
    box_ft = get_feature_type("box")
    feature = Feature(
        id="f1", type="box", name="切", params={"dx": 5, "dy": 5, "dz": 5, "mode": "cut"}
    )
    with pytest.raises(FeatureError, match="切除"):
        box_ft.build(BuildContext(table(), feature, None))


def test_cylinder_cut_without_base_raises():
    ft = get_feature_type("cylinder")
    feature = Feature(
        id="c1", type="cylinder", name="柱", params={"radius": 2, "height": 5, "mode": "cut"}
    )
    with pytest.raises(FeatureError, match="切除"):
        ft.build(BuildContext(table(), feature, None))


def test_box_string_special_values_raise():
    ft = get_feature_type("box")
    for value in ("nan", "1/0"):
        feature = Feature(
            id="f1", type="box", name="方塊", params={"dx": value, "dy": 5, "dz": 5}
        )
        with pytest.raises(FeatureError, match="dx"):
            ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "missing",
    ["dx", "dy", "dz", "radius", "height"],
)
def test_missing_required_param_names_missing_key(missing):
    feature_type = "box" if missing in ("dx", "dy", "dz") else "cylinder"
    if feature_type == "box":
        params = {"dx": 5, "dy": 5, "dz": 5}
    else:
        params = {"radius": 2, "height": 5}
    del params[missing]
    ft = get_feature_type(feature_type)
    feature = Feature(id="f1", type=feature_type, name="缺", params=params)
    with pytest.raises(FeatureError, match=f"{missing!r}|{missing}"):
        ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "params",
    [
        {"dx": 5, "dy": 5, "dz": -1},
        {"dx": 5, "dy": 0, "dz": 5},
        {"dx": -5, "dy": 5, "dz": 5},
        {"dx": 5, "dy": 5, "dz": 5, "mode": "unknown_mode"},
        {"dy": 5, "dz": 5},
        {"dx": 5, "dy": 5, "dz": 5, "x": "nan_expr*"},
    ],
)
def test_box_invalid_params_raise(params):
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params=dict(params))
    with pytest.raises(FeatureError):
        ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "offender",
    ["dx", "dy", "dz", "mode", "x"],
)
def test_box_invalid_params_report_offending_key(offender):
    bad_values = {
        "dx": {"dx": -5, "dy": 5, "dz": 5},
        "dy": {"dx": 5, "dy": 0, "dz": 5},
        "dz": {"dx": 5, "dy": 5, "dz": -1},
        "mode": {"dx": 5, "dy": 5, "dz": 5, "mode": "unknown_mode"},
        "x": {"dx": 5, "dy": 5, "dz": 5, "x": "nan_expr*"},
    }
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params=dict(bad_values[offender]))
    with pytest.raises(FeatureError, match=f"{offender!r}|{offender}") as exc_info:
        ft.build(BuildContext(table(), feature, None))
    assert type(exc_info.value) is FeatureError


@pytest.mark.parametrize(
    "params",
    [
        {"radius": 2, "height": -1},
        {"radius": 0, "height": 5},
        {"height": 5},
        {"radius": 2, "height": 5, "axis": "w"},
        {"radius": 2, "height": 5, "mode": "wrong"},
    ],
)
def test_cylinder_invalid_params_raise(params):
    ft = get_feature_type("cylinder")
    feature = Feature(id="f1", type="cylinder", name="圓柱", params=dict(params))
    offenders = {
        "height": {"radius": 2, "height": -1},
        "radius": {"radius": 0, "height": 5},
        "axis": {"radius": 2, "height": 5, "axis": "w"},
        "mode": {"radius": 2, "height": 5, "mode": "wrong"},
    }
    offending = next(
        (key for key, bad in offenders.items() if params == bad),
        "radius",
    )
    with pytest.raises(FeatureError, match=f"{offending!r}|{offending}"):
        ft.build(BuildContext(table(), feature, None))


def test_cylinder_axis_orientation():
    ft = get_feature_type("cylinder")
    for axis in ("x", "y", "z"):
        feature = Feature(
            id="f", type="cylinder", name="柱", params={"radius": 1.5, "height": 5.0, "axis": axis}
        )
        shape = ft.build(BuildContext(table(), feature, None))
        assert math.isclose(shape.Volume(), math.pi * 1.5 * 1.5 * 5, rel_tol=1e-6)
        bb = shape.BoundingBox()
        if axis == "x":
            assert math.isclose(bb.xmin, 0.0, abs_tol=1e-6)
            assert math.isclose(bb.xmax, 5.0, abs_tol=1e-6)
        elif axis == "y":
            assert math.isclose(bb.ymin, 0.0, abs_tol=1e-6)
            assert math.isclose(bb.ymax, 5.0, abs_tol=1e-6)
        else:
            assert math.isclose(bb.zmin, 0.0, abs_tol=1e-6)
            assert math.isclose(bb.zmax, 5.0, abs_tol=1e-6)


def test_box_expression_params_via_table():
    box_ft = get_feature_type("box")
    feature = Feature(
        id="f1",
        type="box",
        name="參數",
        params={"dx": "width*2", "dy": "width", "dz": "half_height*4"},
    )
    shape = box_ft.build(BuildContext(table(width=5, half_height=2.5), feature, None))
    assert math.isclose(shape.Volume(), 10 * 5 * 10, rel_tol=1e-6)


def test_unknown_property_raises():
    ft = get_feature_type("box")
    feature = Feature(
        id="f1", type="box", name="多", params={"dx": 5, "dy": 5, "dz": 5, "foo": 1}
    )
    with pytest.raises(FeatureError, match="foo"):
        ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "params",
    [
        {"dx": 1e-7, "dy": 5, "dz": 5},
        {"dx": 1e7, "dy": 5, "dz": 5},
        {"dx": 1e300, "dy": 5, "dz": 5},
    ],
)
def test_box_size_out_of_kernel_range_raises_chinese(params):
    # the kernel range check must surface as FeatureError with the range text
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params=dict(params))
    with pytest.raises(FeatureError, match=r"建構方塊失敗：dx 必須在 \[1e-06, 1e\+06\] mm 範圍內"):
        ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "params",
    [
        {"radius": 1e-7, "height": 5},
        {"radius": 1e7, "height": 5},
        {"radius": 1e300, "height": 5},
    ],
)
def test_cylinder_size_out_of_kernel_range_raises_chinese(params):
    ft = get_feature_type("cylinder")
    feature = Feature(id="c1", type="cylinder", name="圓柱", params=dict(params))
    with pytest.raises(FeatureError, match=r"建構圓柱失敗：radius 必須在 \[1e-06, 1e\+06\] mm 範圍內"):
        ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "position",
    [-1e300, 1e300, -1e30, 1e30, -1e7, 1e7, 1.0000001e6, -1.0000001e6],
)
def test_box_position_out_of_range_raises_fast(position):
    # positions beyond ±1e6 mm are rejected before OCC runs, so this cannot hang
    ft = get_feature_type("box")
    feature = Feature(
        id="f1", type="box", name="方塊", params={"dx": 5, "dy": 5, "dz": 5, "x": position}
    )
    with pytest.raises(FeatureError, match="位置參數 'x'"):
        ft.build(BuildContext(table(), feature, None))


@pytest.mark.parametrize(
    "position",
    [-1e300, 1e300, -1e30, 1e30, -1e7, 1e7, 1.0000001e6, -1.0000001e6],
)
def test_cylinder_position_out_of_range_raises_fast(position):
    ft = get_feature_type("cylinder")
    feature = Feature(
        id="c1", type="cylinder", name="圓柱", params={"radius": 2, "height": 5, "z": position}
    )
    with pytest.raises(FeatureError, match="位置參數 'z'"):
        ft.build(BuildContext(table(), feature, None))


def test_position_boundary_one_mm_megameter_is_valid():
    # ±1e6 mm inclusive is the documented limit and must build fine
    box_ft = get_feature_type("box")
    feature = Feature(
        id="f1",
        type="box",
        name="方塊",
        params={"dx": 5, "dy": 5, "dz": 5, "x": 1e6, "y": -1e6, "z": 1e6},
    )
    shape = box_ft.build(BuildContext(table(), feature, None))
    assert shape.isValid()
    bb = shape.BoundingBox()
    assert math.isclose(bb.xmin, 1e6, rel_tol=1e-9)

    cyl_ft = get_feature_type("cylinder")
    cyl_feature = Feature(
        id="c1",
        type="cylinder",
        name="圓柱",
        params={"radius": 2, "height": 5, "x": -1e6, "y": 1e6, "z": -1e6},
    )
    cyl_shape = cyl_ft.build(BuildContext(table(), cyl_feature, None))
    assert cyl_shape.isValid()
    cbb = cyl_shape.BoundingBox()
    assert math.isclose(cbb.xmin, -1e6 - 2.0, rel_tol=1e-9)


def test_box_position_out_of_range_with_base_raises_before_combine():
    # a base shape plus an out-of-range cut position must still fail fast
    box_ft = get_feature_type("box")
    base = Feature(id="b", type="box", name="基", params={"dx": 10, "dy": 10, "dz": 10})
    base_shape = box_ft.build(BuildContext(table(), base, None))
    cutter = Feature(
        id="c",
        type="box",
        name="刀",
        params={"dx": 5, "dy": 5, "dz": 5, "x": -1e30, "mode": "cut"},
    )
    with pytest.raises(FeatureError, match="位置參數 'x'"):
        box_ft.build(BuildContext(table(), cutter, base_shape))


def test_box_translate_failure_raises_feature_error(monkeypatch):
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params={"dx": 5, "dy": 5, "dz": 5, "x": 3})
    real_translate = cadquery.Shape.translate

    def fake_translate(self, *args, **kwargs):
        raise RuntimeError("translate exploded")

    monkeypatch.setattr(cadquery.Shape, "translate", fake_translate)
    with pytest.raises(FeatureError, match="移動方塊失敗"):
        ft.build(BuildContext(table(), feature, None))


def test_box_invalid_after_translate_raises_feature_error(monkeypatch):
    ft = get_feature_type("box")
    feature = Feature(id="f1", type="box", name="方塊", params={"dx": 5, "dy": 5, "dz": 5, "x": 3})
    real_translate = cadquery.Shape.translate

    class InvalidShape:
        def __init__(self, inner):
            self._inner = inner

        def isValid(self):
            return False

    def fake_translate(self, *args, **kwargs):
        return InvalidShape(real_translate(self, *args, **kwargs))

    monkeypatch.setattr(cadquery.Shape, "translate", fake_translate)
    with pytest.raises(FeatureError, match="移動後的方塊無效" ) as exc_info:
        ft.build(BuildContext(table(), feature, None))
    assert "x=3.0" in str(exc_info.value)


def test_build_context_annotations_resolvable():
    # bug: the cadquery import was missing, so get_type_hints raised NameError
    from typing import get_type_hints

    hints = get_type_hints(BuildContext.__init__)
    assert "shape" in hints
    assert get_type_hints(BuildContext.upstream_feature) or True


def test_build_context_carries_upstream_feature():
    from shincad.core.feature_types import _build_context

    upstream = Feature(id="u1", type="box", name="上游", params={"dx": 10, "dy": 10, "dz": 10})
    feature = Feature(id="f1", type="box", name="方塊", params={"dx": 1, "dy": 1, "dz": 1})
    ctx = BuildContext(table(), feature, None, {"u1": upstream})
    applied = _build_context(ctx, _BOX_SCHEMA)
    record = applied.upstream_feature("u1")
    assert record.type == "box"
    assert record.id == "u1"
    assert record.params == {"dx": 10, "dy": 10, "dz": 10}
