import math

import cadquery
import pytest

from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.primitives import make_box, make_cylinder


def test_fuse_box_and_cylinder_volume():
    box = make_box(10.0, 10.0, 10.0)
    # cylinder shares the lateral area with the box: its lower half is inside
    cyl = make_cylinder(2.0, 10.0, center=(5.0, 5.0, 5.0), axis="z")
    result = fuse(box, cyl)
    # union = box + full cylinder - overlap (cylinder half inside the box)
    expected = 1000.0 + math.pi * 4 * 10 - math.pi * 4 * 5
    assert math.isclose(result.Volume(), expected, rel_tol=1e-6)


def test_cut_box_with_cylinder_volume():
    box = make_box(10.0, 10.0, 10.0)
    cyl = make_cylinder(2.0, 10.0, center=(5.0, 5.0, 0.0), axis="z")
    result = cut(box, cyl)
    expected = 1000.0 - math.pi * 4 * 10
    assert math.isclose(result.Volume(), expected, rel_tol=1e-6)


def test_common_box_and_cylinder_volume():
    box = make_box(10.0, 10.0, 10.0)
    # cylinder fully contained inside the box
    cyl = make_cylinder(2.0, 10.0, center=(5.0, 5.0, 0.0), axis="z")
    result = common(box, cyl)
    expected = math.pi * 4 * 10
    assert math.isclose(result.Volume(), expected, rel_tol=1e-6)


def test_fuse_of_overlapping_solids_unwrapped_to_solid():
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0).translate((2.5, 0.0, 0.0))
    result = fuse(a, b)
    assert isinstance(result, type(a))
    assert math.isclose(result.Volume(), 5 * 5 * 7.5, rel_tol=1e-6)


def test_fuse_overlapping_boxes_has_six_faces():
    # clean() merges the splitter faces left by fuse on a lateral overlap
    a = make_box(10.0, 10.0, 10.0)
    b = make_box(10.0, 10.0, 10.0).translate((2.5, 0.0, 0.0))
    result = fuse(a, b)
    assert len(result.Faces()) == 6


def test_fuse_stacked_boxes_has_six_faces():
    a = make_box(10.0, 10.0, 10.0)
    b = make_box(10.0, 10.0, 10.0).translate((0.0, 0.0, 10.0))
    result = fuse(a, b)
    assert len(result.Faces()) == 6


def test_common_of_disjoint_solids_errors_are_chinese():
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0).translate((20.0, 0.0, 0.0))
    with pytest.raises(KernelError, match="交集運算（common）"):
        common(a, b)


def test_cut_away_everything_raises():
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(100.0, 100.0, 100.0).translate((-50.0, -50.0, -50.0))
    with pytest.raises(KernelError, match="切除運算（cut）"):
        cut(a, b)


def test_cut_leaving_two_disconnected_solids():
    # cut a bridge out of a U shape: result is a Compound with two Solids()
    a = make_box(20.0, 10.0, 5.0)
    bridge = make_box(6.0, 10.0, 5.0).translate((7.0, 0.0, 0.0))
    result = cut(a, bridge)
    assert isinstance(result, cadquery.Compound)
    solids = result.Solids()
    assert len(solids) == 2
    assert result.isValid()
    assert math.isclose(sum(s.Volume() for s in solids), 2.0 * 7.0 * 10.0 * 5.0, rel_tol=1e-6)
    assert all(math.isclose(s.Volume(), 7.0 * 10.0 * 5.0, rel_tol=1e-6) for s in solids)


def test_tiny_sliver_solid_is_dropped_after_cut():
    # cut with a tool that does not touch the part: the result still contains
    # the 1e6 mm^3 body plus the ~1e-9 mm^3 sliver; the sliver is below the
    # relative floor (1e-9 x 1e6 mm^3 = 1e-3 mm^3) so it must be dropped,
    # leaving one solid
    big = make_box(100.0, 100.0, 100.0)
    tiny = make_box(1e-3, 1e-3, 1e-3).translate((120.0, 0.0, 0.0))
    combo = big.fuse(tiny)
    assert len(combo.Solids()) == 2
    tool = make_box(10.0, 10.0, 10.0).translate((200.0, 200.0, 200.0))
    result = cut(combo, tool)
    assert len(result.Solids()) == 1
    assert math.isclose(result.Volume(), 1e6, rel_tol=1e-6)


