"""Set-geometry tests for Sketch (task 3-2)."""
import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _sketch_with_arc() -> Sketch:
    sketch = Sketch(SketchPlane.named("top"), name="s")
    sketch.add_point(0.0, 0.0)   # pt1 center
    sketch.add_point(5.0, 0.0)   # pt2 start
    sketch.add_point(0.0, 5.0)   # pt3 end
    sketch.add_line("pt2", "pt3")  # ln1
    sketch.add_arc("pt1", "pt2", "pt3")  # ar1
    return sketch


class TestSetGeometrySuccess:
    def test_updates_points(self):
        sketch = _sketch_with_arc()
        sketch.set_geometry(points={"pt2": (3.0, 4.0)})
        assert (sketch.get("pt2").x, sketch.get("pt2").y) == (3.0, 4.0)

    def test_updates_radius(self):
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_point(0.0, 0.0)
        sketch.add_circle("pt1", 3.0)
        sketch.set_geometry(radii={"ci1": 9.5})
        assert sketch.get("ci1").radius == 9.5

    def test_moves_arc_center_and_endpoints_together(self):
        sketch = _sketch_with_arc()
        sketch.set_geometry(
            points={"pt1": (100.0, 200.0), "pt2": (105.0, 200.0), "pt3": (100.0, 205.0)}
        )
        assert (sketch.get("pt1").x, sketch.get("pt1").y) == (100.0, 200.0)
        assert sketch.get("ar1").center == "pt1"

    def test_move_point_would_reject_joint_arc_move(self):
        sketch = _sketch_with_arc()
        with pytest.raises(SketchError):
            sketch.move_point("pt1", 10.0, 0.0)

    def test_round_trip_dict_after_update(self):
        sketch = _sketch_with_arc()
        sketch.set_geometry(points={"pt2": (3.0, 4.0), "pt3": (4.0, 3.0)})
        restored = Sketch.from_dict(sketch.to_dict())
        assert restored.to_dict() == sketch.to_dict()

    def test_no_arguments_is_noop(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        sketch.set_geometry()
        assert sketch.to_dict() == before

    def test_counters_untouched(self):
        sketch = _sketch_with_arc()
        counters = dict(sketch.to_dict()["counters"])
        sketch.set_geometry(points={"pt1": (1.0, 1.0)})
        assert sketch.to_dict()["counters"] == counters


class TestSetGeometryValidation:
    def test_unknown_point_id(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"pt99": (1.0, 2.0)})
        assert sketch.to_dict() == before

    def test_point_id_refs_non_point(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"ln1": (1.0, 2.0)})
        assert sketch.to_dict() == before

    def test_radius_id_refs_non_circle(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(radii={"ln1": 2.0})
        assert sketch.to_dict() == before

    def test_radius_id_refs_point(self):
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_point(0.0, 0.0)
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(radii={"pt1": 2.0})
        assert sketch.to_dict() == before

    def test_nan_coordinate(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"pt1": (float("nan"), 2.0)})
        assert sketch.to_dict() == before

    def test_nonfinite_radius(self):
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_point(0.0, 0.0)
        sketch.add_circle("pt1", 3.0)
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(radii={"ci1": float("inf")})
        assert sketch.to_dict() == before

    def test_nonpositive_radius(self):
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_point(0.0, 0.0)
        sketch.add_circle("pt1", 3.0)
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(radii={"ci1": 0.0})
        assert sketch.to_dict() == before

    def test_bad_point_payload_type(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"pt1": (1.0,)})
        assert sketch.to_dict() == before

    def test_points_not_mapping(self):
        sketch = _sketch_with_arc()
        with pytest.raises(SketchError):
            sketch.set_geometry(points=[("pt1", (1.0, 2.0))])

    def test_atomic_when_radius_part_fails(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"pt1": (1.0, 1.0)}, radii={"ar1": 5.0})
        assert sketch.to_dict() == before

    def test_arc_radius_inconsistency_rejected(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"pt1": (9.0, 0.0), "pt3": (0.0, 5.0)})
        assert sketch.to_dict() == before

    def test_arc_zero_radius_rejected(self):
        sketch = _sketch_with_arc()
        before = sketch.to_dict()
        with pytest.raises(SketchError):
            sketch.set_geometry(points={"pt1": (5.0, 0.0), "pt3": (1.0, 1.0)})
        assert sketch.to_dict() == before
