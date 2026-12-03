"""Wave AA feature types: miter_flange, hem, closed_corner and the partial-width edge flange."""

from __future__ import annotations

import math

import pytest

from shincad.core.commands import default_registry
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.core.sheetmetal_features import flat_pattern_for_part
from shincad.kernel import sheetmetal as sm
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.llm.assistant_tools import build_toolset
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

T, R, K = 1.5, 2.0, 0.4


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params, name=""):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})


def _ok(result):
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _err(result) -> str:
    assert result.ok, result.message
    assert result.data["state"] == "error", "expected the feature to fail"
    return result.data["message"]


def _plate(session, pid, **sheet):
    _ok(_add(session, pid, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K, **sheet}))
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 100, 60)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))
    return _ok(_add(session, pid, "base_flange", {"sketch": sid}))


def _edge_ref(part, **where):
    for e in list_edges(part.shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
    raise AssertionError(where)


def _flat(part):
    return flat_pattern_for_part(part)


TRIM = R + T


# -- edge flange: partial width and relief -------------------------------------------------------------


def test_edge_flange_start_end_offsets_and_width_agree():
    session, part, pid = _session()
    _plate(session, pid)
    ref = _edge_ref(part, x=100, z=T)
    offsets = _ok(_add(session, pid, "edge_flange", {"edge": ref, "length": 20, "start_offset": 10, "end_offset": 20}))
    volume = part.shape.Volume()
    session.execute("feature_delete", {"part_id": pid, "feature_id": offsets})
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20, "start_offset": 10, "width": 30}))
    assert part.shape.Volume() == pytest.approx(volume, rel=1e-9)
    bends = _flat(part).bends
    assert len(bends) == 1 and bends[0].allowance == pytest.approx(sm.bend_allowance(R, T, K, 90))


def test_edge_flange_width_beyond_the_edge_is_an_error_and_relief_type_changes_the_notch():
    session, part, pid = _session()
    _plate(session, pid)
    ref = _edge_ref(part, x=100, z=T)
    assert "邊長" in _err(_add(session, pid, "edge_flange", {"edge": ref, "length": 20, "start_offset": 40, "width": 30}))
    volumes = {}
    for kind in ("rectangular", "obround", "tear"):
        fid = _ok(_add(session, pid, "edge_flange", {
            "edge": _edge_ref(part, x=100, z=T), "length": 20, "start_offset": 10, "end_offset": 10,
            "relief_type": kind,
        }))
        volumes[kind] = part.shape.Volume()
        session.execute("feature_delete", {"part_id": pid, "feature_id": fid})
    assert volumes["tear"] > volumes["rectangular"]  # a slit removes the least
    assert volumes["obround"] < volumes["rectangular"]  # the rounded end removes a little more


def test_sheet_metal_relief_type_applies_to_partial_flanges():
    session, part, pid = _session()
    _plate(session, pid, relief_type="obround", relief_ratio=1.0)
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20, "end_offset": 20}))
    obround = part.shape.Volume()
    session.execute("feature_edit", {"part_id": pid, "feature_id": part.features[0].id, "params": {"relief_type": "none"}})
    assert part.statuses[part.features[-1].id].state == "ok"
    assert part.shape.Volume() > obround


# -- miter flange -----------------------------------------------------------------------------------------


def _miter_edges(part):
    return [_edge_ref(part, x=100, z=T), _edge_ref(part, y=60, z=T)]


def test_miter_flange_two_edges_without_a_sketch():
    session, part, pid = _session()
    _plate(session, pid)
    fid = _ok(_add(session, pid, "miter_flange", {"edges": _miter_edges(part), "length": 20, "gap": 0.5}))
    assert part.statuses[fid].state == "ok"
    flat = _flat(part)
    assert len(flat.bends) == 2
    box = part.shape.BoundingBox()
    assert box.zmax == pytest.approx(20.0, abs=1e-6)
    assert box.xmax == pytest.approx(100.0, abs=1e-6) and box.ymax == pytest.approx(60.0, abs=1e-6)


def test_miter_flange_uses_the_profile_sketch():
    session, part, pid = _session()
    _plate(session, pid)
    # profile drawn on the right plane (YZ): straight up 25 mm from the plate surface
    profile = Sketch(SketchPlane.named("right"))
    a, b = profile.add_point(0, 0), profile.add_point(0, 25)
    profile.add_line(a, b)
    sid = _ok(_add(session, pid, "sketch", {"sketch": profile.to_dict()}))
    _ok(_add(session, pid, "miter_flange", {"edges": _miter_edges(part), "sketch": sid, "gap": 0.2}))
    assert part.shape.BoundingBox().zmax == pytest.approx(25.0, abs=1e-6)
    assert len(_flat(part).bends) == 2


def test_miter_flange_profile_with_a_return_bend():
    session, part, pid = _session()
    _plate(session, pid)
    profile = Sketch(SketchPlane.named("front"))  # XZ: contains the end-face normal (x) of the edge at x = 100
    ids = [profile.add_point(*p) for p in [(0, 0), (0, 20), (-8, 20)]]  # up, then back over the sheet
    profile.add_line(ids[0], ids[1])
    profile.add_line(ids[1], ids[2])
    sid = _ok(_add(session, pid, "sketch", {"sketch": profile.to_dict()}))
    _ok(_add(session, pid, "miter_flange", {"edges": [_edge_ref(part, x=100, z=T)], "sketch": sid}))
    assert len(_flat(part).bends) == 2


