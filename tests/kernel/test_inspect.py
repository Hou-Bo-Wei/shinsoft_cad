import json
import math

import cadquery
import pytest

from shincad.kernel.errors import KernelError
from shincad.kernel.inspect import shape_summary
from shincad.kernel.primitives import make_box


def test_box_summary_values():
    box = make_box(10.0, 20.0, 30.0)
    summary = shape_summary(box)
    assert math.isclose(summary["volume"], 6000.0, rel_tol=1e-6)
    assert summary["bbox"]["min"] == [0.0, 0.0, 0.0]
    assert summary["bbox"]["max"] == [10.0, 20.0, 30.0]
    assert summary["center_of_mass"] == [5.0, 10.0, 15.0]
    assert summary["counts"] == {"solids": 1, "faces": 6, "edges": 12, "vertices": 8}


def test_summary_is_json_serializable_and_python_types():
    summary = shape_summary(make_box(10.0, 20.0, 30.0))
    encoded = json.dumps(summary)
    decoded = json.loads(encoded)
    assert decoded == summary
    assert isinstance(summary["volume"], float)
    assert isinstance(summary["area"], float)
    assert all(isinstance(v, float) for v in summary["bbox"]["min"])
    assert all(isinstance(v, float) for v in summary["center_of_mass"])
    assert all(isinstance(v, int) for v in summary["counts"].values())


def test_summary_types_not_numpy():
    summary = shape_summary(make_box(10.0, 20.0, 30.0))
    for key in ("volume", "area"):
        assert type(summary[key]) is float
    for v in summary["bbox"]["min"] + summary["bbox"]["max"] + summary["center_of_mass"]:
        assert type(v) is float


def test_summary_accepts_compound():
    compound = cadquery.Compound.makeCompound([make_box(5.0, 5.0, 5.0)])
    summary = shape_summary(compound)
    assert summary["counts"]["solids"] == 1
    assert math.isclose(summary["volume"], 125.0, rel_tol=1e-6)


def test_summary_multi_solid_compound():
    a = make_box(10.0, 10.0, 10.0)
    b = make_box(5.0, 5.0, 5.0).translate((20.0, 0.0, 0.0))
    compound = cadquery.Compound.makeCompound([a, b])
    summary = shape_summary(compound)
    assert summary["counts"]["solids"] == 2
    assert math.isclose(summary["volume"], 1000.0 + 125.0, rel_tol=1e-6)
    assert math.isclose(summary["area"], a.Area() + b.Area(), rel_tol=1e-6)


def test_summary_face_area_not_volume():
    box = make_box(10.0, 10.0, 10.0)
    face = box.Faces()[0]
    summary = shape_summary(face)
    assert math.isclose(summary["volume"], 0.0)
    assert math.isclose(summary["area"], 100.0, rel_tol=1e-6)


def test_summary_wire_and_edge_volume_zero_area_zero():
    wire = cadquery.Wire.makePolygon([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 0, 0)])
    summary = shape_summary(wire)
    assert summary["volume"] == 0.0
    assert summary["area"] == 0.0

    edge = wire.Edges()[0]
    summary_edge = shape_summary(edge)
    assert summary_edge["volume"] == 0.0
    assert summary_edge["area"] == 0.0


def test_summary_vertex_raise():
    box = make_box(10.0, 10.0, 10.0)
    vertex = box.Vertices()[0]
    with pytest.raises(KernelError, match="頂點"):
        shape_summary(vertex)


def test_summary_empty_compound_raise():
    empty = cadquery.Compound.makeCompound([])
    with pytest.raises(KernelError, match="空"):
        shape_summary(empty)


def test_summary_compound_with_stray_face_center_uses_solids_only():
    # a Solid plus a free-floating face: the volumetric center of mass must
    # come from the Solid alone, not be dragged by the face's centroid
    box = make_box(10.0, 10.0, 10.0)
    stray_face = make_box(10.0, 10.0, 10.0).translate((50.0, 0.0, 0.0)).Faces()[0]
    compound = cadquery.Compound.makeCompound([box, stray_face])
    assert compound.Center().x != 5.0  # the naive total center is dragged right
    summary = shape_summary(compound)
    assert summary["center_of_mass"] == [5.0, 5.0, 5.0]
    assert summary["counts"]["solids"] == 1
    assert summary["counts"]["faces"] == 7


def test_summary_face_only_compound_center_uses_whole_shape():
    # without any Solid the whole-shape center is used
    box = make_box(10.0, 10.0, 10.0)
    face = box.Faces()[0]
    compound = cadquery.Compound.makeCompound([face])
    summary = shape_summary(compound)
    assert summary["center_of_mass"] == summary_center(face)


def summary_center(shape):
    v = shape.Center()
    return [float(v.x), float(v.y), float(v.z)]