def test_absolute_volume_floor_drops_1e12_sliver():
    # volume ~1.25e-10 mm^3 sliver against a 0.064 mm^3 reference: the relative
    # floor (1e-9 x 0.064 = 6.4e-11) would KEEP the sliver while the absolute
    # floor 1e-9 mm^3 drops it, so this test fails when only the relative
    # threshold is used
    reference = make_box(0.4, 0.4, 0.4)
    sliver = make_box(1.0, 1.0, 1.0).scale(5e-4).translate((5.0, 0.0, 0.0))
    assert math.isclose(sliver.Volume(), 1.25e-10, rel_tol=1e-6)
    assert sliver.Volume() >= 1e-9 * reference.Volume()  # survives the relative floor
    combo = reference.fuse(sliver)
    assert len(combo.Solids()) == 2
    result = cut(combo, make_box(10.0, 10.0, 10.0).translate((50.0, 50.0, 50.0)))
    assert len(result.Solids()) == 1
    assert math.isclose(result.Volume(), 0.064, rel_tol=1e-6)


def _wrap_invalid_result(inner):
    """A Shape-like object that reports itself invalid, for monkeypatch tests."""

    class InvalidShape:
        def __init__(self, shape):
            self._shape = shape

        def isValid(self):
            return False

        def clean(self, *args, **kwargs):
            return self

        def Volume(self):
            return self._shape.Volume()

        def Solids(self):
            return self._shape.Solids()

    return InvalidShape(inner)


def test_fuse_invalid_result_raises(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)
    real_fuse = cadquery.Shape.fuse

    def fake_fuse(self, *args, **kwargs):
        real = real_fuse(self, *args, **kwargs)
        return _wrap_invalid_result(real)

    monkeypatch.setattr(cadquery.Shape, "fuse", fake_fuse)
    with pytest.raises(KernelError, match="無效"):
        fuse(a, b)


def test_cut_invalid_result_raises(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)
    real_cut = cadquery.Shape.cut

    def fake_cut(self, *args, **kwargs):
        real = real_cut(self, *args, **kwargs)
        return _wrap_invalid_result(real)

    monkeypatch.setattr(cadquery.Shape, "cut", fake_cut)
    with pytest.raises(KernelError, match="無效"):
        cut(a, b)


def test_common_invalid_result_raises(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)
    real_intersect = cadquery.Shape.intersect

    def fake_intersect(self, *args, **kwargs):
        real = real_intersect(self, *args, **kwargs)
        return _wrap_invalid_result(real)

    monkeypatch.setattr(cadquery.Shape, "intersect", fake_intersect)
    with pytest.raises(KernelError, match="無效"):
        common(a, b)


def test_fuse_clean_failure_raises_kernel_error(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)
    real_fuse = cadquery.Shape.fuse

    def fake_fuse(self, *args, **kwargs):
        real = real_fuse(self, *args, **kwargs)

        class BrokenClean:
            def __init__(self, inner):
                self._inner = inner

            def clean(self, *args, **kwargs):
                raise RuntimeError("clean exploded")

        return BrokenClean(real)

    monkeypatch.setattr(cadquery.Shape, "fuse", fake_fuse)
    with pytest.raises(KernelError, match="清理失敗"):
        fuse(a, b)


def test_fuse_with_sliver_solid_keeps_one_solid():
    # a big box fused with a ~1e-9 mm^3 sliver: the sliver is below
    # 1e-9 x 1e6 mm^3 (the relative floor) so it must be dropped, leaving a
    # single Solid, not a two-solid compound
    big = make_box(100.0, 100.0, 100.0)
    tiny = make_box(1e-3, 1e-3, 1e-3).translate((120.0, 0.0, 0.0))
    result = fuse(big, tiny)
    assert len(result.Solids()) == 1
    assert math.isclose(result.Volume(), 1e6, rel_tol=1e-9)


def test_fuse_occ_exception_raises_kernel_error(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)

    def fake_fuse(self, *args, **kwargs):
        raise RuntimeError("fuse exploded in OCC")

    monkeypatch.setattr(cadquery.Shape, "fuse", fake_fuse)
    with pytest.raises(KernelError, match="聯集運算（fuse）") as exc_info:
        fuse(a, b)
    assert "fuse exploded" in str(exc_info.value)


