"""Wave AF: per-part interference / collision / routing obstacles inside flexible subassemblies, the frame anchor."""

from __future__ import annotations

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.drag import DragSession
from shincad.assembly.fileio import save_assembly
from shincad.assembly.interference import check_interference
from shincad.assembly.model import get_assembly, set_assembly
from shincad.assembly.problem import get_status
from shincad.assembly.routing_avoid import component_obstacles
from test_wave_v_sub_bom import make_pair_assembly
from wave_v_helpers import add_mate, face, insert, new_session


@pytest.fixture
def rig(tmp_path):
    """A fixed bar over the right block of a (flexible) pair subassembly: x 0..20 | gap | x 30..50 blocks."""
    pair, block = make_pair_assembly(tmp_path)
    bar = make_part_file(tmp_path / "bar.shcad", box=(35, 5, 45, 15), thickness=10, name="擋條")
    document, session = new_session()
    sub = insert(session, pair, [0, 0, 0], fixed=False)
    left, right = (n.id for n in nested.walk(sub, str(pair)))
    session.execute("component_flexible", {"component_id": sub, "flexible": True})
    bar_id = insert(session, bar, [0, 0, 0], fixed=True)
    return {"document": document, "session": session, "sub": sub, "left": left, "right": right, "bar": bar_id,
            "tmp": tmp_path, "pair": pair, "block": block}


def test_interference_is_found_per_part_inside_a_flexible_subassembly(rig):
    found = check_interference(get_assembly(rig["document"]))
    assert [(f.first, f.second) for f in found] == [(rig["right"], rig["bar"])] or [(f.first, f.second) for f in found] == [(rig["bar"], rig["right"])]
    # moved clear of the bar the right block no longer interferes (the left block never did)
    r = rig["session"].execute("component_move", {"component_id": rig["right"], "position": [30, 80, 0]})
    assert r.ok, r.message
    assert check_interference(get_assembly(rig["document"])) == []
    # the command names the nested part
    out = rig["session"].execute("interference_check", {}).data
    assert out["count"] == 0


def test_interference_command_names_nested_parts(rig):
    out = rig["session"].execute("interference_check", {}).data
    assert out["count"] == 1
    assert any("右塊" in n for n in out["interferences"][0]["names"])


def test_routing_obstacles_are_the_parts_not_one_block(rig):
    session = rig["session"]
    session.execute("component_move", {"component_id": rig["right"], "position": [30, 80, 0]})
    obstacles = component_obstacles(get_assembly(rig["document"]))
    by_id = {o.component: o for o in obstacles}
    assert rig["sub"] not in by_id  # the frame has no geometry
    assert rig["left"] in by_id and rig["right"] in by_id and rig["bar"] in by_id
    assert by_id[rig["right"]].lo[1] == pytest.approx(80.0, abs=0.5)
    assert by_id[rig["left"]].hi[1] == pytest.approx(20.0, abs=0.5)  # nothing fills the empty space in between


def test_dragging_one_part_collides_with_the_bar(rig):
    assembly = get_assembly(rig["document"])
    session = DragSession(assembly, rig["right"], np.array([40.0, 10.0, 5.0]), collision="highlight")
    session.drag_to(np.array([40.0, 90.0, 5.0]))
    assert session.hits == []  # moved clear of the bar
    session.drag_to(np.array([40.0, 10.0, 5.0]))
    assert [h.other for h in session.hits] == []  # it started there: the overlap that existed at the start is ignored
    # the left block (clear of the bar) is dragged into the bar from the side
    left = DragSession(assembly, rig["left"], np.array([10.0, 10.0, 5.0]), collision="highlight")
    left.drag_to(np.array([30.0, 10.0, 5.0]))
    assert rig["bar"] in {h.other for h in left.hits} or rig["right"] in {h.other for h in left.hits}


