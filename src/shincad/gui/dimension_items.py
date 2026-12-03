"""What 「顯示特徵尺寸」 shows for a feature, and how a changed value is stored (no Qt, no VTK).

SolidWorks shows a feature's dimensions in the graphics area when it is double-clicked and
lets you double-click a number to change it. A ``DimItem`` is one such number: its text, a 3D
anchor, and the command that stores a new value (``feature_edit``, so it is one undo step and
the part rebuilds).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from shincad.core.params import ParameterError
from shincad.core.units import DocUnits, format_angle, format_length
from shincad.gui.units_ui import units_of_controller
from shincad.kernel import references as refs
from shincad.sketch.features import effective_sketch_data
from shincad.sketch.model import Sketch
from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.workspace import SketchWorkspace

Vec3 = tuple[float, float, float]

#: Numeric parameters worth showing, per feature type: (param key, label prefix, unit, integer?, extra condition).
PARAM_SPECS: dict[str, tuple[tuple[str, str, str, bool], ...]] = {
    "extrude": (("depth", "", "mm", False), ("depth2", "", "mm", False), ("thin_thickness", "", "mm", False)),
    "revolve": (("angle", "", "度", False),),
    "fillet": (("radius", "R", "mm", False),),
    "chamfer": (("distance", "", "mm", False), ("distance2", "", "mm", False), ("angle", "", "度", False)),
    "shell": (("thickness", "", "mm", False),),
    "draft": (("angle", "", "度", False),),
    "hole": (("diameter", "Ø", "mm", False), ("depth", "", "mm", False)),
    "linear_pattern": (("spacing", "", "mm", False), ("count", "×", "", True), ("spacing2", "", "mm", False)),
    "circular_pattern": (("angle", "", "度", False), ("count", "×", "", True)),
    "curve_pattern": (("spacing", "", "mm", False), ("count", "×", "", True)),
    "rib": (("thickness", "", "mm", False), ("draft_angle", "", "度", False)),
    "dome": (("height", "", "mm", False),),
    "sweep": (("twist_angle", "", "度", False), ("thin_thickness", "", "mm", False)),
    "ref_plane": (("offset", "", "mm", False), ("angle", "", "度", False)),
}


@dataclass
class DimItem:
    """One displayed number."""

    key: str
    text: str
    anchor: Vec3
    value: float
    unit: str
    #: Stores a new value; returns an error message ("" on success).
    apply: Callable[[float], str]


def _format(prefix: str, value: float, unit: str, integer: bool, units: DocUnits | None = None) -> str:
    if integer:
        return f"{prefix}{int(round(value))}"
    if units is not None and not units.is_default and unit == "mm":
        return f"{prefix}{format_length(value, units, decimals=max(units.length_decimals, 3))}"
    if units is not None and units.angle != "deg" and unit == "度":
        return f"{prefix}{format_angle(value, units, decimals=max(units.angle_decimals, 3))}rad"
    shown = f"{value:.3f}".rstrip("0").rstrip(".") if abs(value) >= 1e-9 else "0"
    return f"{prefix}{shown}{'°' if unit == '度' else ''}"


def _evaluate(part, value) -> float | None:  # type: ignore[no-untyped-def]
    """A stored parameter (number or expression) as a number; None when it does not evaluate."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(part.params.evaluate(value))
        except (ParameterError, ArithmeticError, TypeError, ValueError):
            return None
    return None


# -- anchors -------------------------------------------------------------------------------------


def _bbox_center(shape) -> Vec3:  # type: ignore[no-untyped-def]
    if shape is None:
        return (0.0, 0.0, 0.0)
    box = shape.BoundingBox()
    return ((box.xmin + box.xmax) / 2, (box.ymin + box.ymax) / 2, (box.zmin + box.zmax) / 2)


def _ref_center(shape, value) -> Vec3 | None:  # type: ignore[no-untyped-def]
    """Center of the first face or edge reference found in a parameter value."""
    if shape is None:
        return None
    if isinstance(value, list):
        for item in value:
            found = _ref_center(shape, item)
            if found is not None:
                return found
        return None
    if not isinstance(value, dict) or "selector" not in value:
        return None
    try:
        if value.get("kind") == "edge":
            piece = shape.Edges()[refs.resolve_edge_reference(shape, value["selector"])]
        elif value.get("kind") == "face":
            piece = shape.Faces()[refs.resolve_face_reference(shape, value["selector"])]
        else:
            return None
        center = piece.Center()
        return (center.x, center.y, center.z)
    except Exception:  # noqa: BLE001  (an unresolved reference just means no better anchor)
        return None


def _sketch_of(part, feature):  # type: ignore[no-untyped-def]
    try:
        data = effective_sketch_data(feature.params, part.resolved.get(feature.id))
        return Sketch.from_dict(data)
    except Exception:  # noqa: BLE001
        return None


def _sketch_center(sketch: Sketch) -> tuple[float, float]:
    box = sketch.bounding_box()
    if box is None:
        return (0.0, 0.0)
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


# -- items of a feature ------------------------------------------------------------------------------


