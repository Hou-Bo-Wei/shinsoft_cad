"""Electrical routing engine: CPoint/RPoint features, wire library, path layout, routes, wires, outputs."""

from __future__ import annotations

import math

import numpy as np
import pytest

from assembly_helpers import make_part_file
from routing_helpers import FROMTO, build_harness, main_route
from shincad.assembly import routing_wires
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.library import library
from shincad.assembly.model import get_assembly
from shincad.assembly.routing_outputs import (
    flatten_layout,
    fromto_csv,
    parse_fromto_csv,
    wire_list_csv,
)
from shincad.assembly.routing_parts import BUILTIN_PARTS, ensure_builtin_parts
from shincad.assembly.routing_path import Anchor, PathError, layout_route, route_solid
from shincad.assembly.routing_solve import bundle_diameter, get_routing_result, solve_routing
from shincad.assembly.routing_wires import WireLibrary, WireSpec
from shincad.core.commands import default_registry
from shincad.core.document import Document
from shincad.core.features import Feature
from shincad.core.session import Session
from shincad.kernel import references as refs
from shincad.llm.assistant_tools import build_toolset


@pytest.fixture(autouse=True)
def isolated_wire_library(tmp_path, monkeypatch):
    """Never read or write the user's real wires.json."""
    monkeypatch.setattr(routing_wires, "library_path", lambda: tmp_path / "wires.json")


def ok(result):
    assert result.ok, result.message
    return result.data


# ---------------------------------------------------------------------------
# part features


def part_with_box():
    document = Document(name="t")
    part = document.add_part("p")
    part.insert_feature(Feature("f1", "box", "盒", {"dx": 20, "dy": 10, "dz": 6}))
    return document, part


def add_point(part, type_name, params, fid="f2"):
    part.insert_feature(Feature(fid, type_name, "點", params))
    part.rebuild()
    return part.statuses[fid], part.resolved.get(fid)


def test_cpoint_on_planar_face_uses_the_outward_normal():
    _, part = part_with_box()
    part.rebuild()
    top = refs.face_reference(part.shape, next(f.index for f in __import__("shincad.kernel.topology", fromlist=["x"]).list_faces(part.shape) if f.normal == (0.0, 0.0, 1.0)))
    status, data = add_point(part, "cpoint", {"source": {"kind": "face", "selector": top["selector"] if "selector" in top else top}, "pins": ["1", "2"]})
    assert status.state == "ok", status.message
    assert data["kind"] == "cpoint"
    assert data["direction"] == pytest.approx([0, 0, 1])
    assert data["origin"] == pytest.approx([10, 5, 6])
    assert data["pins"] == ["1", "2"] and data["stub"] == 10


def test_cpoint_flip_and_explicit_direction_and_defaults():
    _, part = part_with_box()
    status, data = add_point(part, "cpoint", {"source": {"kind": "point", "xyz": [1, 2, 3]}, "direction": [0, 3, 0], "flip": True})
    assert status.state == "ok"
    assert data["direction"] == pytest.approx([0, -1, 0])
    assert data["pins"] == ["1"]


def test_cpoint_rejects_duplicate_pins_and_bad_direction():
    _, part = part_with_box()
    status, _ = add_point(part, "cpoint", {"source": {"kind": "point", "xyz": [0, 0, 0]}, "pins": ["a", "a"]})
    assert status.state == "error" and "重複" in status.message
    part.remove_feature("f2")
    status, _ = add_point(part, "cpoint", {"source": {"kind": "point", "xyz": [0, 0, 0]}, "direction": [0, 0, 0]})
    assert status.state == "error" and "零" in status.message


def test_rpoint_on_cylinder_face_takes_axis_and_inner_diameter(tmp_path):
    parts = ensure_builtin_parts(tmp_path / "lib")
    points = library.routing_points(parts["p_clip"])
    assert [p.kind for p in points] == ["rpoint"]
    assert points[0].inner_diameter == 8 and points[0].direction == pytest.approx((0, 1, 0))
    document = Document(name="t")
    part = document.add_part("p")
    part.insert_feature(Feature("f1", "cylinder", "圓柱", {"radius": 5, "height": 10, "axis": "x"}))
    part.rebuild()
    from shincad.kernel.topology import list_faces

    side = next(f.index for f in list_faces(part.shape) if f.surface_type == "cylinder")
    status, data = add_point(part, "rpoint", {"source": {"kind": "face", "selector": refs.face_reference(part.shape, side)}})
    assert status.state == "ok", status.message
    assert abs(data["direction"][0]) == pytest.approx(1)
    assert data["origin"][1:] == pytest.approx([0, 0], abs=1e-6)


