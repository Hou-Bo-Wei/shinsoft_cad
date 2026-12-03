"""Wave AE: tapped-hole callouts and cosmetic threads in drawing views (ISO 6410)."""

import math

import pytest
from drawing_helpers import _add

from shincad.core.document import Document
from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.drawing.annotate import dim_text
from shincad.drawing.fileio import new_drawing_document
from shincad.drawing.render import render_sheet
from shincad.kernel import references as refs
from shincad.kernel.topology import list_faces
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def ok(result):
    assert result.ok, result.message
    return result.data


def _plate(tmp_path, hole_params, *, stud=False):
    """A 60 x 40 x 20 plate (top plane) with a tapped hole (or a stud) as given."""
    document = Document(name="plate")
    session = Session(document)
    part_id = session.execute("part_create", {"name": "plate"}).data["part_id"]
    part = document.parts[0]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 60, 40)
    sid = _add(session, part_id, "sketch", {"sketch": sketch.to_dict()})
    _add(session, part_id, "extrude", {"sketch": sid, "depth": 20, "mode": "add"})
    top = max((f for f in list_faces(part.shape) if f.surface_type == "plane"), key=lambda f: f.center[2])
    if stud:
        boss = Sketch(SketchPlane.named("top"))
        c = boss.add_point(30, 20)
        boss.add_circle(c, 3.0)
        bid = _add(session, part_id, "sketch", {"sketch": boss.to_dict()})
        _add(session, part_id, "extrude", {"sketch": bid, "depth": 35, "mode": "add"})
        cyl = next(f for f in list_faces(part.shape) if f.surface_type == "cylinder")
        _add(session, part_id, "cosmetic_thread", {
            "target": {"kind": "face", "selector": refs.face_reference(part.shape, cyl.index)}, **hole_params,
        })
    else:
        params = {"face": {"kind": "face", "selector": refs.face_reference(part.shape, top.index)}, "points": [[15, 20]], **hole_params}
        _add(session, part_id, "hole", params)
    path = tmp_path / "plate.shcad"
    save_document(document, path)
    return path


def _texts(render):
    return [p.text for p in render.prims if p.kind == "text" and p.layer in ("DIMENSIONS", "DANGLING")]


def _callout(session, kind):
    return [d for d in session.document.drawing_data["dimensions"] if d.get("ref", {}).get("callout") == kind]


def _draw(path, with_iso=False):
    session = Session(new_drawing_document(str(path)))
    ids = ok(session.execute("view_standard_add", {"with_iso": with_iso}))
    ok(session.execute("dimension_import_model", {}))
    return session, ids


def test_blind_tapped_hole_callout_reads_thread_then_drill(tmp_path):
    path = _plate(tmp_path, {"hole_type": "tapped", "thread_size": "M6", "end": "blind", "depth": 15, "thread_depth": 12})
    session, _ = _draw(path)
    (hole,) = _callout(session, "hole")
    assert hole["lines"] == ["M6x1.0 ▽12", "Ø5 ▽15"]
    assert hole["radius"] == pytest.approx(2.5)
    assert {"M6x1.0 ▽12", "Ø5 ▽15"} <= set(_texts(render_sheet(session.document.drawing_data)))


def test_through_tapped_hole_callout(tmp_path):
    path = _plate(tmp_path, {"hole_type": "tapped", "thread_size": "M8", "thread_series": "fine", "end": "through_all"})
    session, _ = _draw(path)
    (hole,) = _callout(session, "hole")
    assert hole["lines"] == ["M8x1.0 貫穿"]
    assert dim_text(hole) == "M8x1.0 貫穿"


def test_pipe_tapped_callout(tmp_path):
    path = _plate(tmp_path, {"hole_type": "pipe_tapped", "pipe_size": "Rc1/4", "end": "blind", "depth": 16})
    session, _ = _draw(path)
    (hole,) = _callout(session, "hole")
    assert hole["lines"][0].startswith("Rc 1/4 ▽") and hole["lines"][1] == "Ø11.2 ▽16"


def _thin(render, owner_prefix="view:"):
    return [p for p in render.prims if p.layer in ("VISIBLE", "HIDDEN") and p.width == 0.25 and p.owner.startswith(owner_prefix)]


