"""Wave AB kernel: delete / offset / move faces and imported bodies (STEP / IGES / BREP text)."""

from __future__ import annotations

import math
from pathlib import Path

import cadquery as cq
import pytest
from OCP.IGESControl import IGESControl_Writer

from shincad.kernel import direct_edit as de
from shincad.kernel import imported
from shincad.kernel.bodies import make_body_shape
from shincad.kernel.errors import KernelError
from shincad.kernel.export import export_step
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume


def _vol(shape) -> float:
    return measure_volume(shape).value


def _box(x=40.0, y=30.0, z=10.0):
    return cq.Workplane().box(x, y, z, centered=False).val()


def _faces(shape, surface, pick=lambda f: True):
    return [f.index for f in list_faces(shape) if f.surface_type == surface and pick(f)]


def _filleted():
    box = _box()
    edge = [e for e in box.Edges() if abs(e.Center().z - 10) < 1e-6 and abs(e.Center().x - 20) < 1e-6 and e.Center().y < 1]
    return box, box.fillet(2, edge)


def _holed():
    return _box().cut(cq.Workplane().workplane(offset=-1).center(20, 15).circle(4).extrude(20).val())


def _plate_with_boss():
    return cq.Workplane().box(60, 60, 5, centered=False).faces(">Z").workplane().center(30, 30).circle(8).extrude(10).val()


# -- delete ---------------------------------------------------------------------------------------


def test_deleting_a_fillet_face_restores_the_sharp_edge_volume():
    box, filleted = _filleted()
    assert _vol(filleted) < _vol(box) - 1
    result = de.delete_faces(filleted, _faces(filleted, "cylinder"))
    assert _vol(result) == pytest.approx(_vol(box), rel=1e-9)
    assert result.isValid() and len(result.Faces()) == 6


def test_deleting_the_hole_walls_fills_the_hole():
    holed = _holed()
    result = de.delete_faces(holed, _faces(holed, "cylinder"))
    assert _vol(result) == pytest.approx(40 * 30 * 10, rel=1e-9)
    assert not _faces(result, "cylinder")


def test_deleting_a_boss_shaves_it_off():
    plate = _plate_with_boss()
    boss = _faces(plate, "cylinder") + _faces(plate, "plane", lambda f: abs(f.center[2] - 15) < 1e-6)
    result = de.delete_faces(plate, boss)
    assert _vol(result) == pytest.approx(60 * 60 * 5, rel=1e-9)


def test_delete_errors_are_clear():
    with pytest.raises(KernelError, match="請至少選一個面"):
        de.delete_faces(_box(), [])
    with pytest.raises(KernelError, match="超出範圍"):
        de.delete_faces(_box(), [99])
    with pytest.raises(KernelError, match="無法刪除所選的面"):
        de.delete_faces(_box(), _faces(_box(), "plane", lambda f: f.normal[2] > 0.9))


# -- offset ---------------------------------------------------------------------------------------


def test_offset_planar_face_and_slanted_neighbours_follow():
    box = _box()
    top = _faces(box, "plane", lambda f: f.normal[2] > 0.9)
    assert _vol(de.offset_faces(box, top, 5)) == pytest.approx(40 * 30 * 15, rel=1e-9)
    assert _vol(de.offset_faces(box, top, -4)) == pytest.approx(40 * 30 * 6, rel=1e-9)
    trapezoid = cq.Workplane("XZ").polyline([(0, 0), (40, 0), (30, 10), (10, 10)]).close().extrude(-20).val()
    top = _faces(trapezoid, "plane", lambda f: f.normal[2] > 0.9)
    assert _vol(de.offset_faces(trapezoid, top, 5)) == pytest.approx(7500, rel=1e-6)  # the slanted sides extend


def test_offset_cylindrical_faces_change_the_radius():
    plate = _plate_with_boss()
    boss_wall = _faces(plate, "cylinder")
    assert _vol(de.offset_faces(plate, boss_wall, 2)) == pytest.approx(60 * 60 * 5 + math.pi * 10**2 * 10, rel=1e-6)
    holed = cq.Workplane().box(60, 60, 5).faces(">Z").workplane().hole(10).val()
    wall = _faces(holed, "cylinder")
    # positive = away from the material: the hole gets smaller
    assert _vol(de.offset_faces(holed, wall, 2)) == pytest.approx(60 * 60 * 5 - math.pi * 3**2 * 5, rel=1e-6)


