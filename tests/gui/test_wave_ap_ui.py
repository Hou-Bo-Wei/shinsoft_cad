"""Wave AP in the real part window: saved results come back without solving, result units follow the document,
the max / min labels are overlay text, the probe, and a section view together with a result plot."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from shincad.core.doc_props import DocumentProperties, set_properties  # noqa: E402
from shincad.core.units import DocUnits  # noqa: E402
from shincad.gui.simulation_ui import StudyRunner  # noqa: E402
from shincad.kernel.analysis_section import SectionPlane  # noqa: E402
from test_sketch_editor import _pump  # noqa: E402
from test_wave_an_stress_ui import qapp, run_and_wait, set_up, window  # noqa: E402,F401


def test_a_saved_result_is_shown_after_reopening_without_solving(window, qapp, tmp_path, monkeypatch):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    before = panel.current_result().stats
    path = tmp_path / "beam.shcad"
    window.controller.save(path)
    window.simulation.close()
    window.controller.open(path)
    _pump(qapp, 4)
    monkeypatch.setattr(StudyRunner, "start", lambda *a, **k: (_ for _ in ()).throw(AssertionError("solved again")))
    assert window.simulation.open()
    _pump(qapp, 3)
    panel = window.simulation.panel
    result = panel.current_result()
    assert result is not None and result.stats["max_von_mises"] == pytest.approx(before["max_von_mises"], rel=1e-5)
    assert window.simulation.display.plot.active and window.simulation.display.plot_key == "vm"
    assert "安全" in panel.summary.text()


def test_stress_and_length_units_follow_the_document_units(window, qapp):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    display = window.simulation.display
    result = panel.current_result()
    assert display.plot.bar.GetTitle() == "von Mises (MPa)"
    set_properties(window.controller.document, DocumentProperties(units=DocUnits.preset("IPS")))
    window.controller.document.notify_view()  # what the document-properties command does
    _pump(qapp, 2)
    assert display.plot.bar.GetTitle() == "von Mises (psi)"
    top = display.plot.actor.GetMapper().GetInput().GetPointData().GetScalars().GetRange()[1]
    assert top == pytest.approx(result.stats["max_von_mises"] * 145.0377, rel=0.3)
    assert "psi" in display._markers[0].GetInput() and "Max" in display._markers[0].GetInput()
    panel.show_plot("disp")
    assert display.plot.bar.GetTitle() == "Displacement (in)" and "in" in display._markers[0].GetInput()
    assert "psi" in panel.summary.text() or "in" in panel.summary.text()
    set_properties(window.controller.document, DocumentProperties())
    panel.show_plot("vm")
    assert "MPa" in display._markers[0].GetInput()


def test_the_max_and_min_labels_are_overlay_text_that_the_model_cannot_hide(window, qapp):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    display = window.simulation.display
    assert len(display._markers) == 2
    for label in display._markers:
        assert label.IsA("vtkTextActor")
        assert label.GetPositionCoordinate().GetCoordinateSystem() == 6  # VTK_WORLD: drawn in the overlay pass
        assert label.GetInput().startswith("+ ")
    assert {m.GetInput().split()[1] for m in display._markers} == {"Max", "Min"}


def test_the_probe_labels_the_value_at_a_clicked_point(window, qapp):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    display = window.simulation.display
    assert window.picker.point_placer is None
    panel.probe_check.setChecked(True)
    assert window.picker.point_placer is not None
    assert window.picker.point_placer(0, (30.0, 0.0, 8.0))
    assert len(display._probes) == 1 and "MPa" in display._probes[0].GetInput()
    assert "探測" in panel.probe_label.text()
    expected = 6 * 200.0 * 30.0 / (10 * 8**2)
    assert float(display._probes[0].GetInput().split()[1]) == pytest.approx(expected, rel=0.25)
    panel.show_plot("fos")  # another quantity: the old labels are gone
    assert display._probes == []
    assert window.picker.point_placer(0, (30.0, 0.0, 8.0)) and "MPa" not in display._probes[0].GetInput()
    panel.probe_check.setChecked(False)
    assert window.picker.point_placer is None and display._probes == [] and panel.probe_label.text() == ""


def test_a_section_view_clips_the_result_plot(window, qapp):
    panel = set_up(window, qapp)
    run_and_wait(panel, qapp)
    display = window.simulation.display
    mapper = display.plot.actor.GetMapper()
    assert mapper.GetNumberOfClippingPlanes() == 0
    view = window.analysis.section_tools.view
    view.set_planes([SectionPlane.standard("front", offset=5.0)])
    _pump(qapp, 3)
    assert display.plot.actor.GetMapper().GetNumberOfClippingPlanes() == 1
    panel.show_plot("disp")  # a new overlay actor is clipped too
    _pump(qapp, 2)
    assert display.plot.actor.GetMapper().GetNumberOfClippingPlanes() == 1
    view.clear()


def test_the_frequency_analysis_lists_modes_and_draws_the_mode_shape(window, qapp):
    panel = set_up(window, qapp)
    panel.modes_spin.setValue(3)
    assert panel.run_frequency(), panel.message.text()
    assert panel.runner.running and not panel.frequency_button.isEnabled()
    panel.wait(120)
    _pump(qapp, 4)
    modal = panel.current_modal()
    assert modal is not None and modal.count == 3 and panel.mode_list.count() == 3
    assert "Hz" in panel.mode_list.item(0).text() and panel.status.text().startswith("完成：3 個模態")
    display = window.simulation.display
    assert display.plot_key == "mode" and display.plot.active and display._markers == []
    assert display.plot.bar.GetTitle() == "Mode shape (relative)"
    assert "模態 1" in panel.summary.text()
    panel.mode_list.setCurrentRow(1)
    assert "模態 2" in panel.summary.text() and display.plot_key == "mode"
    # the probe has nothing to say about a mode shape
    assert window.simulation.probe_at(0, (30.0, 0.0, 8.0)) is False
    # a model change makes the modes stale
    extrude = window.controller.part.features[-1].id
    window.controller.execute("feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude, "params": {"depth": 9}})
    _pump(qapp, 4)
    assert panel.current_modal() is None and panel.mode_list.count() == 0 and not display.plot.active


def test_the_frequency_analysis_says_what_is_missing(window, qapp):
    from test_wave_an_stress_ui import beam

    beam(window, qapp)
    assert window.simulation.open()
    panel = window.simulation.panel
    assert not panel.run_frequency() and "材質" in panel.message.text()
    window.controller.execute("part_material_set", {"part_id": window.controller.part_id, "name": "鋼 AISI 1020"})
    assert not panel.run_frequency() and "夾具" in panel.message.text()
