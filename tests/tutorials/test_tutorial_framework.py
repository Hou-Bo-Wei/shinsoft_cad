"""The tutorial framework: checks, runner, targets, UI operations, progress, markup (no window)."""

from __future__ import annotations

import pytest

from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.tutorials import Lesson, check, command, step, ui
from shincad.tutorials import checks as checks_module
from shincad.tutorials.headless import HeadlessHost
from shincad.tutorials.host import DemoError
from shincad.tutorials.markup import plain_text, to_html
from shincad.tutorials.model import compare_count
from shincad.tutorials.progress import ProgressStore
from shincad.tutorials.runner import LessonRunner, substitute
from shincad.tutorials.targets import TargetError, parse_target
from shincad.tutorials.ui_ops import validate_ui_params
from shincad.tutorials.validate import lesson_errors


def _lesson(*steps, kind="part", number=2):
    return Lesson(
        id="t", number=number, category="入門", title="t", summary="s", minutes=1, kind=kind, goal="g", steps=tuple(steps)
    )


# -- counts and check validation ----------------------------------------------------------------------------------------


def test_compare_count_accepts_ints_and_operator_strings():
    assert compare_count(2, 2) and not compare_count(3, 2)
    assert compare_count(3, ">=2") and compare_count(1, "<2") and compare_count(0, "==0") and compare_count(1, "!=0")
    assert not compare_count(2, ">2")
    with pytest.raises(ValueError):
        compare_count(1, "many")


def test_validate_check_reports_unknown_names_parameters_and_wrong_window_kinds():
    assert checks_module.validate_check(check("feature_exists", type="extrude")) == []
    assert any("沒有名為" in p for p in checks_module.validate_check(check("nope")))
    assert any("缺少參數" in p for p in checks_module.validate_check(check("feature_exists")))
    assert any("沒有參數" in p for p in checks_module.validate_check(check("feature_exists", type="x", color=1)))
    assert any("要是 str" in p for p in checks_module.validate_check(check("feature_exists", type=3)))
    assert any("要是 count" in p for p in checks_module.validate_check(check("feature_exists", type="x", count="lots")))
    assert any("只能用在" in p for p in checks_module.validate_check(check("component_count", count=1), "part"))


def test_assembly_and_drawing_checks_are_registered():
    for name in ("component_count", "mate_exists", "drawing_view_count", "drawing_dimension_count", "window_kind", "panel_open"):
        assert name in checks_module.CHECKS


def test_assembly_and_drawing_checks_read_the_document():
    assembly = HeadlessHost("assembly")
    assert checks_module.evaluate(check("component_count", count=0), assembly)
    assert not checks_module.evaluate(check("mate_exists"), assembly)
    assert checks_module.evaluate(check("window_kind", kind="assembly"), assembly)
    drawing = HeadlessHost("drawing")
    assert checks_module.evaluate(check("drawing_view_count", count=0), drawing)
    assert checks_module.evaluate(check("drawing_item_count", collection="sheets", count=1), drawing)


# -- targets --------------------------------------------------------------------------------------------------------------


def test_target_syntax():
    assert parse_target("action:extrude_boss").value == "extrude_boss"
    assert parse_target("field:extrude.depth").field_parts() == ("extrude", "depth")
    assert parse_target("tree:plane.top").tree_parts() == ("plane", "top")
    assert parse_target("menu:說明/新手教學…").kind == "menu"
    for bad in ("extrude_boss", "button:x", "ui:nothing", "field:extrude", "field:extrude.nokey", "field:nofeature.x", "tree:plane.up", "tree:feature."):
        with pytest.raises(TargetError):
            parse_target(bad)


# -- UI operations ----------------------------------------------------------------------------------------------------------


def test_ui_op_parameters_are_validated():
    assert validate_ui_params("sketch_begin", {"plane": "top"}) == []
    assert any("剛好給一個" in p for p in validate_ui_params("sketch_begin", {}))
    assert any("剛好給一個" in p for p in validate_ui_params("sketch_begin", {"plane": "top", "face": {}}))
    assert any("沒有 UI 操作" in p for p in validate_ui_params("fly", {}))
    assert any("缺少參數" in p for p in validate_ui_params("form_open", {}))
    assert any("沒有參數" in p for p in validate_ui_params("save", {"name": "a", "path": "b"}))


def test_the_headless_host_implements_every_ui_operation():
    from shincad.tutorials.ui_ops import UI_OPS

    for name in UI_OPS:
        assert hasattr(HeadlessHost, f"op_{name}"), name


