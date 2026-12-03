"""Wave AP in the real assembly window: the keyframe timeline with 解算結合 (the keyed crank drives, rod and slider follow)."""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from assembly_helpers import build_crank_slider, find_face  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from test_wave_an_motion_ui import pump, qapp, window  # noqa: E402,F401


def rz(angle):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    m = np.eye(4)
    m[:3, :3] = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    return m


def slider_x(angle):
    t = math.radians(angle)
    return 30 * math.cos(t) + math.sqrt(90.0**2 - (30 * math.sin(t)) ** 2)


def test_the_checkbox_stores_the_flag_and_a_key_records_only_the_selected_driver(window, qapp, tmp_path):
    ids, shapes = build_crank_slider(window.controller.session, tmp_path)
    window.controller.changed.emit()
    pump(qapp)
    window.motion_action.setChecked(True)
    window.toggle_motion()
    panel = window.motion_panel
    assert panel.select_driver("timeline", "")
    assert not panel.solve_check.isChecked()
    panel.solve_check.setChecked(True)
    assert window.controller.assembly.timeline.solve_mates
    window.selection.set([Pick("face", find_face(shapes["crank"], "cylinder", near=(0, 0, 2)), ids["crank"])])
    assert panel.add_key(0.0) == "key1"
    assert set(window.controller.assembly.timeline.key("key1").poses) == {ids["crank"]}
    window.selection.set([])
    assert panel.add_key(2.0) == "key2"
    assert set(window.controller.assembly.timeline.key("key2").poses) == set(ids.values())  # nothing selected: all
    panel.solve_check.setChecked(False)
    assert not window.controller.assembly.timeline.solve_mates


def test_playing_with_solved_mates_moves_the_rod_and_the_slider(window, qapp, tmp_path):
    ids, shapes = build_crank_slider(window.controller.session, tmp_path)
    window.controller.changed.emit()
    pump(qapp)
    window.viewport.iso_view()
    for time, angle in ((0.0, 0), (2.0, 90)):
        assert window.controller.execute("motion_key_add", {"time": time, "poses": {ids["crank"]: rz(angle).reshape(-1).tolist()}}).ok
    assert window.controller.execute("motion_settings_set", {"solve_mates": True}).ok
    window.motion_action.setChecked(True)
    window.toggle_motion()
    panel = window.motion_panel
    assert panel.select_driver("timeline", "") and panel.solve_check.isChecked()
    assert panel.play()
    panel.step(1.0)  # crank at 45 degrees
    poses = window.display.poses()
    assert poses[ids["slider"]][0, 3] == pytest.approx(slider_x(45), abs=0.05)
    panel.step(1.0)  # 90 degrees
    poses = window.display.poses()
    assert poses[ids["slider"]][0, 3] == pytest.approx(slider_x(90), abs=0.05)
    crank_pin = poses[ids["crank"]] @ np.array([30, 0, 0, 1.0])
    assert (poses[ids["rod"]] @ np.array([0, 0, 0, 1.0]))[:3] == pytest.approx(crank_pin[:3], abs=1e-3)
    panel.stop()
    assert window.display.poses()[ids["slider"]][0, 3] == pytest.approx(120.0, abs=1e-6)  # back to the stored pose
    # without 解算結合 the follower stays where it is
    assert window.controller.execute("motion_settings_set", {"solve_mates": False}).ok
    assert panel.select_driver("timeline", "") and panel.play()
    panel.step(2.0)
    assert window.display.poses()[ids["slider"]][0, 3] == pytest.approx(120.0, abs=1e-6)
    panel.stop()
