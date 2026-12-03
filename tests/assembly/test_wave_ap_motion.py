"""Wave AP: the keyframe timeline with the mates solved (the keyed crank drives, rod and slider follow)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import build_crank_slider
from shincad.assembly.fileio import new_assembly_document
from shincad.assembly.keyframes import Keyframe, MotionTimeline, pose_at
from shincad.assembly.model import get_assembly
from shincad.assembly.motion_solve import MotionSolver, driven_components
from shincad.core.session import Session


def rz(angle, x=0.0, y=0.0, z=0.0):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    m = np.eye(4)
    m[:3, :3] = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    m[:3, 3] = (x, y, z)
    return m


def slider_x(angle):
    """Slider position of the crank-slider (crank 30, rod 90) for the crank at ``angle`` degrees."""
    theta = math.radians(angle)
    return 30 * math.cos(theta) + math.sqrt(90.0**2 - (30 * math.sin(theta)) ** 2)


@pytest.fixture
def crank_slider(tmp_path):
    session = Session(new_assembly_document())
    ids, _ = build_crank_slider(session, tmp_path)
    return session, ids


def add_crank_keys(session, ids, angles=(0, 90, 180)):
    for i, angle in enumerate(angles):
        result = session.execute("motion_key_add", {"time": 2.0 * i, "poses": {ids["crank"]: rz(angle).reshape(-1).tolist()}})
        assert result.ok, result.message


def test_only_the_components_that_move_between_the_keys_are_driven():
    keys = [
        Keyframe("a", 0, {"c1": rz(0).reshape(-1).tolist(), "c2": rz(0, 5).reshape(-1).tolist()}),
        Keyframe("b", 1, {"c1": rz(90).reshape(-1).tolist(), "c2": rz(0, 5).reshape(-1).tolist()}),
    ]
    assert driven_components(MotionTimeline(keys)) == {"c1"}


def test_the_solve_mates_flag_is_stored_validated_and_round_trips(crank_slider):
    session, ids = crank_slider
    assert not get_assembly(session.document).timeline.solve_mates
    result = session.execute("motion_settings_set", {"solve_mates": True})
    assert result.ok and result.data["solve_mates"]
    timeline = get_assembly(session.document).timeline
    assert timeline.solve_mates and MotionTimeline.from_dict(timeline.to_dict()).solve_mates
    assert "solve_mates" not in MotionTimeline().to_dict()
    assert session.execute("motion_get", {}).data["solve_mates"] is True


def test_rod_and_slider_follow_the_keyed_crank_through_the_mates(crank_slider):
    session, ids = crank_slider
    add_crank_keys(session, ids)
    session.execute("motion_settings_set", {"solve_mates": True})
    assembly = get_assembly(session.document)
    solver = MotionSolver(assembly)
    assert solver.driven == [ids["crank"]]
    for seconds, angle in ((0.0, 0), (1.0, 45), (2.0, 90), (3.0, 135), (4.0, 180)):
        poses = solver.solve_at(seconds)
        crank = poses[ids["crank"]]
        measured = math.degrees(math.atan2(crank[1, 0], crank[0, 0]))
        assert abs((measured - angle + 180) % 360 - 180) < 0.05
        assert poses[ids["slider"]][0, 3] == pytest.approx(slider_x(angle), abs=0.02)
        assert abs(poses[ids["slider"]][1, 3]) < 1e-3  # stays on the X axis
        # the rod pin stays on the crank pin
        crank_pin = crank @ np.array([30, 0, 0, 1.0])
        rod_pin = poses[ids["rod"]] @ np.array([0, 0, 0, 1.0])
        assert rod_pin[:3] == pytest.approx(crank_pin[:3], abs=1e-3)
    assert solver.unsatisfied == []


def test_plain_interpolation_does_not_move_the_followers(crank_slider):
    session, ids = crank_slider
    add_crank_keys(session, ids)
    timeline = get_assembly(session.document).timeline
    assert ids["slider"] not in pose_at(timeline, 2.0)  # the old behaviour: only keyed components move


def test_jumping_in_time_keeps_the_mechanism_on_its_branch(crank_slider):
    session, ids = crank_slider
    add_crank_keys(session, ids, angles=(0, 170, 350))
    session.execute("motion_settings_set", {"solve_mates": True})
    solver = MotionSolver(get_assembly(session.document))
    for seconds in (0.0, 3.4, 0.6, 3.9):  # forwards, back and forth
        poses = solver.solve_at(seconds)
        angle = math.degrees(math.atan2(poses[ids["crank"]][1, 0], poses[ids["crank"]][0, 0]))
        assert poses[ids["slider"]][0, 3] == pytest.approx(slider_x(angle), abs=0.05)
    frames = solver.frames(9)
    assert len(frames) == 9 and frames[0][0] == 0.0 and frames[-1][0] == pytest.approx(4.0)


def test_keys_that_break_a_mate_are_reported_and_the_motion_still_plays(crank_slider):
    session, ids = crank_slider
    # the crank is pulled off the base pin: no solution exists
    session.execute("motion_key_add", {"time": 0, "poses": {ids["crank"]: rz(0).reshape(-1).tolist()}})
    session.execute("motion_key_add", {"time": 2, "poses": {ids["crank"]: rz(90, 50, 0).reshape(-1).tolist()}})
    session.execute("motion_settings_set", {"solve_mates": True})
    solver = MotionSolver(get_assembly(session.document))
    poses = solver.solve_at(2.0)
    assert 2.0 in solver.unsatisfied and ids["slider"] in poses


# -- GIF palette ---------------------------------------------------------------------------------------------------


def _gradient_frame(i, count=6, size=(48, 200)):
    """A smooth two-axis colour ramp whose colours change from frame to frame: far more than 256 colours over the clip."""
    height, width = size
    x = np.linspace(0.0, 1.0, width)[None, :].repeat(height, axis=0)
    y = np.linspace(0.0, 1.0, height)[:, None].repeat(width, axis=1)
    pixels = np.stack([30 + 35 * i + 90 * x, 40 + 90 * y, 200 - 30 * i + 50 * x * y], axis=2)
    return np.clip(pixels, 0, 255).astype(np.uint8)


def _gif_error(path, frames):
    from PIL import Image

    gif = Image.open(path)
    errors = []
    for i, frame in enumerate(frames):
        gif.seek(i)
        errors.append(np.abs(np.asarray(gif.convert("RGB")).astype(int) - frame.astype(int)).mean())
    return gif, float(np.mean(errors))


def test_an_adaptive_gif_palette_keeps_the_colours_of_a_clip_that_changes_look(tmp_path):
    pytest.importorskip("PIL")
    from shincad.assembly.animation_export import write_gif

    frames = [_gradient_frame(i) for i in range(6)]
    cells = {tuple(p) for f in frames for p in (f.reshape(-1, 3) >> 3)}
    assert len(cells) > 600  # more 5-bit colours than a shared palette holds
    write_gif(tmp_path / "shared.gif", frames, fps=10, palette="shared")
    write_gif(tmp_path / "adaptive.gif", frames, fps=10, palette="adaptive", dither=False)
    write_gif(tmp_path / "dithered.gif", frames, fps=10)
    gif, adaptive = _gif_error(tmp_path / "adaptive.gif", frames)
    _, shared = _gif_error(tmp_path / "shared.gif", frames)
    dithered_gif, dithered = _gif_error(tmp_path / "dithered.gif", frames)
    assert gif.n_frames == 6 and gif.size == (200, 48) and gif.info["loop"] == 0 and gif.info["duration"] == 100
    assert adaptive < shared * 0.8, (adaptive, shared)  # each frame has its own 256 entries
    assert dithered < 6.0 and dithered_gif.n_frames == 6
    # banding: the dithered picture has more distinct neighbouring values along a smooth ramp than the plain one
    plain = np.asarray(_gif_first(tmp_path / "adaptive.gif"))[:, :, 0]
    dith = np.asarray(_gif_first(tmp_path / "dithered.gif"))[:, :, 0]
    assert len(np.unique(dith[10])) >= len(np.unique(plain[10]))


def _gif_first(path):
    from PIL import Image

    return Image.open(path).convert("RGB")


def test_the_gif_palette_option_is_validated(tmp_path):
    from shincad.assembly.animation_export import write_gif

    with pytest.raises(ValueError):
        write_gif(tmp_path / "x.gif", [_gradient_frame(0)], palette="octree")