def test_offset_zero_and_too_much_fail_clearly():
    box = _box()
    top = _faces(box, "plane", lambda f: f.normal[2] > 0.9)
    with pytest.raises(KernelError, match="不可為 0"):
        de.offset_faces(box, top, 0)
    with pytest.raises(KernelError):
        de.offset_faces(box, top, -50)


# -- move -----------------------------------------------------------------------------------------


def test_move_hole_walls_moves_the_hole():
    holed = _holed()
    wall = _faces(holed, "cylinder")
    moved = de.move_faces(holed, wall, translate=(8, 0, 0))
    assert _vol(moved) == pytest.approx(_vol(holed), rel=1e-6)
    assert _faces(moved, "cylinder", lambda f: abs(f.center[0] - 28) < 0.5)
    assert not _faces(moved, "cylinder", lambda f: abs(f.center[0] - 20) < 0.5)


def test_move_boss_by_translation_and_rotation():
    plate = _plate_with_boss()
    boss = _faces(plate, "cylinder") + _faces(plate, "plane", lambda f: abs(f.center[2] - 15) < 1e-6)
    moved = de.move_faces(plate, boss, translate=(10, 0, 0))
    assert _vol(moved) == pytest.approx(_vol(plate), rel=1e-6)
    assert _faces(moved, "cylinder", lambda f: abs(f.center[0] - 40) < 0.5)
    turned = de.move_faces(plate, boss, rotate=((30, 15, 0), (0, 0, 1), 90))  # the boss swings from (30, 30) to (15, 15)
    assert _faces(turned, "cylinder", lambda f: abs(f.center[0] - 15) < 0.5 and abs(f.center[1] - 15) < 0.5)


def test_move_planar_face_along_normal_is_an_offset_and_inplane_slide_is_refused():
    box = _box()
    top = _faces(box, "plane", lambda f: f.normal[2] > 0.9)
    assert _vol(de.move_faces(box, top, translate=(0, 0, -3))) == pytest.approx(40 * 30 * 7, rel=1e-9)
    with pytest.raises(KernelError, match="自己的平面內滑動"):
        de.move_faces(box, top, translate=(5, 0, 0))
    with pytest.raises(KernelError, match="都是 0"):
        de.move_faces(box, top)


def test_edits_touch_only_the_owning_body():
    first, second = _box(), _box(10, 10, 10).translate(cq.Vector(100, 0, 0))
    both = make_body_shape([first, second])
    top_of_second = _faces(both, "plane", lambda f: f.normal[2] > 0.9 and f.center[0] > 50)
    result = de.offset_faces(both, top_of_second, 5)
    volumes = sorted(round(_vol(s)) for s in result.Solids())
    assert volumes == [1500, 12000]
    mixed = _faces(both, "plane", lambda f: f.normal[2] > 0.9)
    with pytest.raises(KernelError, match="不同的本體"):
        de.offset_faces(both, mixed, 1)


# -- imported bodies ------------------------------------------------------------------------------


def test_step_round_trip_and_brep_text(tmp_path: Path):
    plate = _plate_with_boss()
    target = tmp_path / "part.step"
    export_step(plate, target)
    again = imported.read_cad_file(target)
    assert _vol(again) == pytest.approx(_vol(plate), rel=1e-6)
    text = imported.pack_shape(again)
    assert isinstance(text, str) and text.isascii()
    restored = imported.unpack_shape(text)
    assert _vol(restored) == pytest.approx(_vol(plate), rel=1e-6)
    assert len(restored.Faces()) == len(plate.Faces())


def test_iges_import(tmp_path: Path):
    target = tmp_path / "block.igs"
    writer = IGESControl_Writer()
    writer.AddShape(_holed().wrapped)
    writer.ComputeModel()
    assert writer.Write(str(target))
    again = imported.read_cad_file(target)
    assert _vol(again) == pytest.approx(_vol(_holed()), rel=1e-4)


def test_import_errors(tmp_path: Path):
    with pytest.raises(KernelError, match="不支援的檔案格式"):
        imported.read_cad_file(tmp_path / "x.dwg")
    with pytest.raises(KernelError, match="找不到檔案"):
        imported.read_cad_file(tmp_path / "missing.step")
    bad = tmp_path / "bad.step"
    bad.write_text("not a step file")
    with pytest.raises(KernelError):
        imported.read_cad_file(bad)
    with pytest.raises(KernelError, match="損毀"):
        imported.unpack_shape("AAAA")
