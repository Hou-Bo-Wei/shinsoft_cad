"""Wave AR sketch engine: equation curves as exact entities / adaptive samples, blocks with constraints and text,
instance angle / scale after insert, intersection curves limited to picked faces."""

from __future__ import annotations

import math

import pytest

from shincad.sketch import Sketch, SketchError, SketchPlane, equation, extras, ops_more, solve_sketch
from tests.sketch.test_wave_ai_engine import _add, _box_part, _ok, _session, _top


# -- equation curves ----------------------------------------------------------------------------------------------


def _geometry(spec):
    return equation.curve_geometry(equation.make_source(spec))


def test_straight_equations_are_lines():
    kind, a, b = _geometry({"kind": "explicit", "expr": "2*x+1", "start": 0, "end": 10})
    assert kind == "line" and a == pytest.approx((0, 1)) and b == pytest.approx((10, 21))
    kind, a, b = _geometry({"kind": "parametric", "x": "3*t", "y": "-t", "start": 0, "end": 5})
    assert kind == "line" and b == pytest.approx((15, -5))


def test_circles_and_arcs_are_exact_entities():
    kind, centre, radius = _geometry({"kind": "parametric", "x": "5+3*cos(t)", "y": "2+3*sin(t)", "start": 0, "end": 360})
    assert kind == "circle" and centre == pytest.approx((5, 2)) and radius == pytest.approx(3)
    kind, centre, start, end = _geometry({"kind": "parametric", "x": "5+3*cos(t)", "y": "2+3*sin(t)", "start": 0, "end": 90})
    assert kind == "arc" and centre == pytest.approx((5, 2)) and start == pytest.approx((8, 2)) and end == pytest.approx((5, 5))
    # traversed clockwise: the arc still runs counter-clockwise, so start and end swap
    kind, centre, start, end = _geometry({"kind": "parametric", "x": "5+3*cos(t)", "y": "2-3*sin(t)", "start": 0, "end": 90})
    assert kind == "arc" and start == pytest.approx((5, -1)) and end == pytest.approx((8, 2))


def test_two_turns_or_an_ellipse_stay_splines():
    assert _geometry({"kind": "parametric", "x": "3*cos(t)", "y": "3*sin(t)", "start": 0, "end": 720})[0] == "spline"
    assert _geometry({"kind": "parametric", "x": "20*cos(t)", "y": "10*sin(t)", "start": 0, "end": 360})[0] == "spline"
    assert _geometry({"kind": "explicit", "expr": "x**2/20", "start": -10, "end": 10})[0] == "spline"


def test_analytic_equations_become_linked_line_and_circle_entities():
    sk = Sketch(_top())
    line = ops_more.add_equation_curve(sk, {"kind": "explicit", "expr": "x", "start": 0, "end": 10})
    circle = ops_more.add_equation_curve(
        sk, {"kind": "parametric", "x": "12*cos(t)", "y": "12*sin(t)", "start": 0, "end": 360}
    )
    assert sk.get(line).kind == "line" and sk.get(circle).kind == "circle"
    assert sk.external_source(line)["type"] == "equation"
    assert Sketch.from_dict(sk.to_dict()).get(circle).radius == pytest.approx(12.0)


def test_adaptive_samples_put_more_points_where_the_curve_bends():
    source = equation.make_source({"kind": "explicit", "expr": "20/(1+4*x*x)", "start": -8, "end": 8})
    ts = source["ts"]
    assert len(ts) == source["samples"] <= equation.MAX_SAMPLES
    assert all(b > a for a, b in zip(ts, ts[1:]))
    gaps_near_peak = [b - a for a, b in zip(ts, ts[1:]) if -1.5 < a < 1.5]
    gaps_far = [b - a for a, b in zip(ts, ts[1:]) if a > 5]
    assert max(gaps_near_peak) < max(gaps_far)
    # the spline stays within the tolerance of the exact curve
    points, _ = equation.curve_points(source)
    assert len(points) == len(ts)
    assert max(abs(20 / (1 + 4 * t * t) - y) for t, (_, y) in zip(ts, points)) < 1e-9


def test_ts_survive_a_round_trip_and_bad_ts_are_rejected():
    sk = Sketch(_top())
    cid = ops_more.add_equation_curve(sk, {"kind": "explicit", "expr": "5*sin(x*3)", "start": 0, "end": 20})
    source = sk.external_source(cid)
    again = Sketch.from_dict(sk.to_dict())
    assert again.external_source(cid)["ts"] == source["ts"]
    with pytest.raises(SketchError, match="ts"):
        equation.make_source({**source, "ts": [0.0, 5.0, 3.0, 20.0, 21.0, 22.0, 23.0, 24.0]})


