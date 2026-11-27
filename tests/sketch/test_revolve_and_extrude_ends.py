"""revolve feature and the extrude completions (up_to, direction_ref, thin)."""

from __future__ import annotations

import math

import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _new():
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], pid


def _sketch(session, pid, build, plane="front"):
    sketch = Sketch(SketchPlane.named(plane))
    build(sketch)
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert r.ok, r.message
    return r.data["feature_id"]


def _add(session, pid, type_name, params):
    return session.execute("feature_add", {"part_id": pid, "type": type_name, "params": params})


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _profile_with_axis(x0, x1, height=40.0, axis=True):
    def build(sk: Sketch):
        sk.add_rectangle(x0, 0, x1, height)
        if axis:
            sk.add_line_xy(0, -5, 0, height + 5, construction=True)

    return build


# -- revolve -----------------------------------------------------------------------------------


def test_revolve_full_cylinder_and_tube():
    session, part, pid = _new()
    sk = _sketch(session, pid, _profile_with_axis(0, 10))
    r = _add(session, pid, "revolve", {"sketch": sk})
    assert r.data["state"] == "ok", r.data["message"]
    assert _vol(part) == pytest.approx(math.pi * 100 * 40, rel=1e-6)

    s2, p2, pid2 = _new()
    sk2 = _sketch(s2, pid2, _profile_with_axis(5, 10))
    r = _add(s2, pid2, "revolve", {"sketch": sk2})
    assert r.data["state"] == "ok"
    assert _vol(p2) == pytest.approx(math.pi * 75 * 40, rel=1e-6)


def test_revolve_partial_angles_and_directions():
    full = math.pi * 100 * 40
    session, part, pid = _new()
    sk = _sketch(session, pid, _profile_with_axis(0, 10))
    one = _add(session, pid, "revolve", {"sketch": sk, "angle": 90})
    assert one.data["state"] == "ok"
    assert _vol(part) == pytest.approx(full / 4, rel=1e-6)

    s2, p2, pid2 = _new()
    sk2 = _sketch(s2, pid2, _profile_with_axis(0, 10))
    mid = _add(s2, pid2, "revolve", {"sketch": sk2, "angle": 90, "direction": "mid_plane"})
    assert mid.data["state"] == "ok"
    assert _vol(p2) == pytest.approx(full / 4, rel=1e-6)
    box = p2.shape.BoundingBox()
    assert box.ymin == pytest.approx(-box.ymax, abs=1e-4)  # symmetric about the front plane

    s3, p3, pid3 = _new()
    sk3 = _sketch(s3, pid3, _profile_with_axis(0, 10))
    two = _add(s3, pid3, "revolve", {"sketch": sk3, "angle": 90, "direction": "two_way", "angle2": 180})
    assert two.data["state"] == "ok"
    assert _vol(p3) == pytest.approx(full * 270 / 360, rel=1e-6)

    s4, p4, pid4 = _new()
    sk4 = _sketch(s4, pid4, _profile_with_axis(0, 10))
    flipped = _add(s4, pid4, "revolve", {"sketch": sk4, "angle": 90, "reverse": True})
    assert flipped.data["state"] == "ok"
    assert p4.shape.BoundingBox().ymax * p4.shape.BoundingBox().ymin == pytest.approx(0, abs=1e-4)
    assert (p4.shape.BoundingBox().ymax > 1) != (part.shape.BoundingBox().ymax > 1)


def test_revolve_vase_with_a_slanted_profile_matches_pappus():
    points = [(0, 0), (15, 0), (10, 30), (12, 40), (0, 40)]

    def build(sk: Sketch):
        ids = [sk.add_point(x, y) for x, y in points]
        for a, b in zip(ids, ids[1:] + ids[:1]):
            sk.add_line(a, b)
        sk.add_line_xy(0, -5, 0, 45, construction=True)

    session, part, pid = _new()
    sk = _sketch(session, pid, build)
    r = _add(session, pid, "revolve", {"sketch": sk})
    assert r.data["state"] == "ok", r.data["message"]
    # shoelace area and the volume of revolution about the Z axis: V = pi * integral x^2 dy (polygon formula)
    volume = 0.0
    n = len(points)
    for i in range(n):
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % n]
        volume += math.pi / 3.0 * (x1 * x1 + x1 * x2 + x2 * x2) * (y2 - y1)
    assert _vol(part) == pytest.approx(abs(volume), rel=1e-6)


def test_revolve_profile_crossing_the_axis_is_rejected():
    session, part, pid = _new()
    sk = _sketch(session, pid, _profile_with_axis(-5, 10))
    r = _add(session, pid, "revolve", {"sketch": sk})
    assert r.data["state"] == "error" and "跨過旋轉軸" in r.data["message"]


