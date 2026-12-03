"""Wave AN: keyframe timeline, linear motors, speed profiles and the animation file writers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file
from shincad.assembly.animation_export import frame_count, frame_times, write_gif, write_png, write_png_sequence
from shincad.assembly.fileio import new_assembly_document
from shincad.assembly.keyframes import Keyframe, MotionTimeline, interpolate_pose, pose_at, profile_fraction
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, Motor, get_assembly
from shincad.assembly.motion import MotionStudy
from shincad.core.session import Session


def pose(x=0.0, y=0.0, z=0.0, angle=0.0):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    m = np.eye(4)
    m[:3, :3] = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    m[:3, 3] = (x, y, z)
    return m


def key(key_id, t, **poses):
    return Keyframe(key_id, t, {cid: p.reshape(-1).tolist() for cid, p in poses.items()})


# -- interpolation -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("angle", [0, 30, 90, 179, 180, -90, 270])
def test_quaternion_round_trip_through_interpolation_endpoints(angle):
    a, b = pose(angle=angle), pose(1, 2, 3, angle=angle + 20)
    assert np.allclose(interpolate_pose(a, b, 0.0), a, atol=1e-9)
    assert np.allclose(interpolate_pose(a, b, 1.0), b, atol=1e-9)


def test_pose_interpolation_moves_linearly_and_turns_by_the_shorter_way():
    half = interpolate_pose(pose(0, 0, 0, 0), pose(10, 20, 30, 90), 0.5)
    assert half[:3, 3] == pytest.approx([5, 10, 15])
    assert half[:3, :3] == pytest.approx(pose(angle=45)[:3, :3], abs=1e-9)
    wrap = interpolate_pose(pose(angle=170), pose(angle=-170), 0.5)  # 20 degrees apart, across 180
    assert abs(math.degrees(math.atan2(wrap[1, 0], wrap[0, 0]))) == pytest.approx(180.0, abs=1e-6)


def test_timeline_clamps_before_and_after_the_keys_and_interpolates_between():
    timeline = MotionTimeline([key("a", 1.0, c1=pose(0)), key("b", 3.0, c1=pose(20, angle=90))])
    assert pose_at(timeline, 0.0)["c1"][0, 3] == 0.0 and pose_at(timeline, 9.0)["c1"][0, 3] == 20.0
    mid = pose_at(timeline, 2.0)["c1"]
    assert mid[0, 3] == pytest.approx(10.0) and mid[:3, :3] == pytest.approx(pose(angle=45)[:3, :3], abs=1e-9)
    timeline.interpolation = "smooth"
    assert pose_at(timeline, 1.5)["c1"][0, 3] == pytest.approx(20 * 0.25**2 * (3 - 2 * 0.25))  # eased: slower at the start
    assert pose_at(timeline, 2.0)["c1"][0, 3] == pytest.approx(10.0)


def test_a_component_missing_from_a_key_is_interpolated_between_the_keys_that_have_it():
    timeline = MotionTimeline([key("a", 0, c1=pose(0)), key("b", 2, c2=pose(5)), key("c", 4, c1=pose(8))])
    assert pose_at(timeline, 2.0)["c1"][0, 3] == pytest.approx(4.0)
    assert pose_at(timeline, 0.0)["c2"][0, 3] == 5.0  # c2 only exists from its first key


def test_the_timeline_is_validated_and_round_trips():
    timeline = MotionTimeline([key("a", 0.5, c1=pose(1)), key("b", 2.0, c1=pose(2))], "smooth")
    again = MotionTimeline.from_dict(timeline.to_dict())
    assert again.interpolation == "smooth" and [k.time for k in again.keys] == [0.5, 2.0] and again.duration == 2.0
    for bad in ({"keys": [{"id": "x", "time": -1, "poses": {}}]}, {"keys": [{"id": "x", "time": 1, "poses": {"c": [1, 2]}}]},
                {"interpolation": "cubic"}, {"keys": [key("a", 0).to_dict(), key("a", 1).to_dict()]}):
        with pytest.raises(ValueError):
            MotionTimeline.from_dict(bad)


@pytest.mark.parametrize("name", ["constant", "ease_in", "ease_out", "ease_in_out"])
def test_speed_profiles_start_at_zero_end_at_one_and_never_go_backwards(name):
    values = [profile_fraction(name, i / 50) for i in range(51)]
    assert values[0] == 0.0 and values[-1] == pytest.approx(1.0)
    assert all(b >= a - 1e-12 for a, b in zip(values, values[1:]))
    assert profile_fraction(name, -1) == 0.0 and profile_fraction(name, 2) == pytest.approx(1.0)


def test_profile_shapes():
    assert profile_fraction("constant", 0.5) == 0.5
    assert profile_fraction("ease_in", 0.5) < 0.5 < profile_fraction("ease_out", 0.5)
    assert profile_fraction("ease_in_out", 0.5) == pytest.approx(0.5)


# -- the assembly records ------------------------------------------------------------------------------------------


def test_old_motor_records_load_and_new_fields_are_only_stored_when_used():
    from shincad.assembly.model import MateRef

    ref = MateRef("face", component="c1", selector={"filters": []}).to_dict()
    plain = Motor.from_dict({"id": "m1", "name": "旋轉馬達1", "axis": ref})
    assert plain.kind == "rotary" and plain.profile == "constant"
    assert "kind" not in plain.to_dict() and "profile" not in plain.to_dict()
    linear = Motor.from_dict({"id": "m2", "name": "線性馬達1", "axis": ref, "kind": "linear", "profile": "ease_in_out"})
    assert Motor.from_dict(linear.to_dict()).kind == "linear" and linear.to_dict()["profile"] == "ease_in_out"
    with pytest.raises(ValueError):
        Motor.from_dict({"id": "m3", "name": "x", "axis": ref, "profile": "wobble"})
    assert "motion" not in Assembly().to_dict()


# -- commands and the linear motor ---------------------------------------------------------------------------------


@pytest.fixture
def pin_in_hole(tmp_path):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    session = Session(new_assembly_document())
    plate_id = session.execute("component_insert", {"path": str(plate)}).data["component_id"]
    pin_id = session.execute("component_insert", {"path": str(pin)}).data["component_id"]
    plate_shape, pin_shape = library.load(plate)[0], library.load(pin)[0]
    hole, shaft = find_face(plate_shape, "cylinder"), find_face(pin_shape, "cylinder")
    assert session.execute("mate_add", {"type": "concentric", "refs": [
        {"kind": "face", "component": plate_id, "index": hole}, {"kind": "face", "component": pin_id, "index": shaft}]}).ok
    return session, plate_id, pin_id, shaft


def test_a_linear_motor_slides_a_component_along_its_axis_and_profiles_are_stored(pin_in_hole):
    session, plate_id, pin_id, shaft = pin_in_hole
    result = session.execute("motor_add", {
        "component_id": pin_id, "axis": {"kind": "face", "index": shaft}, "kind": "linear", "speed": 10, "start": 0, "end": 25,
        "profile": "ease_in_out",
    })
    assert result.ok, result.message
    assembly = get_assembly(session.document)
    motor = assembly.motors[0]
    assert motor.kind == "linear" and motor.profile == "ease_in_out" and motor.name.startswith("線性馬達")
    study = MotionStudy(assembly)
    study.drive_motor(motor)
    start = study.current()[pin_id][:3, 3].copy()
    frame = study.step_to(12.5)
    moved = frame.poses[pin_id][:3, 3] - start
    assert moved[:2] == pytest.approx([0, 0], abs=1e-4) and abs(moved[2]) == pytest.approx(12.5, abs=1e-4)  # along the pin axis (Z)
    assert frame.poses[plate_id][:3, 3] == pytest.approx(study.current()[plate_id][:3, 3])
    assert abs(study.step_to(25.0).poses[pin_id][2, 3] - start[2]) == pytest.approx(25.0, abs=1e-4)
    assert session.execute("motor_edit", {"motor_id": motor.id, "profile": "ease_out"}).ok
    assert get_assembly(session.document).motors[0].profile == "ease_out"
    assert not session.execute("motor_edit", {"motor_id": motor.id, "profile": "bumpy"}).ok
    info = session.execute("assembly_info", {}).data
    assert info["motors"][0]["kind"] == "linear"


def test_a_rotary_motor_still_needs_a_circular_axis_but_a_linear_one_takes_any_straight_edge(pin_in_hole):
    session, plate_id, pin_id, shaft = pin_in_hole
    from shincad.kernel.topology import list_edges

    plate_path = get_assembly(session.document).component(plate_id).part_path
    edges = list_edges(library.load(plate_path)[0])
    line = next(i for i, e in enumerate(edges) if e.curve_type == "line")
    assert not session.execute("motor_add", {"component_id": plate_id, "axis": {"kind": "edge", "index": line}}).ok
    assert session.execute("motor_add", {"component_id": plate_id, "axis": {"kind": "edge", "index": line}, "kind": "linear"}).ok


def test_keyframe_commands_add_edit_update_delete_and_clear(pin_in_hole):
    session, plate_id, pin_id, _ = pin_in_hole
    first = session.execute("motion_key_add", {"time": 0})
    assert first.ok and first.data["key_id"] == "key1"
    session.execute("component_move", {"component_id": pin_id, "position": [10, 5, 0]})
    second = session.execute("motion_key_add", {"time": 2.5, "name": "到位"})
    assert second.ok
    info = session.execute("motion_get", {}).data
    assert info["duration"] == 2.5 and [k["time"] for k in info["keys"]] == [0.0, 2.5] and info["keys"][1]["name"] == "到位"
    assembly = get_assembly(session.document)
    assert set(assembly.timeline.key("key1").poses) == {plate_id, pin_id}
    assert not session.execute("motion_key_add", {"time": 2.5}).ok  # a key is already there
    assert session.execute("motion_key_edit", {"key_id": "key2", "time": 4.0}).ok
    assert session.execute("motion_key_edit", {"key_id": "key2", "time": 0.0}).ok is False
    explicit = {pin_id: pose(1, 2, 3).reshape(-1).tolist()}
    assert session.execute("motion_key_update", {"key_id": "key2", "poses": explicit}).ok
    assert get_assembly(session.document).timeline.key("key2").pose(pin_id)[:3, 3] == pytest.approx([1, 2, 3])
    assert not session.execute("motion_key_add", {"time": 9, "poses": {"nope": pose().reshape(-1).tolist()}}).ok
    assert not session.execute("motion_key_add", {"time": 9, "poses": {pin_id: [1, 2, 3]}}).ok
    assert session.execute("motion_settings_set", {"interpolation": "smooth"}).ok
    saved = session.document.to_dict()
    again = get_assembly(Session(type(session.document).from_dict(saved)).document)
    assert again.timeline.interpolation == "smooth" and len(again.timeline.keys) == 2
    assert session.execute("motion_key_delete", {"key_id": "key1"}).ok
    session.undo()
    assert len(get_assembly(session.document).timeline.keys) == 2  # undoable like any command
    session.execute("component_delete", {"component_id": pin_id})
    assert all(pin_id not in k.poses for k in get_assembly(session.document).timeline.keys)
    assert session.execute("motion_settings_set", {"clear": True}).ok and session.execute("motion_get", {}).data["keys"] == []


def test_the_commands_are_assembly_only_with_chinese_descriptions():
    from shincad.core.commands import default_registry

    registry = default_registry()
    for name in ("motion_get", "motion_key_add", "motion_key_edit", "motion_key_update", "motion_key_delete", "motion_settings_set"):
        spec = registry.get(name)
        assert spec.assembly_only and any("一" <= ch <= "鿿" for ch in spec.description)
    assert registry.get("motion_key_add").get_schema()["required"] == ["time"]


# -- animation files -----------------------------------------------------------------------------------------------


def test_frame_schedule_includes_both_ends():
    assert frame_times(2.0, 5) == pytest.approx([i * 0.2 for i in range(11)])
    assert frame_count(0.0, 30) == 1 and frame_times(0.0, 30) == [0.0]
    assert frame_count(1.01, 10) == 12
    with pytest.raises(ValueError):
        frame_count(1.0, 0)


def _picture(i, w=96, h=64):
    img = np.full((h, w, 3), (235, 238, 245), dtype=np.uint8)
    img[10:50, 8 + 10 * i : 38 + 10 * i] = (200, 60, 40)
    img[28:36, :] = (30, 120, 200)
    return img


def test_png_and_gif_writers_produce_files_other_programs_can_read(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    frames = [_picture(i) for i in range(4)]
    files = write_png_sequence(tmp_path / "png", frames, "clip")
    assert [f.name for f in files] == [f"clip_000{i}.png" for i in range(1, 5)]
    assert np.array_equal(np.asarray(Image.open(files[2]).convert("RGB")), frames[2])
    rgba = np.dstack([frames[0], np.full(frames[0].shape[:2], 255, np.uint8)])
    write_png(tmp_path / "rgba.png", rgba)
    assert np.array_equal(np.asarray(Image.open(tmp_path / "rgba.png")), rgba)
    write_gif(tmp_path / "clip.gif", frames, fps=10)
    gif = Image.open(tmp_path / "clip.gif")
    assert gif.n_frames == 4 and gif.size == (96, 64) and gif.info["duration"] == 100 and gif.info["loop"] == 0
    for i in range(4):
        gif.seek(i)
        assert np.abs(np.asarray(gif.convert("RGB")).astype(int) - frames[i].astype(int)).mean() < 4.0


def test_gif_writer_refuses_empty_and_mismatched_input(tmp_path):
    with pytest.raises(ValueError):
        write_gif(tmp_path / "x.gif", [])
    with pytest.raises(ValueError):
        write_gif(tmp_path / "x.gif", [_picture(0), _picture(1, 50, 50)])