def test_internal_thread_end_view_has_a_three_quarter_circle(tmp_path):
    path = _plate(tmp_path, {"hole_type": "tapped", "thread_size": "M6", "end": "blind", "depth": 15, "thread_depth": 12})
    session, ids = _draw(path)
    render = render_sheet(session.document.drawing_data)
    arcs = [p for p in render.prims if p.kind == "arc" and p.owner == f"view:{ids['top']}" and p.layer == "VISIBLE"]
    thread = [p for p in arcs if abs(p.r - 3.0 * _scale(session)) < 1e-6]  # the major diameter, Ø6
    assert len(thread) == 1
    assert (thread[0].a1 - thread[0].a0) % 360 == pytest.approx(270.0)
    assert thread[0].width == pytest.approx(0.25)  # thin


def _scale(session):
    return float(session.document.drawing_data["sheets"][0].get("scale", 1.0))


def test_internal_thread_side_view_is_dashed_when_hidden_lines_show(tmp_path):
    path = _plate(tmp_path, {"hole_type": "tapped", "thread_size": "M6", "end": "blind", "depth": 15, "thread_depth": 12})
    session, ids = _draw(path)
    data = session.document.drawing_data
    for view in data["views"]:
        view["display"] = "hidden_dashed"
    render = render_sheet(data)
    owner = f"view:{ids['front']}"
    dashed = [p for p in render.prims if p.owner == owner and p.layer == "HIDDEN" and p.kind == "line" and p.style == "dashed"]
    s = _scale(session)
    # the hole's own wall lines (Ø5) and the thread's major diameter lines (Ø6) both run along the hole
    spans = sorted({round(abs(p.pts[0][0] - p.pts[1][0]), 3) + round(abs(p.pts[0][1] - p.pts[1][1]), 3) for p in dashed})
    assert any(abs(span - 12.0 * s) < 1e-3 for span in spans)  # the thread length, 12 mm
    assert any(abs(span - 15.0 * s) < 1e-3 for span in spans)  # the drilled depth


def test_external_thread_side_view_has_two_thin_visible_lines(tmp_path):
    path = _plate(tmp_path, {"end": "blind", "length": 12, "size": "M6"}, stud=True)
    session, ids = _draw(path)
    render = render_sheet(session.document.drawing_data)
    owner = f"view:{ids['front']}"
    s = _scale(session)
    thin = [p for p in render.prims if p.owner == owner and p.layer == "VISIBLE" and p.kind == "line" and p.width == 0.25]
    lengths = [math.dist(*p.pts) for p in thin]
    assert sum(1 for length in lengths if abs(length - 12 * s) < 1e-6) == 2
    # the lines sit at the minor diameter (d3 = 4.77 mm), not on the outline
    offsets = sorted({round(p.pts[0][0], 3) for p in thin if abs(math.dist(*p.pts) - 12 * s) < 1e-6})
    assert len(offsets) == 2 and offsets[1] - offsets[0] == pytest.approx((6 - 2 * 0.6134) * s, abs=1e-3)


def test_external_thread_end_view_arc_and_callout(tmp_path):
    path = _plate(tmp_path, {"end": "blind", "length": 12, "size": "M6"}, stud=True)
    session, ids = _draw(path)
    render = render_sheet(session.document.drawing_data)
    s = _scale(session)
    arcs = [p for p in render.prims if p.kind == "arc" and p.owner == f"view:{ids['top']}" and p.width == 0.25]
    assert any(abs(p.r - (6 - 2 * 0.6134) / 2 * s) < 1e-6 for p in arcs)
    (call,) = _callout(session, "thread")
    assert call["lines"] == ["M6x1.0-6g ▽12"]
    assert "M6x1.0-6g ▽12" in _texts(render)


def test_no_threads_no_thin_curves(tmp_path):
    path = _plate(tmp_path, {"hole_type": "simple", "diameter": 5, "end": "through_all"})
    session, ids = _draw(path)
    render = render_sheet(session.document.drawing_data)
    arcs = [p for p in render.prims if p.kind == "arc" and p.owner == f"view:{ids['top']}"]
    assert not arcs
