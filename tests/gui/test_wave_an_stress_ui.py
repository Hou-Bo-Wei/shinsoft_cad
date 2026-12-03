"""Wave AN in the real part window: the 靜態應力分析 wizard (set-up from the 3D selection, background run, result plots,
stale results, report). Runs on the secondary screen without stealing focus (see conftest)."""

from __future__ import annotations

import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_sketch_editor import _pump  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.simulation.shutdown()
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def sketch_feature(controller, sketch) -> str:
    result = controller.execute("feature_add", {"part_id": controller.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert result.ok, result.message
    return result.data["feature_id"]


def beam(window, qapp, length=60.0, width=10.0, height=8.0):
    """A bar along X: x from 0 to ``length``, 10 wide (Y), 8 high (Z)."""
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, length, width)
    add_extrude(window.controller, sketch_feature(window.controller, sk), height)
    _pump(qapp, 4)


def end_face(window, x: float) -> Pick:
    shape = window.controller.part.shape
    for info in list_faces(shape):
        if info.surface_type == "plane" and info.normal and abs(abs(info.normal[0]) - 1) < 1e-6 and abs(info.center[0] - x) < 1e-6:
            return Pick("face", info.index)
    raise AssertionError(x)


def set_up(window, qapp, material="鋼 AISI 1020", mesh="coarse"):
    beam(window, qapp)
    window.controller.execute("part_material_set", {"part_id": window.controller.part_id, "name": material})
    assert window.simulation.open()
    panel = window.simulation.panel
    window.selection.set([end_face(window, 0.0)])
    assert panel.add_fixture(), panel.message.text()
    window.selection.set([end_face(window, 60.0)])
    panel.load_value.setValue(200.0)
    panel.load_direction.setCurrentText("沿 −Z")
    assert panel.add_load(), panel.message.text()
    panel.set_mesh(mesh)
    _pump(qapp, 3)
    return panel


def run_and_wait(panel, qapp):
    assert panel.run(), panel.message.text()
    panel.wait(120)
    _pump(qapp, 4)


def test_the_action_is_in_the_evaluate_tab_and_menu_and_opens_the_panel(window, qapp):
    assert "靜態應力分析" in [a.text() for a in window.command_manager.actions_in("評估")]
    tools = next(m.menu() for m in window.menuBar().actions() if m.text() == "工具")
    evaluate = next(a.menu() for a in tools.actions() if a.text() == "評估")
    assert window.simulation.action in evaluate.actions()
    assert not window.simulation.action.isEnabled() or window.controller.display_shape is not None
    assert not window.simulation.open()  # nothing to analyse yet: no solid
    assert window.simulation.panel is None or not window.simulation.panel.isVisible()
    beam(window, qapp)
    window.simulation.refresh_state()
    assert window.simulation.action.isEnabled()
    window.simulation.action.trigger()
    _pump(qapp, 3)
    panel = window.simulation.panel
    assert panel is not None and panel.isVisible() and window.simulation.action.isChecked()
    assert panel.tabs.count() == 5 and not panel.add_fixture_button.isEnabled()  # nothing selected yet
    window.simulation.action.trigger()
    assert not panel.isVisible() and not window.simulation.action.isChecked()


def test_fixture_and_load_come_from_the_3d_selection_and_are_stored_with_the_document(window, qapp):
    panel = set_up(window, qapp)
    config = panel.config()
    assert len(config.fixtures) == 1 and len(config.loads) == 1 and config.mesh == "coarse"
    assert config.loads[0].direction == {"mode": "vector", "vector": [0, 0, -1]} and config.loads[0].magnitude == 200.0
    assert panel.fixture_list.count() == 1 and panel.load_list.count() == 1
    assert "夾具1" in panel.fixture_list.item(0).text() and "200" in panel.load_list.item(0).text()
    # markers: tinted faces and arrows are drawn, then go away when the panel closes
    assert len(window.simulation.display._setup) >= 3
    assert window.controller.is_dirty
    panel.close()
    _pump(qapp, 2)
    assert window.simulation.display._setup == []
    # the file keeps the study
    assert window.controller.document.to_dict(with_view=True)["props"]["simulation"]
    window.simulation.open()
    window.selection.set([])
    assert panel.remove_fixture_button.isEnabled() and panel._remove(panel.fixture_list)
    assert panel.fixture_list.count() == 0


def test_a_load_along_an_edge_needs_an_edge_and_pressure_needs_no_direction(window, qapp):
    panel = set_up(window, qapp)
    window.selection.set([end_face(window, 60.0)])
    panel.load_direction.setCurrentText("沿所選的直線邊")
    assert not panel.add_load() and "直線邊" in panel.message.text()
    shape = window.controller.part.shape
    edge = next(i for i, e in enumerate(shape.Edges()) if e.geomType() == "LINE" and abs(e.tangentAt(0.5).y) > 0.99)
    window.selection.set([end_face(window, 60.0), Pick("edge", edge)])
    assert panel.add_load(), panel.message.text()
    assert panel.config().loads[-1].direction["mode"] == "edge"
    window.selection.set([end_face(window, 60.0)])
    panel.load_type.setCurrentIndex(panel.load_type.findData("pressure"))
    assert not panel.load_direction.isEnabled() and panel.load_value.suffix() == " MPa"
    panel.load_value.setValue(5.0)
    assert panel.add_load() and panel.config().loads[-1].type == "pressure"


def test_running_without_material_fixture_or_load_says_what_is_missing(window, qapp):
    beam(window, qapp)
    assert window.simulation.open()
    panel = window.simulation.panel
    assert not panel.run() and "材質" in panel.message.text() and panel.tabs.currentIndex() == 2
    window.controller.execute("part_material_set", {"part_id": window.controller.part_id, "name": "鋼 AISI 1020"})
    assert not panel.run() and "夾具" in panel.message.text()
    window.selection.set([end_face(window, 0.0)])
    panel.add_fixture()
    assert not panel.run() and "負載" in panel.message.text()


def test_the_material_page_applies_a_library_material_to_the_part(window, qapp):
    beam(window, qapp)
    window.simulation.open()
    panel = window.simulation.panel
    assert "還沒有指定材質" in panel.material_label.text()
    panel.material_combo.setCurrentIndex(panel.material_combo.findData("鋁合金 6061"))
    assert panel.apply_material()
    assert window.controller.part.material["name"] == "鋁合金 6061"
    assert "68.9" in panel.material_label.text() and "276" in panel.material_label.text()
    panel.yield_spin.setValue(300.0)
    panel.yield_spin.editingFinished.emit()
    assert panel.config().yield_strength == 300.0 and "300" in panel.material_label.text()


def test_run_in_the_background_shows_the_plots_and_matches_beam_theory(window, qapp):
    panel = set_up(window, qapp, mesh="coarse")
    panel.config()
    t0 = time.time()
    assert panel.run()
    assert panel.runner.running and not panel.run_button.isEnabled() and panel.cancel_button.isEnabled()
    assert not panel.run()  # one at a time
    panel.wait(120)
    _pump(qapp, 4)
    result = panel.current_result()
    assert result is not None and time.time() - t0 < 60
    assert panel.progress.value() == 100 and panel.tabs.currentIndex() == 4 and panel.run_button.isEnabled()
    inertia = 10 * 8**3 / 12
    assert result.stats["max_displacement"] == pytest.approx(200 * 60**3 / (3 * 205000 * inertia), rel=0.1)
    # the von Mises plot is on: the model's shading is replaced by one coloured overlay with a legend
    display = window.simulation.display
    assert display.plot.active and display.plot.kind == "simulation" and display.plot_key == "vm"
    assert display.plot.bar is not None and len(display._markers) == 2 and display._setup == []
    assert "安全" in panel.summary.text()
    colors = display.plot.actor.GetMapper().GetInput().GetPointData().GetScalars()
    assert colors.GetRange()[1] == pytest.approx(result.stats["max_von_mises"], rel=0.3)  # the peak node sits at the clamp edge, the overlay samples the tessellation
    # the other plots
    for key, kind in (("disp", "simulation"), ("fos", "simulation"), ("deformed", "simulation")):
        panel.show_plot(key)
        assert display.plot_key == key and display.plot.kind == kind
    # the deformed shape moves the surface by the (exaggerated) displacement
    panel.show_plot("deformed")
    panel.scale_spin.setValue(0.0)
    flat = np.array(display.plot.actor.GetMapper().GetInput().GetPoints().GetData())
    panel.scale_spin.setValue(50.0)
    bent = np.array(display.plot.actor.GetMapper().GetInput().GetPoints().GetData())
    tip = flat[:, 0] > 59.0
    assert (bent[tip, 2] - flat[tip, 2]).mean() == pytest.approx(-50.0 * result.stats["max_displacement"], rel=0.15)
    panel.marker_check.setChecked(False)
    assert display._markers == []
    panel.clear_button.click()
    assert not display.plot.active and len(display._setup) >= 3  # the set-up markers come back


def test_a_run_can_be_cancelled(window, qapp):
    panel = set_up(window, qapp, mesh="fine")
    assert panel.run()
    deadline = time.time() + 20
    while time.time() < deadline and panel.progress.value() < 1:
        _pump(qapp, 2)
        time.sleep(0.02)
    panel.cancel_button.click()
    panel.wait(60)
    _pump(qapp, 3)
    assert not panel.runner.running and panel.status.text() == "已取消" and panel.current_result() is None
    assert not window.simulation.display.plot.active and panel.run_button.isEnabled()


def test_changing_the_model_or_the_setup_makes_the_result_stale(window, qapp):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    assert panel.current_result() is not None and window.simulation.display.plot.active
    extrude = window.controller.part.features[-1].id
    window.controller.execute("feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude, "params": {"depth": 9}})
    _pump(qapp, 4)
    assert panel.current_result() is None and not window.simulation.display.plot.active
    assert "作廢" in panel.summary.text()
    run_and_wait(panel, qapp)
    assert panel.current_result() is not None
    assert panel.set_mesh("medium") is None
    _pump(qapp, 2)
    assert panel.current_result() is None  # a setup change drops the result too


def test_the_report_is_an_html_file_with_four_pictures(window, qapp, tmp_path):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    target = tmp_path / "report.html"
    saved = panel.save_report(str(target), width=480, height=320)
    assert saved == target and target.exists()
    html = target.read_text(encoding="utf-8")
    assert html.count("data:image/png;base64,") == 4
    assert "靜態應力分析報告" in html and "最大 von Mises 應力" in html and "鋼 AISI 1020" in html and "夾具1" in html
    assert window.simulation.display.plot_key == "vm"  # the viewport shows the chosen plot again
    # a picture is a real picture, not an empty background
    import base64
    import re

    first = base64.b64decode(re.findall(r"base64,([A-Za-z0-9+/=]+)'", html)[0])
    assert first[:8] == b"\x89PNG\r\n\x1a\n" and len(first) > 3000
