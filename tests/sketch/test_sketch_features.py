"""End-to-end tests for the sketch/extrude feature types (Task 4-1).

Covers the three named planes, profile kinds, every end condition,
cut semantics, parameter expressions, upstream rules, Session
commands with undo/redo, .shcad round-trip, export, and the
immutability of upstream records against the document.
"""

from __future__ import annotations

import math

import pytest

import shincad.core  # noqa: F401  (registers built-in feature types)
import shincad.sketch  # noqa: F401  (registers sketch/extrude feature types)
from shincad.core.document import Document
from shincad.core.exporting import export_part
from shincad.core.fileio import load_document, save_document
from shincad.core.features import Feature
from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

TOL = 1e-6


def _rect_feature(fid: str, plane: str, x1: float, y1: float, x2: float, y2: float) -> Feature:
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_rectangle(x1, y1, x2, y2)
    return Feature(
        id=fid, type="sketch", name=f"草圖-{fid}", params={"sketch": sketch.to_dict()}
    )


def _circle_feature(fid: str, plane: str, cx: float, cy: float, radius: float) -> Feature:
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_circle_xy(cx, cy, radius)
    return Feature(
        id=fid, type="sketch", name=f"草圖-{fid}", params={"sketch": sketch.to_dict()}
    )


def _extrude(eid: str, sketch_id: str, **params) -> Feature:
    return Feature(id=eid, type="extrude", name=f"拉伸-{eid}", params={"sketch": sketch_id, **params})


def _rect_part(plane: str = "top") -> tuple[Document, object]:
    doc = Document(name="測試")
    part = doc.add_part("零件")
    part.features.append(_rect_feature("s1", plane, 0.0, 0.0, 10.0, 20.0))
    part.features.append(_extrude("e1", "s1", end="blind", depth=5.0))
    doc.rebuild_all()
    return doc, part


def _plate() -> tuple[Document, object]:
    """10 x 10 x 10 plate (volume 1000) from a top-face sketch."""
    doc = Document(name="板")
    part = doc.add_part("零件")
    part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
    part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
    doc.rebuild_all()
    return doc, part


def _session_with_extrude(depth: float | str = 5) -> tuple[Session, str, str, str]:
    session = Session()
    part_id = session.execute("part_create", {}).data["part_id"]
    sketch_id = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "sketch",
            "params": {"sketch": _rect_feature("tmp", "top", 0, 0, 10, 20).params["sketch"]},
        },
    ).data["feature_id"]
    extrude_id = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "extrude", "params": {"sketch": sketch_id, "depth": depth}},
    ).data["feature_id"]
    return session, part_id, sketch_id, extrude_id


# ---------------------------------------------------------------------------
# named planes: direction and bounding box
# ---------------------------------------------------------------------------


class TestNamedPlanes:
    def test_top_plane_extrudes_along_plus_z(self) -> None:
        _, part = _rect_part("top")
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)
        assert math.isclose(bb.xmax, 10.0, abs_tol=TOL)
        assert math.isclose(bb.ymax, 20.0, abs_tol=TOL)
        assert math.isclose(bb.zmin, 0.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 5.0, abs_tol=TOL)

    def test_front_plane_extrudes_along_minus_y(self) -> None:
        doc = Document(name="前")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "front", 0.0, 0.0, 10.0, 6.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=4.0))
        doc.rebuild_all()
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 240.0, rel_tol=TOL)
        assert math.isclose(bb.ymin, -4.0, abs_tol=TOL)
        assert math.isclose(bb.ymax, 0.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 6.0, abs_tol=TOL)
        assert math.isclose(bb.xmax, 10.0, abs_tol=TOL)

    def test_right_plane_maps_sketch_x_to_world_y(self) -> None:
        doc = Document(name="右")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "right", 0.0, 0.0, 8.0, 4.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=7.0))
        doc.rebuild_all()
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 224.0, rel_tol=TOL)
        # sketch x -> world Y, sketch y -> world Z, normal +X
        assert math.isclose(bb.ymax, 8.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 4.0, abs_tol=TOL)
        assert math.isclose(bb.xmin, 0.0, abs_tol=TOL)
        assert math.isclose(bb.xmax, 7.0, abs_tol=TOL)


# ---------------------------------------------------------------------------
# profile kinds
# ---------------------------------------------------------------------------


class TestProfilesThroughExtrude:
    def _part_with(self, build) -> object:
        doc = Document(name="輪")
        part = doc.add_part("零件")
        sketch = Sketch(SketchPlane.named("top"))
        build(sketch)
        part.features.append(
            Feature(id="s1", type="sketch", name="草圖1", params={"sketch": sketch.to_dict()})
        )
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        doc.rebuild_all()
        return part

    def test_circle_becomes_cylinder(self) -> None:
        part = self._part_with(lambda s: s.add_circle_xy(0.0, 0.0, 3.0))
        assert math.isclose(part.shape.Volume(), math.pi * 9 * 10, rel_tol=TOL)
        assert len(part.shape.Solids()) == 1

    def test_rect_with_circle_hole_is_hollow(self) -> None:
        def build(s: Sketch) -> None:
            s.add_rectangle(0.0, 0.0, 10.0, 20.0)
            s.add_circle_xy(5.0, 10.0, 3.0)

        part = self._part_with(build)
        expected = 2000.0 - math.pi * 9 * 10
        assert math.isclose(part.shape.Volume(), expected, rel_tol=TOL)
        assert len(part.shape.Solids()) == 1

    def test_two_separate_rects_yield_two_solids(self) -> None:
        def build(s: Sketch) -> None:
            s.add_rectangle(0.0, 0.0, 5.0, 5.0)
            s.add_rectangle(20.0, 0.0, 25.0, 5.0)

        part = self._part_with(build)
        assert len(part.shape.Solids()) == 2
        assert math.isclose(part.shape.Volume(), 500.0, rel_tol=TOL)

    def test_overlapping_contours_rejected_at_profile_extraction(self) -> None:
        def build(s: Sketch) -> None:
            s.add_rectangle(0.0, 0.0, 10.0, 10.0)
            s.add_rectangle(5.0, 0.0, 15.0, 10.0)

        part = self._part_with(build)
        assert part.statuses["e1"].state == "error"
        assert "輪廓" in part.statuses["e1"].message