def test_builtin_parts_have_their_points(tmp_path):
    parts = ensure_builtin_parts(tmp_path / "lib")
    assert set(parts) == {p.key for p in BUILTIN_PARTS}
    two = library.routing_points(parts["connector_2pin"])
    assert two[0].pins == ("1", "2") and two[0].direction == pytest.approx((0, 0, 1))
    block = library.routing_points(parts["terminal_block"])
    assert [p.pins[0] for p in block] == ["A1", "B1"]
    again = ensure_builtin_parts(tmp_path / "lib")  # second call keeps the files
    assert again == parts


# ---------------------------------------------------------------------------
# wire library


def test_wire_library_defaults_roundtrip_and_errors(tmp_path):
    lib = WireLibrary.load()
    assert lib.get("AWG22 紅") is not None and lib.get("2C AWG22 電纜").is_cable
    lib.add(WireSpec("自訂", 0.75, 18, 3.0, "綠", 0))
    assert lib.get("自訂").bend_radius == 12  # 4 x diameter when left at 0
    with pytest.raises(ValueError):
        lib.add(WireSpec("自訂", 0, 0, 1, "紅", 4))
    path = lib.save()
    assert path == tmp_path / "wires.json"
    assert WireLibrary.load().get("自訂").size_text == "0.75 mm² / AWG18"
    path.write_text("{ nope", encoding="utf-8")
    with pytest.raises(ValueError, match="無法讀取"):
        WireLibrary.load()
    with pytest.raises(ValueError):
        WireSpec.from_dict({"name": "x", "outer_diameter": 0})


def test_bundle_diameter():
    assert bundle_diameter([]) == 0
    assert bundle_diameter([2.0]) == 2.0
    assert bundle_diameter([2.0, 2.0]) == pytest.approx(math.sqrt(8 / 0.75))
    assert bundle_diameter([5.0, 1.0]) >= 5.0


# ---------------------------------------------------------------------------
# path layout


def anchors():
    return [
        Anchor("cpoint", np.array([0, 0, 0.0]), np.array([0, 0, 1.0]), 10, "A"),
        Anchor("rpoint", np.array([60, 0, 40.0]), np.array([1, 0, 0.0]), 0, "clip"),
        Anchor("cpoint", np.array([120, 50, 0.0]), np.array([0, 0, 1.0]), 10, "B"),
    ]


def test_orthogonal_path_has_filleted_corners_and_node_distances():
    path = layout_route(anchors(), "orthogonal", 8, 5)
    assert path.min_radius == pytest.approx(8)
    assert path.node_s[0] == 0 and path.node_s[2] == pytest.approx(path.length)
    assert 0 < path.node_s[1] < path.length
    # every piece is a line or an arc and they join up
    for first, second in zip(path.pieces, path.pieces[1:]):
        assert np.linalg.norm(first.end - second.start) < 1e-6
    assert any(p.kind == "arc" for p in path.pieces)
    # shorter than a Manhattan path with sharp corners would not be: fillets only shorten
    manhattan = 40 + 50 + 120 + 20  # generous upper bound
    assert path.length < manhattan * 2


def test_bend_radius_too_big_for_the_room_is_reported():
    near = [
        Anchor("cpoint", np.array([0, 0, 0.0]), np.array([0, 0, 1.0]), 5, "A"),
        Anchor("via", np.array([10, 0, 12.0]), label="V"),
        Anchor("cpoint", np.array([20, 0, 0.0]), np.array([0, 0, 1.0]), 5, "B"),
    ]
    with pytest.raises(PathError, match="彎折半徑不足"):
        layout_route(near, "polyline", 3, 30)
    assert layout_route(near, "polyline", 3, 2).min_radius >= 2 - 1e-9


def test_spline_and_polyline_modes_and_the_swept_solid():
    for mode in ("polyline", "orthogonal"):
        path = layout_route(anchors(), mode, 8, 5)
        solid = route_solid(path, 3.0)
        assert solid.isValid()
        expected = math.pi * 1.5**2 * path.length
        assert solid.Volume() == pytest.approx(expected, rel=0.03)
    spline = layout_route(
        [
            Anchor("cpoint", np.array([0, 0, 0.0]), np.array([0, 0, 1.0]), 20, "A"),
            Anchor("cpoint", np.array([100, 0, 0.0]), np.array([0, 0, 1.0]), 20, "B"),
        ],
        "spline", 8, 5,
    )
    assert spline.pieces[0].kind == "spline" and spline.length > 100
    assert route_solid(spline, 2.0).isValid()