def feature_items(controller, feature_id: str) -> list[DimItem]:  # type: ignore[no-untyped-def]
    """The numbers to show for ``feature_id`` (empty when it has none)."""
    part = controller.part
    if part is None:
        return []
    try:
        feature = part.find(feature_id)
    except KeyError:
        return []
    if feature.type == "sketch":
        return _sketch_items(controller, part, feature)
    items: list[DimItem] = []
    shape = part.shape
    try:
        before = part.shape_before(feature_id)
    except Exception:  # noqa: BLE001
        before = shape
    base: Vec3 | None = None
    normal: Vec3 | None = None
    if feature.type in ("extrude", "revolve"):
        owner = next((f for f in part.features if f.id == feature.params.get("sketch")), None)
        sketch = _sketch_of(part, owner) if owner is not None else None
        if sketch is not None:
            cx, cy = _sketch_center(sketch)
            base = sketch.plane.to_3d(cx, cy)
            normal = sketch.plane.normal
    if base is None:
        for value in feature.params.values():
            base = _ref_center(before, value)
            if base is not None:
                break
    if base is None:
        base = _bbox_center(shape)
    for key, prefix, unit, integer in PARAM_SPECS.get(feature.type, ()):
        if key not in feature.params:
            continue
        number = _evaluate(part, feature.params[key])
        if number is None:
            continue
        anchor = base
        if feature.type == "extrude" and normal is not None and key in ("depth", "depth2"):
            end = feature.params.get("end", "blind")
            sign = -1.0 if feature.params.get("reverse") else 1.0
            if key == "depth2":
                sign = -sign
            reach = number / 2 if end == "symmetric" and key == "depth" else number
            anchor = tuple(base[i] + normal[i] * sign * reach for i in range(3))  # type: ignore[assignment]
        items.append(
            DimItem(
                key=f"param:{key}",
                text=_format(prefix, number, unit, integer, units_of_controller(controller)),
                anchor=anchor,
                value=number,
                unit=unit,
                apply=lambda value, k=key, i=integer: _store_param(controller, feature_id, k, value, i),
            )
        )
    return items


def _store_param(controller, feature_id: str, key: str, value: float, integer: bool) -> str:  # type: ignore[no-untyped-def]
    stored = int(round(value)) if integer else float(value)
    if not math.isfinite(stored):
        return "請輸入有限的數值"
    result = controller.execute_checked(
        "feature_edit",
        {"part_id": controller.part_id, "feature_id": feature_id, "params": {key: stored}, "config_scope": _scope(controller)},
    )
    return "" if result.ok else result.message


def _scope(controller) -> str:  # type: ignore[no-untyped-def]
    """The 此組態／所有組態 answer the overlay stored for the edit in progress ("auto" without one)."""
    return getattr(controller, "edit_scope", "auto")


def _sketch_items(controller, part, feature) -> list[DimItem]:  # type: ignore[no-untyped-def]
    sketch = _sketch_of(part, feature)
    if sketch is None:
        return []
    box = sketch.bounding_box()
    span = max((box[2] - box[0], box[3] - box[1]), default=10.0) if box else 10.0
    mm_per_px = max(span, 10.0) / 120.0
    items: list[DimItem] = []
    for constraint in sketch.constraints:
        if constraint.type not in dimensioning.VALUE_TYPES or constraint.reference:
            continue
        shown = dimensioning.shown_value(sketch, constraint)
        placement = constraint.placement
        if placement is None:
            try:
                placement = dimensioning.default_placement(
                    sketch, constraint.type, constraint.refs, mm_per_px, constraint.conditions
                )
            except Exception:  # noqa: BLE001
                placement = _sketch_center(sketch)
        prefix = {"radius": "R", "diameter": "Ø"}.get(constraint.type, "")
        unit = dimensioning.UNITS[constraint.type]
        items.append(
            DimItem(
                key=f"constraint:{constraint.id}",
                text=_format(prefix, shown, unit, False, units_of_controller(controller)),
                anchor=sketch.plane.to_3d(*placement),
                value=shown,
                unit=unit,
                apply=lambda value, c=constraint: _store_sketch_dimension(controller, feature.id, c.id, value),
            )
        )
    return items


def _store_sketch_dimension(controller, feature_id: str, constraint_id: str, value: float) -> str:  # type: ignore[no-untyped-def]
    part = controller.part
    feature = part.find(feature_id)
    sketch = _sketch_of(part, feature)
    if sketch is None:
        return "找不到草圖資料"
    workspace = SketchWorkspace(sketch)
    constraint = next((c for c in workspace.sketch.constraints if c.id == constraint_id), None)
    if constraint is None:
        return "找不到這個尺寸"
    try:
        workspace.set_dimension(constraint.type, constraint.refs, value)
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    if not workspace.solve_ok:
        return "這個數值使草圖無解，請改用其他數值"
    result = controller.execute_checked(
        "feature_edit",
        {
            "part_id": controller.part_id, "feature_id": feature_id, "params": {"sketch": workspace.sketch.to_dict()},
            "config_scope": _scope(controller),
        },
    )
    return "" if result.ok else result.message


def unit_spec(item: DimItem) -> "dimensioning.DimensionSpec":
    """A spec for the 修改 box: millimetres, or degrees for angles (the box shows the unit of the type)."""
    return dimensioning.DimensionSpec("angle" if item.unit == "度" else "distance", (), item.value, None)