def test_dragging_a_whole_flexible_subassembly_tests_each_part(tmp_path):
    pair, _block = make_pair_assembly(tmp_path)
    wall = make_part_file(tmp_path / "wall.shcad", box=(0, 60, 60, 70), thickness=20, name="牆")
    document, session = new_session()
    sub = insert(session, pair, [0, 0, 0], fixed=False)
    session.execute("component_flexible", {"component_id": sub, "flexible": True})
    wall_id = insert(session, wall, [0, 0, 0], fixed=True)
    assembly = get_assembly(document)
    drag = DragSession(assembly, sub, np.array([5.0, 5.0, 5.0]), collision="highlight")
    for y in np.linspace(5.0, 70.0, 14):  # the mouse moves in many small steps
        drag.drag_to(np.array([5.0, float(y), 5.0]))
    assert wall_id in {h.other for h in drag.hits}  # the blocks run into the wall (each part is tested)
    stop = DragSession(assembly, sub, np.array([5.0, 5.0, 5.0]), collision="stop")
    for y in np.linspace(5.0, 70.0, 14):
        stop.drag_to(np.array([5.0, float(y), 5.0]))
    assert stop.blocked
    assert stop.final_pose[1, 3] < 45.0  # stopped in front of the wall (the blocks are 20 deep, the wall starts at y = 60)


def test_frame_stays_on_its_grounded_part_while_parts_are_moved(rig):
    session, document = rig["session"], rig["document"]
    rng = np.random.default_rng(3)
    for _ in range(8):
        r = session.execute(
            "component_move",
            {"component_id": rig["right"],
             "position": [float(rng.uniform(20, 90)), float(rng.uniform(-40, 40)), float(rng.uniform(0, 40))],
             "rotation": [float(rng.uniform(-30, 30)), 0.0, float(rng.uniform(-60, 60))]},
        )
        assert r.ok, r.message
        assembly = get_assembly(document)
        frame = P.from_list(assembly.component(rig["sub"]).transform)
        ground = nested.stored_poses(assembly)[rig["left"]]
        local = nested.find_node(assembly, rig["left"]).rel
        assert np.max(np.abs(frame @ local - ground)) < 1e-9
    assert get_status(document).solved


def test_anchor_frames_repairs_a_skewed_frame_without_moving_the_parts(rig):
    document = rig["document"]
    rig["session"].execute("component_move", {"component_id": rig["right"], "position": [30, 40, 20], "rotation": [0, 0, 25]})
    assembly = get_assembly(document)
    before = nested.stored_poses(assembly)
    top = assembly.component(rig["sub"])
    skew = P.rotation_about([0, 0, 1], 0.3, [10, 10, 0])
    skewed = skew @ P.from_list(top.transform)
    inverse = P.inverse(skewed)
    for node in nested.plan_for(top).bodies:
        key = nested._local_key(nested.plan_for(top), node.id)
        top.sub_poses[key] = P.to_list(inverse @ before[node.id])
    top.transform = P.to_list(skewed)
    assert nested.anchor_frames(assembly)
    after = nested.stored_poses(assembly)
    for cid, pose in before.items():
        assert np.max(np.abs(after[cid] - pose)) < 1e-9
    frame = P.from_list(assembly.component(rig["sub"]).transform)
    assert np.max(np.abs(frame @ nested.find_node(assembly, rig["left"]).rel - before[rig["left"]])) < 1e-9
    assert not nested.anchor_frames(assembly)  # already in place


def test_frame_anchor_with_a_rotated_grounded_part(tmp_path):
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    a = insert(session, block, [100, 50, 7], rotation=[0, 0, 90], fixed=True, name="甲")
    b = insert(session, block, [130, 0, 0], name="乙")
    shape = shape_of(block)
    add_mate(session, {"type": "distance", "value": 10, "refs": [
        face(a, find_face(shape, "plane", normal=(1, 0, 0))), face(b, find_face(shape, "plane", normal=(-1, 0, 0)))]})
    pair = tmp_path / "rotated.shasm"
    save_assembly(document, pair)
    top_doc, top = new_session()
    sub = insert(top, pair, [0, 0, 50], rotation=[0, 0, 30])
    first, second = (n.id for n in nested.walk(sub, str(pair)))
    assert top.execute("component_flexible", {"component_id": sub, "flexible": True}).ok
    assert top.execute("component_move", {"component_id": second, "position": [60, 30, 20], "rotation": [10, 0, 40]}).ok
    assembly = get_assembly(top_doc)
    frame = P.from_list(assembly.component(sub).transform)
    ground = nested.stored_poses(assembly)[first]
    assert np.max(np.abs(frame @ nested.find_node(assembly, first).rel - ground)) < 1e-9