def test_a_sketch_in_the_headless_host_is_a_live_object_until_it_is_confirmed():
    host = HeadlessHost("part")
    host.run_ui("sketch_begin", {"plane": "top"})
    host.run_ui("sketch_add", {"entity": "center_rectangle", "width": 70, "height": 40})
    assert check_ok(host, check("sketch_open", plane="top")) and check_ok(host, check("sketch_has", kind="rectangle"))
    assert not check_ok(host, check("sketch_fully_defined"))
    host.run_ui("sketch_dimension", {"type": "length", "line": 0, "value": 80})
    host.run_ui("sketch_dimension", {"type": "length", "line": 1, "value": 50})
    assert check_ok(host, check("sketch_fully_defined"))
    assert check_ok(host, check("sketch_dimension", type="length", value=80, count=1))
    assert not host.document.parts[0].features  # nothing in the document yet
    host.run_ui("sketch_exit", {})
    assert [f.type for f in host.document.parts[0].features] == ["sketch"]
    assert check_ok(host, check("no_sketch_open")) and check_ok(host, check("selected", kind="feature"))


def check_ok(host, c):
    return checks_module.evaluate(c, host)


def test_a_failing_ui_operation_names_the_problem():
    host = HeadlessHost("part")
    with pytest.raises(DemoError, match="沒有開啟的草圖"):
        host.run_ui("sketch_add", {"entity": "circle", "center": [0, 0], "radius": 1})
    with pytest.raises(DemoError, match="沒有開著的表單"):
        host.run_ui("form_apply", {})
    host.run_ui("sketch_begin", {"plane": "top"})
    with pytest.raises(DemoError, match="第 3 個直線"):
        host.run_ui("sketch_dimension", {"type": "length", "line": 3, "value": 1})


def test_a_form_that_cannot_build_leaves_the_document_unchanged():
    host = HeadlessHost("part")
    host.run_ui("sketch_begin", {"plane": "top"})
    host.run_ui("sketch_add", {"entity": "line", "p1": [0, 0], "p2": [10, 0]})  # an open profile: no solid
    host.run_ui("sketch_exit", {})
    host.run_ui("form_open", {"action": "extrude_boss"})
    with pytest.raises(DemoError):
        host.run_ui("form_apply", {})
    assert [f.type for f in host.document.parts[0].features] == ["sketch"]


# -- runner -----------------------------------------------------------------------------------------------------------------


def test_substitute_replaces_variables_and_the_working_folder(tmp_path):
    out = substitute({"a": "${x}", "b": ["{workdir}/f.shcad", 1]}, {"x": 5}, tmp_path)
    assert out == {"a": 5, "b": [f"{tmp_path}/f.shcad", 1]}
    with pytest.raises(DemoError, match="變數"):
        substitute("${missing}", {}, None)


def test_save_as_keeps_the_created_id_for_later_actions():
    lesson = _lesson(
        step("a", "A", "一。二。", check=check("feature_exists", type="sketch"), demo=(
            ui("sketch_begin", plane="top"), ui("sketch_add", entity="rectangle", corner1=[0, 0], corner2=[10, 10]),
            ui("sketch_exit"),
        )),
        step("b", "B", "一。二。", check=check("feature_param", type="extrude", key="depth", value=5), demo=(
            command("feature_add", {"part_id": "${part_id}", "type": "sketch", "params": {
                "sketch": Sketch(SketchPlane.named("top")).to_dict()}}, save_as="sk"),
            command("feature_add", {"part_id": "${part_id}", "type": "extrude", "params": {"sketch": "${sk}", "depth": 5}}),
        )),
    )
    host = HeadlessHost("part")
    runner = LessonRunner(lesson, host)
    runner.goto(0)
    runner.run_demo()
    assert runner.poll() is True and runner.step.id in runner.done
    runner.goto(1)
    assert runner.variables == {}
    # the second demo uses an empty sketch only to prove the variable plumbing; the extrude itself may fail
    with pytest.raises(DemoError):
        runner.run_demo()
    assert "sk" in runner.variables