def test_revolve_axis_selection_and_errors():
    session, part, pid = _new()
    no_axis = _sketch(session, pid, _profile_with_axis(0, 10, axis=False))
    r = _add(session, pid, "revolve", {"sketch": no_axis})
    assert r.data["state"] == "error" and "旋轉軸" in r.data["message"]
    r = _add(session, pid, "revolve", {"sketch": no_axis, "axis": {"kind": "datum_axis", "name": "z"}})
    assert r.data["state"] == "ok"
    assert _vol(part) == pytest.approx(math.pi * 100 * 40, rel=1e-6)

    s2, p2, pid2 = _new()
    two = _sketch(s2, pid2, lambda sk: (_profile_with_axis(0, 10)(sk), sk.add_line_xy(20, 0, 20, 40, construction=True)))
    r = _add(s2, pid2, "revolve", {"sketch": two})
    assert r.data["state"] == "error" and "2 條建構線" in r.data["message"]
    sketch = s2.document.parts[0].features[0].params["sketch"]
    lines = [e["id"] for e in sketch["entities"] if e["kind"] == "line" and e["construction"]]
    r = _add(s2, pid2, "revolve", {"sketch": two, "axis": {"kind": "sketch_line", "line": lines[0]}})
    assert r.data["state"] == "ok"
    r = _add(s2, pid2, "revolve", {"sketch": two, "axis": {"kind": "sketch_line", "line": "nope"}})
    assert r.data["state"] == "error"
    r = _add(s2, pid2, "revolve", {"sketch": two, "axis": {"kind": "datum_axis", "name": "z"}, "angle": 400})
    assert r.data["state"] == "error" and "360" in r.data["message"]


def test_revolve_cut_removes_a_groove_and_survives_rebuild(tmp_path):
    session, part, pid = _new()
    base = _sketch(session, pid, lambda sk: sk.add_rectangle(-20, -20, 20, 20), plane="top")
    ex = _add(session, pid, "extrude", {"sketch": base, "depth": 40}).data["feature_id"]
    groove = _sketch(session, pid, _profile_with_axis(10, 25, height=40))  # front plane: x 10..25, z 0..40
    r = _add(session, pid, "revolve", {"sketch": groove, "mode": "cut", "axis": {"kind": "datum_axis", "name": "z"}})
    assert r.data["state"] == "ok", r.data["message"]
    fid = r.data["feature_id"]
    assert _vol(part) < 40 * 40 * 40
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 30}})
    assert part.statuses[fid].state == "ok"
    path = tmp_path / "rev.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    loaded.rebuild_all()
    assert loaded.parts[0].statuses[fid].state == "ok"
    assert _vol(loaded.parts[0]) == pytest.approx(_vol(part), rel=1e-9)


def test_revolve_thin_feature():
    session, part, pid = _new()
    sk = _sketch(session, pid, _profile_with_axis(5, 10))
    r = _add(session, pid, "revolve", {"sketch": sk, "thin": True, "thin_thickness": 1})
    assert r.data["state"] == "ok", r.data["message"]
    expected = math.pi * (100 - 25) * 40 - math.pi * (81 - 36) * 38
    assert _vol(part) == pytest.approx(expected, rel=1e-6)
    r = _add(session, pid, "revolve", {"sketch": sk, "thin": True})
    assert r.data["state"] == "error" and "thin_thickness" in r.data["message"]


# -- extrude completions -----------------------------------------------------------------------


def _block(session, pid, height=20.0):
    base = _sketch(session, pid, lambda sk: sk.add_rectangle(0, 0, 40, 30), plane="top")
    return _add(session, pid, "extrude", {"sketch": base, "depth": height}).data["feature_id"]


def _circle_on_top(session, pid, cx=100.0, cy=100.0, r=5.0):
    return _sketch(session, pid, lambda sk: sk.add_circle_xy(cx, cy, r), plane="top")


def test_extrude_up_to_a_face_follows_the_target():
    session, part, pid = _new()
    ex = _block(session, pid, 20)
    top = next(f.index for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
    ref = {"kind": "face", "selector": face_reference(part.shape, top)}
    circle = _circle_on_top(session, pid)
    r = _add(session, pid, "extrude", {"sketch": circle, "end": "up_to", "up_to": ref})
    assert r.data["state"] == "ok", r.data["message"]
    assert _vol(part) == pytest.approx(40 * 30 * 20 + math.pi * 25 * 20, rel=1e-6)
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 35}})
    assert part.statuses[r.data["feature_id"]].state == "ok"
    assert _vol(part) == pytest.approx(40 * 30 * 35 + math.pi * 25 * 35, rel=1e-6)