# ---------------------------------------------------------------------------
# end conditions
# ---------------------------------------------------------------------------


class TestEndConditions:
    def test_symmetric(self) -> None:
        doc = Document(name="對")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="symmetric", depth=10.0))
        doc.rebuild_all()
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)
        assert math.isclose(bb.zmin, -5.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 5.0, abs_tol=TOL)

    def test_two_sided(self) -> None:
        doc = Document(name="二")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="two_sided", depth=3.0, depth2=4.0))
        doc.rebuild_all()
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 700.0, rel_tol=TOL)
        assert math.isclose(bb.zmin, -4.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 3.0, abs_tol=TOL)

    def test_two_sided_without_depth2_wraps_kernel_error(self) -> None:
        doc = Document(name="缺")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="two_sided", depth=3.0))
        doc.rebuild_all()
        assert part.statuses["e1"].state == "error"
        message = part.statuses["e1"].message
        assert "two_sided" in message
        assert "depth2" in message

    def test_blind_reverse_extrudes_below(self) -> None:
        doc = Document(name="反")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=5.0, reverse=True))
        doc.rebuild_all()
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 500.0, rel_tol=TOL)
        assert math.isclose(bb.zmin, -5.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 0.0, abs_tol=TOL)

    def test_two_sided_reverse_swaps_sides(self) -> None:
        doc = Document(name="反向二")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(
            _extrude("e1", "s1", end="two_sided", depth=3.0, depth2=4.0, reverse=True)
        )
        doc.rebuild_all()
        bb = part.shape.BoundingBox()
        assert math.isclose(part.shape.Volume(), 700.0, rel_tol=TOL)
        assert math.isclose(bb.zmin, -3.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 4.0, abs_tol=TOL)


# ---------------------------------------------------------------------------
# through all
# ---------------------------------------------------------------------------


