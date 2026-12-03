"""Wave AE in the real app: 移動面/偏移面 drag arrow, tapped-hole form, 外觀 (dialog, tab, right-click) and 另存影像."""

from __future__ import annotations

import struct

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.face_handle import closest_param_on_line  # noqa: E402
from shincad.gui.image_export import ImageOptions  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402

A, B, H = 40.0, 30.0, 10.0


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 6) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    return window


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def _top_face(window) -> int:
    return next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9)


def _display(window, point):
    renderer = window.viewport.scene.renderer
    renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
    renderer.WorldToDisplay()
    x, y, _ = renderer.GetDisplayPoint()
    return x, y


# -- drag arrow ---------------------------------------------------------------------------------


def test_closest_param_on_line():
    assert closest_param_on_line((0, 0, 0), (0, 0, 1), (3, 0, 5), (3, 0.0, 6)) is None  # parallel to the line
    assert closest_param_on_line((0, 0, 0), (0, 0, 1), (4, 0, 0), (0, 0, 3)) == pytest.approx(3.0)  # the ray crosses the line
    assert closest_param_on_line((0, 0, 0), (0, 0, 1), (-10, 0, 6), (10, 0, 6)) == pytest.approx(6.0)


def test_offset_face_arrow_drag_updates_the_form_and_commits_in_one_step(block, qapp):
    window = block
    handle = window.face_handle
    assert not handle.visible
    window.selection.set([Pick("face", _top_face(window))])
    assert window.bodies.insert_offset_face()
    _pump(qapp)
    assert handle.visible and handle.normal == pytest.approx((0, 0, 1)) and handle.origin == pytest.approx((A / 2, B / 2, H))
    before = len(window.controller.part.features)
    start = _display(window, handle._base())
    assert not handle.begin_drag(start[0] + 200, start[1] + 200)  # far from the arrow: not grabbed
    assert handle.begin_drag(*start)
    target = _display(window, (A / 2, B / 2, H + 8.0))
    handle.drag_to(*target, force_preview=True)
    assert float(window.property_panel.field_value("distance")) == pytest.approx(8.0, abs=0.01)
    assert window.property_panel.preview_error == ""
    handle.end_drag()
    assert not handle.dragging and handle.visible
    assert window.property_panel.apply()
    assert _volume(window) == pytest.approx(A * B * (H + 8.0), rel=2e-3)
    assert len(window.controller.part.features) == before + 1
    assert window.controller.undo() and _volume(window) == pytest.approx(A * B * H, rel=1e-9)
    assert not handle.visible  # the form closed


def test_move_face_arrow_drag_writes_a_translate_along_the_normal(block, qapp):
    window = block
    handle = window.face_handle
    window.selection.set([Pick("face", _top_face(window))])
    assert window.bodies.insert_move_face()
    _pump(qapp)
    assert handle.visible
    assert handle.begin_drag(*_display(window, handle._base()))
    handle.drag_to(*_display(window, (A / 2, B / 2, H - 4.0)), force_preview=True)
    handle.end_drag()
    translate = window.property_panel.field_value("translate")
    assert translate[:2] == [0, 0] and translate[2] == pytest.approx(-4.0, abs=0.01)
    assert window.property_panel.apply()
    assert _volume(window) == pytest.approx(A * B * (H - 4.0), rel=2e-3)


def test_arrow_follows_mouse_events_and_ignores_other_forms(block, qapp):
    window = block
    handle = window.face_handle
    window.selection.set([Pick("face", _top_face(window))])
    assert window.bodies.insert_offset_face()
    _pump(qapp)
    widget = window.viewport.input_widget
    ratio = widget.devicePixelRatioF()

    def qt_point(device):
        return QPoint(int(round(device[0] / ratio)), int(round(widget.height() - 1 - device[1] / ratio)))

    press = qt_point(_display(window, handle._base()))
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, press)
    assert handle.dragging
    QTest.mouseMove(widget, qt_point(_display(window, (A / 2, B / 2, H + 5.0))))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, qt_point(_display(window, (A / 2, B / 2, H + 5.0))))
    _pump(qapp)
    assert not handle.dragging
    assert float(window.property_panel.field_value("distance")) == pytest.approx(5.0, abs=0.3)
    window.property_panel.cancel()
    assert not handle.visible
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_hole()
    _pump(qapp)
    assert not handle.visible  # only 移動面 / 偏移面 get the arrow


