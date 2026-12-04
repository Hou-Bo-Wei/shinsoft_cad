"""Lessons 13-18 (鈑金, 熔接件, 曲面, 模具工具, 靜態應力分析, 組態與評估) build what they promise, and the checks they added work.

Engine level, no window: the demos of each lesson run through ``LessonRunner`` and the resulting document is inspected.
"""

from __future__ import annotations

import pytest

from shincad.kernel import bodies, surfaces
from shincad.kernel.volume import measure_volume
from shincad.tutorials import get_lesson
from shincad.tutorials.checks import evaluate
from shincad.tutorials.headless import HeadlessHost, load_document_of
from shincad.tutorials.model import check
from shincad.tutorials.runner import LessonRunner


def _finish(lesson_id: str, folder):
    lesson = get_lesson(lesson_id)
    host = HeadlessHost("part", workdir=folder)
    if lesson.start is not None:
        _kind, document = load_document_of(lesson.start.build(folder))
        host = HeadlessHost("part", workdir=folder, document=document)
    LessonRunner(lesson, host, folder).run_all()
    return host


def _fixture(lesson_id: str):
    @pytest.fixture(scope="module")
    def finished(tmp_path_factory):
        return _finish(lesson_id, tmp_path_factory.mktemp(lesson_id.replace("-", "")))

    return finished


sheet_metal = _fixture("sheet-metal")
weldment = _fixture("weldment")
surface_lesson = _fixture("surfaces")
mold = _fixture("mold-tools")
stress = _fixture("stress-analysis")
configurations = _fixture("configurations")


def _part(host):
    return host.document.parts[0]


def _types(host) -> list[str]:
    return [f.type for f in _part(host).features]


def _check(host, check_name: str, /, **params) -> bool:
    return evaluate(check(check_name, **params), host)


# -- 13 鈑金 --------------------------------------------------------------------------------------------------------


def test_sheet_metal_has_the_flanges_hem_and_forming_tool_and_is_saved_folded(sheet_metal, tmp_path_factory):
    types = _types(sheet_metal)
    for expected in ("sheet_metal", "base_flange", "edge_flange", "miter_flange", "hem", "forming_tool"):
        assert expected in types
    assert _check(sheet_metal, "flat_pattern_on", on=False)
    assert sheet_metal.saved_path().endswith(".shcad")


def test_sheet_metal_exported_the_flat_pattern_dxf(sheet_metal):
    exported = [p for p in sheet_metal.workdir.glob("*.dxf")]
    assert len(exported) == 1 and exported[0].stat().st_size > 200


# -- 14 熔接件 ------------------------------------------------------------------------------------------------------


def test_weldment_has_members_trim_caps_and_gusset_as_separate_bodies(weldment):
    types = _types(weldment)
    for expected in ("structural_member", "weld_trim", "end_cap", "gusset"):
        assert expected in types
    assert len(bodies.solids_of(_part(weldment).shape)) >= 7
    assert _check(weldment, "part_material", contains="鋼")


# -- 15 曲面 --------------------------------------------------------------------------------------------------------


def test_surfaces_end_as_one_thickened_solid_without_loose_surfaces(surface_lesson):
    part = _part(surface_lesson)
    assert [t for t in _types(surface_lesson) if t in ("lofted_surface", "planar_surface", "knit_surface", "thicken")] == [
        "lofted_surface", "planar_surface", "knit_surface", "thicken",
    ]
    assert len(bodies.solids_of(part.shape)) == 1 and not surfaces.list_surface_bodies(part.shape)
    assert 60000 <= measure_volume(part.shape).value <= 120000


# -- 16 模具工具 ----------------------------------------------------------------------------------------------------


def test_mold_tools_split_the_block_into_part_core_and_cavity(mold):
    part = _part(mold)
    assert len(bodies.solids_of(part.shape)) == 3
    split = next(f for f in part.features if f.type == "tooling_split")
    assert split.params["separation"] == 20