class TestThroughAll:
    """A 10 x 20 x 10 plate (volume 2000) with a radius-2 through hole."""

    def _part(self, plane: SketchPlane, **params) -> tuple[Document, object]:
        doc = Document(name="穿")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 20.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        circle = Sketch(plane)
        circle.add_circle_xy(5.0, 10.0, 2.0)
        part.features.append(
            Feature(id="s2", type="sketch", name="草圖2", params={"sketch": circle.to_dict()})
        )
        full = {"sketch": "s2", "mode": "cut", "end": "through_all"}
        full.update(params)
        part.features.append(Feature(id="e2", type="extrude", name="孔", params=full))
        doc.rebuild_all()
        return doc, part

    def test_through_all_from_below_plane(self) -> None:
        plane = SketchPlane(origin=(0.0, 0.0, -3.0), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        _, part = self._part(plane)
        expected = 2000.0 - math.pi * 4 * 10
        assert math.isclose(part.shape.Volume(), expected, rel_tol=TOL)
        assert part.statuses["e2"].state == "ok"

    def test_through_all_reverse_cutting_below(self) -> None:
        plane = SketchPlane(origin=(0.0, 0.0, 5.0), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        _, part = self._part(plane, reverse=True)
        # only the lower half of the hole is cut
        expected = 2000.0 - math.pi * 4 * 5
        assert math.isclose(part.shape.Volume(), expected, rel_tol=TOL)
        assert part.statuses["e2"].state == "ok"

    def test_through_all_both_from_middle(self) -> None:
        plane = SketchPlane(origin=(0.0, 0.0, 5.0), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        _, part = self._part(plane, end="through_all_both")
        expected = 2000.0 - math.pi * 4 * 10
        assert math.isclose(part.shape.Volume(), expected, rel_tol=TOL)
        assert part.statuses["e2"].state == "ok"

    def test_through_all_with_target_totally_behind_errors(self) -> None:
        plane = SketchPlane(origin=(0.0, 0.0, 13.0), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        _, part = self._part(plane)
        assert part.statuses["e2"].state == "error"
        assert "反方向那側" in part.statuses["e2"].message

    def test_through_without_any_base_solid(self) -> None:
        doc = Document(name="空穿")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="through_all"))
        doc.rebuild_all()
        assert part.statuses["e1"].state == "error"
        assert "需要先有實體" in part.statuses["e1"].message


class TestThroughAllExactExtent:
    """ through_all add must stop at the target extent, never overshoot it."""

    def test_through_all_add_matches_target_extent(self) -> None:
        doc = Document(name="貼")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 20.0, 20.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        part.features.append(_circle_feature("s2", "top", 10.0, 10.0, 3.0))
        part.features.append(_extrude("e2", "s2", end="through_all"))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 4000.0, rel_tol=1e-7)
        bb = part.shape.BoundingBox()
        assert math.isclose(bb.zmax, 10.0, abs_tol=1e-7)
        assert math.isclose(bb.zmin, 0.0, abs_tol=1e-7)


class TestThroughAllAboveTarget:
    def test_reverse_add_through_all_from_above(self) -> None:
        doc = Document(name="上")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        pin = Sketch(
            SketchPlane(origin=(0.0, 0.0, 13.0), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        )
        pin.add_circle_xy(5.0, 5.0, 2.0)
        part.features.append(
            Feature(id="s2", type="sketch", name="草圖2", params={"sketch": pin.to_dict()})
        )
        part.features.append(_extrude("e2", "s2", end="through_all", reverse=True))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0 + math.pi * 4 * 3, rel_tol=TOL)
        bb = part.shape.BoundingBox()
        assert math.isclose(bb.zmax, 13.0, abs_tol=1e-7)
        assert math.isclose(bb.zmin, 0.0, abs_tol=1e-7)


class TestFloatNoiseDirectionError:
    """dz='0.1+0.2' builds to 0.30000000000000004 but the sketch plane sits at 0.3."""

    def _part_with(self, mode: str) -> object:
        doc = Document(name="噪")
        part = doc.add_part("零件")
        part.features.append(
            Feature(
                id="b1",
                type="box",
                name="box-b1",
                params={"dx": 1.0, "dy": 1.0, "dz": "0.1+0.2"},
            )
        )
        sketch = Sketch(
            SketchPlane(origin=(0.0, 0.0, 0.3), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        )
        sketch.add_circle_xy(0.15, 0.15, 0.05)
        part.features.append(
            Feature(id="s2", type="sketch", name="草圖2", params={"sketch": sketch.to_dict()})
        )
        part.features.append(_extrude("e2", "s2", mode=mode, end="through_all"))
        doc.rebuild_all()
        return part

    def test_add_through_all_facing_up_errors(self) -> None:
        part = self._part_with("add")
        assert part.statuses["e2"].state == "error"
        assert "反方向那側" in part.statuses["e2"].message

    def test_cut_through_all_facing_up_errors(self) -> None:
        part = self._part_with("cut")
        assert part.statuses["e2"].state == "error"
        assert "反方向那側" in part.statuses["e2"].message


class TestTiltedCylinderDirectionError:
    def test_cut_behind_tilted_base_errors(self) -> None:
        doc = Document(name="斜")
        part = doc.add_part("零件")
        part.features.append(
            Feature(id="b1", type="box", name="box-b1", params={"dx": 20.0, "dy": 20.0, "dz": 20.0})
        )
        base = Sketch(
            SketchPlane(
                origin=(14.142135623730951, 14.142135623730951, 0.0),
                x_dir=(-1.0, 1.0, 0.0),
                y_dir=(0.0, 0.0, 1.0),
            )
        )
        base.add_circle_xy(0.0, 0.0, 3.0)
        part.features.append(
            Feature(id="s1", type="sketch", name="斜柱", params={"sketch": base.to_dict()})
        )
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        tool = Sketch(
            SketchPlane(
                origin=(22.0, 22.0, 0.0),
                x_dir=(-1.0, 1.0, 0.0),
                y_dir=(0.0, 0.0, 1.0),
            )
        )
        tool.add_circle_xy(0.0, 0.0, 3.0)
        part.features.append(
            Feature(id="s2", type="sketch", name="斜刀", params={"sketch": tool.to_dict()})
        )
        part.features.append(_extrude("e2", "s2", mode="cut", end="through_all"))
        doc.rebuild_all()
        assert part.statuses["e1"].state == "ok"
        assert part.statuses["e2"].state == "error"
        assert "反方向那側" in part.statuses["e2"].message


class TestMultiArcDiscCut:
    def test_disc_built_from_four_arcs_and_missed_cut(self) -> None:
        doc = Document(name="弧")
        part = doc.add_part("零件")

        def _pt(deg: float) -> tuple[float, float]:
            rad = math.radians(deg)
            return (30.0 * math.cos(rad), 30.0 * math.sin(rad))

        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_arc_3pt(_pt(0.0), _pt(125.0), _pt(250.0))
        sketch.add_arc_3pt(_pt(250.0), _pt(255.0), _pt(260.0))
        sketch.add_arc_3pt(_pt(260.0), _pt(307.5), _pt(355.0))
        sketch.add_arc_3pt(_pt(355.0), _pt(357.5), _pt(360.0))
        part.features.append(
            Feature(id="s1", type="sketch", name="圓盤", params={"sketch": sketch.to_dict()})
        )
        part.features.append(_extrude("e1", "s1", end="blind", depth=20.0))
        doc.rebuild_all()
        assert part.statuses["e1"].state == "ok"
        assert math.isclose(part.shape.Volume(), 18000.0 * math.pi, rel_tol=1e-5)

        part.features.append(_circle_feature("s2", "top", 100.0, 0.0, 2.0))
        part.features.append(_extrude("e2", "s2", mode="cut", end="blind", depth=5.0))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "error"
        assert "切除沒有移除任何材料" in part.statuses["e2"].message


class TestTinyRealCutOnHugeBox:
    def test_sub_millimetre_cut_is_detected(self) -> None:
        doc = Document(name="巨")
        part = doc.add_part("零件")
        part.features.append(
            Feature(
                id="b1",
                type="box",
                name="box-b1",
                params={"dx": 1e5, "dy": 1e5, "dz": 1e5},
            )
        )
        sketch = Sketch(
            SketchPlane(origin=(50.0, 50.0, 1e5), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))
        )
        sketch.add_circle_xy(0.0, 0.0, 1.0)
        part.features.append(
            Feature(id="s2", type="sketch", name="微孔", params={"sketch": sketch.to_dict()})
        )
        part.features.append(
            _extrude("e2", "s2", mode="cut", end="blind", depth=4e-4, reverse=True)
        )
        doc.rebuild_all()
        assert part.statuses["e2"].state == "ok"
        assert abs(part.shape.Volume() - (1e15 - math.pi * 4e-4)) <= 1.0


class TestUnusedDepthParams:
    def _part_with(self, params: dict) -> object:
        doc = Document(name="參")
        part = doc.add_part("零件")
        part.features.append(
            Feature(
                id="b1",
                type="box",
                name="box-b1",
                params={"dx": 10.0, "dy": 10.0, "dz": 10.0},
            )
        )
        part.features.append(_rect_feature("s1", "top", 2.0, 2.0, 8.0, 8.0))
        part.features.append(_extrude("e2", "s1", mode="add", **params))
        doc.rebuild_all()
        return part

    def test_unused_huge_depth_ignored(self) -> None:
        part = self._part_with({"end": "through_all", "depth": 2e6})
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

    def test_unused_depth2_ignored(self) -> None:
        part = self._part_with({"depth": 5, "depth2": 0})
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

    def test_boolean_depth2_ignored_for_blind(self) -> None:
        part = self._part_with({"end": "blind", "depth": 5.0, "depth2": True})
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

    def test_symmetric_ignores_extra_depth2(self) -> None:
        part = self._part_with({"end": "symmetric", "depth": 20, "depth2": ""})
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1360.0, rel_tol=TOL)

    def test_through_all_ignores_stale_depth(self) -> None:
        part = self._part_with({"end": "through_all", "depth": "old_param"})
        assert part.statuses["e2"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

    def test_required_dict_depth2_rejected(self) -> None:
        part = self._part_with({"end": "two_sided", "depth": 3, "depth2": {"a": 1}})
        assert part.statuses["e2"].state == "error"
        assert "depth2" in part.statuses["e2"].message

    def test_boolean_depth2_rejected_when_required(self) -> None:
        part = self._part_with({"end": "two_sided", "depth": 3, "depth2": True})
        assert part.statuses["e2"].state == "error"
        assert "depth2" in part.statuses["e2"].message

    def test_negative_required_depth2_rejected(self) -> None:
        part = self._part_with({"end": "two_sided", "depth": 3, "depth2": -1})
        assert part.statuses["e2"].state == "error"
        assert "depth2" in part.statuses["e2"].message


# ---------------------------------------------------------------------------
# cut semantics (blind cuts on a 10 x 10 x 10 plate)
# ---------------------------------------------------------------------------


class TestCut:
    def _part(self, circle_xy: tuple[float, float], radius: float, depth: float) -> object:
        doc, part = _plate()
        part.features.append(
            _circle_feature("s2", "top", circle_xy[0], circle_xy[1], radius)
        )
        part.features.append(
            _extrude("e2", "s2", mode="cut", end="blind", depth=depth)
        )
        doc.rebuild_all()
        return part

    def test_blind_pocket(self) -> None:
        part = self._part((5.0, 5.0), 2.0, 2.0)
        expected = 1000.0 - math.pi * 4 * 2
        assert math.isclose(part.shape.Volume(), expected, rel_tol=TOL)
        assert part.statuses["e2"].state == "ok"

    def test_blind_punch_through(self) -> None:
        part = self._part((5.0, 5.0), 3.0, 30.0)
        expected = 1000.0 - math.pi * 9 * 10
        assert math.isclose(part.shape.Volume(), expected, rel_tol=TOL)
        assert part.statuses["e2"].state == "ok"

    def test_cut_misses_material_error(self) -> None:
        part = self._part((50.0, 10.0), 2.0, 5.0)
        assert part.statuses["e2"].state == "error"
        assert "切除沒有移除任何材料" in part.statuses["e2"].message

    def test_all_material_removed_error(self) -> None:
        doc = Document(name="切光")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        part.features.append(_rect_feature("s2", "top", -20.0, -20.0, 30.0, 30.0))
        part.features.append(_extrude("e2", "s2", mode="cut", end="blind", depth=50.0))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "error"
        assert "結果為空（沒有剩餘實體）" in part.statuses["e2"].message

    def test_cut_without_base_solid_errors(self) -> None:
        doc = Document(name="空切")
        part = doc.add_part("零件")
        part.features.append(_circle_feature("s1", "top", 0.0, 0.0, 2.0))
        part.features.append(_extrude("e1", "s1", mode="cut", end="blind", depth=5.0))
        doc.rebuild_all()
        assert part.statuses["e1"].state == "error"
        assert "切除（cut）需要已存在的實體" in part.statuses["e1"].message


# ---------------------------------------------------------------------------
# parameter expressions and rebuild-on-change
# ---------------------------------------------------------------------------


class TestExpressions:
    def test_depth_expression_and_param_change(self) -> None:
        doc = Document(name="式")
        part = doc.add_part("零件")
        part.params.set("h", 4.0)
        part.features.append(_rect_feature("s1", "top", 0.0, 0.0, 10.0, 10.0))
        part.features.append(_extrude("e1", "s1", end="blind", depth="h*2"))
        doc.rebuild_all()
        assert math.isclose(part.shape.Volume(), 800.0, rel_tol=TOL)
        part.params.set("h", 7.0)
        doc.rebuild_all()
        assert math.isclose(part.shape.Volume(), 1400.0, rel_tol=TOL)


# ---------------------------------------------------------------------------
# upstream rules
# ---------------------------------------------------------------------------


class TestUpstreamRules:
    def _part(self, *features: Feature) -> tuple[Document, object]:
        doc = Document(name="上游")
        part = doc.add_part("零件")
        part.features.extend(features)
        doc.rebuild_all()
        return doc, part

    def test_sketch_after_extrude_errors(self) -> None:
        _, part = self._part(
            _extrude("e1", "s1", end="blind", depth=5.0),
            _rect_feature("s1", "top", 0, 0, 10, 20),
        )
        assert part.statuses["s1"].state == "ok"
        assert part.statuses["e1"].state == "error"
        assert "找不到上游特徵 's1'" in part.statuses["e1"].message
        assert part.shape is None

    def test_sketch_id_not_found(self) -> None:
        _, part = self._part(
            _rect_feature("s1", "top", 0, 0, 10, 20), _extrude("e1", "missing", depth=5.0)
        )
        assert part.statuses["e1"].state == "error"
        assert "找不到上游特徵 'missing'" in part.statuses["e1"].message

    def test_sketch_suppressed(self) -> None:
        sketch = _rect_feature("s1", "top", 0, 0, 10, 20)
        sketch.suppressed = True
        _, part = self._part(sketch, _extrude("e1", "s1", depth=5.0))
        assert part.statuses["s1"].state == "suppressed"
        assert part.statuses["e1"].state == "error"
        assert "找不到上游特徵 's1'" in part.statuses["e1"].message

    def test_sketch_behind_rollback_fails_extrude(self) -> None:
        doc = Document(name="捲")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0, 0, 10, 20))
        part.features.append(_extrude("e1", "s1", depth=5.0))
        part.set_rollback(1)
        doc.rebuild_all()
        assert part.statuses["s1"].state == "ok"
        assert part.statuses["e1"].state == "rolled_back"
        # only the sketch is active: no geometry results
        assert part.shape is None

    def test_extrude_pointing_at_non_sketch_feature(self) -> None:
        box = Feature(id="b1", type="box", name="box-b1", params={"dx": 10, "dy": 10, "dz": 10})
        _, part = self._part(box, _extrude("e1", "b1", depth=5.0))
        assert part.statuses["e1"].state == "error"
        message = part.statuses["e1"].message
        assert "不是草圖特徵" in message
        assert "box" in message
        assert "'sketch'" in message

    def test_error_only_affects_that_feature(self) -> None:
        bad = _extrude("e1", "s1", mode="cut", end="blind", depth=5.0)
        good = Feature(id="b1", type="box", name="box-b1", params={"dx": 2, "dy": 2, "dz": 2})
        _, part = self._part(_rect_feature("s1", "top", 0, 0, 10, 20), bad, good)
        assert part.statuses["e1"].state == "error"
        assert part.statuses["b1"].state == "ok"
        # the box restarts from nothing and builds on its own
        assert math.isclose(part.shape.Volume(), 8.0, rel_tol=TOL)

    def test_open_extrude_profile_errors(self) -> None:
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_line_xy(0.0, 0.0, 10.0, 0.0)
        sketch.add_line_xy(10.0, 0.0, 10.0, 10.0)
        _, part = self._part(
            Feature(id="s1", type="sketch", name="開", params={"sketch": sketch.to_dict()}),
            _extrude("e1", "s1", end="blind", depth=5.0),
        )
        assert part.statuses["e1"].state == "error"
        assert "沒有可用的封閉輪廓" in part.statuses["e1"].message

    def test_bad_sketch_data_reports_error(self) -> None:
        _, part = self._part(
            Feature(id="s1", type="sketch", name="壞", params={"sketch": {"version": 99}}),
            _extrude("e1", "s1", end="blind", depth=5.0),
        )
        assert part.statuses["s1"].state == "error"
        assert "草圖資料無法解析" in part.statuses["s1"].message
        # a failed sketch never enters upstream, so the extrude fails too
        assert part.statuses["e1"].state == "error"
        assert "找不到上游特徵 's1'" in part.statuses["e1"].message

    def test_upstream_record_mutation_does_not_touch_document(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import shincad.sketch.features as sketch_features

        captured: list[Feature] = []
        real_faces = sketch_features._profile_faces

        def spy(ctx, record):
            captured.append(record)
            return real_faces(ctx, record)

        monkeypatch.setattr(sketch_features, "_profile_faces", spy)

        doc = Document(name="副")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0, 0, 10, 20))
        part.features.append(_extrude("e1", "s1", depth=5.0))
        doc.rebuild_all()
        assert len(captured) == 1
        record = captured[0]
        assert record is not part.features[0]

        original_name = part.features[0].name
        original_sketch_name = part.features[0].params["sketch"]["name"]

        # mutate the upstream copy handed to the extrude build
        record.name = "被改名"
        record.params["sketch"]["name"] = "被改的草圖名"
        assert record.params["sketch"]["name"] == "被改的草圖名"

        # the document record is untouched
        assert part.features[0].name == original_name
        assert part.features[0].params["sketch"]["name"] == original_sketch_name

        # a second rebuild still succeeds with the untouched document data
        doc.rebuild_all()
        assert part.statuses["e1"].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)
        assert part.features[0].params["sketch"]["name"] == original_sketch_name