def test_cut_occ_exception_raises_kernel_error(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)

    def fake_cut(self, *args, **kwargs):
        raise RuntimeError("cut exploded in OCC")

    monkeypatch.setattr(cadquery.Shape, "cut", fake_cut)
    with pytest.raises(KernelError, match="切除運算（cut）") as exc_info:
        cut(a, b)
    assert "cut exploded" in str(exc_info.value)


def test_common_occ_exception_raises_kernel_error(monkeypatch):
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)

    def fake_intersect(self, *args, **kwargs):
        raise RuntimeError("intersect exploded in OCC")

    monkeypatch.setattr(cadquery.Shape, "intersect", fake_intersect)
    with pytest.raises(KernelError, match="交集運算（common）") as exc_info:
        common(a, b)
    assert "intersect exploded" in str(exc_info.value)


def test_filtered_compound_marked_invalid_raises(monkeypatch):
    """A rebuilt compound that fails isValid must raise, not pass silently."""
    big = make_box(100.0, 100.0, 100.0)
    mid = make_box(10.0, 10.0, 10.0).translate((200.0, 0.0, 0.0))
    tiny = make_box(1e-3, 1e-3, 1e-3).translate((400.0, 0.0, 0.0))
    tool = make_box(10.0, 10.0, 10.0).translate((900.0, 900.0, 900.0))

    real_makeCompound = cadquery.Compound.makeCompound

    class BrokenCompound(cadquery.Compound):
        def isValid(self):
            return False

    def fake_makeCompound(shapes):
        shapes = list(shapes)
        # the filter rebuilds the compound with exactly the two kept solids
        if len(shapes) == 2 and all(isinstance(s, cadquery.Solid) for s in shapes):
            return BrokenCompound(shapes[0].wrapped)
        return real_makeCompound(shapes)

    monkeypatch.setattr(cadquery.Compound, "makeCompound", fake_makeCompound)
    with pytest.raises(KernelError, match="碎片濾除後的結果無效"):
        cut(combo_with_sliver(), tool)


def combo_with_sliver() -> cadquery.Compound:
    # 999999.99 + 1000 mm^3 solids plus a ~1e-9 mm^3 sliver; after the cut the
    # sliver is filtered out and the remaining two solids are rebuilt
    big = make_box(100.0, 100.0, 100.0)
    mid = make_box(10.0, 10.0, 10.0).translate((200.0, 0.0, 0.0))
    tiny = make_box(1e-3, 1e-3, 1e-3).translate((400.0, 0.0, 0.0))
    return cadquery.Compound.makeCompound([big, mid, tiny])


def test_filter_invalid_compound_via_cut_raises(monkeypatch):
    big = make_box(100.0, 100.0, 100.0)
    mid = make_box(10.0, 10.0, 10.0).translate((200.0, 0.0, 0.0))
    tiny = make_box(1e-3, 1e-3, 1e-3).translate((400.0, 0.0, 0.0))
    combo = cadquery.Compound.makeCompound([big, mid, tiny])
    tool = make_box(10.0, 10.0, 10.0).translate((900.0, 900.0, 900.0))

    real_makeCompound = cadquery.Compound.makeCompound

    class BrokenCompound(cadquery.Compound):
        def isValid(self):
            return False

    def fake_makeCompound(shapes):
        shapes = list(shapes)
        if len(shapes) == 2 and all(isinstance(s, cadquery.Solid) for s in shapes):
            return BrokenCompound(shapes[0].wrapped)
        return real_makeCompound(shapes)

    monkeypatch.setattr(cadquery.Compound, "makeCompound", fake_makeCompound)
    with pytest.raises(KernelError, match="碎片濾除後的結果無效"):
        cut(combo, tool)


def test_negative_volume_result_raises(monkeypatch):
    """A result reporting a negative volume must raise KernelError."""
    a = make_box(5.0, 5.0, 5.0)
    b = make_box(5.0, 5.0, 5.0)
    real_fuse = cadquery.Shape.fuse

    class NegativeVolume:
        def __init__(self, inner):
            self._inner = inner

        def isValid(self):
            return True

        def clean(self, *args, **kwargs):
            return self

        def Volume(self):
            return -1234.0

        def Solids(self):
            return self._inner.Solids()

    def fake_fuse(self, *args, **kwargs):
        return NegativeVolume(real_fuse(self, *args, **kwargs))

    monkeypatch.setattr(cadquery.Shape, "fuse", fake_fuse)
    with pytest.raises(KernelError, match="聯集運算（fuse）"):
        fuse(a, b)
