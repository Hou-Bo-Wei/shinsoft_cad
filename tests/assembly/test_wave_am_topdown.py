"""Wave AM: top-down design -- a new part in the assembly, 外部參考 between components that follow, lock and break."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly import ext_refs
from shincad.assembly.in_context import AssemblyContext
from shincad.assembly.model import get_assembly
from shincad.core.fileio import load_document
from shincad.kernel.topology import list_edges
from shincad.sketch.external import collect_items
from shincad.sketch.plane import SketchPlane
from wave_v_helpers import insert, new_session, position_of


@pytest.fixture()
def rig(tmp_path):
    """Owner plate A (sketch + extrude saved in its file) and a floating plate B beside it."""
    a = make_part_file(tmp_path / "a.shcad", box=(0, 0, 40, 30), thickness=10, name="a")
    b = make_part_file(tmp_path / "b.shcad", box=(0, 0, 20, 20), thickness=5, name="b")
    document, session = new_session()
    ca = insert(session, a)
    cb = insert(session, b, position=[100, 0, 0])
    return document, session, ca, cb, a, b


def top_edge_index(path: Path, along: str = "x", y: float = 0.0) -> int:
    """An edge of plate ``path`` on its top face that runs along ``along`` at ``y``."""
    shape = shape_of(path)
    top = max(e.center[2] for e in list_edges(shape))
    for e in list_edges(shape):
        if e.curve_type == "line" and abs(e.center[2] - top) < 1e-6 and abs(e.center[1] - y) < 1e-6 and abs(e.direction[0 if along == "x" else 1]) > 0.99:
            return e.index
    raise AssertionError("edge not found")


def sketch_id_of(path: Path) -> str:
    return next(f.id for f in load_document(path).parts[0].features if f.type == "sketch")


def external_of(path: Path) -> dict:
    part = load_document(path).parts[0]
    sketch = next(f for f in part.features if f.type == "sketch")
    return sketch.params["sketch"]["externals"][0]["source"]


def add_ref(session, ca, cb, a, b, **extra):
    return session.execute("ext_ref_add", {
        "owner": ca, "sketch": sketch_id_of(a), "source_component": cb, "local": "edge",
        "index": top_edge_index(b, y=0.0), **extra,
    })


# -- 插入新零件 --------------------------------------------------------------------------------------------


def test_new_part_on_assembly_plane(rig, tmp_path):
    document, session, ca, cb, a, b = rig
    path = tmp_path / "bracket.shcad"
    result = session.execute("component_new_part", {"name": "支架", "plane": {"kind": "plane", "name": "front"}, "path": str(path)})
    assert result.ok, result.message
    assert path.is_file()
    cid = result.data["component_id"]
    assert result.data.get("mate_id")
    # the part's top plane (its XY) lies on the assembly's front plane (XZ): its local Z points along world Y
    pose = np.array(get_assembly(document).component(cid).transform)
    assert abs(abs(pose[1, 2]) - 1.0) < 1e-6
    part = load_document(path).parts[0]
    assert [f.type for f in part.features] == ["sketch"]


def test_new_part_on_a_face_with_offset(rig, tmp_path):
    document, session, ca, cb, a, b = rig
    top = find_face(shape_of(a), "plane", normal=(0, 0, 1))
    result = session.execute("component_new_part", {
        "name": "蓋", "plane": {"kind": "face", "component": ca, "index": top}, "path": str(tmp_path / "cap.shcad"), "offset": 5,
    })
    assert result.ok, result.message
    pose = np.array(get_assembly(document).component(result.data["component_id"]).transform)
    assert abs(pose[2, 3] - 15.0) < 1e-6  # plate top at z=10, plus the offset
    assert "mate_id" not in result.data  # an offset part is placed, not mated


def test_new_part_needs_a_path_when_the_assembly_is_unsaved(rig):
    document, session, *_ = rig
    result = session.execute("component_new_part", {"name": "x", "plane": {"kind": "plane", "name": "top"}})
    assert not result.ok and "path" in result.message


# -- 外部參考 ------------------------------------------------------------------------------------------------


def test_external_reference_is_stored_in_the_sketch_and_the_part_rebuilds(rig):
    document, session, ca, cb, a, b = rig
    result = add_ref(session, ca, cb, a, b)
    assert result.ok, result.message
    source = external_of(a)
    assert source["type"] == "asm_ref" and source["component"] == cb and source["geom"]["t"] == "line"
    # B sits 100 mm to the right of A: its y=0 top edge runs x 100..120 at z=5, in A's own coordinates
    xs = sorted((source["geom"]["a"][0], source["geom"]["b"][0]))
    assert xs == pytest.approx([100.0, 120.0]) and source["geom"]["a"][2] == pytest.approx(5.0)
    part = load_document(a).parts[0]
    assert all(s.state == "ok" for s in part.statuses.values())


def test_reference_follows_the_component_when_it_moves(rig):
    document, session, ca, cb, a, b = rig
    assert add_ref(session, ca, cb, a, b).ok
    listed = session.execute("ext_ref_list", {}).data["references"]
    assert [(r["owner"], r["source_component"], r["state"]) for r in listed] == [(ca, cb, "ok")]
    assert session.execute("component_move", {"component_id": cb, "position": [130, 20, 0]}).ok
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "out_of_date"
    updated = session.execute("ext_ref_update", {})
    assert updated.ok and updated.data["updated"] == 1
    geom = external_of(a)["geom"]
    assert sorted((geom["a"][0], geom["b"][0])) == pytest.approx([130.0, 150.0])
    assert geom["a"][1] == pytest.approx(20.0)
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "ok"
    # a second update finds nothing to do
    assert session.execute("ext_ref_update", {}).data["updated"] == 0


def test_locked_reference_stays_and_unlocks(rig):
    document, session, ca, cb, a, b = rig
    assert add_ref(session, ca, cb, a, b).ok
    fid = sketch_id_of(a)
    entity = external_entity(a)
    assert session.execute("ext_ref_lock", {"owner": ca, "feature_id": fid, "entity_id": entity, "locked": True}).ok
    assert session.execute("component_move", {"component_id": cb, "position": [140, 0, 0]}).ok
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "locked"
    assert session.execute("ext_ref_update", {}).data["updated"] == 0
    assert sorted(external_of(a)["geom"][k][0] for k in ("a", "b")) == pytest.approx([100.0, 120.0])
    assert session.execute("ext_ref_lock", {"owner": ca, "feature_id": fid, "entity_id": entity, "locked": False}).ok
    assert session.execute("ext_ref_update", {}).data["updated"] == 1


def external_entity(path: Path) -> str:
    part = load_document(path).parts[0]
    sketch = next(f for f in part.features if f.type == "sketch")
    return sketch.params["sketch"]["externals"][0]["id"]


def test_broken_source_is_marked_and_break_removes_the_link(rig):
    document, session, ca, cb, a, b = rig
    assert add_ref(session, ca, cb, a, b).ok
    assert session.execute("component_suppress", {"component_id": cb, "suppressed": True}).ok
    updated = session.execute("ext_ref_update", {})
    assert updated.ok and updated.data["changes"][0]["state"] == "broken"
    assert external_of(a).get("broken") is True
    assert session.execute("ext_ref_list", {}).data["references"][0]["state"] == "broken"
    # 中斷: the entity stays as an ordinary one, nothing drives it any more
    broke = session.execute("ext_ref_break", {"owner": ca, "feature_id": sketch_id_of(a), "entity_id": external_entity(a)})
    assert broke.ok, broke.message
    part = load_document(a).parts[0]
    sketch = next(f for f in part.features if f.type == "sketch")
    assert "externals" not in sketch.params["sketch"]
    assert session.execute("ext_ref_list", {}).data["references"] == []


def test_vertex_and_centre_references(rig, tmp_path):
    document, session, ca, cb, a, b = rig
    edge = top_edge_index(b, y=0.0)
    result = session.execute("ext_ref_add", {
        "owner": ca, "sketch": sketch_id_of(a), "source_component": cb, "local": "vertex", "index": edge, "vertex_end": "end",
    })
    assert result.ok, result.message
    geom = external_of(a)["geom"]
    assert geom["t"] == "point" and geom["p"][0] in (pytest.approx(100.0), pytest.approx(120.0))


def test_reference_to_itself_or_a_missing_component_is_refused(rig):
    document, session, ca, cb, a, b = rig
    bad = session.execute("ext_ref_add", {"owner": ca, "sketch": sketch_id_of(a), "source_component": ca, "local": "edge", "index": 0})
    assert not bad.ok and "另一個零組件" in bad.message
    missing = session.execute("ext_ref_add", {"owner": ca, "sketch": sketch_id_of(a), "source_component": "comp99", "local": "edge", "index": 0})
    assert not missing.ok


# -- the in-context window's side ---------------------------------------------------------------------------


def test_context_offers_the_other_components_geometry_to_a_sketch(rig):
    document, session, ca, cb, a, b = rig
    context = AssemblyContext(document, ca)
    names = [name for _, name, _, _ in context.others()]
    assert len(names) == 1
    plane = SketchPlane.named("top")
    items = context.items(plane)
    assert items and all(i.key.startswith("ctx_") for i in items)
    points = [i for i in items if i.kind == "point"]
    assert points
    source = points[0].source
    assert source["type"] == "asm_ref" and source["geom"]["t"] == "point"
    # the geometry shown is B's: x between 100 and 120 in A's coordinates
    assert all(99.9 <= i.geometry[1][0] <= 120.1 for i in points)


def test_context_items_flow_into_the_sketch_collect_items(rig):
    document, session, ca, cb, a, b = rig
    from shincad.sketch.external import ExternalEnv

    env = ExternalEnv(context=AssemblyContext(document, ca))
    items = collect_items(SketchPlane.named("top"), env)
    assert any(i.key.startswith("ctx_") for i in items)


def test_update_through_a_part_session_is_undoable(rig):
    document, session, ca, cb, a, b = rig
    from shincad.core.session import Session

    assert add_ref(session, ca, cb, a, b).ok
    assert session.execute("component_move", {"component_id": cb, "position": [160, 0, 0]}).ok
    part_doc = load_document(a)
    part_session = Session(part_doc)
    context = AssemblyContext(document, ca)
    changes = context.update_sources(part_session, part_doc.parts[0].id)
    assert [c.state for c in changes] == ["moved"]
    sketch = next(f for f in part_doc.parts[0].features if f.type == "sketch")
    assert sorted(sketch.params["sketch"]["externals"][0]["source"]["geom"][k][0] for k in ("a", "b")) == pytest.approx([160.0, 180.0])
    assert part_session.undo()
    sketch = next(f for f in part_doc.parts[0].features if f.type == "sketch")
    assert sorted(sketch.params["sketch"]["externals"][0]["source"]["geom"][k][0] for k in ("a", "b")) == pytest.approx([100.0, 120.0])