# ---------------------------------------------------------------------------
# schema validation via commands
# ---------------------------------------------------------------------------


class TestSchemaViaCommands:
    def test_unknown_end_and_unknown_key_messages(self) -> None:
        session = Session()
        part_id = session.execute("part_create", {}).data["part_id"]
        sketch_id = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "sketch",
                "params": {"sketch": _rect_feature("t", "top", 0, 0, 10, 10).params["sketch"]},
            },
        ).data["feature_id"]
        bad_end = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "extrude",
                "params": {"sketch": sketch_id, "end": "nope", "depth": 5},
            },
        )
        assert not bad_end.ok
        assert "end" in bad_end.message
        assert "nope" in bad_end.message
        weird = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "extrude",
                "params": {"sketch": sketch_id, "depth": 5, "weird": 1},
            },
        )
        assert not weird.ok
        assert "weird" in weird.message

    def test_blind_without_depth_stays_as_error_feature(self) -> None:
        session = Session()
        part_id = session.execute("part_create", {}).data["part_id"]
        sketch_id = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "sketch",
                "params": {"sketch": _rect_feature("t", "top", 0, 0, 10, 10).params["sketch"]},
            },
        ).data["feature_id"]
        result = session.execute(
            "feature_add",
            {"part_id": part_id, "type": "extrude", "params": {"sketch": sketch_id}},
        )
        assert result.ok  # the feature is added to the tree with an error state
        assert result.data["state"] == "error"
        assert "depth" in result.data["message"]
        assert result.warnings

    def test_depth_zero_and_negative_rejected(self) -> None:
        session = Session()
        part_id = session.execute("part_create", {}).data["part_id"]
        sketch_id = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "sketch",
                "params": {"sketch": _rect_feature("t", "top", 0, 0, 10, 10).params["sketch"]},
            },
        ).data["feature_id"]
        for bad in (0, -3):
            result = session.execute(
                "feature_add",
                {"part_id": part_id, "type": "extrude", "params": {"sketch": sketch_id, "depth": bad}},
            )
            assert result.ok
            assert result.data["state"] == "error"
            assert "depth" in result.data["message"]
            assert result.warnings

    def test_through_all_accepts_stale_depth_param(self) -> None:
        session = Session()
        part_id = session.execute("part_create", {}).data["part_id"]
        session.execute(
            "feature_add",
            {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
        )
        sketch_id = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "sketch",
                "params": {"sketch": _rect_feature("t", "top", 0, 0, 10, 10).params["sketch"]},
            },
        ).data["feature_id"]
        result = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "extrude",
                "params": {"sketch": sketch_id, "end": "through_all", "depth": "已刪除的參數名"},
            },
        )
        assert result.ok
        assert result.data["state"] == "ok"
        assert not result.warnings

    def test_feature_edit_switch_end_to_symmetric_with_stale_depth2(self) -> None:
        session = Session()
        part_id = session.execute("part_create", {}).data["part_id"]
        sketch_id = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "sketch",
                "params": {"sketch": _rect_feature("t", "top", 0, 0, 10, 10).params["sketch"]},
            },
        ).data["feature_id"]
        added = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "extrude",
                "params": {"sketch": sketch_id, "end": "symmetric", "depth": 20, "depth2": 7},
            },
        )
        assert added.ok
        extrude_id = added.data["feature_id"]
        assert added.data["state"] == "ok"
        edited = session.execute(
            "feature_edit",
            {
                "part_id": part_id,
                "feature_id": extrude_id,
                "params": {"end": "blind", "depth": 5},
            },
        )
        assert edited.ok
        assert edited.data["state"] == "ok"
        assert not edited.warnings


