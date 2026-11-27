"""Sketches on faces and reference planes: the plane follows upstream changes."""

from __future__ import annotations

import json

import pytest

from shincad.core.session import Session
from shincad.kernel.references import face_plane_frame, face_reference
from shincad.kernel.topology import list_faces
from shincad.sketch.features import effective_sketch_data
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

BLOCK = (40.0, 30.0, 10.0)


def _block(session, pid, height=BLOCK[2]):
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, BLOCK[0], BLOCK[1])
    sk = session.execute(
        "feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    ).data["feature_id"]
    ex = session.execute(
        "feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": height}}
    ).data["feature_id"]
    return sk, ex


def _setup():
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    _, ex = _block(session, pid)
    return session, session.document.parts[0], pid, ex


def _face_sketch(session, part, pid, normal_z=1, circle=(20, 15, 5)):
    shape = part.shape
    index = next(
        f.index for f in list_faces(shape) if f.normal and f.normal[2] * normal_z > 0.9
    )
    frame = face_plane_frame(shape, index)
    sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir))
    sketch.add_circle_xy(*circle)
    ref = {"kind": "face", "selector": face_reference(shape, index)}
    r = session.execute(
        "feature_add",
        {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict(), "face_ref": ref}},
    )
    assert r.ok and r.data["state"] == "ok", r.data
    return r.data["feature_id"]


def test_sketch_on_top_face_then_cut_pocket_follows_the_block():
    session, part, pid, ex = _setup()
    sk = _face_sketch(session, part, pid)
    assert part.resolved[sk]["plane"]["origin"] == pytest.approx([0, 0, 10])
    cut = session.execute(
        "feature_add",
        {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 4, "mode": "cut", "reverse": True}},
    )
    assert cut.data["state"] == "ok", cut.data
    pocket = 3.141592653589793 * 25 * 4
    assert part.shape.Volume() == pytest.approx(40 * 30 * 10 - pocket, rel=1e-3)
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 20}})
    assert part.statuses[sk].state == "ok" and part.statuses[cut.data["feature_id"]].state == "ok"
    assert part.resolved[sk]["plane"]["origin"] == pytest.approx([0, 0, 20])
    assert part.shape.Volume() == pytest.approx(40 * 30 * 20 - pocket, rel=1e-3)


def test_boss_on_a_face_grows_away_from_the_solid():
    session, part, pid, _ = _setup()
    sk = _face_sketch(session, part, pid)
    r = session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 6}})
    assert r.data["state"] == "ok"
    bounds = part.shape.BoundingBox()
    assert bounds.zmax == pytest.approx(16) and bounds.zmin == pytest.approx(0)


def test_sketch_on_the_bottom_face_points_down():
    session, part, pid, _ = _setup()
    sk = _face_sketch(session, part, pid, normal_z=-1)
    plane = part.resolved[sk]["plane"]
    assert plane["origin"] == pytest.approx([0, 0, 0])
    r = session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 3}})
    assert part.shape.BoundingBox().zmin == pytest.approx(-3)


def test_sketch_on_a_side_face_has_a_vertical_y_axis():
    session, part, pid, _ = _setup()
    shape = part.shape
    index = next(f.index for f in list_faces(shape) if f.normal and f.normal[1] < -0.9)
    frame = face_plane_frame(shape, index)
    assert frame.y_dir == pytest.approx((0, 0, 1))
    sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir))
    sketch.add_circle_xy(20, 5, 3)
    ref = {"kind": "face", "selector": face_reference(shape, index)}
    sk = session.execute(
        "feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict(), "face_ref": ref}}
    ).data["feature_id"]
    r = session.execute(
        "feature_add",
        {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 8, "mode": "cut", "reverse": True}},
    )
    assert r.data["state"] == "ok", r.data
    assert part.shape.Volume() < 40 * 30 * 10


def test_face_that_disappears_flags_the_sketch_and_what_uses_it():
    session, part, pid, ex = _setup()
    sk = _face_sketch(session, part, pid)
    cut = session.execute(
        "feature_add",
        {"part_id": pid, "type": "extrude", "params": {"sketch": sk, "depth": 2, "mode": "cut", "reverse": True}},
    ).data["feature_id"]
    session.execute("feature_delete", {"part_id": pid, "feature_id": ex})
    assert part.statuses[sk].state == "error"
    assert "沒有可供參照的實體" in part.statuses[sk].message
    assert part.statuses[cut].state == "error"


def test_sketch_on_a_reference_plane_follows_the_offset():
    session, part, pid, ex = _setup()
    plane = session.execute(
        "feature_add",
        {"part_id": pid, "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "top"}, "offset": 30}},
    ).data["feature_id"]
    frame = part.resolved[plane]
    sketch = Sketch(SketchPlane(tuple(frame["origin"]), tuple(frame["x_dir"]), tuple(frame["y_dir"])))
    sketch.add_circle_xy(20, 15, 4)
    sk = session.execute(
        "feature_add",
        {
            "part_id": pid,
            "type": "sketch",
            "params": {"sketch": sketch.to_dict(), "face_ref": {"kind": "plane_feature", "feature": plane}},
        },
    ).data["feature_id"]
    assert part.resolved[sk]["plane"]["origin"] == pytest.approx([0, 0, 30])
    session.execute("feature_edit", {"part_id": pid, "feature_id": plane, "params": {"offset": 12}})
    assert part.resolved[sk]["plane"]["origin"] == pytest.approx([0, 0, 12])
    # the 3D data other code draws is the resolved plane, not the stored one
    stored = part.find(sk).params
    assert effective_sketch_data(stored, part.resolved[sk])["plane"]["origin"] == pytest.approx([0, 0, 12])
    assert stored["sketch"]["plane"]["origin"] == pytest.approx([0, 0, 30])


def test_bad_face_ref_is_an_error_not_a_crash():
    session, part, pid, _ = _setup()
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(5, 5, 2)
    r = session.execute(
        "feature_add",
        {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict(), "face_ref": {"kind": "nope"}}},
    )
    assert r.ok and r.data["state"] == "error" and "face_ref" in r.data["message"]


def test_old_sketch_without_face_ref_is_unchanged():
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("front"))
    sketch.add_rectangle(0, 0, 10, 10)
    r = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    part = session.document.parts[0]
    assert r.data["state"] == "ok" and part.resolved == {}
    ex = session.execute(
        "feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": r.data["feature_id"], "depth": 5}}
    )
    assert ex.data["state"] == "ok"
    assert part.shape.BoundingBox().ymin == pytest.approx(-5)  # front normal is -Y


def test_tool_schema_documents_face_ref():
    from shincad.core.features import get_feature_type

    sketch = get_feature_type("sketch")
    text = json.dumps(sketch.documented_schema(), ensure_ascii=False)
    assert "face_ref" in text and "plane_feature" in text and "reverse" in text