def test_no_arrow_for_a_curved_face(block, qapp):
    window = block
    window.selection.set([Pick("edge", e.index) for e in list_edges(window.controller.part.shape) if abs(e.center[2] - H) < 1e-6])
    assert window.insert_fillet()
    window.property_panel.set_field("radius", 2)
    assert window.property_panel.apply()
    _pump(qapp)
    cylinder = next(f.index for f in list_faces(window.controller.part.shape) if f.surface_type == "cylinder")
    window.selection.set([Pick("face", cylinder)])
    assert window.bodies.insert_offset_face()
    _pump(qapp)
    assert not window.face_handle.visible


# -- tapped hole form ----------------------------------------------------------------------------


def test_tapped_hole_form_fills_the_tap_drill_and_cuts_the_hole(block, qapp):
    window = block
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_hole()
    panel = window.property_panel
    panel.set_field("hole_type", "tapped")
    keys = panel.visible_field_keys()
    assert "thread_size" in keys and "thread_depth" in keys and "cosmetic" in keys and "csk_diameter" not in keys
    assert float(panel.field_widget("diameter").text()) == pytest.approx(5.0)  # M6 tap drill
    panel.set_field("thread_size", "M8")
    assert float(panel.field_widget("diameter").text()) == pytest.approx(6.8)
    panel.set_field("depth", 8)
    assert panel.place_hole_point(_top_face(window), (20.0, 15.0, H))
    assert panel.apply()
    feature = window.controller.part.features[-1]
    assert feature.type == "hole" and feature.params["hole_type"] == "tapped" and feature.params["thread_size"] == "M8"
    assert _volume(window) < A * B * H


def test_thread_commands_open_their_forms(block, qapp):
    window = block
    assert window.threads.cosmetic_action.isEnabled() and window.threads.thread_action.isEnabled()
    assert window.threads.insert_cosmetic_thread()
    assert window.property_panel.title_label.text().endswith("裝飾螺紋")
    window.property_panel.cancel()
    assert window.threads.insert_replace_face()
    assert window.property_panel.feature_type_name == "replace_face"
    window.property_panel.cancel()


# -- 外觀 ------------------------------------------------------------------------------------------


def test_appearance_tab_dialog_and_right_click(block, qapp):
    window = block
    manager = window.command_manager
    assert "外觀" in manager.tab_names()
    assert [a.text() for a in manager.actions_in("外觀")] == ["外觀…", "清除外觀", "另存影像…"]
    top = _top_face(window)
    window.selection.set([Pick("face", top)])
    menu = window.graphics_context.build_menu(Pick("face", top))
    assert "外觀…" in [a.text() for a in menu.actions()] and "清除外觀" in [a.text() for a in menu.actions()]

    def accept(dialog):
        dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findData("glass"))
        dialog.set_color("#2060c0")
        dialog.accept()

    window.appearance.run_dialog = accept
    assert window.appearance.apply_appearance()
    part = window.controller.part
    assert len(part.appearances) == 1 and part.appearances[0]["scope"] == "face"
    assert part.appearances[0]["appearance"] == {"preset": "glass", "color": "#2060c0"}
    _pump(qapp)
    opacities = sorted(round(a.GetProperty().GetOpacity(), 2) for a in window.viewport.scene._surface_actors)
    assert len(opacities) == 2 and opacities[0] < 1.0 and opacities[1] == 1.0
    assert window.controller.undo() and window.controller.part.appearances == []  # undo swaps the document: fetch the part again
    assert window.controller.redo() and len(window.controller.part.appearances) == 1
    assert window.appearance.clear_appearance() and window.controller.part.appearances == []
    window.selection.set([])
    window.appearance.run_dialog = lambda dialog: (dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findData("plastic")), dialog.accept())
    assert window.appearance.apply_appearance()  # nothing picked: the whole part
    assert window.controller.part.appearances == [{"scope": "part", "ref": None, "appearance": {"preset": "plastic"}}]
    window.appearance.run_dialog = lambda dialog: dialog.reject()
    assert not window.appearance.apply_appearance()


def test_save_image_writes_a_png_of_the_chosen_size(block, qapp, tmp_path):
    window = block
    path = tmp_path / "shot.png"

    def choose(dialog):
        dialog.width_spin.setValue(480)
        dialog.height_spin.setValue(270)
        dialog.background_combo.setCurrentIndex(dialog.background_combo.findData("gradient"))
        dialog.accept()

    window.appearance.run_dialog = choose
    window.appearance.ask_path = lambda parent, suggested: str(path)
    assert window.appearance.save_image()
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (480, 270)
    assert window.appearance.last_options.background == "gradient"
    window.appearance.ask_path = lambda parent, suggested: ""
    assert not window.appearance.save_image()
    assert window.appearance.export_image(str(tmp_path / "plain"), ImageOptions(200, 100, "white", 1))
    assert (tmp_path / "plain.png").exists()
    texts = {a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()}
    assert "另存影像…" in texts