# ---------------------------------------------------------------------------
# Session command flow + undo/redo
# ---------------------------------------------------------------------------


class TestSessionFlow:
    def test_command_build_volume_and_names(self) -> None:
        session, part_id, sketch_id, extrude_id = _session_with_extrude()
        part = session.document.get_part(part_id)
        assert [feature.id for feature in part.features] == [sketch_id, extrude_id]
        assert part.features[0].name == "草圖1"
        assert part.features[1].name == "伸長填料1"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)
        assert part.statuses[sketch_id].state == "ok"
        assert part.statuses[extrude_id].state == "ok"

    def test_feature_edit_depth_updates_volume(self) -> None:
        session, part_id, _, extrude_id = _session_with_extrude()
        edited = session.execute(
            "feature_edit", {"part_id": part_id, "feature_id": extrude_id, "params": {"depth": 8}}
        )
        assert edited.ok
        part = session.document.get_part(part_id)
        assert math.isclose(part.shape.Volume(), 1600.0, rel_tol=TOL)

    def test_undo_redo_roundtrip(self) -> None:
        session, part_id, sketch_id, extrude_id = _session_with_extrude()
        part = session.document.get_part(part_id)
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

        assert session.undo()  # removes the extrude
        part = session.document.get_part(part_id)
        assert [feature.id for feature in part.features] == [sketch_id]
        assert part.shape is None
        assert session.can_redo
        assert session.redo_label == "新增特徵"

        assert session.redo()
        part = session.document.get_part(part_id)
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

        assert session.undo()
        assert session.undo()  # removes the sketch, part remains
        part = session.document.get_part(part_id)
        assert part.features == []
        assert session.can_undo  # part_create is still in history

        assert session.undo()  # removes the part
        assert session.document.parts == []
        assert not session.can_undo

        assert session.redo()
        assert len(session.document.parts) == 1
        assert session.redo()
        assert session.redo()
        part = session.document.get_part(part_id)
        assert len(part.features) == 2
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)


