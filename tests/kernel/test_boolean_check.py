"""Booleans never return a wrong solid silently (volume identity check).

OCC can return a valid-looking solid that is wrong, and ``clean()`` can damage
a correct one; these tests stand in for such kernel failures with patches
and check that the result is either corrected or rejected with KernelError.
"""

import math

import cadquery
import pytest

import shincad.kernel.booleans as booleans
from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import intersection_volume
from shincad.kernel.primitives import make_box, make_cylinder
from shincad.kernel.volume import volume

V = cadquery.Vector


def _body_and_tool():
    return make_box(10.0, 10.0, 10.0), make_cylinder(2.0, 20.0, center=(5.0, 5.0, -5.0), axis="z")


def test_cut_returning_unchanged_body_raises(monkeypatch):
    body, tool = _body_and_tool()
    real_cut = cadquery.Shape.cut
    monkeypatch.setattr(
        cadquery.Shape, "cut", lambda self, *a, **k: self if self is body else real_cut(self, *a, **k)
    )
    with pytest.raises(KernelError, match=r"切除運算（cut）結果檢查失敗.*體積不一致"):
        cut(body, tool)


def test_cut_returning_half_the_hole_raises(monkeypatch):
    body, tool = _body_and_tool()
    real_cut = cadquery.Shape.cut
    shorter = make_cylinder(2.0, 10.0, center=(5.0, 5.0, 5.0), axis="z")
    monkeypatch.setattr(
        cadquery.Shape,
        "cut",
        lambda self, other, **k: real_cut(self, shorter) if self is body else real_cut(self, other, **k),
    )
    with pytest.raises(KernelError, match="結果檢查失敗"):
        cut(body, tool)


def test_fuse_dropping_the_tool_raises(monkeypatch):
    body = make_box(10.0, 10.0, 10.0)
    boss = make_cylinder(2.0, 10.0, center=(5.0, 5.0, 5.0), axis="z")
    monkeypatch.setattr(cadquery.Shape, "fuse", lambda self, *args, **kwargs: self)
    with pytest.raises(KernelError, match=r"聯集運算（fuse）結果檢查失敗"):
        fuse(body, boss)


def test_common_returning_whole_operand_raises(monkeypatch):
    body, tool = _body_and_tool()
    real_intersect = cadquery.Shape.intersect
    monkeypatch.setattr(
        cadquery.Shape,
        "intersect",
        lambda self, *a, **k: self if self is body else real_intersect(self, *a, **k),
    )
    with pytest.raises(KernelError, match=r"交集運算（common）結果檢查失敗"):
        common(body, tool)


def test_clean_damaging_a_correct_result_falls_back_to_uncleaned(monkeypatch):
    body, tool = _body_and_tool()
    monkeypatch.setattr(cadquery.Shape, "clean", lambda self, *args, **kwargs: make_box(1.0, 1.0, 1.0))
    result = cut(body, tool)
    assert result.isValid()
    assert volume(result) == pytest.approx(1000.0 - math.pi * 4.0 * 10.0, rel=1e-9)


def test_clean_making_result_invalid_falls_back_to_uncleaned(monkeypatch):
    body, tool = _body_and_tool()
    real_clean = cadquery.Shape.clean

    class Invalid(cadquery.Solid):
        def isValid(self):
            return False

    monkeypatch.setattr(cadquery.Shape, "clean", lambda self, *a, **k: Invalid(real_clean(self).wrapped))
    result = cut(body, tool)
    assert volume(result) == pytest.approx(1000.0 - math.pi * 4.0 * 10.0, rel=1e-9)


def test_wrong_common_is_outvoted_by_the_reverse_cut(monkeypatch):
    """OCC's common can be wrong while the cut is right (tangent pin in a bore)."""
    body, tool = _body_and_tool()
    big = make_box(30.0, 30.0, 30.0)
    monkeypatch.setattr(cadquery.Shape, "intersect", lambda self, *args, **kwargs: big)
    result = cut(body, tool)
    assert volume(result) == pytest.approx(1000.0 - math.pi * 4.0 * 10.0, rel=1e-9)


