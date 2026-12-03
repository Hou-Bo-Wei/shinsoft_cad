"""Wave AC: the weldment kernel — profile library, members with corner treatment, trim/extend, end caps, gussets."""

from __future__ import annotations

import json
import math

import cadquery
import pytest

from shincad.kernel import weld_profiles as wp
from shincad.kernel import weldment as wd
from shincad.kernel.errors import KernelError

A, B, C, D = (0, 0, 0), (1000, 0, 0), (1000, 600, 0), (0, 600, 0)
TUBE = "40x40x3"


def _spec(type_id="square_tube", size=TUBE):
    return wp.get_profile(type_id, size)


def _frame(corner="miter", gap=0.0, spec=None):
    spec = spec or _spec()
    return [wd.MemberInput(a, b, spec, corner=corner, gap=gap) for a, b in ((A, B), (B, C), (C, D), (D, A))]


# -- profile library -------------------------------------------------------------------------------------------------


def test_library_has_all_the_section_families_with_sizes():
    kinds = dict(wp.profile_types())
    assert kinds == {
        "square_tube": "方管", "rect_tube": "矩形管", "pipe": "圓管", "angle": "角鋼", "channel": "C 型鋼",
        "h_beam": "H 型鋼", "i_beam": "I 型鋼",
    }
    for type_id in kinds:
        assert len(wp.sizes_of(type_id)) >= 4


@pytest.mark.parametrize(
    "type_id,size,area",
    [
        ("square_tube", "40x40x3", 40 * 40 - 34 * 34),
        ("rect_tube", "60x40x3", 60 * 40 - 54 * 34),
        ("pipe", "48.6x3.5", math.pi * (48.6 ** 2 - 41.6 ** 2) / 4),
        ("angle", "50x50x6", 50 * 6 + 44 * 6),
        ("channel", "100x50x5x7.5", 50 * 7.5 * 2 + (100 - 15) * 5),
        ("h_beam", "150x150x7x10", 150 * 10 * 2 + 130 * 7),
    ],
)
def test_profile_area_matches_the_hand_calculation(type_id, size, area):
    spec = wp.get_profile(type_id, size)
    assert wp.profile_area(spec) == pytest.approx(area, rel=1e-9)
    face = wp.profile_face(spec, (0, 0, 0), (1, 0, 0))
    assert face.Area() == pytest.approx(area, rel=1e-6)


def test_unknown_profile_or_size_names_the_choices():
    with pytest.raises(KernelError, match="方管"):
        wp.get_profile("square_tube", "1x1x1")
    with pytest.raises(KernelError, match="square_tube"):
        wp.get_profile("nope", "40x40x3")


def test_anchor_points_and_orientation():
    spec = wp.get_profile("angle", "50x50x6")
    assert wp.anchor_point(spec, "center") == (25, 25)
    assert wp.anchor_point(spec, "bl") == (0, 0) and wp.anchor_point(spec, "tr") == (50, 50)
    # the pierce point sits on the member axis: the 'bl' corner of the angle is at the axis
    face = wp.profile_face(spec, (0, 0, 0), (1, 0, 0), pierce="bl")
    box = face.BoundingBox()
    assert (box.ymin, box.zmin) == pytest.approx((0, 0), abs=1e-9) or (box.ymax, box.zmax) == pytest.approx((0, 0), abs=1e-9)
    rotated = wp.profile_face(wp.get_profile("rect_tube", "60x40x3"), (0, 0, 0), (1, 0, 0), rotation=90)
    box = rotated.BoundingBox()
    assert (box.ymax - box.ymin, box.zmax - box.zmin) == pytest.approx((40, 60), abs=1e-6)
    plain = wp.profile_face(wp.get_profile("rect_tube", "60x40x3"), (0, 0, 0), (1, 0, 0)).BoundingBox()
    assert (plain.ymax - plain.ymin, plain.zmax - plain.zmin) == pytest.approx((60, 40), abs=1e-6)