def test_miter_flange_errors():
    session, part, pid = _session()
    _plate(session, pid)
    assert "length" in _err(_add(session, pid, "miter_flange", {"edges": _miter_edges(part)}))
    assert "連續" in _err(_add(session, pid, "miter_flange", {
        "edges": [_edge_ref(part, x=100, z=T), _edge_ref(part, x=0, z=T)], "length": 20}))
    refused = _add(session, pid, "miter_flange", {"edges": [], "length": 20})
    assert not refused.ok and "minItems" in refused.message


def test_miter_flange_corner_relief_option():
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "miter_flange", {"edges": _miter_edges(part), "length": 20, "gap": 0.5}))
    plain = part.shape.Volume()
    fid = part.features[-1].id
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid,
                                     "params": {"corner_relief": "circular", "corner_relief_size": 4}})
    assert part.statuses[fid].state == "ok" and part.shape.Volume() < plain


# -- hem ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind,extra,r_in,theta,leg", [
    ("closed", {"length": 10}, 0.01, 180.0, 10 - (0.01 + T)),
    ("open", {"length": 10, "gap": 4}, 2.0, 180.0, 10 - (2.0 + T)),
    ("teardrop", {"radius": 2, "angle": 215, "length": 1}, 2.0, 215.0, 1.0),
    ("rolled", {"radius": 2, "angle": 270}, 2.0, 270.0, 0.0),
])
def test_hem_feature_developed_length(kind, extra, r_in, theta, leg):
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "hem", {"edges": [_edge_ref(part, x=100, z=T)], "hem_type": kind, **extra}))
    flat = _flat(part)
    assert flat.bends[0].angle == pytest.approx(theta, abs=1e-6)
    expected = (100 - (r_in + T)) + sm.bend_allowance(r_in, T, K, theta) + leg
    assert max(flat.bounding_box) == pytest.approx(expected, abs=1e-6)


def test_hem_dxf_export_includes_the_hem_bend(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "hem", {"edges": [_edge_ref(part, x=100, z=T)], "hem_type": "open", "length": 12, "gap": 3}))
    path = tmp_path / "hem.dxf"
    assert session.execute("flat_pattern_export_dxf", {"part_id": pid, "path": str(path)}).ok
    msp = ezdxf.readfile(path).modelspace()
    assert [e.dxf.text for e in msp.query("TEXT") if e.dxf.layer == "BEND_NOTES"] == ["上 180° R1.5"]
    xs = [p for e in msp if e.dxf.layer == "OUTLINE" for p in (e.dxf.start.x, e.dxf.end.x)]
    r_in = 1.5
    expected = 100 - (r_in + T) + sm.bend_allowance(r_in, T, K, 180) + 12 - (r_in + T)
    assert max(xs) - min(xs) == pytest.approx(expected, abs=1e-3)


def test_hem_errors_are_reported_on_the_feature():
    session, part, pid = _session()
    _plate(session, pid)
    assert "太短" in _err(_add(session, pid, "hem", {"edges": [_edge_ref(part, x=100, z=T)], "length": 1}))
    assert "干涉" in _err(_add(session, pid, "hem", {
        "edges": [_edge_ref(part, x=100, z=T)], "hem_type": "teardrop", "radius": 2, "angle": 215, "length": 12}))


# -- closed corner -----------------------------------------------------------------------------------------


def test_closed_corner_between_two_edge_flanges():
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, y=60, z=T), "length": 20}))
    before = part.shape.Volume()
    cap = wall = None
    for f in list_faces(part.shape):
        if f.surface_type == "plane" and f.normal and abs(abs(f.normal[0]) - 1.0) < 1e-6:
            if abs(f.center[0] - 96.5) < 1e-6 and f.normal[0] > 0:
                cap = f.index
            if abs(f.center[0] - 98.5) < 1e-6 and f.normal[0] < 0:
                wall = f.index
    ref = lambda i: {"kind": "face", "selector": face_reference(part.shape, i)}  # noqa: E731
    fid = _ok(_add(session, pid, "closed_corner", {"cap_face": ref(cap), "wall_face": ref(wall), "gap": 0.2}))
    assert part.statuses[fid].state == "ok" and part.shape.Volume() > before
    assert len(_flat(part).bends) == 2
    # a gap larger than the opening is reported on the feature
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"gap": 9}})
    assert part.statuses[fid].state == "error" and "間隙" in part.statuses[fid].message


# -- registry / AI / file --------------------------------------------------------------------------------


def test_ai_tools_exist_and_are_described_in_chinese():
    toolset = build_toolset(default_registry())
    for name in ("miter_flange", "hem", "closed_corner"):
        tool = next(t for t in toolset.tools if t["function"]["name"] == f"feature_add__{name}")
        assert any("一" <= ch <= "鿿" for ch in tool["function"]["description"])
        params = tool["function"]["parameters"]["properties"]["params"]
        assert params["properties"], name
        for key, spec in params["properties"].items():
            assert spec.get("description"), f"{name}.{key} has no description"


def test_new_features_round_trip_through_the_file(tmp_path):
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "hem", {"edges": [_edge_ref(part, x=100, z=T)], "hem_type": "open", "length": 12, "gap": 3}))
    _ok(_add(session, pid, "miter_flange", {"edges": [_edge_ref(part, y=60, z=T), _edge_ref(part, x=0, z=T)], "length": 15}))
    volume = part.shape.Volume()
    path = tmp_path / "sm.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    again = loaded.parts[0]
    assert [f.type for f in again.features][-2:] == ["hem", "miter_flange"]
    assert again.shape.Volume() == pytest.approx(volume, rel=1e-9)
    assert all(again.statuses[f.id].state == "ok" for f in again.features)
