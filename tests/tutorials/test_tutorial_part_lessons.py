"""Part lessons 02-06 build what they promise (engine level), plus the ops, checks and variables they added."""

from __future__ import annotations

import pytest

from shincad.kernel.volume import measure_volume
from shincad.tutorials import get_lesson
from shincad.tutorials.checks import CHECKS
from shincad.tutorials.headless import HeadlessHost, load_document_of
from shincad.tutorials.host import DemoError
from shincad.tutorials.part_vars import part_variables
from shincad.tutorials.runner import LessonRunner
from shincad.tutorials.sketch_ops import resolve_token


def _run(lesson_id: str, folder):
    lesson = get_lesson(lesson_id)
    host = HeadlessHost("part", workdir=folder)
    if lesson.start is not None:
        _, document = load_document_of(lesson.start.build(folder))
        host = HeadlessHost("part", workdir=folder, document=document)
    LessonRunner(lesson, host, folder).run_all(strict=True)
    return host


def _types(host):
    return [f.type for f in host.document.parts[0].features]


def _volume(host) -> float:
    return measure_volume(host.document.parts[0].shape).value


def _no_errors(host) -> None:
    assert all(s.state != "error" for s in host.document.parts[0].statuses.values())


def test_revolve_sweep_makes_a_stepped_shaft_with_a_bent_handle(tmp_path):
    host = _run("revolve-sweep", tmp_path)
    assert _types(host) == ["sketch", "revolve", "sketch", "sketch", "sweep"]
    assert _volume(host) == pytest.approx(23964, rel=0.01)
    _no_errors(host)
    assert host.saved_path().endswith(".shcad") and not host.is_dirty()


def test_loft_shell_rib_makes_a_hollow_hopper_with_a_rib(tmp_path):
    host = _run("loft-shell-rib", tmp_path)
    assert _types(host) == ["sketch", "ref_plane", "sketch", "loft", "shell", "sketch", "rib"]
    assert _volume(host) == pytest.approx(18297.4, rel=0.01)
    _no_errors(host)


def test_patterns_mirror_builds_the_flange_with_both_patterns_and_the_mirror(tmp_path):
    host = _run("patterns-mirror", tmp_path)
    features = host.document.parts[0].features
    pattern = next(f for f in features if f.type == "circular_pattern")
    assert pattern.params["count"] == 8
    assert [f.type for f in features][-2:] == ["linear_pattern", "mirror"]
    _no_errors(host)
    box = host.document.parts[0].shape.BoundingBox()
    assert (box.xmin, box.xmax) == pytest.approx((-62, 62), abs=0.5)


def test_sketch_relations_ends_with_a_frame_and_a_lip(tmp_path):
    host = _run("sketch-relations", tmp_path)
    assert _types(host).count("extrude") == 2
    assert _volume(host) == pytest.approx(12434.8, rel=0.01)
    _no_errors(host)


def test_hole_chamfer_thread_adds_every_finishing_feature_and_an_appearance(tmp_path):
    host = _run("hole-chamfer-thread", tmp_path)
    assert {"hole", "chamfer", "fillet", "cosmetic_thread"} <= set(_types(host))
    assert host.document.parts[0].appearances
    _no_errors(host)


# -- ops, checks and variables ----------------------------------------------------------------------------------------


@pytest.fixture
def sketch_host(tmp_path):
    host = HeadlessHost("part", workdir=tmp_path)
    host.op_sketch_begin(plane="top")
    return host


def test_sketch_draw_polyline_shares_points_and_tokens_resolve(sketch_host):
    sketch_host.op_sketch_draw("polyline", points=[[0, 0], [20, 0], [20, 10], [0, 10]], closed=True)
    sketch = sketch_host.sketch()
    assert len(sketch.lines) == 4 and len(sketch.points) == 4
    assert resolve_token(sketch, "line:0.p1") == sketch.lines[0].p1
    with pytest.raises(Exception):
        resolve_token(sketch, "line:9")