def test_user_library_file_adds_and_overrides(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    path.write_text(
        json.dumps(
            {
                "types": [
                    {"id": "square_tube", "sizes": {"15x15x1.5": {"w": 15, "h": 15, "t": 1.5}}},
                    {
                        "id": "my_flat", "label": "扁鐵", "shape": "outline",
                        "sizes": {"30x5": {"outer": [[0, 0], [30, 0], [30, 5], [0, 5]]}},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SHINCAD_WELD_PROFILES", str(path))
    wp.reset_library_cache()
    try:
        assert "15x15x1.5" in wp.sizes_of("square_tube") and "40x40x3" in wp.sizes_of("square_tube")
        flat = wp.get_profile("my_flat", "30x5")
        assert wp.profile_area(flat) == pytest.approx(150)
        assert ("my_flat", "扁鐵") in wp.profile_types()
    finally:
        monkeypatch.delenv("SHINCAD_WELD_PROFILES")
        wp.reset_library_cache()
    assert "my_flat" not in dict(wp.profile_types())


# -- members and corner treatment ---------------------------------------------------------------------------------


def test_mitered_rectangular_frame_has_member_lengths_and_angles():
    built = wd.build_members(_frame("miter"))
    assert len(built) == 4
    area = wp.profile_area(_spec())
    for member, centre_length in zip(built, (1000, 600, 1000, 600)):
        info = member.info
        assert info["length"] == pytest.approx(centre_length + 40, abs=1e-6)  # the long point reaches half a width past
        assert info["angle1"] == pytest.approx(45.0, abs=1e-9) and info["angle2"] == pytest.approx(45.0, abs=1e-9)
        assert info["end1"] == info["end2"] == "miter"
        assert member.solid.isValid()
        assert member.solid.Volume() == pytest.approx(area * centre_length, rel=1e-9)  # a miter keeps the centre-line volume
    box = cadquery.Compound.makeCompound([m.solid for m in built]).BoundingBox()
    assert (box.xmax - box.xmin, box.ymax - box.ymin, box.zmax - box.zmin) == pytest.approx((1040, 640, 40), abs=1e-6)


def test_miter_angle_follows_the_corner_angle():
    spec = _spec()
    # a 120 degree corner: each member is cut at 30 degrees from square
    members = [
        wd.MemberInput((0, 0, 0), (1000, 0, 0), spec),
        wd.MemberInput((1000, 0, 0), (1000 + 500 * math.cos(math.radians(60)), 500 * math.sin(math.radians(60)), 0), spec),
    ]
    built = wd.build_members(members)
    assert built[0].info["angle2"] == pytest.approx(30.0, abs=1e-6)
    assert built[1].info["angle1"] == pytest.approx(30.0, abs=1e-6)
    assert built[0].info["angle1"] == 0.0 and built[0].info["end1"] == "free"


def test_butt_joints_run_one_member_through():
    first = wd.build_members(_frame("butt1"))
    lengths = [round(m.info["length"], 6) for m in first]
    assert lengths == [1040, 600, 1000, 560]  # member 1 runs through both its corners, member 4 is butted at both
    assert first[3].info["end1"] == first[3].info["end2"] == "butt"
    second = wd.build_members(_frame("butt2"))
    assert [round(m.info["length"], 6) for m in second] == [960, 600, 1000, 640]
    area = wp.profile_area(_spec())
    # nothing overlaps: the through member keeps its full volume, the butted one loses what it shared
    assert first[0].solid.Volume() == pytest.approx(area * 1040, rel=1e-9)
    assert first[3].solid.Volume() == pytest.approx(area * 560, rel=1e-6)
    assert first[3].info["angle1"] == pytest.approx(0.0, abs=1e-9)


def test_gap_leaves_clearance_at_miter_and_butt_corners():
    miter = wd.build_members(_frame("miter", gap=2.0))
    # each end is pulled back by (gap / 2) / sin(45 deg) along the axis
    assert miter[0].info["length"] == pytest.approx(1040 - 2 * 2.0 / math.sqrt(2), abs=1e-6)
    butt = wd.build_members(_frame("butt1", gap=2.0))
    assert [round(m.info["length"], 6) for m in butt] == [1040, 598, 998, 556]


def test_t_joint_butts_the_end_against_the_through_member():
    spec = _spec()
    members = [
        wd.MemberInput((0, 0, 0), (1000, 0, 0), spec),
        wd.MemberInput((500, 0, 0), (500, 600, 0), spec),  # starts on the middle of the first
    ]
    built = wd.build_members(members)
    assert built[0].info["length"] == pytest.approx(1000)  # the beam is untouched
    assert built[1].info["end1"] == "butt" and built[1].info["end2"] == "free"
    assert built[1].info["length"] == pytest.approx(600 - 20)
    assert built[0].solid.intersect(built[1].solid).Volume() < 1e-6  # they touch, they do not overlap


def test_corner_none_leaves_the_members_untouched():
    built = wd.build_members(_frame("none"))
    assert all(m.info["length"] == pytest.approx(l) for m, l in zip(built, (1000, 600, 1000, 600)))
    assert all(m.info["end1"] == "free" for m in built)


def test_bad_inputs_are_reported():
    spec = _spec()
    with pytest.raises(KernelError, match="太短"):
        wd.build_members([wd.MemberInput((0, 0, 0), (0, 0, 0), spec)])
    with pytest.raises(KernelError, match="角落處理"):
        wd.build_members([wd.MemberInput((0, 0, 0), (10, 0, 0), spec, corner="weld")])
    with pytest.raises(KernelError, match="折返"):
        wd.build_members([wd.MemberInput((0, 0, 0), (100, 0, 0), spec), wd.MemberInput((100, 0, 0), (0, 0, 0), spec)])


def test_curved_member_follows_the_arc():
    spec = _spec("pipe", "34x3.2")
    edge = cadquery.Edge.makeThreePointArc(cadquery.Vector(0, 0, 0), cadquery.Vector(100, 100, 0), cadquery.Vector(200, 0, 0))
    member = wd.MemberInput((0, 0, 0), (200, 0, 0), spec, edge=edge)
    built = wd.build_members([member])[0]
    assert built.info["curved"] is True
    expected = wp.profile_area(spec) * edge.Length()
    assert built.solid.Volume() == pytest.approx(expected, rel=1e-3)


# -- trim / extend --------------------------------------------------------------------------------------------------


def _beam(length=1000, corner="none"):
    return wd.build_members([wd.MemberInput((0, 0, 0), (length, 0, 0), _spec(), corner=corner)])[0]


def test_trim_shortens_and_extends_to_a_plane():
    beam = _beam()
    shorter, info = wd.trim_member(beam.solid, beam.info, end="end", plane=((800, 0, 0), (1, 0, 0)))
    assert info["length"] == pytest.approx(800) and info["end"][0] == pytest.approx(800)
    assert shorter.Volume() == pytest.approx(wp.profile_area(_spec()) * 800, rel=1e-9)
    longer, info2 = wd.trim_member(beam.solid, beam.info, end="end", plane=((1300, 0, 0), (1, 0, 0)))
    assert info2["length"] == pytest.approx(1300)
    assert longer.Volume() == pytest.approx(wp.profile_area(_spec()) * 1300, rel=1e-9)
    assert len(longer.Solids()) == 1
    # auto picks the nearer end
    near_start, info3 = wd.trim_member(beam.solid, beam.info, end="auto", plane=((100, 0, 0), (1, 0, 0)))
    assert info3["start"][0] == pytest.approx(100) and info3["end"][0] == pytest.approx(1000)


def test_trim_to_a_slanted_plane_cuts_at_an_angle():
    beam = _beam()
    normal = (math.cos(math.radians(30)), math.sin(math.radians(30)), 0.0)
    trimmed, info = wd.trim_member(beam.solid, beam.info, end="end", plane=((900, 0, 0), normal))
    assert info["angle2"] == pytest.approx(30.0, abs=1e-6)
    assert trimmed.isValid()


def test_trim_extends_a_member_up_to_a_body_and_cuts_it_flush():
    beam = _beam(length=400)
    wall = cadquery.Solid.makeBox(50, 400, 400, cadquery.Vector(700, -200, -200))
    trimmed, info = wd.trim_member(beam.solid, beam.info, end="end", body=wall)
    box = trimmed.BoundingBox()
    assert box.xmax == pytest.approx(700, abs=1e-6)
    assert info["end"][0] == pytest.approx(700)
    assert trimmed.intersect(wall).Volume() < 1e-6
    with pytest.raises(KernelError, match="沒有碰到"):
        wd.trim_member(beam.solid, beam.info, end="end", body=cadquery.Solid.makeBox(10, 10, 10, cadquery.Vector(0, 500, 500)))


def test_trim_parallel_plane_is_an_error():
    beam = _beam()
    with pytest.raises(KernelError, match="平行"):
        wd.trim_member(beam.solid, beam.info, end="end", plane=((0, 100, 0), (0, 1, 0)))


# -- caps and gussets ------------------------------------------------------------------------------------------------


def test_end_cap_is_a_filled_plate_at_the_end():
    beam = _beam()
    cap = wd.end_cap(beam.info, "end", 3.0)
    box = cap.BoundingBox()
    assert (box.xmin, box.xmax) == pytest.approx((1000, 1003), abs=1e-6)
    assert cap.Volume() == pytest.approx(40 * 40 * 3, rel=1e-9)
    inside = wd.end_cap(beam.info, "end", 3.0, inward=True)
    assert inside.BoundingBox().xmax == pytest.approx(1000, abs=1e-6)
    assert wd.end_cap(beam.info, "start", 3.0).BoundingBox().xmax == pytest.approx(0, abs=1e-6)
    with pytest.raises(KernelError):
        wd.end_cap(beam.info, "end", 0.0)


def test_gusset_is_a_triangle_in_the_corner():
    # the corner of the +X side of a plate (normal +X) and the top of a plate (normal +Z), along the Y direction
    plate = wd.gusset_plate(((0, -50, 0), (0, 50, 0)), (1, 0, 0), (0, 0, 1), leg1=40, leg2=30, thickness=6, position=0.5)
    assert plate.Volume() == pytest.approx(0.5 * 40 * 30 * 6, rel=1e-9)
    box = plate.BoundingBox()
    # leg1 runs up along the face with the +X normal, leg2 out along the face with the +Z normal
    assert (box.xmin, box.xmax) == pytest.approx((0, 30), abs=1e-6)
    assert (box.zmin, box.zmax) == pytest.approx((0, 40), abs=1e-6)
    assert (box.ymin, box.ymax) == pytest.approx((-3, 3), abs=1e-6)
    clipped = wd.gusset_plate(((0, -50, 0), (0, 50, 0)), (1, 0, 0), (0, 0, 1), leg1=40, leg2=30, thickness=6, shape="clipped", clip=5)
    assert clipped.Volume() == pytest.approx((0.5 * 40 * 30 - 0.5 * 5 * 5) * 6, rel=1e-9)
    with pytest.raises(KernelError):
        wd.gusset_plate(((0, 0, 0), (0, 10, 0)), (1, 0, 0), (1, 0, 0), leg1=10, leg2=10, thickness=2)