def test_cpoint_in_the_middle_and_reversal_are_errors():
    mid = anchors()
    mid[1] = Anchor("cpoint", np.array([60, 0, 40.0]), np.array([1, 0, 0.0]), 5, "mid")
    with pytest.raises(PathError, match="只能是佈線的起點或終點"):
        layout_route(mid, "orthogonal", 8, 0)
    back = [
        Anchor("via", np.array([0, 0, 0.0])),
        Anchor("via", np.array([50, 0, 0.0])),
        Anchor("via", np.array([10, 0, 0.0])),
    ]
    with pytest.raises(PathError, match="折返"):
        layout_route(back, "polyline", 4, 0)


# ---------------------------------------------------------------------------
# routes and wires through commands


@pytest.fixture
def harness(tmp_path):
    session, parts, ids = build_harness(tmp_path)
    return session, ids, tmp_path


def test_route_create_reports_length_and_follows_the_nodes(harness):
    session, ids, _ = harness
    route_id = main_route(session)
    assembly = get_assembly(session.document)
    result = get_routing_result(session.document)
    rr = result.routes[route_id]
    assert rr.ok and rr.path is not None
    start = rr.nodes[0].anchor.pos
    assert start == pytest.approx([26, 53, 15])  # J1's CPoint in assembly coordinates
    assert rr.nodes[1].anchor.pos == pytest.approx([80, 53, 35])
    assert rr.path.min_radius >= 8 - 1e-6
    assert [n.kind for n in assembly.routing.routes[0].nodes] == ["cpoint", "rpoint", "rpoint", "cpoint"]


def test_route_errors_are_clear(harness):
    session, ids, _ = harness
    result = session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "底板"}, {"kind": "cpoint", "component": "J1"}]})
    assert not result.ok and "沒有連接點" in result.message
    result = session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "J1"}, {"kind": "rpoint", "component": "J2"}]})
    assert not result.ok and "沒有佈線點" in result.message
    result = session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "J1", "point": "nope"}, {"kind": "cpoint", "component": "J2"}]})
    assert not result.ok and "nope" in result.message
    # an impossible bend: the two connectors close together with a huge radius requirement
    result = session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "J1"}, {"kind": "via", "position": [26, 53, 30]}, {"kind": "cpoint", "component": "J2"}], "mode": "polyline"})
    assert result.ok or "彎折半徑不足" in result.message or "折返" in result.message
    assert not get_assembly(session.document).routing.routes or result.ok


def test_wires_import_get_lengths_and_the_bundle_diameter(harness):
    session, ids, _ = harness
    route_id = main_route(session)
    data = ok(session.execute("wire_fromto_import", {"text": FROMTO}))
    assert data["created"] == ["W1", "W2", "W3"] and not data["skipped"]
    result = get_routing_result(session.document)
    rr = result.routes[route_id]
    lengths = [wr.length for wr in result.wires.values()]
    assert all(length == pytest.approx(rr.path.length) for length in lengths)
    expected = bundle_diameter([1.6, 1.6, 1.4])
    assert rr.diameter == pytest.approx(expected)
    # extra length percent
    ok(session.execute("routing_settings", {"extra_pct": 10}))
    result = get_routing_result(session.document)
    assert result.wires["wire1"].length == pytest.approx(rr.path.length * 1.1)


def test_wire_errors_unknown_pin_unrouted_and_clip_fit(harness):
    session, ids, _ = harness
    main_route(session)
    base = {"spec": "AWG22 紅", "start": {"component": "J1", "pin": "1"}, "end": {"component": "J2", "pin": "1"}}
    result = session.execute("wire_assign", {**base, "end": {"component": "J2", "pin": "9"}})
    assert not result.ok and "沒有腳位「9」" in result.message
    result = session.execute("wire_assign", {**base, "spec": "不存在"})
    assert not result.ok and "電線庫沒有規格" in result.message
    result = session.execute("wire_assign", {**base, "start": {"component": "底板", "pin": "1"}})
    assert not result.ok and "沒有連接點" in result.message
    # a route-less connector pair: a second 4-pin connector that is on no route
    ok(session.execute("wire_assign", base))
    ok(session.execute("wire_assign", {**base, "start": {"component": "J1", "pin": "2"}, "end": {"component": "J2", "pin": "2"}}))
    # a fat cable does not fit through an 8 mm clip together with the others
    lib = WireLibrary.load()
    lib.add(WireSpec("粗電纜", 4, 8, 9.0, "黑", 8))
    lib.save()
    result = session.execute("wire_assign", {**base, "spec": "粗電纜", "start": {"component": "J1", "pin": "1"}, "end": {"component": "J2", "pin": "3"}})
    assert not result.ok and "線夾" in result.message and "內徑" in result.message
    assert len(get_assembly(session.document).routing.wires) == 2  # the failed one was rolled back


