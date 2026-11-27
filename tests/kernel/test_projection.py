"""Projection of model edges and other sketches onto a sketch plane."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import references as refs
from shincad.kernel.projection import project_edge, project_shape_edges
from shincad.kernel.topology import list_faces
from shincad.sketch import ops
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch


def _plate_with_hole():
    return cq.Workplane("XY").box(20, 10, 5).faces(">Z").workplane().hole(4).val()


def _top_face_index(shape):
    return max((f for f in list_faces(shape) if f.normal is not None), key=lambda f: f.normal[2]).index


def test_face_boundary_edges_project_onto_the_face_plane():
    shape = _plate_with_hole()
    index = _top_face_index(shape)
    frame = refs.face_plane_frame(shape, index)
    plane = SketchPlane(frame.origin, frame.x_dir, frame.y_dir)
    edges = [e for e in project_shape_edges(shape, plane) if index in e.faces]
    kinds = sorted(c[0] for e in edges for c in e.curves)
    assert kinds == ["circle", "line", "line", "line", "line"]
    circle = next(c for e in edges for c in e.curves if c[0] == "circle")
    assert circle[2] == pytest.approx(2.0)
    assert math.hypot(*circle[1]) == pytest.approx(0.0, abs=1e-9)
    sketch = Sketch(plane)
    ops.add_projected_curves(sketch, [c for e in edges for c in e.curves])
    result = solve_sketch(sketch, apply=False)
    assert result.status == "ok" and result.dof == 0


def test_vertical_edges_project_to_nothing_and_tilted_circles_to_lines():
    shape = cq.Workplane("XY").box(10, 10, 10).val()
    plane = SketchPlane.named("top")
    verticals = [e for e in shape.Edges() if abs(e.startPoint().z - e.endPoint().z) > 1]
    assert verticals and all(project_edge(e, plane) == [] for e in verticals)
    cylinder = cq.Workplane("XY").circle(5).extrude(10).val()
    circle = next(e for e in cylinder.Edges() if e.geomType() == "CIRCLE")
    # seen from the side the circle is an ellipse: approximated by short lines
    side = project_edge(circle, SketchPlane.named("front"))
    assert len(side) > 10 and all(c[0] == "line" for c in side)
    assert project_edge(circle, plane)[0][0] == "circle"


def test_an_arc_edge_projects_to_a_counterclockwise_arc():
    shape = cq.Workplane("XY").moveTo(0, 0).lineTo(10, 0).threePointArc((12, 3), (10, 6)).close().extrude(2).val()
    plane = SketchPlane.named("top")
    arcs = [c for e in shape.Edges() for c in project_edge(e, plane) if c[0] == "arc"]
    assert arcs
    for _kind, centre, start, end in arcs:
        sweep = (math.atan2(end[1] - centre[1], end[0] - centre[0]) - math.atan2(start[1] - centre[1], start[0] - centre[0])) % (2 * math.pi)
        assert 0 < sweep < math.pi + 1e-6  # the short way round, counterclockwise


def test_convert_another_sketch_onto_a_parallel_plane():
    source = Sketch(SketchPlane.named("top"))
    source.add_rectangle(0, 0, 10, 5)
    source.add_circle_xy(5, 2, 1)
    target_plane = SketchPlane((0, 0, 7), (1, 0, 0), (0, 1, 0))
    curves = ops.project_sketch_curves(source, target_plane)
    assert sorted(c[0] for c in curves) == ["circle", "line", "line", "line", "line"]
    # an opposite-facing plane mirrors x: the circle moves to x = -5 in that frame
    back = SketchPlane((0, 0, 0), (-1, 0, 0), (0, 1, 0))
    mirrored = ops.project_sketch_curves(source, back)
    assert next(c for c in mirrored if c[0] == "circle")[1] == pytest.approx((-5, 2))
    tilted = ops.project_sketch_curves(source, SketchPlane.named("front"))
    assert all(c[0] == "line" for c in tilted)
