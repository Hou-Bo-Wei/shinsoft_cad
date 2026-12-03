"""Wave AN: the stress-study commands (set-up stored in the document, run, results, report) and file round trip."""

from __future__ import annotations

import pytest

from shincad.core.doc_props import DocumentProperties, get_properties, set_properties
from shincad.core.document import Document
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel import references as refs
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


@pytest.fixture(autouse=True)
def _library_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))


def _block():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 60, 10)
    sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}}).data["feature_id"]
    assert session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": 8}}).data["state"] == "ok"
    return session, session.document.parts[0], part_id


def _end_face(part, x):
    for i, face in enumerate(part.shape.Faces()):
        if face.geomType() == "PLANE" and abs(face.Center().x - x) < 1e-6:
            return {"kind": "face", "selector": refs.face_reference(part.shape, i)}
    raise AssertionError


def _ready(session, part, part_id, mesh="coarse"):
    assert session.execute("part_material_set", {"part_id": part_id, "name": "鋼 AISI 1020"}).ok
    assert session.execute("sim_study_set", {"part_id": part_id, "mesh": mesh, "cell_size": 2.0}).ok
    fix = session.execute("sim_fixture_add", {"part_id": part_id, "faces": [_end_face(part, 0)], "name": "固定端"})
    assert fix.ok, fix.message
    load = session.execute("sim_load_add", {
        "part_id": part_id, "type": "force", "faces": [_end_face(part, 60)], "magnitude": 200.0,
        "direction": {"mode": "vector", "vector": [0, 0, -1]},
    })
    assert load.ok, load.message
    return fix.data["fixture_id"], load.data["load_id"]


def test_the_commands_are_registered_with_chinese_descriptions_and_json_schemas():
    from shincad.core.commands import default_registry

    registry = default_registry()
    for name in ("sim_study_get", "sim_study_set", "sim_fixture_add", "sim_load_add", "sim_remove", "sim_clear", "sim_run", "sim_results", "sim_report"):
        spec = registry.get(name)
        assert any("一" <= ch <= "鿿" for ch in spec.description), name
        schema = spec.get_schema()
        assert schema["type"] == "object" and "part_id" in schema["properties"]
    assert registry.get("sim_load_add").get_schema()["required"] == ["part_id", "type", "faces", "magnitude"]


def test_setup_run_results_and_report():
    session, part, part_id = _block()
    first = session.execute("sim_run", {"part_id": part_id})
    assert not first.ok and "尚未設定夾具" in first.message
    _ready(session, part, part_id)
    state = session.execute("sim_study_get", {"part_id": part_id}).data
    assert state["missing"] == [] and state["material"] == "鋼 AISI 1020" and state["yield_strength_used"] == 350.0
    assert len(state["fixtures"]) == 1 and len(state["loads"]) == 1 and not state["has_result"]
    run = session.execute("sim_run", {"part_id": part_id})
    assert run.ok, run.message
    delta = 200.0 * 60**3 / (3 * 205000.0 * (10 * 8**3 / 12))
    assert run.data["max_displacement"] == pytest.approx(delta, rel=0.05)
    assert run.data["converged"] and run.data["min_factor_of_safety"] > 1.0 and "安全" in run.data["verdict"]
    assert session.execute("sim_study_get", {"part_id": part_id}).data["has_result"]
    assert session.execute("sim_results", {"part_id": part_id}).data["elements"] == run.data["elements"]
    md = session.execute("sim_report", {"part_id": part_id}).data["report"]
    assert "最大 von Mises 應力" in md and "固定端" in md
    html = session.execute("sim_report", {"part_id": part_id, "format": "html"}).data["report"]
    assert html.startswith("<!doctype html>") and "安全係數" in html


def test_changing_the_setup_or_the_model_makes_the_result_stale():
    session, part, part_id = _block()
    fixture_id, load_id = _ready(session, part, part_id)
    assert session.execute("sim_run", {"part_id": part_id}).ok
    assert session.execute("sim_remove", {"part_id": part_id, "id": load_id}).ok
    assert not session.execute("sim_results", {"part_id": part_id}).ok
    assert session.execute("sim_remove", {"part_id": part_id, "id": "nope"}).ok is False
    session.execute("sim_load_add", {"part_id": part_id, "type": "pressure", "faces": [_end_face(part, 60)], "magnitude": 3.0})
    assert session.execute("sim_run", {"part_id": part_id}).ok
    feature_id = part.features[-1].id
    session.execute("feature_edit", {"part_id": part_id, "feature_id": feature_id, "params": {"depth": 9}})
    assert not session.execute("sim_results", {"part_id": part_id}).ok  # the solid changed after the run


def test_bad_input_gives_clear_errors():
    session, part, part_id = _block()
    bad = session.execute("sim_load_add", {"part_id": part_id, "type": "force", "faces": [{"kind": "face", "selector": {"filters": [{"type": "sphere"}]}}], "magnitude": 5})
    assert not bad.ok
    assert not session.execute("sim_load_add", {"part_id": part_id, "type": "pressure", "faces": [_end_face(part, 0)], "magnitude": 5, "direction": {"mode": "vector", "vector": [1, 0, 0]}}).ok
    assert not session.execute("sim_study_set", {"part_id": part_id, "mesh": "ultra"}).ok
    assert not session.execute("sim_run", {"part_id": "nope"}).ok
    _ready(session, part, part_id)
    session.execute("part_material_set", {"part_id": part_id, "name": ""})
    result = session.execute("sim_run", {"part_id": part_id})
    assert not result.ok and "材質" in result.message


def test_the_study_is_saved_with_the_file_and_survives_the_document_properties(tmp_path):
    session, part, part_id = _block()
    _ready(session, part, part_id)
    document = session.document
    set_properties(document, get_properties(document))  # rewriting the properties must keep the studies
    assert "simulation" in document.props
    path = tmp_path / "study.shincad"
    save_document(document, path)
    again = load_document(path)
    reloaded = Session(again)
    state = reloaded.execute("sim_study_get", {"part_id": part_id}).data
    assert len(state["fixtures"]) == 1 and state["loads"][0]["magnitude"] == 200.0 and state["cell_size"] == 2.0
    assert reloaded.execute("sim_run", {"part_id": part_id}).ok
    assert reloaded.execute("sim_clear", {"part_id": part_id}).ok
    assert "simulation" not in again.props