def test_extrude_up_to_a_tilted_plane_is_trimmed():
    session, part, pid = _new()
    plane = _add(
        session,
        pid,
        "ref_plane",
        {"base": {"kind": "datum", "name": "top"}, "mode": "angle", "axis": {"kind": "datum_axis", "name": "y"}, "angle": -30},
    ).data["feature_id"]
    sk = _sketch(session, pid, lambda s: s.add_rectangle(20, 0, 30, 10), plane="top")
    r = _add(session, pid, "extrude", {"sketch": sk, "end": "up_to", "up_to": {"kind": "plane_feature", "feature": plane}})
    assert r.data["state"] == "ok", r.data["message"]
    assert _vol(part) == pytest.approx(10 * math.tan(math.radians(30)) * (30**2 - 20**2) / 2, rel=1e-6)


def test_extrude_up_to_errors():
    session, part, pid = _new()
    sk = _sketch(session, pid, lambda s: s.add_rectangle(0, 0, 10, 10), plane="top")
    r = _add(session, pid, "extrude", {"sketch": sk, "end": "up_to"})
    assert r.data["state"] == "error" and "up_to" in r.data["message"]
    r = _add(session, pid, "extrude", {"sketch": sk, "end": "up_to", "up_to": {"kind": "datum", "name": "front"}})
    assert r.data["state"] == "error" and "平行" in r.data["message"]
    r = _add(session, pid, "extrude", {"sketch": sk, "end": "up_to", "up_to": {"kind": "datum", "name": "top"}})
    assert r.data["state"] == "error" and "前方" in r.data["message"]


def test_extrude_direction_reference_and_through_all():
    session, part, pid = _new()
    sk = _sketch(session, pid, lambda s: s.add_rectangle(0, 0, 10, 10), plane="front")
    r = _add(session, pid, "extrude", {"sketch": sk, "depth": 7, "direction_ref": {"kind": "datum_axis", "name": "y"}})
    assert r.data["state"] == "ok", r.data["message"]
    box = part.shape.BoundingBox()
    assert box.ymin == pytest.approx(0, abs=1e-6) and box.ymax == pytest.approx(7)  # front normal is -Y; +Y asked
    r = _add(session, pid, "extrude", {"sketch": sk, "depth": 7, "direction_ref": {"kind": "datum_axis", "name": "x"}})
    assert r.data["state"] == "error" and "平行" in r.data["message"]
    r = _add(session, pid, "extrude", {"sketch": sk, "depth": 3, "direction_ref": {"kind": "datum", "name": "right"}})
    assert r.data["state"] == "error" and "平行" in r.data["message"]
    # a plane reference gives its normal: the top datum plane is parallel to nothing here
    other = _sketch(session, pid, lambda s: s.add_rectangle(30, 0, 40, 10), plane="front")
    r = _add(session, pid, "extrude", {"sketch": other, "depth": 3, "direction_ref": {"kind": "datum", "name": "front"}})
    assert r.data["state"] == "ok"
    r = _add(session, pid, "extrude", {"sketch": other, "end": "through_all", "mode": "cut", "direction_ref": {"kind": "datum_axis", "name": "z"}})
    assert r.data["state"] == "error"


def test_extrude_thin_feature():
    session, part, pid = _new()
    circle = _sketch(session, pid, lambda s: s.add_circle_xy(0, 0, 10), plane="top")
    r = _add(session, pid, "extrude", {"sketch": circle, "depth": 5, "thin": True, "thin_thickness": 2})
    assert r.data["state"] == "ok", r.data["message"]
    assert _vol(part) == pytest.approx(math.pi * (100 - 64) * 5, rel=1e-6)
    for side, inner, outer in (("outside", 10, 12), ("mid", 9, 11)):
        s2, p2, pid2 = _new()
        c2 = _sketch(s2, pid2, lambda s: s.add_circle_xy(0, 0, 10), plane="top")
        r = _add(s2, pid2, "extrude", {"sketch": c2, "depth": 5, "thin": True, "thin_thickness": 2, "thin_side": side})
        assert r.data["state"] == "ok", r.data["message"]
        assert _vol(p2) == pytest.approx(math.pi * (outer**2 - inner**2) * 5, rel=1e-6)
    r = _add(session, pid, "extrude", {"sketch": circle, "depth": 5, "thin": True, "thin_thickness": 20})
    assert r.data["state"] == "error" and "太大" in r.data["message"]


def test_extrude_symmetric_and_two_sided_still_work():
    session, part, pid = _new()
    sk = _sketch(session, pid, lambda s: s.add_rectangle(0, 0, 10, 10), plane="top")
    assert _add(session, pid, "extrude", {"sketch": sk, "end": "symmetric", "depth": 8}).data["state"] == "ok"
    box = part.shape.BoundingBox()
    assert box.zmin == pytest.approx(-4) and box.zmax == pytest.approx(4)
