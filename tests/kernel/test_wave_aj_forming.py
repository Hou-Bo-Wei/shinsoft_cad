"""Wave AJ sheet-metal forming tools (louver, dimple, rib, extruded hole, lance): volumes and placement."""

from __future__ import annotations

import math

import cadquery as cq
import numpy as np
import pytest

from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal_forming import FORMING_TOOLS, apply_forming, forming_outline
from shincad.kernel.topology import list_faces

T = 1.5
W, D = 100.0, 60.0


def _sheet() -> cq.Solid:
    return cq.Solid.makeBox(W, D, T)


def _top(shape) -> int:
    return next(
        f.index for f in list_faces(shape)
        if f.surface_type == "plane" and f.normal[2] > 0.99 and abs(f.center[2] - T) < 1e-6
    )


def _bottom(shape) -> int:
    return next(
        f.index for f in list_faces(shape)
        if f.surface_type == "plane" and f.normal[2] < -0.99 and abs(f.center[2]) < 1e-6
    )


def _cap(radius: float, height: float) -> float:
    return math.pi * height * height * (3 * radius - height) / 3


def test_dimple_volume_matches_the_spherical_cap_formula():
    sheet = _sheet()
    d, h = 10.0, 3.0
    result, info = apply_forming(sheet, _top(sheet), "dimple", thickness=T, position=(30, 30, T), diameter=d, height=h)
    rs = ((d / 2) ** 2 + h * h) / (2 * h)
    assert result.isValid() and len(result.Solids()) == 1
    assert result.Volume() - sheet.Volume() == pytest.approx(_cap(rs, h) - _cap(rs - T, h), rel=1e-6)
    box = result.BoundingBox()
    assert box.zmax == pytest.approx(T + h) and box.zmin == pytest.approx(0.0)
    assert info.center == pytest.approx((30, 30, T)) and info.normal == pytest.approx((0, 0, 1))


def test_dimple_is_centred_on_the_placement_point():
    sheet = _sheet()
    result, _ = apply_forming(sheet, _top(sheet), "dimple", thickness=T, position=(70, 20, T), diameter=12, height=3)
    added = result.cut(sheet)  # the raised cap only
    box = added.BoundingBox()
    assert (box.xmin + box.xmax) / 2 == pytest.approx(70, abs=1e-6)
    assert (box.ymin + box.ymax) / 2 == pytest.approx(20, abs=1e-6)
    assert box.xmax - box.xmin == pytest.approx(12, abs=1e-6)


def test_flip_presses_the_dimple_to_the_other_side():
    sheet = _sheet()
    up, _ = apply_forming(sheet, _top(sheet), "dimple", thickness=T, diameter=10, height=3)
    down, _ = apply_forming(sheet, _top(sheet), "dimple", thickness=T, diameter=10, height=3, flip=True)
    assert down.Volume() == pytest.approx(up.Volume(), rel=1e-9)
    assert down.BoundingBox().zmin == pytest.approx(-3.0) and down.BoundingBox().zmax == pytest.approx(T)
    assert up.BoundingBox().zmax == pytest.approx(T + 3.0)


def test_extruded_hole_volume_and_collar():
    sheet = _sheet()
    d, h = 6.0, 4.0
    r = d / 2
    result, _ = apply_forming(sheet, _top(sheet), "extruded_hole", thickness=T, position=(50, 30, T), diameter=d, height=h)
    assert result.isValid() and len(result.Solids()) == 1
    expected = math.pi * ((r + T) ** 2 - r * r) * h - math.pi * r * r * T
    assert result.Volume() - sheet.Volume() == pytest.approx(expected, rel=1e-6)
    assert result.BoundingBox().zmax == pytest.approx(T + h)
    # the hole goes through: no material on the axis
    assert not result.isInside(cq.Vector(50, 30, T / 2)) and not result.isInside(cq.Vector(50, 30, T + h / 2))


def _stadium_area(length, width):
    return (length - width) * width + math.pi * width * width / 4.0


def test_rib_volume_matches_the_tapered_prism_integral():
    sheet = _sheet()
    length, width, height, wall = 30.0, 8.0, 2.0, 15.0
    result, _ = apply_forming(
        sheet, _top(sheet), "rib", thickness=T, position=(50, 30, T), length=length, width=width, height=height, taper=wall
    )
    tan = math.tan(math.radians(wall))

    def area(z, l0, w0):
        return _stadium_area(l0 - 2 * z * tan, w0 - 2 * z * tan)

    outer_above = np.trapezoid([area(z, length, width) for z in np.linspace(T, height + T, 2001)], np.linspace(T, height + T, 2001))
    inner = np.trapezoid([area(z, length - 2 * T, width - 2 * T) for z in np.linspace(0, height, 2001)], np.linspace(0, height, 2001))
    assert result.isValid() and len(result.Solids()) == 1
    assert result.Volume() - sheet.Volume() == pytest.approx(outer_above - inner, rel=1e-4)
    assert result.BoundingBox().zmax == pytest.approx(T + height)