# ---------------------------------------------------------------------------
# file round-trip and export
# ---------------------------------------------------------------------------


class TestPersistAndExport:
    def test_shcad_roundtrip_volume(self, tmp_path) -> None:
        session, part_id, _, _ = _session_with_extrude()
        doc = session.document
        path = tmp_path / "sketch.shcad"
        save_document(doc, path)
        loaded = load_document(path)
        assert loaded.to_dict() == doc.to_dict()
        loaded.rebuild_all()
        part = loaded.get_part(part_id)
        assert part.statuses[part.features[1].id].state == "ok"
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)
        assert part.shape.isValid()

    def test_export_stl_and_step(self, tmp_path) -> None:
        _, part = _rect_part("top")
        stl = tmp_path / "part.stl"
        result = export_part(part, stl)
        assert result.format == "STL（網格）"
        assert result.warnings == ()
        assert stl.exists() and stl.stat().st_size > 0
        step = tmp_path / "part.step"
        result2 = export_part(part, step)
        assert result2.format == "STEP"
        assert step.exists() and step.stat().st_size > 0

    def test_export_with_errored_feature_warns(self, tmp_path) -> None:
        doc = Document(name="錯")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0, 0, 10, 10))
        part.features.append(_extrude("e1", "s1", end="blind", depth=10.0))
        part.features.append(_circle_feature("s2", "top", 50.0, 10.0, 2.0))
        part.features.append(_extrude("e2", "s2", mode="cut", end="blind", depth=5.0))
        doc.rebuild_all()
        result = export_part(part, tmp_path / "warned.step")
        assert result.format == "STEP"
        assert result.warnings  # the failed cut features are reported
        assert tmp_path.joinpath("warned.step").stat().st_size > 0

    def test_export_without_shape_raises(self, tmp_path) -> None:
        doc = Document(name="無")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", 0, 0, 10, 10))
        part.set_rollback(1)  # the sketch alone produces no geometry
        doc.rebuild_all()
        with pytest.raises(Exception, match="沒有實體"):
            export_part(part, tmp_path / "empty.step")