def test_correct_result_with_both_partners_wrong_raises(monkeypatch):
    body, tool = _body_and_tool()
    big = make_box(30.0, 30.0, 30.0)
    real_cut = cadquery.Shape.cut
    monkeypatch.setattr(cadquery.Shape, "intersect", lambda self, *args, **kwargs: big)
    monkeypatch.setattr(
        cadquery.Shape, "cut", lambda self, *a, **k: self if self is tool else real_cut(self, *a, **k)
    )
    with pytest.raises(KernelError, match="結果檢查失敗"):
        cut(body, tool)


def test_cut_after_intersection_volume_reuses_the_common(monkeypatch):
    body, tool = _body_and_tool()
    calls = []
    real_intersect = cadquery.Shape.intersect

    def counting(self, *args, **kwargs):
        calls.append(1)
        return real_intersect(self, *args, **kwargs)

    monkeypatch.setattr(cadquery.Shape, "intersect", counting)
    assert intersection_volume(body, tool) == pytest.approx(math.pi * 4.0 * 10.0, rel=1e-9)
    cut(body, tool)
    assert len(calls) == 1


def test_failed_partner_raises_kernel_error(monkeypatch):
    body, tool = _body_and_tool()

    def boom(self, *args, **kwargs):
        raise RuntimeError("partner exploded")

    monkeypatch.setattr(cadquery.Shape, "intersect", boom)
    with pytest.raises(KernelError, match="結果檢查失敗.*partner exploded"):
        cut(body, tool)


def test_drill_grazing_sphere_poles_is_rejected_not_returned():
    # The cylinder wall passes 0.005 mm from both poles of a rotated sphere:
    # OCC returns an invalid near-empty shell here.
    axis, angle = V(-0.09856000098623147, -2.332110595455428, 1.3236048840003802), 304.37711331825307
    sphere = cadquery.Solid.makeSphere(10.0, angleDegrees1=-90, angleDegrees2=90, angleDegrees3=360)
    drill = cadquery.Solid.makeCylinder(2.733074543746252, 40.0, V(2.7379848302341827, 0.0, -20.0))
    sphere = sphere.rotate(V(0, 0, 0), axis, angle)
    drill = drill.rotate(V(0, 0, 0), axis, angle)
    try:
        result = cut(sphere, drill, keep_small_solids=True)
    except KernelError:
        return
    # if a later kernel gets it right, the result must be the true one
    assert volume(result) == pytest.approx(3747.0326, rel=1e-6)


def test_real_cuts_and_fuses_still_pass():
    body = cadquery.Solid.makeCone(10.0, 3.0, 12.0)
    drill = cadquery.Solid.makeCylinder(1.5, 40.0, V(4.0, 1.0, -20.0), V(0.1, 0.2, 1.0))
    for op in (booleans.cut, booleans.fuse):
        assert op(body, drill, keep_small_solids=True).isValid()
    assert booleans.common(body, drill).isValid()


def _square(x0: float, size: float) -> cadquery.Face:
    points = [V(x0, 0, 0), V(x0 + size, 0, 0), V(x0 + size, size, 0), V(x0, size, 0), V(x0, 0, 0)]
    return cadquery.Face.makeFromWires(cadquery.Wire.makePolygon(points))


def test_multi_profile_extrude_dropping_a_profile_raises(monkeypatch):
    from shincad.kernel.extrude import extrude_faces

    faces = [_square(0.0, 2.0), _square(10.0, 3.0)]
    monkeypatch.setattr(cadquery.Shape, "fuse", lambda self, *args, **kwargs: self)
    with pytest.raises(KernelError, match="拉伸聯集結果檢查失敗"):
        extrude_faces(faces, (0, 0, 1), end="blind", depth=1.0)


def test_multi_profile_extrude_overlapping_profiles_pass():
    from shincad.kernel.extrude import extrude_faces

    result = extrude_faces([_square(0.0, 2.0), _square(1.0, 2.0)], (0, 0, 1), end="blind", depth=1.0)
    assert volume(result) == pytest.approx(6.0, rel=1e-9)
