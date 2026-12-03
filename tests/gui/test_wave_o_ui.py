"""Wave O in the editor: spline / ellipse / partial-ellipse tools, dimensions on them, dragging,
linked 轉換圖元 with the 中斷連結 menu item, icons and tool-bar entries.

The first half feeds synthetic pointers to the tools (no window); the second half drives the real main
window with real Qt mouse events on the secondary screen (see conftest).
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.gui.sketch import geometry2d as g2  # noqa: E402
from shincad.gui.sketch.tools import DimensionTool, Pointer, SelectTool, make_tool  # noqa: E402
from shincad.gui.sketch.workspace import LINK_PREFIX, SketchWorkspace  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch import spline as spl  # noqa: E402
from shincad.sketch.features import effective_sketch_data  # noqa: E402
from shincad.sketch.model import Ellipse, Sketch, Spline  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from shincad.sketch.profiles import find_profiles  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402

MM = 0.1


def P(x: float, y: float, **kw) -> Pointer:
    return Pointer((x, y), 8 * MM, MM, **kw)


def click(tool, x, y, **kw):
    pointer = P(x, y, **kw)
    tool.move(pointer)
    tool.press(pointer)
    tool.release(pointer)


def _ws() -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named("front")))


def _tool(name, ws):
    return make_tool(name, ws, lambda spec, existing: None)


# -- spline tool -------------------------------------------------------------------------------------


def test_spline_tool_collects_points_and_finishes_on_double_click():
    ws = _ws()
    tool = _tool("spline", ws)
    for x, y in ((0, 0), (20, 15), (40, -5), (60, 10)):
        click(tool, x, y)
    assert tool.busy and not ws.sketch.splines
    assert tool.preview() and len(tool.preview()[0]) > 8  # the curve being made is drawn
    assert tool.double_click(P(60, 10)) is True
    assert not tool.busy
    (spline,) = ws.sketch.splines
    assert not spline.closed and len(spline.points) == 4
    assert [(p.x, p.y) for p in map(ws.sketch.get, spline.points)] == [(0, 0), (20, 15), (40, -5), (60, 10)]


def test_spline_tool_escape_finishes_and_clicking_the_first_point_closes():
    ws = _ws()
    tool = _tool("spline", ws)
    for x, y in ((0, 0), (30, 0), (30, 20)):
        click(tool, x, y)
    assert tool.cancel() is True  # Esc keeps what was drawn
    assert len(ws.sketch.splines) == 1 and not tool.busy
    assert tool.cancel() is False

    ws2 = _ws()
    tool = _tool("spline", ws2)
    for x, y in ((0, 0), (30, 0), (30, 20), (0, 20)):
        click(tool, x, y)
    click(tool, 0.2, 0.1)  # the first point again
    (closed,) = ws2.sketch.splines
    assert closed.closed and len(closed.points) == 4 and not tool.busy
    assert len(find_profiles(ws2.sketch).profiles) == 1


def test_spline_tool_with_one_point_makes_nothing_and_a_snapped_end_reuses_the_point():
    ws = _ws()
    line = ws.add_line((0, 0), (20, 0))
    end = ws.sketch.get(line).p2
    tool = _tool("spline", ws)
    click(tool, 20, 0)  # snaps to the line's end point
    click(tool, 40, 15)
    click(tool, 60, 5)
    tool.double_click(P(60, 5))
    spline = ws.sketch.splines[0]
    assert spline.points[0] == end  # shares the point instead of making a new one
    solo = _ws()
    one = _tool("spline", solo)
    click(one, 5, 5)
    one.cancel()
    assert not solo.sketch.splines


def test_dragging_a_spline_point_and_the_whole_spline():
    ws = _ws()
    sketch = ws.sketch
    spline_id, points = sketch.add_spline_xy([(0, 0), (20, 15), (40, -5), (60, 10)])
    ws.solve(apply=False)
    tool = SelectTool(ws, lambda s, e: None)
    tool.min_drag_interval = 0.0
    tool.press(P(20, 15))
    tool.drag(P(25, 20))
    tool.release(P(25, 20))
    moved = ws.sketch.get(points[1])
    assert (moved.x, moved.y) == pytest.approx((25, 20), abs=1e-6)
    assert ws.sketch.get(points[0]).x == 0
    # grab the curve itself (between the 1st and 2nd point): everything moves together
    poly = g2.entity_polyline(ws.sketch, spline_id)
    mid = poly[len(poly) // 6]
    tool2 = SelectTool(ws, lambda s, e: None)
    tool2.min_drag_interval = 0.0
    before = [(ws.sketch.get(p).x, ws.sketch.get(p).y) for p in points]
    tool2.press(P(*mid))
    tool2.drag(P(mid[0] + 5, mid[1] + 3))
    tool2.release(P(mid[0] + 5, mid[1] + 3))
    after = [(ws.sketch.get(p).x, ws.sketch.get(p).y) for p in points]
    for (x0, y0), (x1, y1) in zip(before, after):
        assert (x1 - x0, y1 - y0) == pytest.approx((5, 3), abs=1e-4)


def test_geometry_helpers_know_splines_and_ellipses():
    ws = _ws()
    sid, _ = ws.sketch.add_spline_xy([(0, 0), (20, 10), (40, 0)])
    eid = ws.add_ellipse((0, 40), (30, 40), (0, 50))
    poly = g2.entity_polyline(ws.sketch, sid)
    assert poly[0] == (0, 0) and poly[-1] == (40, 0)
    assert g2.entity_distance(ws.sketch, sid, (20, 10)) == pytest.approx(0.0, abs=1e-6)
    quarter = poly[len(poly) // 4]
    assert g2.pick(ws.sketch, (quarter[0], quarter[1] + 0.2), 0.5) == sid
    # the ellipse passes through (30, 40) and (0, 50): 30 x 10 radii
    assert g2.entity_distance(ws.sketch, eid, (0, 50)) == pytest.approx(0.0, abs=1e-6)
    assert g2.closest_point_on(ws.sketch, eid, (0, 60)) == pytest.approx((0, 50), abs=0.3)
    anchor = g2.entity_anchor(ws.sketch, sid)
    assert g2.entity_distance(ws.sketch, sid, anchor) == pytest.approx(0.0, abs=1e-6)
    # edges of splines / ellipses are not snap targets (no point-on relation exists for them)
    assert g2.snap_point(ws.sketch, quarter, 0.5, edges=True) is None


# -- ellipse tools -----------------------------------------------------------------------------------


def test_ellipse_tool_centre_major_minor_makes_an_ellipse_with_axes():
    ws = _ws()
    tool = _tool("ellipse", ws)
    click(tool, 10, 10)
    click(tool, 40, 10)
    assert tool.preview()  # the axis line, then the curve while the minor end is chosen
    tool.move(P(10, 20))
    assert len(tool.preview()) == 3
    click(tool, 10, 20)
    (ellipse,) = ws.sketch.ellipses
    assert not ellipse.partial and ellipse.major_axis and ellipse.minor_axis
    geom = ws.sketch.ellipse_geometry(ellipse)
    assert (geom.a, geom.b) == pytest.approx((30.0, 10.0))
    assert ws.sketch.get(ellipse.major_axis).construction and ws.sketch.get(ellipse.minor_axis).construction
    assert ws.solve_ok and ws.result.dof == 7 - 2  # centre 2 + the 3 point params of an ellipse = 5 free numbers


def test_ellipse_minor_end_is_made_perpendicular_to_the_click():
    ws = _ws()
    tool = _tool("ellipse", ws)
    click(tool, 0, 0)
    click(tool, 30, 0)
    click(tool, 12, -8)  # not on the perpendicular: only the distance to the axis counts, on the clicked side
    ellipse = ws.sketch.ellipses[0]
    minor = ws.sketch.get(ellipse.minor)
    assert (minor.x, minor.y) == pytest.approx((0.0, -8.0), abs=1e-6)


def test_ellipse_tool_without_a_minor_radius_says_so():
    ws = _ws()
    tool = _tool("ellipse", ws)
    click(tool, 0, 0)
    click(tool, 30, 0)
    click(tool, 12, 0)  # on the major axis: no minor radius
    assert not ws.sketch.ellipses and "短軸" in tool.message


def test_partial_ellipse_tool_takes_five_clicks_and_its_ends_lie_on_the_curve():
    ws = _ws()
    tool = _tool("ellipse_partial", ws)
    for x, y in ((0, 0), (30, 0), (0, 12)):
        click(tool, x, y)
    assert len(tool.preview()) >= 3
    click(tool, 40, 1)  # start: moved onto the ellipse
    click(tool, -20, 14)  # end
    (ellipse,) = ws.sketch.ellipses
    assert ellipse.partial
    geom = ws.sketch.ellipse_geometry(ellipse)
    for pid in (ellipse.start, ellipse.end):
        p = ws.sketch.get(pid)
        assert (p.x / 30.0) ** 2 + (p.y / 12.0) ** 2 == pytest.approx(1.0, abs=1e-9)
    assert geom.a == pytest.approx(30.0)
    assert ws.solve_ok


def test_dimensioning_an_ellipse_goes_to_the_nearer_axis_and_a_spline_gives_a_message():
    ws = _ws()
    eid = ws.add_ellipse((0, 0), (30, 0), (0, 12))
    ellipse = ws.sketch.get(eid)
    asked: list[tuple] = []

    def ask(spec, existing):
        asked.append((spec.type, spec.refs, round(spec.value, 3)))
        return 35.0 if len(asked) == 1 else 15.0

    tool = DimensionTool(ws, ask)
    click(tool, 29.7, 0.9)  # the curve near the major end: the major axis is dimensioned
    assert tool.picked == [ellipse.major_axis]
    click(tool, 15, -25)  # empty space: place it
    assert asked[0][0] == "distance" and asked[0][2] == pytest.approx(30.0)
    assert ws.sketch.ellipse_geometry(ellipse).a == pytest.approx(35.0)
    click(tool, 3.0, 11.94)  # the curve near the minor end
    assert tool.picked == [ellipse.minor_axis]
    click(tool, -20, 5)
    assert ws.sketch.ellipse_geometry(ellipse).b == pytest.approx(15.0)
    assert ws.solve_ok

    sid, _ = ws.sketch.add_spline_xy([(0, 40), (20, 55), (40, 40)])
    tool2 = DimensionTool(ws, ask)
    click(tool2, 20, 55.1 - 0.0)
    # the through-point wins when it is clicked; the curve between the points gives the hint
    tool2.cancel()
    poly = g2.entity_polyline(ws.sketch, sid)
    q = poly[len(poly) // 4]
    click(tool2, *q)
    assert not tool2.picked and "雲形線" in tool2.message


def test_relations_from_the_workspace_tangent_spline_to_line_and_coincident_partial_ellipse_end():
    ws = _ws()
    line = ws.add_line((-30, 0), (0, 0))
    ends = ws.sketch.get(line)
    spline_id = ws.add_spline([(0, 0), (20, 15), (40, 0)])
    ws.add_constraint("coincident", (ends.p2, ws.sketch.get(spline_id).points[0]))
    names = [name for name, _refs in ws.applicable_constraints([line, spline_id])]
    assert "tangent" in names
    ws.add_constraint("tangent", (line, spline_id))
    assert ws.solve_ok
    d = spl.bezier_derivative(ws.sketch.spline_segments(spline_id)[0], 0.0)
    la, lb = (ws.sketch.get(ends.p1).x, ws.sketch.get(ends.p1).y), (ws.sketch.get(ends.p2).x, ws.sketch.get(ends.p2).y)
    cross = (lb[0] - la[0]) * d[1] - (lb[1] - la[1]) * d[0]
    assert abs(cross) / (math.dist(la, lb) * math.hypot(*d)) < 1e-6  # the curve leaves along the line

    ws2 = _ws()
    eid = ws2.add_ellipse((0, 0), (30, 0), (0, 12), (30, 1), (0, 14))
    ellipse = ws2.sketch.get(eid)
    tail = ws2.add_line((0, 12), (-20, 12))
    ws2.add_constraint("coincident", (ws2.sketch.get(tail).p1, ellipse.end))
    assert ws2.solve_ok
    end = ws2.sketch.get(ellipse.end)
    join = ws2.sketch.get(ws2.sketch.get(tail).p1)
    assert (join.x, join.y) == pytest.approx((end.x, end.y), abs=1e-6)
    geom = ws2.sketch.ellipse_geometry(ellipse)
    assert geom.point(geom.param((end.x, end.y))) == pytest.approx((end.x, end.y), abs=1e-6)  # still on the curve


# -- linked converted entities in the workspace ------------------------------------------------------


def test_converted_entities_show_a_link_glyph_and_cannot_be_moved_until_unlinked():
    ws = _ws()
    items = [(("line", (0.0, 0.0), (30.0, 0.0)), {"type": "sketch_entity", "feature": "sketch1", "entity": "l1"})]
    ids = ws.convert_linked(items)
    assert ids and ws.sketch.converted
    glyphs = [label for label in ws.labels(0.1) if label.constraint_id.startswith(LINK_PREFIX)]
    assert len(glyphs) == 1 and glyphs[0].glyph == "on_edge"
    assert ws.label_hit(glyphs[0].position, 1.0, 0.1) is None  # it is not a constraint: nothing to select
    from shincad.sketch.errors import SketchError

    with pytest.raises(SketchError, match="中斷連結"):
        ws.move(ids, 5.0, 0.0)
    freed = ws.break_links()
    assert freed and not ws.sketch.converted and not ws.sketch.externals
    assert not [label for label in ws.labels(0.1) if label.constraint_id.startswith(LINK_PREFIX)]
    ws.move(ids, 5.0, 0.0)  # now an ordinary line
    assert ws.undo() and ws.undo() is True


def test_break_links_without_linked_entities_says_so():
    from shincad.sketch.errors import SketchError

    ws = _ws()
    with pytest.raises(SketchError, match="沒有連結"):
        ws.break_links()


# -- the real window ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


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
def mouse(window, qapp):
    return Mouse(window, qapp)


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def test_new_tools_have_icons_chinese_tooltips_and_sit_in_the_sketch_tab(window):
    editor = window.sketch_editor
    manager = window.command_manager
    for name, text in (("spline", "雲形線"), ("ellipse", "橢圓"), ("ellipse_partial", "部分橢圓")):
        action = editor.tool_actions[name]
        assert action.text() == text
        assert icons.icon_path(name) is not None and not action.icon().isNull(), name
        assert action in manager.actions_in("草圖")
        assert text in action.toolTip() or action.statusTip()
    assert icons.icon_path("on_edge") is not None
    group = manager.group_of(editor.tool_actions["ellipse"])
    assert group is not None and tuple(group.actions) == tuple(editor.tool_actions[n] for n in ("ellipse", "ellipse_partial", "polygon"))
    for button in manager.buttons("草圖"):
        assert not button.icon().isNull()


def test_draw_a_closed_spline_and_an_ellipse_with_the_mouse_then_extrude_and_cut(window, mouse, qapp):
    _start(window, "top")
    editor = window.sketch_editor
    editor.tool_actions["spline"].trigger()
    for u, v in ((0, 0), (40, -6), (70, 20), (30, 45), (-5, 25)):
        mouse.click(u, v)
    assert editor.tool_name == "spline" and editor.tool.busy
    mouse.click(0, 0)  # the first point again closes it
    ws = editor.ws
    (spline,) = ws.sketch.splines
    assert spline.closed and len(spline.points) == 5
    assert len(find_profiles(ws.sketch).profiles) == 1
    editor.tool_actions["ellipse"].trigger()
    mouse.click(30, 20)
    mouse.click(45, 20)
    mouse.click(30, 28)
    (ellipse,) = ws.sketch.ellipses
    assert ellipse.major_axis and ws.solve_ok
    assert len(find_profiles(ws.sketch).profiles) == 1  # the ellipse is a hole of the spline region
    editor.confirm_action.trigger()
    assert not editor.active
    sketch_feature = window.controller.part.features[-1]
    assert sketch_feature.type == "sketch"
    stored = Sketch.from_dict(sketch_feature.params["sketch"])
    assert len(stored.splines) == 1 and len(stored.ellipses) == 1
    add_extrude(window.controller, sketch_feature.id, 10)
    area_with_hole = _volume(window) / 10.0
    assert area_with_hole > 1000.0
    ellipse_area = math.pi * 15.0 * 8.0
    assert area_with_hole + ellipse_area > area_with_hole  # the hole was subtracted (sanity)
    stored_hole = Sketch.from_dict(sketch_feature.params["sketch"])
    full = Sketch.from_dict(sketch_feature.params["sketch"])
    full.remove_entity(next(iter(full.ellipses)).id)
    assert find_profiles(full).profiles[0].area == pytest.approx(area_with_hole + ellipse_area, rel=2e-3)
    assert stored_hole.ellipses


def test_spline_tangent_handles_and_dimensions_from_the_context_menu(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["spline"].trigger()
    for u, v in ((0, 0), (30, 20), (60, 0)):
        mouse.click(u, v)
    mouse.double_click(60, 0)
    (spline,) = ws.sketch.splines
    editor.tool_actions["select"].trigger()
    mouse.click(30, 20)  # the middle through-point
    assert ws.selection == [spline.points[1]]
    shown: list[list[str]] = []
    editor.exec_menu = lambda menu, pos: shown.append([a.text() for a in menu.actions() if not a.isSeparator()])
    _right_click(window, mouse, 30, 20)
    assert "加入切線控制點" in shown[-1] and "中斷連結" not in shown[-1]
    menu = editor.build_context_menu()
    action = next(a for a in menu.actions() if a.text() == "加入切線控制點")
    action.trigger()
    spline = ws.sketch.get(spline.id)
    assert spline.handle_of(1)
    menu = editor.build_context_menu()
    assert "移除切線控制點" in [a.text() for a in menu.actions()]
    next(a for a in menu.actions() if a.text() == "移除切線控制點").trigger()
    assert not ws.sketch.get(spline.id).handle_of(1)
    # a distance between two through-points through the dimension tool
    answers = []
    editor.ask_value = lambda spec, existing: (answers.append(spec.type), 50.0)[1]
    editor.tool_actions["dimension"].trigger()
    mouse.click(0, 0)
    mouse.click(60, 0)
    mouse.click(30, -15)
    assert answers == ["hdistance"]
    assert ws.solve_ok


def _right_click(window, mouse, u: float, v: float) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    point = mouse.pos(u, v)
    for kind, buttons in (
        (QEvent.Type.MouseButtonPress, Qt.MouseButton.RightButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
    ):
        local = QPointF(point)
        event = QMouseEvent(
            kind, local, mouse.widget.mapToGlobal(local), Qt.MouseButton.RightButton, buttons, Qt.KeyboardModifier.NoModifier
        )
        QApplication.sendEvent(mouse.widget, event)
        _pump(QApplication.instance(), 1)


def _top_face(window):
    return next(f for f in list_faces(window.controller.part.shape) if f.normal and abs(f.normal[2] - 1) < 1e-6)


def test_convert_face_edges_links_to_the_model_and_follows_a_change_then_break_link(window, qapp):
    base = add_sketch(window.controller)  # 40 x 30 rectangle on top
    add_extrude(window.controller, base, 10)
    _pump(qapp)
    window.picker.click(Pick("face", _top_face(window).index))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    editor.tool_actions["convert_entities"].trigger()
    editor.panel.action_buttons["face"].click()
    editor.panel.action_buttons["apply"].click()
    ws = editor.ws
    assert len(ws.sketch.lines) == 4 and len(ws.sketch.converted) == 4
    assert all(src["type"] == "edge" for src in ws.sketch.externals.values())
    assert len([lbl for lbl in ws.labels(0.1) if lbl.glyph == "on_edge"]) == 4
    assert len(find_profiles(ws.sketch).profiles) == 1
    editor.tool_actions["select"].trigger()
    editor.confirm_action.trigger()
    converted_sketch = window.controller.part.features[-1]
    assert converted_sketch.type == "sketch"

    # change the block in the parent sketch: the converted sketch follows on the rebuild
    wide = Sketch(SketchPlane.named("top"))
    wide.add_rectangle(0, 0, 55, 30)
    result = window.controller.execute(
        "feature_edit", {"part_id": window.controller.part_id, "feature_id": base, "params": {"sketch": wide.to_dict()}}
    )
    assert result.ok, result.message
    part = window.controller.part
    followed = Sketch.from_dict(effective_sketch_data(part.find(converted_sketch.id).params, part.resolved.get(converted_sketch.id)))
    box = followed.bounding_box()
    assert box[2] - box[0] == pytest.approx(55.0)

    # editing it again: the glyphs show, and 中斷連結 in the right-click menu frees the entities
    assert editor.begin_edit(converted_sketch.id)
    ws = editor.ws
    assert len(ws.sketch.converted) == 4
    ws.selection = [ws.sketch.lines[0].id]
    menu = editor.build_context_menu()
    link = next(a for a in menu.actions() if a.text() == "中斷連結")
    link.trigger()
    assert len(ws.sketch.converted) == 3 and len(ws.sketch.externals) == 3  # only the selected one was freed
    ws.selection = [line.id for line in ws.sketch.lines]
    next(a for a in editor.build_context_menu().actions() if a.text() == "中斷連結").trigger()
    assert not ws.sketch.converted and not ws.sketch.externals
    assert not any(a.text() == "中斷連結" for a in editor.build_context_menu().actions())
    assert len(ws.sketch.lines) == 4 and not [lbl for lbl in ws.labels(0.1) if lbl.glyph == "on_edge"]