def test_sketch_relation_and_edit_ops(sketch_host):
    sketch_host.op_sketch_draw("polyline", points=[[0, 0], [20, 3], [25, 12]])
    assert not CHECKS["sketch_constraint"].func(sketch_host, type="horizontal")
    sketch_host.op_sketch_relation("horizontal", entities=["line:0"])
    sketch_host.op_sketch_draw("centerline", p1=[-5, 0], p2=[-5, 30])
    assert CHECKS["sketch_constraint"].func(sketch_host, type="horizontal")
    assert CHECKS["sketch_construction"].func(sketch_host)
    sketch_host.op_sketch_edit("construction", entities=["line:1"], flag=True)
    assert CHECKS["sketch_extent"].func(sketch_host, max_width=25.0001)
    assert not CHECKS["sketch_extent"].func(sketch_host, max_width=10)
    sketch_host.op_sketch_relation("horizontal", entities=["line:0"], remove=True)
    assert not CHECKS["sketch_constraint"].func(sketch_host, type="horizontal")


def test_conflicting_relations_make_the_sketch_over_defined(sketch_host):
    sketch_host.op_sketch_draw("polyline", points=[[10, 10], [70, 18], [66, 52], [14, 48]], closed=True)
    for kind, entity in (("horizontal", "line:0"), ("horizontal", "line:2"), ("vertical", "line:1"), ("vertical", "line:3")):
        sketch_host.op_sketch_relation(kind, entities=[entity])
    sketch_host.op_sketch_relation("coincident", entities=["line:0.p1", "origin"])
    sketch_host.op_sketch_relation("equal", entities=["line:0", "line:3"])
    sketch_host.op_sketch_dimension(type="length", line=0, value=50)
    assert CHECKS["sketch_fully_defined"].func(sketch_host)
    assert not CHECKS["sketch_over_defined"].func(sketch_host)
    sketch_host.op_sketch_relation("parallel", entities=["line:0", "line:3"])
    assert CHECKS["sketch_over_defined"].func(sketch_host)
    assert not CHECKS["sketch_over_defined"].func(sketch_host, over=False)


def test_sketch_ops_report_a_clear_error_without_an_open_sketch(tmp_path):
    host = HeadlessHost("part", workdir=tmp_path)
    with pytest.raises(DemoError):
        host.op_sketch_draw("circle", center=[0, 0], radius=5)


def test_view_op_accepts_the_known_names_only(tmp_path):
    host = HeadlessHost("part", workdir=tmp_path)
    for name in ("fit", "iso", "front", "top", "right"):
        host.op_view(name)
    with pytest.raises(DemoError):
        host.op_view("bottom")


def test_sketch_begin_on_opens_a_sketch_on_a_reference_plane(tmp_path):
    host = HeadlessHost("part", workdir=tmp_path)
    host.op_select(plane="top")
    host.op_sketch_begin(plane="top")
    host.op_sketch_add(entity="center_rectangle", width=20, height=20)
    host.op_sketch_exit()
    host.op_form_open(action="ref_plane")
    host.op_form_set(values={"base": {"kind": "datum", "name": "top"}, "offset": 10})
    host.op_form_apply()
    variables = part_variables(host.document)
    assert set(variables) == {"sketch_1", "ref_plane_1"}
    host.op_sketch_begin_on(variables["ref_plane_1"])
    assert host.sketch() is not None
    assert CHECKS["sketch_open"].func(host, plane="face")


def test_form_field_set_and_part_has_appearance_checks(tmp_path):
    host = HeadlessHost("part", workdir=tmp_path)
    assert not CHECKS["form_field_set"].func(host, key="path")
    assert not CHECKS["part_has_appearance"].func(host)


def test_part_variables_count_features_per_type_from_one(tmp_path):
    host = _run("loft-shell-rib", tmp_path)
    variables = part_variables(host.document)
    features = host.document.parts[0].features
    assert variables["sketch_1"] == features[0].id and variables["sketch_3"] == features[5].id
    assert variables["rib_1"] == features[-1].id and "sketch_4" not in variables