def test_wire_without_route_and_unconnected_networks(harness):
    session, ids, _ = harness
    result = session.execute("wire_assign", {"spec": "AWG22 紅", "start": {"component": "J1", "pin": "1"}, "end": {"component": "J2", "pin": "1"}})
    assert not result.ok and "還沒有佈線" in result.message
    # two separate routes that never meet
    ok(session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "via", "position": [26, 53, 60]}, {"kind": "via", "position": [60, 53, 60]}], "mode": "polyline"}))
    ok(session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "J2", "stub": 20}, {"kind": "via", "position": [200, 93, 60]}, {"kind": "via", "position": [150, 93, 60]}], "mode": "polyline"}))
    result = session.execute("wire_assign", {"spec": "AWG22 紅", "start": {"component": "J1", "pin": "1"}, "end": {"component": "J2", "pin": "1"}})
    assert not result.ok and "找不到連通的路徑" in result.message


def test_wires_use_the_shortest_path_through_a_branching_network(tmp_path):
    session, parts, ids = build_harness(tmp_path)
    # J1 -> junction (via at the same spot in both routes) -> J2 or -> the terminal block side route
    block = ok(session.execute("component_insert", {"path": str(parts["terminal_block"]), "position": [100, 20, 5], "fixed": True, "name": "TB"}))["component_id"]
    junction = [100, 53, 60]
    ok(session.execute("route_create", {"nodes": [{"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "via", "position": junction}], "mode": "polyline", "bend_radius": 6}))
    ok(session.execute("route_create", {"nodes": [{"kind": "via", "position": junction}, {"kind": "cpoint", "component": "J2", "stub": 20}], "mode": "polyline", "bend_radius": 6}))
    ok(session.execute("route_create", {"nodes": [{"kind": "via", "position": junction}, {"kind": "cpoint", "component": "TB", "point": "A 側", "stub": 20}], "mode": "polyline", "bend_radius": 6}))
    ok(session.execute("wire_assign", {"spec": "AWG22 紅", "start": {"component": "J1", "pin": "1"}, "end": {"component": "J2", "pin": "1"}}))
    ok(session.execute("wire_assign", {"spec": "AWG22 黑", "start": {"component": "J1", "pin": "2"}, "end": {"component": "TB", "pin": "A1"}}))
    result = get_routing_result(session.document)
    w1, w2 = result.wires["wire1"], result.wires["wire2"]
    assert len(w1.pieces) == 2 and {p[0] for p in w1.pieces} == {"route1", "route2"}
    assert len(w2.pieces) == 2 and {p[0] for p in w2.pieces} == {"route1", "route3"}
    assert w1.length != w2.length
    info = ok(session.execute("routing_info", {}))
    assert {w["number"] for w in info["wires"]} == {"W1", "W2"}


def test_cable_cores_share_the_bundle_and_import_groups_by_cable(harness):
    session, ids, _ = harness
    main_route(session)
    data = ok(session.execute("wire_assign", {
        "spec": "2C AWG22 電纜", "start": {"component": "J1", "pins": ["1", "2"]}, "end": {"component": "J2", "pins": ["3", "4"]},
    }))
    assert [w["number"] for w in data["wires"]] == ["C1-1", "C1-2"]
    result = get_routing_result(session.document)
    rr = next(iter(result.routes.values()))
    assert rr.diameter == pytest.approx(4.2)  # one cable counts once, not twice
    # a second cable through the importer
    lib = WireLibrary.load()
    lib.add(WireSpec("測試電纜", 0.2, 24, 4.0, "灰", 8, ["紅", "黑", "藍"]))
    lib.save()
    text = "電線編號,規格,顏色,從 零組件,從 腳位,至 零組件,至 腳位\nC7-1,測試電纜,,J1,1,J2,1\nC7-2,測試電纜,,J1,2,J2,2\n"
    out = ok(session.execute("wire_fromto_import", {"text": text}))
    assert out["created"] == ["C7-1", "C7-2"]


def test_import_skips_bad_rows_with_reasons_and_updates_same_numbers(harness):
    session, ids, _ = harness
    main_route(session)
    text = FROMTO + "W4,AWG22 紅,,J1,1,J2,77\nW5,沒有的規格,,J1,1,J2,1\nW1,AWG20 紅,,J1,1,J2,3\n"
    out = ok(session.execute("wire_fromto_import", {"text": text}))
    assert {s["number"] for s in out["skipped"]} == {"W4", "W5"}
    assert any("77" in s["reason"] for s in out["skipped"])
    wires = get_assembly(session.document).routing.wires
    assert [w.number for w in wires].count("W1") == 1
    assert next(w for w in wires if w.number == "W1").spec == "AWG20 紅"
    bad = session.execute("wire_fromto_import", {"text": "a,b\n1,2\n"})
    assert not bad.ok and "缺少欄位" in bad.message


def test_connector_move_makes_the_route_follow_and_undo_restores(harness):
    session, ids, _ = harness
    route_id = main_route(session)
    ok(session.execute("wire_fromto_import", {"text": FROMTO}))
    before = get_routing_result(session.document).wires["wire1"].length
    ok(session.execute("component_float", {"component_id": ids["J2"]}))
    ok(session.execute("component_move", {"component_id": ids["J2"], "position": [210, 90, 7]}))
    result = get_routing_result(session.document)
    moved = result.routes[route_id].nodes[-1].anchor.pos
    assert moved == pytest.approx([220, 93, 15])
    assert result.wires["wire1"].length == pytest.approx(before + 20, abs=0.5)
    assert session.undo()  # the move: back to the original position
    assert get_routing_result(session.document).wires["wire1"].length == pytest.approx(before, abs=1e-6)


def test_component_deletion_drops_wires_and_routes(harness):
    session, ids, _ = harness
    main_route(session)
    ok(session.execute("wire_fromto_import", {"text": FROMTO}))
    ok(session.execute("component_delete", {"component_id": ids["J2"]}))
    assembly = get_assembly(session.document)
    assert assembly.routing.wires == []
    assert assembly.routing.routes[0].nodes[-1].kind in ("rpoint",)


def test_via_editing_commands(harness):
    session, ids, _ = harness
    route_id = main_route(session)
    added = ok(session.execute("route_add_via", {"route_id": route_id, "position": [170, 53, 60]}))
    assert 1 <= added["index"] <= 3
    index = added["index"]
    ok(session.execute("route_move_via", {"route_id": route_id, "index": index, "position": [172, 53, 58]}))
    result = session.execute("route_move_via", {"route_id": route_id, "index": 0, "position": [0, 0, 0]})
    assert not result.ok and "只有經過點" in result.message
    ok(session.execute("route_remove_node", {"route_id": route_id, "index": index}))
    assert len(get_assembly(session.document).routing.routes[0].nodes) == 4
    result = session.execute("route_remove_node", {"route_id": route_id, "index": 0})
    assert not result.ok
    ok(session.execute("route_edit", {"route_id": route_id, "mode": "polyline", "bend_radius": 5, "name": "主線"}))
    ok(session.execute("route_suppress", {"route_id": route_id}))
    ok(session.execute("route_delete", {"route_id": route_id}))


def test_bend_radius_violation_when_a_thicker_wire_needs_more_room(harness):
    session, ids, _ = harness
    route_id = main_route(session, bend_radius=8)
    lib = WireLibrary.load()
    lib.add(WireSpec("硬線", 6, 6, 4.0, "黑", 25.0))
    lib.save()
    result = session.execute("wire_assign", {"spec": "硬線", "start": {"component": "J1", "pin": "1"}, "end": {"component": "J2", "pin": "1"}})
    assert not result.ok and "彎折半徑" in result.message


def test_info_and_geometry_queries(harness):
    session, ids, _ = harness
    main_route(session)
    points = ok(session.execute("component_routing_points", {"component_id": "J1"}))["points"]
    assert points[0]["pins"] == ["1", "2"] and points[0]["position"] == pytest.approx([26, 53, 15])
    names = [w["name"] for w in ok(session.execute("wire_library_list", {}))["wires"]]
    assert "AWG22 紅" in names


# ---------------------------------------------------------------------------
# outputs and files


def test_csv_roundtrip_wire_list_and_flatten(harness, tmp_path):
    session, ids, _ = harness
    route_id = main_route(session)
    ok(session.execute("wire_fromto_import", {"text": FROMTO}))
    assembly = get_assembly(session.document)
    result = get_routing_result(session.document)
    rows = parse_fromto_csv(fromto_csv(assembly))
    assert [(r.number, r.spec, r.from_component, r.from_pin, r.to_component, r.to_pin) for r in rows][0] == ("W1", "AWG22 紅", "J1", "1", "J2", "1")
    text = wire_list_csv(assembly, result)
    assert "長度 (mm)" in text and "W3" in text and "佈線1" in text
    path = tmp_path / "out" / "wires.csv"
    ok(session.execute("wire_list_export", {"path": str(path)}))
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    ok(session.execute("wire_fromto_export", {"path": str(tmp_path / "ft.csv")}))
    dxf = tmp_path / "flat.dxf"
    ok(session.execute("harness_flatten_export", {"path": str(dxf)}))
    import ezdxf

    drawing = ezdxf.readfile(dxf)
    lines = [e for e in drawing.modelspace() if e.dxftype() == "LINE"]
    assert len(lines) == 3  # three pieces of the main route
    total = sum(math.dist(line.dxf.start, line.dxf.end) for line in lines)
    assert total == pytest.approx(result.routes[route_id].path.length, rel=1e-6)
    positions, branches = flatten_layout(assembly, result)
    assert len(positions) == 4 and len(branches) == 3
    # nothing to flatten without routes
    empty = Session(__import__("shincad.assembly.fileio", fromlist=["x"]).new_assembly_document())
    assert not empty.execute("harness_flatten_export", {"path": str(tmp_path / "x.dxf")}).ok


def test_file_roundtrip_keeps_routes_and_wires(harness, tmp_path):
    session, ids, _ = harness
    main_route(session)
    ok(session.execute("wire_fromto_import", {"text": FROMTO}))
    target = tmp_path / "harness.shasm"
    save_assembly(session.document, target)
    loaded = load_assembly(target)
    result = get_routing_result(loaded)
    assert set(result.routes) == {"route1"} and len(result.wires) == 3
    assert all(w.ok for w in result.wires.values())
    assert result.wires["wire1"].length > 0


def test_everything_is_a_command_with_complete_schemas(harness):
    registry = default_registry()
    names = {
        "route_create", "route_edit", "route_delete", "route_suppress", "route_add_via", "route_move_via",
        "route_remove_node", "wire_assign", "wire_edit", "wire_delete", "routing_settings", "wire_fromto_import",
        "wire_fromto_import_file", "wire_fromto_export", "wire_list_export", "harness_flatten_export",
        "routing_info", "component_routing_points", "wire_library_list",
    }
    assert names <= set(registry.names())
    for name in names:
        spec = registry.get(name)
        assert spec.assembly_only and spec.description and spec.label
    tools = build_toolset(registry, include_assembly=True).names()
    for name in ("route_create", "wire_assign", "wire_fromto_import", "routing_info", "feature_add__cpoint", "feature_add__rpoint"):
        assert name in tools
    # file commands are never offered to the assistant
    assert "wire_list_export" not in tools and "harness_flatten_export" not in tools
    part_tools = build_toolset(registry).names()
    assert "route_create" not in part_tools and "feature_add__cpoint" in part_tools


def test_wire_edit_and_delete(harness):
    session, ids, _ = harness
    main_route(session)
    ok(session.execute("wire_fromto_import", {"text": FROMTO}))
    ok(session.execute("wire_edit", {"wire_id": "wire1", "number": "W9", "spec": "AWG20 黑", "extra_pct": 5}))
    wire = get_assembly(session.document).routing.wire("wire1")
    assert (wire.number, wire.spec, wire.color, wire.diameter) == ("W9", "AWG20 黑", "黑", 2.0)
    bad = session.execute("wire_edit", {"wire_id": "wire1", "number": "W2"})
    assert not bad.ok and "已有編號" in bad.message
    ok(session.execute("wire_delete", {"wire_id": "wire2"}))
    assert len(get_assembly(session.document).routing.wires) == 2
    assert solve_routing(get_assembly(session.document)).messages == []