def test_poll_completes_a_step_once_and_never_again_after_going_back():
    lesson = _lesson(
        step("one", "One", "一。二。", check=check("selected", kind="datum_plane", key="top"), demo=(ui("select", plane="top"),)),
        step("two", "Two", "一。二。"),
    )
    host = HeadlessHost("part")
    runner = LessonRunner(lesson, host)
    assert runner.poll() is False
    runner.run_demo()
    assert runner.poll() is True and runner.poll() is False  # reported once
    runner.advance()
    assert runner.back()
    assert runner.poll() is False  # entered going back: the learner presses 下一步
    host.run_ui("select", {"clear": True})
    assert runner.poll() is False
    host.run_ui("select", {"plane": "top"})
    assert runner.poll() is False  # it was done before, no second completion


def test_a_step_already_true_when_entered_forward_completes_at_once():
    lesson = _lesson(
        step("one", "One", "一。二。"),
        step("two", "Two", "一。二。", check=check("selected", kind="datum_plane"), demo=(ui("select", plane="top"),)),
    )
    host = HeadlessHost("part")
    runner = LessonRunner(lesson, host)
    host.run_ui("select", {"plane": "front"})  # the learner did step two ahead of time
    runner.advance()
    assert runner.poll() is True


def test_run_all_rejects_a_check_that_is_true_before_the_demo():
    lesson = _lesson(step("one", "One", "一。二。", check=check("window_kind", kind="part"), demo=(ui("set_tab", name="特徵"),)))
    with pytest.raises(DemoError, match="學員會被直接跳過"):
        LessonRunner(lesson, HeadlessHost("part")).run_all()


def test_run_all_rejects_a_demo_that_does_not_satisfy_the_check():
    lesson = _lesson(step("one", "One", "一。二。", check=check("panel_open", id="measure"), demo=(ui("set_tab", name="特徵"),)))
    with pytest.raises(DemoError, match="仍不成立"):
        LessonRunner(lesson, HeadlessHost("part")).run_all()


def test_validate_catches_the_usual_mistakes():
    bad = _lesson(
        step("a", "A", "一。二。", targets=("action:x", "ui:nothing"), check=check("nope"), demo=(ui("fly"), command("no_such_cmd"))),
        step("a", "A2", "一。二。", check=check("feature_exists", type="extrude")),
    )
    text = "\n".join(lesson_errors(bad))
    for expected in ("目標", "沒有名為", "沒有 UI 操作", "沒有指令", "id 重複", "一定要有示範", "步驟數"):
        assert expected in text


# -- progress, markup ---------------------------------------------------------------------------------------------------------


def test_progress_is_saved_and_survives_a_damaged_file(tmp_path):
    path = tmp_path / "p.json"
    store = ProgressStore(path)
    store.mark_step("first-part", "sketch_top")
    store.mark_step("first-part", "sketch_top")
    store.finish("first-part")
    again = ProgressStore(path)
    assert again.done_steps("first-part") == ["sketch_top"] and again.is_finished("first-part")
    again.reset("first-part")
    assert ProgressStore(path).done_steps("first-part") == [] and ProgressStore(path).is_finished("first-part")
    path.write_text("{ not json", encoding="utf-8")
    assert ProgressStore(path).done_steps("first-part") == []


def test_markup_makes_paragraphs_bold_and_lists():
    html = to_html("先按 **草圖** 再按 `Enter`。\n\n- 一\n- 二\n\n1. 甲\n2. 乙")
    assert "<b>草圖</b>" in html and "<code>Enter</code>" in html and "<ul><li>一</li><li>二</li></ul>" in html
    assert "<ol><li>甲</li><li>乙</li></ol>" in html
    assert to_html("a < b") == "<p>a &lt; b</p>"
    assert plain_text("按 **草圖** 與 `x`") == "按 草圖 與 x"


# -- the author guide stays complete -------------------------------------------------------------------------------------------


def test_the_author_guide_documents_every_check_ui_operation_and_target_kind():
    from pathlib import Path

    from shincad.tutorials.targets import FIXED_UI, KINDS as TARGET_KINDS
    from shincad.tutorials.ui_ops import UI_OPS

    guide = (Path(__file__).resolve().parents[2] / "docs" / "教學" / "撰寫教學.md").read_text(encoding="utf-8")
    missing = [f"check {name}" for name in checks_module.CHECKS if f"`{name}`" not in guide]
    missing += [f"ui op {name}" for name in UI_OPS if f"`{name}`" not in guide]
    missing += [f"target {kind}" for kind in TARGET_KINDS if f"`{kind}:" not in guide]
    missing += [f"ui:{name}" for name in FIXED_UI if f"`{name}`" not in guide]
    assert missing == [], "add these to docs/教學/撰寫教學.md (section 5-7): " + ", ".join(missing)
