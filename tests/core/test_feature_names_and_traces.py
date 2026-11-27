"""Default feature names follow SolidWorks terms; the part remembers the shape before each feature."""

from __future__ import annotations

import pytest

from shincad.core.document import Part
from shincad.core.features import Feature
from shincad.core.session import Session
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params, name=""):
    result = session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})
    assert result.ok, result.message
    return result.data["feature_id"]


def _rect(session, part_id, size=40.0):
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, size, size)
    return _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})


def test_extrude_names_follow_the_mode_and_count_per_name():
    session, part, part_id = _session()
    sk = _rect(session, part_id)
    _add(session, part_id, "extrude", {"sketch": sk, "depth": 10})
    _add(session, part_id, "extrude", {"sketch": sk, "depth": 5})
    _add(session, part_id, "extrude", {"sketch": sk, "depth": 2, "mode": "cut", "end": "through_all_both"})
    assert [f.name for f in part.features if f.type == "extrude"] == ["伸長填料1", "伸長填料2", "伸長除料1"]


def test_revolve_and_other_types_use_their_terms():
    session, part, part_id = _session()
    sketch = Sketch(SketchPlane.named("front"))
    sketch.add_rectangle(5, 0, 15, 20)
    sketch.add_line_xy(0, -5, 0, 25, construction=True)
    sk = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "revolve", {"sketch": sk})
    assert part.features[-1].name == "旋轉填料1"
    assert part.features[-1].name == "旋轉填料1"


def test_numbering_skips_names_already_in_use_and_explicit_names_are_kept():
    session, part, part_id = _session()
    sk = _rect(session, part_id)
    first = _add(session, part_id, "extrude", {"sketch": sk, "depth": 10})
    _add(session, part_id, "extrude", {"sketch": sk, "depth": 4})
    session.execute("feature_delete", {"part_id": part_id, "feature_id": first})
    _add(session, part_id, "extrude", {"sketch": sk, "depth": 3})
    names = [f.name for f in part.features if f.type == "extrude"]
    assert names == ["伸長填料2", "伸長填料3"]
    _add(session, part_id, "extrude", {"sketch": sk, "depth": 1}, name="底座")
    assert part.features[-1].name == "底座"


def test_old_files_keep_their_names():
    part = Part("p1", "p")
    part.features.append(Feature("f1", "extrude", "拉伸1", {"sketch": "x", "depth": 1}))
    restored = Part.from_dict(part.to_dict())
    assert restored.features[0].name == "拉伸1"


def test_display_label_depends_on_the_mode():
    from shincad.core.features import get_feature_type

    extrude = get_feature_type("extrude")
    assert extrude.display_label({"mode": "cut"}) == "伸長除料"
    assert extrude.display_label({}) == "伸長填料"
    assert get_feature_type("fillet").display_label({}) == "圓角"


def test_part_remembers_the_shape_before_each_feature():
    session, part, part_id = _session()
    sk = _rect(session, part_id)
    extrude = _add(session, part_id, "extrude", {"sketch": sk, "depth": 10})
    top = next(f for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
    hole = _add(
        session, part_id, "hole",
        {"face": {"kind": "face", "selector": face_reference(part.shape, top.index)},
         "points": [[20, 20]], "diameter": 6, "end": "through_all"},
    )
    assert part.shape_before(sk) is None
    assert part.shape_before(extrude) is None
    before_hole = part.shape_before(hole)
    assert measure_volume(before_hole).value == pytest.approx(40 * 40 * 10)
    assert len(before_hole.Faces()) == 6
    assert len(part.shape.Faces()) == 7
    assert set(part.traces) == {extrude, hole}  # sketches produce no geometry
    assert part.traces[hole][0] is before_hole and part.traces[hole][1] is part.shape