def test_rib_rotation_turns_the_length_direction():
    sheet = _sheet()
    flat, _ = apply_forming(sheet, _top(sheet), "rib", thickness=T, position=(50, 30, T), length=30, width=8, height=2)
    turned, _ = apply_forming(sheet, _top(sheet), "rib", thickness=T, position=(50, 30, T), length=30, width=8, height=2, rotation=90)
    a, b = flat.cut(sheet).BoundingBox(), turned.cut(sheet).BoundingBox()
    shrink = 2 * T * math.tan(math.radians(15.0))  # the wall leans: the footprint on the face is a little smaller
    assert a.xmax - a.xmin == pytest.approx(30 - shrink, abs=1e-4) and a.ymax - a.ymin == pytest.approx(8 - shrink, abs=1e-4)
    assert b.xmax - b.xmin == pytest.approx(8 - shrink, abs=1e-4) and b.ymax - b.ymin == pytest.approx(30 - shrink, abs=1e-4)
    assert turned.Volume() == pytest.approx(flat.Volume(), rel=1e-9)


def test_lance_is_an_arched_strip_open_at_both_ends():
    sheet = _sheet()
    length, width, height = 14.0, 6.0, 2.5
    result, _ = apply_forming(sheet, _top(sheet), "lance", thickness=T, position=(40, 30, T), length=length, width=width, height=height)
    assert result.isValid() and len(result.Solids()) == 1
    assert result.Volume() > sheet.Volume() - 1e-6
    box = result.BoundingBox()
    assert box.zmax == pytest.approx(T + height)
    # open at the ends and hollow under the arch, solid in the legs
    assert not result.isInside(cq.Vector(40, 30, T + 0.5)) and not result.isInside(cq.Vector(40, 30 + width / 2 - 0.1, T + 0.5))
    assert result.isInside(cq.Vector(40 + 5.7, 30, T + 0.5)) and result.isInside(cq.Vector(40 - 5.7, 30, T + 0.5))
    assert result.isInside(cq.Vector(40, 30, T + height - T / 2))  # the top plate


def test_louver_slot_is_centred_and_the_tab_is_raised():
    sheet = _sheet()
    length, width, angle = 20.0, 8.0, 30.0
    result, _ = apply_forming(
        sheet, _top(sheet), "louver", thickness=T, position=(50, 30, T), length=length, width=width, angle=angle
    )
    assert result.isValid() and len(result.Solids()) == 1
    removed = sheet.cut(result)  # the slot, minus what the tab refills at its hinge
    assert removed.Volume() > 0
    box = removed.BoundingBox()
    assert (box.xmin + box.xmax) / 2 == pytest.approx(50, abs=1e-6)
    assert box.xmax - box.xmin == pytest.approx(length + 0.04, abs=1e-6)
    top = result.BoundingBox().zmax
    assert top == pytest.approx(width * math.sin(math.radians(angle)) + T * math.cos(math.radians(angle)), abs=1e-6)
    # the slot is open: under the raised tab there is no material
    assert not result.isInside(cq.Vector(50, 30, T / 2))
    assert result.isInside(cq.Vector(50, 30 - width * math.cos(math.radians(angle)) / 2 - 2.0, T / 2))  # the sheet beside it


def test_forming_outline_shapes():
    assert len(forming_outline("dimple", diameter=10)) >= 12
    xs = [p[0] for p in forming_outline("rib", length=30, width=8)]
    assert max(xs) - min(xs) == pytest.approx(30, abs=1e-6)
    ys = [p[1] for p in forming_outline("lance", length=14, width=6)]
    assert max(ys) - min(ys) == pytest.approx(6)
    with pytest.raises(KernelError):
        forming_outline("nope")


def test_every_tool_works_on_the_bottom_face_too():
    sheet = _sheet()
    dims = {
        "louver": dict(length=14, width=6, angle=30), "dimple": dict(diameter=8, height=3),
        "rib": dict(length=20, width=6, height=2), "extruded_hole": dict(diameter=5, height=3),
        "lance": dict(length=12, width=6, height=2.5),
    }
    assert set(dims) == set(FORMING_TOOLS)
    for tool, kw in dims.items():
        result, info = apply_forming(sheet, _bottom(sheet), tool, thickness=T, position=(50, 30, 0), **kw)
        assert result.isValid() and len(result.Solids()) == 1
        assert info.normal == pytest.approx((0, 0, -1))
        assert result.BoundingBox().zmin < -1e-6  # raised toward the bottom face's side


def test_errors_are_reported_in_chinese():
    sheet = _sheet()
    with pytest.raises(KernelError, match="超出"):
        apply_forming(sheet, _top(sheet), "dimple", thickness=T, position=(3, 30, T), diameter=10, height=3)
    with pytest.raises(KernelError, match="半徑"):
        apply_forming(sheet, _top(sheet), "dimple", thickness=T, diameter=10, height=8)
    with pytest.raises(KernelError, match="寬度"):
        apply_forming(sheet, _top(sheet), "rib", thickness=T, length=20, width=2, height=2)
    side = next(f.index for f in list_faces(sheet) if f.surface_type == "plane" and abs(f.normal[0] - 1) < 1e-6)
    with pytest.raises(KernelError):
        apply_forming(sheet, side, "dimple", thickness=T, diameter=1, height=0.4)