# ---------------------------------------------------------------------------
# a cut that claims material but removes none
# ---------------------------------------------------------------------------


def _tilted_tangent_pin_part() -> tuple[Document, object]:
    """10 m block on a tilted plane, three-arc bore, then a pin tangent inside it.

    OCC's intersection of this body and pin returns the whole pin even though
    the boolean cut removes nothing.
    """
    plane = SketchPlane(
        origin=(-1.8171363791812283, 33.524475217455176, -13.419269315837354),
        x_dir=(-0.7499063175269397, 0.15032978505818195, -0.644237123004834),
        y_dir=(0.30009960361982874, 0.9451764459985168, -0.12877000363762675),
    )
    block = Sketch(plane)
    block.add_rectangle(-5000.0, -5000.0, 5000.0, 5000.0)
    bore = Sketch(plane)
    centre = bore.add_point(-241.20789987216395, -9.551309521162455)
    a = bore.add_point(-1739.0661152020373, -1672.647580334381)
    b = bore.add_point(1948.0048272561844, -475.1864398574447)
    c = bore.add_point(-932.5624116706381, 2119.1800916283396)
    bore.add_arc(centre, a, b)
    bore.add_arc(centre, b, c)
    bore.add_arc(centre, c, a)
    pin = Sketch(plane)
    pin.add_circle_xy(-1368.5556945951553, -817.5475215922073, 851.183488108622)

    def sketch_record(fid: str, sketch: Sketch) -> Feature:
        return Feature(id=fid, type="sketch", name=fid, params={"sketch": sketch.to_dict()})

    doc = Document(name="切空")
    part = doc.add_part("零件")
    part.features.extend(
        [
            sketch_record("s0", block),
            _extrude("e0", "s0", depth=1035.6651471651344),
            sketch_record("s1", bore),
            _extrude("e1", "s1", mode="cut", end="through_all"),
            sketch_record("s2", pin),
            _extrude("e2", "s2", mode="cut", depth=657.4664410323895),
        ]
    )
    return doc, part


class TestCutThatRemovesNothing:
    def test_tangent_pin_inside_a_large_tilted_bore_is_a_miss(self) -> None:
        doc, part = _tilted_tangent_pin_part()
        doc.rebuild_all()
        states = {fid: status.state for fid, status in part.statuses.items()}
        assert states == {**dict.fromkeys(["s0", "e0", "s1", "e1", "s2"], "ok"), "e2": "error"}
        assert "切除沒有移除任何材料" in part.statuses["e2"].message

    @pytest.mark.parametrize("claimed", [1.0, 500.0])
    def test_claimed_intersection_is_checked_against_the_volume_drop(
        self, monkeypatch: pytest.MonkeyPatch, claimed: float
    ) -> None:
        import shincad.sketch.features as sketch_features

        monkeypatch.setattr(sketch_features, "intersection_volume", lambda a, b: claimed)
        doc, part = _plate()
        part.features.append(_circle_feature("s2", "top", 50.0, 10.0, 2.0))
        part.features.append(_extrude("e2", "s2", mode="cut", depth=5.0))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "error"
        assert "切除沒有移除任何材料" in part.statuses["e2"].message
        assert math.isclose(part.shape.Volume(), 1000.0, rel_tol=TOL)

    @pytest.mark.parametrize("claimed_factor", [0.5, 3.0])
    def test_measurable_removal_is_accepted_whatever_was_claimed(
        self, monkeypatch: pytest.MonkeyPatch, claimed_factor: float
    ) -> None:
        import shincad.sketch.features as sketch_features

        removed = math.pi * 4 * 2
        monkeypatch.setattr(
            sketch_features, "intersection_volume", lambda a, b: removed * claimed_factor
        )
        doc, part = _plate()
        part.features.append(_circle_feature("s2", "top", 5.0, 5.0, 2.0))
        part.features.append(_extrude("e2", "s2", mode="cut", end="through_all", reverse=False))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "ok", part.statuses["e2"].message

    @pytest.mark.parametrize(
        ("size", "radius", "depth"),
        [(10.0, 1e-3, 1e-2), (1e4, 1.0, 1.0), (1e4, 30.0, 40.0), (1e5, 100.0, 100.0)],
    )
    def test_real_small_cuts_on_large_parts_are_accepted(self, size, radius, depth) -> None:
        doc = Document(name="小切")
        part = doc.add_part("零件")
        part.features.append(
            Feature(id="b1", type="box", name="b1", params={"dx": size, "dy": size, "dz": size})
        )
        sketch = Sketch(SketchPlane(origin=(size / 3, size / 3, size)))
        sketch.add_circle_xy(0.0, 0.0, radius)
        part.features.append(
            Feature(id="s2", type="sketch", name="s2", params={"sketch": sketch.to_dict()})
        )
        part.features.append(_extrude("e2", "s2", mode="cut", depth=depth, reverse=True))
        doc.rebuild_all()
        assert part.statuses["e2"].state == "ok", part.statuses["e2"].message