def test_tooling_split_closes_a_through_hole_with_a_shut_off(tmp_path):
    """The Ø8 hole through the cup bottom would join core and cavity; the split must still give two halves."""
    host = HeadlessHost("part", workdir=tmp_path)
    _kind, document = load_document_of(get_lesson("mold-tools").start.build(tmp_path))
    host = HeadlessHost("part", workdir=tmp_path, document=document)
    part_id = _part(host).id
    line = host.execute("feature_add", {"part_id": part_id, "type": "parting_line", "params": {}}).data["feature_id"]
    result = host.execute("feature_add", {
        "part_id": part_id, "type": "tooling_split", "params": {"parting_line": line, "margin": 10, "separation": 0},
    })
    assert result.ok and result.data.get("state") != "error", result.message
    assert len(bodies.solids_of(_part(host).shape)) == 3


# -- 17 靜態應力分析 ------------------------------------------------------------------------------------------------


def test_stress_analysis_has_setup_material_and_a_cached_result(stress):
    assert _check(stress, "sim_setup", fixtures=1, loads=1)
    assert _check(stress, "sim_result")
    assert _check(stress, "part_material", contains="鋼")


def test_stress_analysis_deflection_is_near_the_beam_formula(stress):
    from shincad.simulation.commands import cached_result

    result = cached_result(stress.document, _part(stress).id)
    assert result is not None
    # delta = F L^3 / (3 E I) = 500 * 100^3 / (3 * 205000 * 20 * 10^3 / 12) ~ 0.49 mm; a coarse voxel mesh is stiffer or softer by a few tens of percent
    assert 0.2 <= float(result.stats["max_displacement"]) <= 0.8


# -- 18 組態與評估 --------------------------------------------------------------------------------------------------


def test_configurations_three_with_the_thin_one_active(configurations):
    part = _part(configurations)
    assert part.configs.names() == ["預設", "厚版", "薄版"]
    assert part.configs.active == "薄版"
    assert part.params.raw("t") == 5
    assert measure_volume(part.shape).value == pytest.approx(80 * 50 * 5 - 3.14159265 * 36 * 5, rel=1e-3)


def test_configurations_each_holds_its_own_thickness(configurations):
    part = _part(configurations)
    volumes = {}
    for name in ("預設", "厚版", "薄版"):
        assert configurations.execute("config_activate", {"part_id": part.id, "name": name}).ok
        volumes[name] = measure_volume(_part(configurations).shape).value
    assert volumes["厚版"] == pytest.approx(2 * volumes["預設"], rel=1e-3)
    assert volumes["薄版"] == pytest.approx(volumes["預設"] / 2, rel=1e-3)
    configurations.execute("config_activate", {"part_id": part.id, "name": "薄版"})


# -- the checks added with these lessons ----------------------------------------------------------------------------


def test_new_checks_are_false_on_an_empty_part_and_true_on_the_finished_ones(tmp_path, configurations, surface_lesson):
    empty = HeadlessHost("part", workdir=tmp_path)
    assert not _check(empty, "flat_pattern_on")
    assert not _check(empty, "body_count", count=1)
    assert not _check(empty, "surface_body_count", count=">=1")
    assert not _check(empty, "config_exists", count=3)
    assert not _check(empty, "config_active", name="厚版")
    assert not _check(empty, "part_param", name="t")
    assert not _check(empty, "sim_setup", fixtures=1)
    assert not _check(empty, "sim_result")
    assert _check(configurations, "config_exists", name="厚版")
    assert _check(configurations, "config_exists", count=3) and not _check(configurations, "config_exists", count=">3")
    assert _check(configurations, "part_param", name="t") and not _check(configurations, "part_param", name="t", value=99)
    assert _check(surface_lesson, "body_count", count=1) and _check(surface_lesson, "surface_body_count", count=0)
