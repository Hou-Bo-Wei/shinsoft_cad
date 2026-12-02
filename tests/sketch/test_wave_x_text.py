"""Wave X: sketch text (文字) - entity model, outlines, extrusion and the AI schema."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.kernel.volume import measure_volume
from shincad.sketch import text as text_engine
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch, Text
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import sketch_to_faces

pytestmark = pytest.mark.skipif(
    text_engine.DEFAULT_FONT not in text_engine.available_fonts() and not text_engine.available_fonts(),
    reason="no TrueType font installed",
)

HAS_CJK = text_engine.font_has_glyph("Microsoft JhengHei", "中")


def _sketch(text="ABC", **style) -> tuple[Sketch, str]:
    sk = Sketch(SketchPlane.named("top"))
    tid, _ = sk.add_text_xy(2.0, 3.0, text, **style)
    return sk, tid


def _area(faces) -> float:
    return sum(f.Area() for f in faces)


# -- entity ---------------------------------------------------------------------------------------


def test_text_is_an_entity_with_an_anchor_point():
    sk, tid = _sketch("Hi", height=8)
    entity = sk.get(tid)
    assert isinstance(entity, Text) and entity.kind == "text" and entity.height == 8
    assert sk.point_ids_of(tid) == [entity.anchor]
    assert (sk.get(entity.anchor).x, sk.get(entity.anchor).y) == (2.0, 3.0)
    assert sk.texts == [entity]


def test_text_roundtrips_through_a_dict_and_keeps_all_style_fields():
    sk, tid = _sketch("A\nB", height=7, font="Arial", angle=30, bold=True, italic=True, width_factor=80,
                      spacing=120, halign="center")
    again = Sketch.from_dict(sk.to_dict())
    assert again.get(tid) == sk.get(tid)
    assert again.to_dict() == sk.to_dict()


@pytest.mark.parametrize(
    "style",
    [{"height": 0}, {"width_factor": 0}, {"spacing": -1}, {"halign": "top"}, {"bold": "yes"}, {"font": 3}],
)
def test_invalid_style_is_rejected(style):
    sk = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError):
        sk.add_text_xy(0, 0, "A", **style)
    assert not sk.entities  # nothing was left behind


def test_blank_text_is_rejected():
    sk = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError):
        sk.add_text_xy(0, 0, "   ")


def test_deleting_the_text_removes_its_anchor_and_deleting_the_anchor_removes_the_text():
    sk, tid = _sketch("A")
    removed = sk.remove_entity(tid)
    assert tid in removed and not sk.entities
    sk, tid = _sketch("A")
    sk.remove_entity(sk.get(tid).anchor)
    assert not sk.entities


def test_deleting_the_curve_keeps_the_text_as_straight_text():
    sk = Sketch(SketchPlane.named("top"))
    line, *_ = sk.add_line_xy(0, 0, 50, 0)
    tid, _ = sk.add_text_xy(0, 0, "AB", curve=line)
    sk.remove_entity(line)
    assert sk.get(tid).curve == ""


def test_a_text_curve_must_exist():
    sk = Sketch(SketchPlane.named("top"))
    with pytest.raises(SketchError):
        sk.add_text_xy(0, 0, "A", curve="line9")
    data = _sketch("A")[0].to_dict()
    data["entities"][-1]["curve"] = "nope"
    with pytest.raises(SketchError):
        Sketch.from_dict(data)


def test_an_older_record_without_style_keys_loads_with_defaults():
    sk, tid = _sketch("A")
    data = sk.to_dict()
    record = next(e for e in data["entities"] if e["kind"] == "text")
    for key in list(record):
        if key not in ("kind", "id", "anchor", "text"):
            del record[key]
    entity = Sketch.from_dict(data).get(tid)
    assert entity.height == 10.0 and entity.halign == "left" and entity.font == ""


# -- outlines -------------------------------------------------------------------------------------


def test_each_glyph_with_a_hole_is_one_face_and_the_height_scales_the_area():
    sk, tid = _sketch("AB", height=10)
    faces = text_engine.text_faces(sk, sk.get(tid))
    assert len(faces) == 2  # A and B have counters but each is one face with holes
    assert any(f.innerWires() for f in faces)
    small = _area(faces)
    sk2, tid2 = _sketch("AB", height=20)
    assert _area(text_engine.text_faces(sk2, sk2.get(tid2))) == pytest.approx(small * 4, rel=1e-3)


def test_the_text_starts_at_the_anchor_and_a_space_only_advances():
    sk, tid = _sketch("A", height=10)
    x0, y0, x1, y1 = text_engine.text_bbox(sk, sk.get(tid))
    assert 2.0 <= x0 < 3.5 and y0 == pytest.approx(3.0, abs=0.2)  # on the baseline at (2, 3)
    assert 5.0 < y1 - y0 < 9.0
    sk2, tid2 = _sketch("A A", height=10)
    boxes = [f.BoundingBox() for f in text_engine.text_faces(sk2, sk2.get(tid2))]
    assert len(boxes) == 2 and boxes[1].xmin > boxes[0].xmax + 2.0


def test_angle_rotates_about_the_anchor():
    sk, tid = _sketch("A", height=10, angle=90)
    x0, y0, x1, y1 = text_engine.text_bbox(sk, sk.get(tid))
    assert y1 - y0 > x1 - x0 - 1.0 and x1 <= 2.5  # now runs upwards, glyph body to the left of the anchor


def test_halign_center_and_right_shift_the_text():
    base = text_engine.text_bbox(*_pair(_sketch("ABC", height=10)))
    centre = text_engine.text_bbox(*_pair(_sketch("ABC", height=10, halign="center")))
    right = text_engine.text_bbox(*_pair(_sketch("ABC", height=10, halign="right")))
    width = base[2] - base[0]
    assert centre[0] == pytest.approx(base[0] - width / 2, abs=width * 0.2)
    assert right[2] == pytest.approx(2.0, abs=1.5) and right[0] < base[0] - width * 0.8


def _pair(result):
    sk, tid = result
    return sk, sk.get(tid)


def test_two_lines_stack_downwards():
    one = text_engine.text_bbox(*_pair(_sketch("A", height=10)))
    two = text_engine.text_bbox(*_pair(_sketch("A\nA", height=10)))
    assert two[3] == pytest.approx(one[3], abs=1e-6) and two[1] < one[1] - 9.0


def test_width_factor_and_spacing_widen_the_text():
    base = text_engine.text_bbox(*_pair(_sketch("ABC")))
    wide = text_engine.text_bbox(*_pair(_sketch("ABC", width_factor=200)))
    spaced = text_engine.text_bbox(*_pair(_sketch("ABC", spacing=200)))
    assert wide[2] - wide[0] > 1.7 * (base[2] - base[0])
    assert spaced[2] - spaced[0] > 1.3 * (base[2] - base[0])


def test_bold_has_more_ink_than_regular():
    regular = _area(text_engine.text_faces(*_pair(_sketch("HIL"))))
    bold = _area(text_engine.text_faces(*_pair(_sketch("HIL", bold=True))))
    assert bold > regular * 1.05


def test_italic_slants_the_glyphs():
    upright = text_engine.text_bbox(*_pair(_sketch("I", font="Microsoft JhengHei")))
    slanted = text_engine.text_bbox(*_pair(_sketch("I", font="Microsoft JhengHei", italic=True)))
    assert slanted[2] - slanted[0] > upright[2] - upright[0]


@pytest.mark.skipif(not HAS_CJK, reason="no CJK font installed")
def test_chinese_characters_are_drawn_even_from_a_latin_font():
    assert not text_engine.font_has_glyph("Arial", "中")
    sk, tid = _sketch("中文", font="Arial", height=10)
    faces = text_engine.text_faces(sk, sk.get(tid))
    assert len(faces) >= 2 and _area(faces) > 20.0
    x0, y0, x1, y1 = text_engine.text_bbox(sk, sk.get(tid))
    assert 12.0 < x1 - x0 < 24.0  # two CJK characters of about the font height each


def test_unknown_font_falls_back_to_an_installed_one():
    sk, tid = _sketch("AB", font="No Such Font 123")
    assert len(text_engine.text_faces(sk, sk.get(tid))) == 2


def test_text_loops_are_closed_polylines_of_the_glyph_contours():
    sk, tid = _sketch("AO", height=10)
    loops = text_engine.text_loops(sk, sk.get(tid))
    assert len(loops) == 4  # outer + counter of A, outer + counter of O
    assert all(loop[0] == loop[-1] and len(loop) > 3 for loop in loops)


def test_text_along_a_circle_keeps_the_glyphs_at_the_curve_radius():
    sk = Sketch(SketchPlane.named("top"))
    circle, centre = sk.add_circle_xy(0, 0, 30)
    tid, _ = sk.add_text_xy(30, 0, "ABCDEF", height=6, curve=circle)
    faces = text_engine.text_faces(sk, sk.get(tid))
    assert len(faces) >= 6
    for face in faces:  # baseline on the circle, glyphs stand 0..6 mm inside it (text sits left of the travel direction)
        c = face.Center()
        assert 22.0 < math.hypot(c.x, c.y) < 31.0
    # the glyphs are spread round the circle, not laid on a straight line
    angles = sorted(math.atan2(f.Center().y, f.Center().x) for f in faces)
    assert angles[-1] - angles[0] > 0.5
    flipped = Sketch.from_dict(sk.to_dict())
    flipped.replace_entity(Text(**{**flipped.get(tid).__dict__, "flip": True}))
    radii = [math.hypot(f.Center().x, f.Center().y) for f in text_engine.text_faces(flipped, flipped.get(tid))]
    assert all(r > 29.0 for r in radii)  # the other way round the glyphs stand outside


def test_the_anchor_slides_the_text_along_the_curve():
    sk = Sketch(SketchPlane.named("top"))
    line, *_ = sk.add_line_xy(0, 0, 100, 0)
    tid, pid = sk.add_text_xy(0, 5, "AB", height=8, curve=line)
    first = text_engine.text_bbox(sk, sk.get(tid))
    sk.move_point(pid, 40, 5)
    moved = text_engine.text_bbox(sk, sk.get(tid))
    assert moved[0] == pytest.approx(first[0] + 40, abs=1e-6)
    assert first[1] == pytest.approx(0.0, abs=0.2)  # on the line (baseline y = 0), not at the anchor's y = 5


def test_text_bbox_is_part_of_the_sketch_bounding_box():
    sk, tid = _sketch("ABCDEFGH", height=10)
    box = sk.bounding_box()
    assert box[2] > 40.0


# -- faces for features ------------------------------------------------------------------------------


def test_sketch_to_faces_returns_the_glyph_faces_on_the_sketch_plane():
    sk = Sketch(SketchPlane(origin=(0, 0, 10), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    sk.add_text_xy(1, 1, "AB", height=10)
    faces = sketch_to_faces(sk)
    assert len(faces) == 2
    for face in faces:
        assert face.Center().z == pytest.approx(10.0)
        assert face.normalAt().z > 0.99


def test_construction_text_makes_no_faces_and_text_is_not_a_profile_loop():
    sk, tid = _sketch("AB")
    sk.replace_entity(Text(**{**sk.get(tid).__dict__, "construction": True}))
    assert sketch_to_faces(sk) == []


def test_text_and_a_rectangle_in_one_sketch_give_both():
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 80, 30)
    sk.add_text_xy(5, 8, "AB", height=10)
    assert len(sketch_to_faces(sk)) == 3


# -- features ----------------------------------------------------------------------------------------


def _part_with_block():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    base = Sketch(SketchPlane.named("top"))
    base.add_rectangle(0, 0, 80, 40)
    sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": base.to_dict()}}).data["feature_id"]
    result = session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": 10}})
    assert result.data["state"] == "ok", result.data
    return session, session.document.parts[0], part_id


def _text_sketch_on_top(text, **style):
    sk = Sketch(SketchPlane(origin=(0, 0, 10), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    sk.add_text_xy(6, 14, text, **style)
    return sk


def test_extruding_text_up_embosses_it_and_cutting_engraves_it():
    session, part, part_id = _part_with_block()
    block = measure_volume(part.shape).value
    sk = _text_sketch_on_top("ShinCAD", height=12)
    ink = _area(sketch_to_faces(sk))
    sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}}).data["feature_id"]
    boss = session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": 2}})
    assert boss.data["state"] == "ok", boss.data
    assert measure_volume(part.shape).value == pytest.approx(block + ink * 2, rel=1e-3)
    session.execute("feature_delete", {"part_id": part_id, "feature_id": boss.data["feature_id"]})
    cut = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": 1.5, "mode": "cut", "reverse": True}},
    )
    assert cut.data["state"] == "ok", cut.data
    assert measure_volume(part.shape).value == pytest.approx(block - ink * 1.5, rel=1e-3)


@pytest.mark.skipif(not HAS_CJK, reason="no CJK font installed")
def test_engraved_chinese_text_removes_material():
    session, part, part_id = _part_with_block()
    block = measure_volume(part.shape).value
    sk = _text_sketch_on_top("新漢電腦", height=14)
    sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}}).data["feature_id"]
    cut = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": 1.0, "mode": "cut", "reverse": True}},
    )
    assert cut.data["state"] == "ok", cut.data
    removed = block - measure_volume(part.shape).value
    assert 20.0 < removed < 400.0
    assert len(part.shape.Solids()) == 1


def test_the_sketch_feature_accepts_text_records_and_describes_them_for_the_assistant():
    from shincad.core.features import get_feature_type

    schema = get_feature_type("sketch").documented_schema()
    description = schema["properties"]["sketch"]["properties"]["entities"]["description"]
    assert "text {kind, id, anchor, text" in description
    session, part, part_id = _part_with_block()
    sk = _text_sketch_on_top("OK")
    result = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}})
    assert result.data["state"] == "ok", result.data