class TestIntersectionCheckFailure:
    def test_failed_check_is_not_reported_as_a_miss(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import cadquery

        doc, part = _plate()
        part.features.append(_circle_feature("s2", "top", 5.0, 5.0, 2.0))
        part.features.append(_extrude("e2", "s2", mode="cut", depth=5.0))

        def boom(self, *args, **kwargs):
            raise RuntimeError("OCC boolean failed")

        monkeypatch.setattr(cadquery.Shape, "intersect", boom)
        doc.rebuild_all()
        message = part.statuses["e2"].message
        assert part.statuses["e2"].state == "error"
        assert "OCC boolean failed" in message
        assert "沒有移除" not in message and "internal error" not in message


# ---------------------------------------------------------------------------
# small disjoint solids survive feature operations
# ---------------------------------------------------------------------------


class TestSmallDisjointBoss:
    BOSS = math.pi * 0.1**2 * 1.0

    def _part(self, *extra: Feature) -> object:
        doc = Document(name="小凸台")
        part = doc.add_part("零件")
        part.features.append(_rect_feature("s1", "top", -500.0, -500.0, 500.0, 500.0))
        part.features.append(_extrude("e1", "s1", depth=100.0))
        part.features.extend(extra)
        doc.rebuild_all()
        assert all(status.state == "ok" for status in part.statuses.values()), part.statuses
        return part

    def _assert_boss_survives(self, part) -> None:
        volumes = sorted(solid.Volume() for solid in part.shape.Solids())
        assert len(volumes) == 2
        assert math.isclose(volumes[0], self.BOSS, rel_tol=TOL)

    def _boss(self) -> list[Feature]:
        return [
            _circle_feature("s2", "top", 900.0, 0.0, 0.1),
            _extrude("e2", "s2", depth=1.0),
        ]

    def test_extrude_add(self) -> None:
        self._assert_boss_survives(self._part(*self._boss()))

    def test_built_in_add(self) -> None:
        boss = Feature(
            id="c1",
            type="cylinder",
            name="c1",
            params={"radius": 0.1, "height": 1.0, "x": 900.0},
        )
        self._assert_boss_survives(self._part(boss))

    def test_boss_survives_a_later_extrude_cut(self) -> None:
        later = [
            _circle_feature("s3", "top", 0.0, 0.0, 20.0),
            _extrude("e3", "s3", mode="cut", end="through_all"),
        ]
        self._assert_boss_survives(self._part(*self._boss(), *later))

    def test_boss_survives_a_later_built_in_cut(self) -> None:
        later = Feature(
            id="c3",
            type="cylinder",
            name="c3",
            params={"radius": 20.0, "height": 100.0, "mode": "cut"},
        )
        self._assert_boss_survives(self._part(*self._boss(), later))

    def test_pin_next_to_a_huge_profile(self) -> None:
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_rectangle(-1000.0, -1000.0, 1000.0, 1000.0)
        sketch.add_circle_xy(3000.0, 0.0, 0.02)
        doc = Document(name="針")
        part = doc.add_part("零件")
        part.features.append(
            Feature(id="s1", type="sketch", name="s1", params={"sketch": sketch.to_dict()})
        )
        part.features.append(_extrude("e1", "s1", depth=200.0))
        doc.rebuild_all()
        assert len(part.shape.Solids()) == 2


# ---------------------------------------------------------------------------
# parameter values must be storable
# ---------------------------------------------------------------------------


def _cyclic_list() -> list:
    value: list = []
    value.append(value)
    return value


_UNSTORABLE = {
    "set": {1, 2},
    "bytes": b"x",
    "object": object(),
    "nan": float("nan"),
    "inf": float("inf"),
    "huge-int": 10**5000,
    "nested-set": {"a": [{1}]},
    "tuple-key": {(1, 2): 3},
    "surrogate": "\ud800",
    "cycle": _cyclic_list(),
}


class TestUnstorableParamValues:
    @pytest.mark.parametrize("key", _UNSTORABLE)
    def test_add_rejects_unused_key_and_keeps_document_saveable(self, key, tmp_path) -> None:
        session, part_id, sketch_id, _ = _session_with_extrude()
        before = session.document.to_dict()
        result = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "extrude",
                "params": {"sketch": sketch_id, "depth": 1, "depth2": _UNSTORABLE[key]},
            },
        )
        assert not result.ok
        assert "depth2" in result.message
        assert "internal error" not in result.message
        assert session.document.to_dict() == before
        save_document(session.document, tmp_path / "ok.shcad")

    @pytest.mark.parametrize("key", ["set", "nan"])
    def test_edit_rejects_unused_key(self, key, tmp_path) -> None:
        session, part_id, _, extrude_id = _session_with_extrude()
        before = session.document.to_dict()
        result = session.execute(
            "feature_edit",
            {
                "part_id": part_id,
                "feature_id": extrude_id,
                "params": {"depth2": _UNSTORABLE[key]},
            },
        )
        assert not result.ok
        assert "depth2" in result.message
        assert session.document.to_dict() == before
        save_document(session.document, tmp_path / "ok.shcad")

    @pytest.mark.parametrize("value", [True, "", "stale_name", 0, -1.5, [1, 2], {"a": None}])
    def test_json_values_stay_acceptable_in_unused_keys(self, value, tmp_path) -> None:
        session, part_id, sketch_id, _ = _session_with_extrude()
        result = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "extrude",
                "params": {"sketch": sketch_id, "depth": 1, "depth2": value},
            },
        )
        assert result.ok and result.data["state"] == "ok", result.message
        path = tmp_path / "ok.shcad"
        save_document(session.document, path)
        assert load_document(path).to_dict() == session.document.to_dict()