# -- blocks with constraints and text -----------------------------------------------------------------------------


def _constrained_block():
    sk = Sketch(_top())
    r = sk.add_rectangle(0, 0, 10, 5)
    sk.add_constraint("distance", [r.p1, r.p2], 10.0)
    text, _ = sk.add_text_xy(2, 2, "AB", height=3.0)
    solids = [e for e in sk.entities if sk.entities[e].kind != "point"]
    block, inst = extras.make_block(sk, solids, "標籤")
    return sk, block, inst


def test_a_block_keeps_its_internal_constraints_and_text():
    sk, block, inst = _constrained_block()
    data = sk.blocks[block]
    assert {c["type"] for c in data["constraints"]} == {"horizontal", "vertical", "distance"}
    assert any(r["kind"] == "text" for r in data["entities"])
    assert not sk.constraints  # they moved into the block
    again = Sketch.from_dict(sk.to_dict())
    assert again.blocks[block]["constraints"] == data["constraints"]


def test_instance_angle_and_scale_can_be_changed_after_insert():
    sk, block, inst = _constrained_block()
    extras.set_instance(sk, inst, angle=90, scale=2)
    assert sk.instances[inst]["angle"] == 90 and sk.instances[inst]["scale"] == 2
    box = sk.bounding_box()
    assert (box[2] - box[0], box[3] - box[1]) == pytest.approx((10, 20), abs=1e-6)  # 20 x 10 rotated a quarter turn
    with pytest.raises(SketchError):
        extras.set_instance(sk, inst, scale=0)


def test_exploding_restores_the_constraints_scaled_and_rotated_and_the_text():
    sk, block, inst = _constrained_block()
    extras.set_instance(sk, inst, angle=90, scale=2)
    created = extras.explode_instance(sk, inst)
    types = sorted(c["type"] for c in sk.to_dict()["constraints"])
    assert types == ["distance", "horizontal", "horizontal", "vertical", "vertical"]
    assert next(c for c in sk.to_dict()["constraints"] if c["type"] == "distance")["value"] == pytest.approx(20.0)
    text = next(sk.get(e) for e in created if sk.get(e).kind == "text")
    assert text.height == pytest.approx(6.0) and text.angle == pytest.approx(90.0)
    assert solve_sketch(sk).status == "ok"
    # a turn that is no multiple of 90 degrees drops horizontal / vertical but keeps the dimension
    sk2, block2, inst2 = _constrained_block()
    extras.set_instance(sk2, inst2, angle=30)
    extras.explode_instance(sk2, inst2)
    assert sorted(c["type"] for c in sk2.to_dict()["constraints"]) == ["distance"]


def test_block_with_text_on_a_curve_needs_the_curve():
    sk = Sketch(_top())
    arc_ids = sk.add_circle_xy(0, 0, 10)
    circle = arc_ids[0] if sk.get(arc_ids[0]).kind == "circle" else arc_ids[1]
    anchor = sk.add_point(0, 0)
    text = sk.add_text(anchor, "ABC", height=2.0, curve=circle)
    with pytest.raises(SketchError, match="曲線"):
        extras.make_block(sk, [text])
    block, inst = extras.make_block(sk, [text, circle])
    assert any(r["kind"] == "text" and r.get("curve") for r in sk.blocks[block]["entities"])


# -- intersection curves with several faces -------------------------------------------------------------------------


def test_intersection_with_a_list_of_faces_uses_only_those_faces():
    from shincad.kernel.references import face_reference
    from shincad.kernel.topology import list_faces

    session, part, part_id, _ = _box_part()
    sides = [i for i in list_faces(part.shape) if i.normal is not None and abs(i.normal[2]) < 0.1]
    assert len(sides) == 4
    picked = [face_reference(part.shape, sides[0].index), face_reference(part.shape, sides[1].index)]
    sk = Sketch(_top(10))
    ids = ops_more.add_intersection_curves(sk, part.shape, picked)
    assert len(ids) == 2 and all(sk.get(i).kind == "line" for i in ids)
    whole = Sketch(_top(10))
    assert len(ops_more.add_intersection_curves(whole, part.shape)) == 4
