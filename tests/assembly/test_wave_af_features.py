"""Wave AF: 組合件特徵 (assembly cut / hole) and 零組件複製排列 / 鏡射."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly import asm_features, nested
from shincad.assembly import poses as P
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.interference import check_interference
from shincad.assembly.library import library
from shincad.assembly.massprops import assembly_mass_properties
from shincad.assembly.model import get_assembly
from shincad.assembly.problem import component_shapes, get_status, world_shape
from wave_v_helpers import add_mate, face, insert, new_session, position_of


@pytest.fixture(autouse=True)
def isolated_materials(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))


@pytest.fixture
def stack(tmp_path):
    """Two plates 40x40x10, the second one on top of the first (z 10..20), both fixed."""
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 40), thickness=10, name="板")
    document, session = new_session()
    lower = insert(session, plate, fixed=True)
    upper = insert(session, plate, [0, 0, 10], fixed=True)
    return {"document": document, "session": session, "lower": lower, "upper": upper, "plate": plate,
            "top": find_face(shape_of(plate), "plane", normal=(0, 0, 1)), "tmp": tmp_path}


def volume_of(document, component_id) -> float:
    assembly = get_assembly(document)
    shapes, _ = component_shapes(assembly)
    return float(asm_features.effective_shapes(assembly, shapes)[component_id].Volume())


def test_cut_through_two_components_lists_both_and_removes_a_cylinder(stack):
    r = stack["session"].execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 25}, "point": [20, 20, 25], "profile": {"type": "circle", "diameter": 10},
         "reverse": True},
    )
    assert r.ok, r.message
    assert sorted(r.data["components"]) == sorted([stack["lower"], stack["upper"]])
    hole = math.pi * 25 * 10
    for cid in (stack["lower"], stack["upper"]):
        assert volume_of(stack["document"], cid) == pytest.approx(16000 - hole, rel=1e-4)
    # the part file itself is untouched
    assert shape_of(stack["plate"]).Volume() == pytest.approx(16000, rel=1e-6)


def test_cut_with_a_finite_depth_only_reaches_the_first_component(stack):
    r = stack["session"].execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 20}, "point": [20, 20, 20], "profile": {"type": "rectangle", "width": 10, "height": 6},
         "depth": 6, "reverse": True},
    )
    assert r.ok, r.message
    assert r.data["components"] == [stack["upper"]]
    assert volume_of(stack["document"], stack["upper"]) == pytest.approx(16000 - 60 * 6, rel=1e-4)
    assert volume_of(stack["document"], stack["lower"]) == pytest.approx(16000, rel=1e-6)


def test_components_option_limits_the_cut_to_the_chosen_parts(stack):
    r = stack["session"].execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 25}, "point": [20, 20, 25], "profile": {"type": "circle", "diameter": 10},
         "reverse": True, "components": [stack["upper"]]},
    )
    assert r.ok, r.message
    assert r.data["components"] == [stack["upper"]]
    assert volume_of(stack["document"], stack["lower"]) == pytest.approx(16000, rel=1e-6)


def test_hole_on_a_component_face_goes_through_everything_below(stack):
    r = stack["session"].execute(
        "assembly_hole_add", {"face": {"component": stack["upper"], "index": stack["top"]}, "point": [10, 30, 20], "diameter": 6}
    )
    assert r.ok, r.message
    assert sorted(r.data["components"]) == sorted([stack["lower"], stack["upper"]])
    hole = math.pi * 9 * 10
    assert volume_of(stack["document"], stack["upper"]) == pytest.approx(16000 - hole, rel=1e-4)
    # the hole follows its face: the upper plate moves away, the hole moves along (and no longer cuts the lower one)
    session = stack["session"]
    session.execute("component_float", {"component_id": stack["upper"]})
    session.execute("component_move", {"component_id": stack["upper"], "position": [100, 0, 10]})
    assembly = get_assembly(stack["document"])
    shapes, _ = component_shapes(assembly)
    cut = asm_features.effective_shapes(assembly, shapes)
    placed = world_shape(cut[stack["upper"]], P.from_list(assembly.component(stack["upper"]).transform))
    assert placed.Volume() == pytest.approx(16000 - hole, rel=1e-4)
    box = placed.BoundingBox()
    assert box.xmin == pytest.approx(100, abs=1e-6)


def test_a_cut_that_misses_everything_is_refused(stack):
    r = stack["session"].execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 100}, "point": [20, 20, 100], "profile": {"type": "circle", "diameter": 4}, "depth": 3},
    )
    assert not r.ok and "沒有穿過" in r.message


def test_cut_changes_interference_and_mass(tmp_path):
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 40, 40), thickness=20, name="塊")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 4, 30)], name="銷")
    document, session = new_session()
    b = insert(session, block, fixed=True)
    p = insert(session, pin, [20, 20, -5], fixed=True)
    assembly = get_assembly(document)
    assert len(check_interference(assembly)) == 1  # the pin pokes through the block
    before = assembly_mass_properties(assembly).mass
    r = session.execute(
        "assembly_hole_add",
        {"face": {"component": b, "index": find_face(shape_of(block), "plane", normal=(0, 0, 1))},
         "point": [20, 20, 20], "diameter": 10, "components": [b]},
    )
    assert r.ok, r.message
    assembly = get_assembly(document)
    assert check_interference(assembly) == []  # the pin now sits in the hole
    after = assembly_mass_properties(assembly).mass
    assert after < before
    assert before - after == pytest.approx(math.pi * 25 * 20 * 1000.0 * 1e-6, rel=1e-4)  # default density, g


def test_suppress_delete_undo_and_info(stack):
    session = stack["session"]
    r = session.execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 25}, "point": [20, 20, 25], "profile": {"type": "circle", "diameter": 10}, "reverse": True},
    )
    fid = r.data["feature_id"]
    info = session.execute("assembly_feature_info", {}).data
    assert info["count"] == 1 and info["features"][0]["error"] is None and len(info["features"][0]["components"]) == 2
    assert session.execute("assembly_feature_suppress", {"feature_id": fid}).ok
    assert volume_of(stack["document"], stack["upper"]) == pytest.approx(16000, rel=1e-6)
    session.execute("assembly_feature_suppress", {"feature_id": fid, "suppressed": False})
    assert volume_of(stack["document"], stack["upper"]) < 16000
    assert session.execute("assembly_feature_edit", {"feature_id": fid, "depth": 8}).ok
    assert get_assembly(stack["document"]).feature(fid).params["depth"] == 8.0
    assert session.execute("assembly_feature_delete", {"feature_id": fid}).ok
    assert get_assembly(stack["document"]).features == []
    assert session.undo()
    assert len(get_assembly(stack["document"]).features) == 1


def test_features_survive_save_and_load_and_reach_the_drawing_source(stack):
    session = stack["session"]
    session.execute(
        "assembly_hole_add", {"face": {"component": stack["upper"], "index": stack["top"]}, "point": [10, 30, 20], "diameter": 6}
    )
    target = stack["tmp"] / "cut.shasm"
    save_assembly(stack["document"], target)
    loaded = get_assembly(load_assembly(target))
    assert len(loaded.features) == 1 and loaded.features[0].type == "hole"
    from shincad.drawing.source import load_source

    source = load_source(str(target), "assembly")
    assert source.error is None or source.error == ""
    volumes = sorted(float(c.shape.Volume()) for c in source.components)
    assert volumes[0] == pytest.approx(16000 - math.pi * 9 * 10, rel=1e-3)


def test_propagate_writes_the_cut_into_the_part_file(stack):
    plate_copy = stack["tmp"] / "single.shcad"
    make_part_file(plate_copy, box=(0, 0, 40, 40), thickness=10, name="單板")
    document, session = new_session()
    c = insert(session, plate_copy, fixed=True)
    r = session.execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 10}, "point": [20, 20, 10], "profile": {"type": "circle", "diameter": 8},
         "reverse": True, "propagate": True},
    )
    assert r.ok, r.message
    assert get_assembly(document).features[0].propagated == [c]
    library.invalidate(plate_copy)
    assert shape_of(plate_copy).Volume() == pytest.approx(16000 - math.pi * 16 * 10, rel=1e-4)
    # it is not cut a second time
    assert volume_of(document, c) == pytest.approx(16000 - math.pi * 16 * 10, rel=1e-4)


def test_sub_assembly_cannot_be_cut_directly(stack, tmp_path):
    from test_wave_v_sub_bom import make_pair_assembly

    pair, _block = make_pair_assembly(tmp_path)
    sub = insert(stack["session"], pair, [100, 0, 0])
    r = stack["session"].execute(
        "assembly_cut_add",
        {"plane": {"name": "top", "offset": 25}, "point": [20, 20, 25], "profile": {"type": "circle", "diameter": 4},
         "reverse": True, "components": [sub]},
    )
    assert not r.ok and "子組合件" in r.message


# -- 零組件複製排列 -------------------------------------------------------------------------------------------


@pytest.fixture
def one_block(tmp_path):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 10, 10), thickness=5, name="塊")
    document, session = new_session()
    seed = insert(session, block, fixed=False)
    return {"document": document, "session": session, "seed": seed, "block": block, "tmp": tmp_path}


def test_linear_pattern_places_copies_and_they_follow_the_seed(one_block):
    session, document, seed = one_block["session"], one_block["document"], one_block["seed"]
    r = session.execute(
        "component_pattern_linear", {"component_id": seed, "direction": [1, 0, 0], "spacing": 30, "count": 4}
    )
    assert r.ok, r.message
    assert len(r.data["instances"]) == 3
    xs = sorted(position_of(document, c)[0] for c in [seed, *r.data["instances"]])
    base = xs[0]
    assert [round(x - base, 6) for x in xs] == [0, 30, 60, 90]
    moved = session.execute("component_move", {"component_id": seed, "position": [0, 50, 0]})
    assert moved.ok, moved.message
    for cid in r.data["instances"]:
        assert position_of(document, cid)[1] == pytest.approx(50.0, abs=1e-6)
    # copies cannot be moved or mated on their own
    bad = session.execute("component_move", {"component_id": r.data["instances"][0], "position": [0, 0, 0]})
    assert not bad.ok and "種子" in bad.message
    # editing the count adds / removes copies
    pid = r.data["pattern_id"]
    assert session.execute("component_pattern_edit", {"pattern_id": pid, "count": 6}).ok
    assert len(get_assembly(document).pattern(pid).instances) == 5
    assert session.execute("component_pattern_edit", {"pattern_id": pid, "count": 2}).ok
    assert len(get_assembly(document).pattern(pid).instances) == 1
    assert len(get_assembly(document).components) == 2


def test_two_directional_linear_pattern(one_block):
    r = one_block["session"].execute(
        "component_pattern_linear",
        {"component_id": one_block["seed"], "direction": [1, 0, 0], "spacing": 20, "count": 3,
         "direction2": [0, 1, 0], "spacing2": 25, "count2": 2},
    )
    assert r.ok, r.message
    assert len(r.data["instances"]) == 5
    assert len(get_assembly(one_block["document"]).components) == 6


def test_circular_pattern_about_a_world_axis(one_block):
    session, document, seed = one_block["session"], one_block["document"], one_block["seed"]
    session.execute("component_move", {"component_id": seed, "position": [40, 0, 0]})
    r = session.execute(
        "component_pattern_circular",
        {"component_id": seed, "axis_point": [0, 0, 0], "axis_dir": [0, 0, 1], "count": 4},
    )
    assert r.ok, r.message
    centres = []
    for cid in [seed, *r.data["instances"]]:
        pose = P.from_list(get_assembly(document).component(cid).transform)
        centres.append(pose[:3, :3] @ np.array([5, 5, 2.5]) + pose[:3, 3])
    radii = [float(np.hypot(c[0], c[1])) for c in centres]
    assert radii == pytest.approx([radii[0]] * 4, abs=1e-6)
    angles = sorted(math.degrees(math.atan2(c[1], c[0])) % 360 for c in centres)
    steps = np.diff(angles + [angles[0] + 360])
    assert steps == pytest.approx([90] * 4, abs=1e-6)


def test_circular_pattern_with_an_axis_face(tmp_path):
    disc = make_part_file(tmp_path / "disc.shcad", cylinders=[(0, 0, 30, 5)], name="盤")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 2, 12)], name="銷")
    document, session = new_session()
    d = insert(session, disc, fixed=True)
    p = insert(session, pin, [20, 0, 5], fixed=False)
    axis = find_face(shape_of(disc), "cylinder", radius=30)
    r = session.execute(
        "component_pattern_circular", {"component_id": p, "axis_face": {"component": d, "index": axis}, "count": 6}
    )
    assert r.ok, r.message
    assert len(r.data["instances"]) == 5
    positions = [position_of(document, c) for c in [p, *r.data["instances"]]]
    assert [round(float(np.hypot(x, y)), 6) for x, y, _ in positions] == [20.0] * 6


def test_mirror_places_the_copy_on_the_other_side(one_block):
    session, document, seed = one_block["session"], one_block["document"], one_block["seed"]
    session.execute("component_move", {"component_id": seed, "position": [30, 0, 0]})
    r = session.execute("component_mirror", {"components": [seed], "plane": {"name": "right", "offset": 0}})
    assert r.ok, r.message
    (copy,) = r.data["instances"]
    assembly = get_assembly(document)
    shapes, _ = component_shapes(assembly)
    a = world_shape(shapes[seed], P.from_list(assembly.component(seed).transform)).BoundingBox()
    b = world_shape(shapes[copy], P.from_list(assembly.component(copy).transform)).BoundingBox()
    assert (b.xmin, b.xmax) == pytest.approx((-a.xmax, -a.xmin), abs=1e-6)
    assert (b.ymin, b.ymax) == pytest.approx((a.ymin, a.ymax), abs=1e-6)
    assert np.linalg.det(P.from_list(assembly.component(copy).transform)[:3, :3]) == pytest.approx(1.0)


def test_feature_driven_pattern_follows_the_holes_of_a_plate(tmp_path):
    plate = make_part_file(
        tmp_path / "holes.shcad", box=(0, 0, 60, 40), thickness=8, holes=[(10, 10, 3), (50, 10, 3), (10, 30, 3), (50, 30, 3)], name="孔板"
    )
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 3, 12)], name="銷")
    document, session = new_session()
    pl = insert(session, plate, fixed=False)
    pn = insert(session, pin, [10, 10, 8], fixed=False)
    hole = find_face(shape_of(plate), "cylinder", near=(10, 10, 4))
    r = session.execute("component_pattern_feature", {"component_id": pn, "driver": {"component": pl, "index": hole}})
    assert r.ok, r.message
    assert len(r.data["instances"]) == 3
    got = sorted((round(position_of(document, c)[0]), round(position_of(document, c)[1])) for c in [pn, *r.data["instances"]])
    assert got == [(10, 10), (10, 30), (50, 10), (50, 30)]
    # moving the plate moves the whole set (the seed is not mated here, so it stays: only the copies are derived)
    session.execute("component_move", {"component_id": pn, "position": [10, 10, 8], "rotation": [0, 0, 0]})
    assert get_status(document).solved


def test_deleting_the_seed_removes_its_copies_and_a_copy_just_leaves(one_block):
    session, document, seed = one_block["session"], one_block["document"], one_block["seed"]
    r = session.execute("component_pattern_linear", {"component_id": seed, "direction": [1, 0, 0], "spacing": 20, "count": 3})
    first, second = r.data["instances"]
    assert session.execute("component_delete", {"component_id": first}).ok
    assert get_assembly(document).pattern(r.data["pattern_id"]).instances == [second]
    assert session.execute("component_delete", {"component_id": seed}).ok
    assert get_assembly(document).components == [] and get_assembly(document).patterns == []


def test_patterns_survive_save_and_load(one_block):
    session, document = one_block["session"], one_block["document"]
    r = session.execute("component_pattern_linear", {"component_id": one_block["seed"], "direction": [0, 1, 0], "spacing": 15, "count": 3})
    target = one_block["tmp"] / "pat.shasm"
    save_assembly(document, target)
    loaded = load_assembly(target)
    assembly = get_assembly(loaded)
    assert assembly.pattern(r.data["pattern_id"]).instances == r.data["instances"]
    assert all(assembly.component(c).derived == r.data["pattern_id"] for c in r.data["instances"])


def test_mates_to_a_copy_are_refused(one_block, tmp_path):
    session = one_block["session"]
    other = make_part_file(tmp_path / "o.shcad", box=(0, 0, 10, 10), thickness=5, name="另一塊")
    o = insert(session, other, [100, 100, 0], fixed=True)
    r = session.execute("component_pattern_linear", {"component_id": one_block["seed"], "direction": [1, 0, 0], "spacing": 20, "count": 2})
    top = find_face(shape_of(one_block["block"]), "plane", normal=(0, 0, 1))
    bad = session.execute(
        "mate_add", {"type": "coincident", "refs": [face(r.data["instances"][0], top), face(o, top)]}
    )
    assert not bad.ok and "複製品" in bad.message
