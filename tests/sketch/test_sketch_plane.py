"""Tests for the sketch plane dataclass."""

import math

import pytest

from shincad.sketch.errors import SketchError
from shincad.sketch.plane import SketchPlane


class TestNamedPlanes:
    def test_top_normal_plus_z(self):
        plane = SketchPlane.named("top")
        assert plane.normal == pytest.approx((0.0, 0.0, 1.0))
        assert plane.x_dir == pytest.approx((1.0, 0.0, 0.0))
        assert plane.y_dir == pytest.approx((0.0, 1.0, 0.0))

    def test_front_normal_minus_y(self):
        plane = SketchPlane.named("front")
        assert plane.normal == pytest.approx((0.0, -1.0, 0.0))
        # front view maps sketch y to world +Z
        assert plane.y_dir == pytest.approx((0.0, 0.0, 1.0))

    def test_right_normal_plus_x(self):
        plane = SketchPlane.named("right")
        assert plane.normal == pytest.approx((1.0, 0.0, 0.0))
        assert plane.x_dir == pytest.approx((0.0, 1.0, 0.0))
        assert plane.y_dir == pytest.approx((0.0, 0.0, 1.0))

    def test_case_insensitive(self):
        assert SketchPlane.named("FRONT").normal == pytest.approx((0.0, -1.0, 0.0))

    def test_unknown_name_lists_available(self):
        with pytest.raises(SketchError, match="top"):
            SketchPlane.named("bottom")

    def test_non_string_name(self):
        with pytest.raises(SketchError, match="名稱必須是字串"):
            SketchPlane.named(123)  # type: ignore[arg-type]


class TestRoundTrip:
    def test_to_3d_to_2d_top(self):
        plane = SketchPlane.named("top")
        p = plane.to_3d(3.0, 4.0)
        assert p == pytest.approx((3.0, 4.0, 0.0))
        assert plane.to_2d(p) == pytest.approx((3.0, 4.0))

    def test_to_3d_to_2d_front(self):
        plane = SketchPlane.named("front")
        p = plane.to_3d(2.0, 5.0)
        assert p == pytest.approx((2.0, 0.0, 5.0))
        assert plane.to_2d(p) == pytest.approx((2.0, 5.0))

    def test_to_3d_to_2d_offset_plane(self):
        plane = SketchPlane(origin=(10.0, 20.0, 30.0))
        p = plane.to_3d(1.0, 2.0)
        assert p == pytest.approx((11.0, 22.0, 30.0))
        assert plane.to_2d(p) == pytest.approx((1.0, 2.0))

    def test_to_2d_ignores_normal_component(self):
        plane = SketchPlane.named("top")
        assert plane.to_2d((3.0, 4.0, 999.0)) == pytest.approx((3.0, 4.0))

    def test_to_3d_rejects_non_number(self):
        plane = SketchPlane.named("top")
        with pytest.raises(SketchError, match="必須是數字"):
            plane.to_3d("a", 1.0)  # type: ignore[arg-type]

    def test_to_3d_rejects_nan(self):
        plane = SketchPlane.named("top")
        with pytest.raises(SketchError, match="有限數值"):
            plane.to_3d(float("nan"), 1.0)


class TestValidation:
    def test_non_orthogonal_dirs_rejected(self):
        with pytest.raises(SketchError, match="正交"):
            SketchPlane(x_dir=(1.0, 0.0, 0.0), y_dir=(1.0, 0.0, 0.0))

    def test_zero_x_dir_rejected(self):
        with pytest.raises(SketchError, match="零向量"):
            SketchPlane(x_dir=(0.0, 0.0, 0.0), y_dir=(0.0, 1.0, 0.0))

    def test_zero_y_dir_rejected(self):
        with pytest.raises(SketchError, match="零向量"):
            SketchPlane(x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, 0.0, 0.0))

    def test_nan_origin_rejected(self):
        with pytest.raises(SketchError, match="有限數值"):
            SketchPlane(origin=(float("nan"), 0.0, 0.0))

    def test_dirs_are_unit_normalized(self):
        plane = SketchPlane(x_dir=(2.0, 0.0, 0.0), y_dir=(0.0, 3.0, 0.0))
        assert plane.x_dir == pytest.approx((1.0, 0.0, 0.0))
        assert plane.y_dir == pytest.approx((0.0, 1.0, 0.0))
        assert math.isclose(sum(c * c for c in plane.normal), 1.0)


class TestSerialization:
    def test_named_to_dict_and_back(self):
        plane = SketchPlane.named("front")
        data = plane.to_dict()
        assert data == {"name": "front", "origin": [0.0, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 0.0, 1.0]}
        restored = SketchPlane.from_dict(data)
        assert restored == plane

    def test_from_dict_name_only_still_accepted(self):
        plane = SketchPlane.from_dict({"name": "front"})
        assert plane == SketchPlane.named("front")

    def test_explicit_to_dict_and_back(self):
        plane = SketchPlane(origin=(1.0, 2.0, 3.0), x_dir=(0.0, 1.0, 0.0), y_dir=(0.0, 0.0, 1.0))
        data = plane.to_dict()
        assert set(data) == {"origin", "x_dir", "y_dir"}
        restored = SketchPlane.from_dict(data)
        assert restored == plane

    def test_from_dict_accepts_name_format(self):
        plane = SketchPlane.from_dict({"name": "right"})
        assert plane == SketchPlane.named("right")

    def test_from_dict_unknown_name(self):
        with pytest.raises(SketchError, match="未知的標準平面名稱"):
            SketchPlane.from_dict({"name": "back"})

    def test_from_dict_missing_keys(self):
        with pytest.raises(SketchError, match="缺少鍵"):
            SketchPlane.from_dict({"origin": [0.0, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0]})

    def test_from_dict_unknown_keys(self):
        with pytest.raises(SketchError, match="未知鍵"):
            SketchPlane.from_dict(
                {
                    "origin": [0.0, 0.0, 0.0],
                    "x_dir": [1.0, 0.0, 0.0],
                    "y_dir": [0.0, 1.0, 0.0],
                    "extra": 1,
                }
            )

    def test_from_dict_wrong_length(self):
        with pytest.raises(SketchError, match="3 個數字"):
            SketchPlane.from_dict(
                {"origin": [0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]}
            )

    def test_from_dict_non_numeric(self):
        with pytest.raises(SketchError, match="不是數字"):
            SketchPlane.from_dict(
                {"origin": [0.0, "x", 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]}
            )

    def test_from_dict_nan(self):
        with pytest.raises(SketchError, match="有限數值"):
            SketchPlane.from_dict(
                {"origin": [0.0, 0.0, 0.0], "x_dir": [float("inf"), 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]}
            )

    def test_from_dict_not_a_dict(self):
        with pytest.raises(SketchError, match="必須是物件"):
            SketchPlane.from_dict(["top"])

    def test_from_dict_non_orthogonal(self):
        with pytest.raises(SketchError, match="正交"):
            SketchPlane.from_dict(
                {"origin": [0.0, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [1.0, 1.0, 0.0]}
            )

    def test_bool_rejected_as_component(self):
        with pytest.raises(SketchError, match="不是數字"):
            SketchPlane.from_dict(
                {"origin": [True, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]}
            )

    def test_from_dict_trio_without_name(self):
        plane = SketchPlane.from_dict(
            {"origin": [1.0, 2.0, 3.0], "x_dir": [0.0, 1.0, 0.0], "y_dir": [0.0, 0.0, 1.0]}
        )
        assert plane == SketchPlane(origin=(1.0, 2.0, 3.0), x_dir=(0.0, 1.0, 0.0), y_dir=(0.0, 0.0, 1.0))

    def test_from_dict_name_plus_trio_consistent(self):
        plane = SketchPlane.from_dict(
            {
                "name": "top",
                "origin": [0.0, 0.0, 0.0],
                "x_dir": [1.0, 0.0, 0.0],
                "y_dir": [0.0, 1.0, 0.0],
            }
        )
        assert plane == SketchPlane.named("top")

    def test_from_dict_name_plus_trio_inconsistent(self):
        with pytest.raises(SketchError, match="不一致"):
            SketchPlane.from_dict(
                {
                    "name": "top",
                    "origin": [1.0, 0.0, 0.0],
                    "x_dir": [1.0, 0.0, 0.0],
                    "y_dir": [0.0, 1.0, 0.0],
                }
            )

    def test_from_dict_name_with_partial_trio(self):
        with pytest.raises(SketchError, match="缺少鍵"):
            SketchPlane.from_dict({"name": "top", "origin": [0.0, 0.0, 0.0]})

    def test_from_dict_wrong_name_with_trio(self):
        with pytest.raises(SketchError, match="未知的標準平面名稱"):
            SketchPlane.from_dict(
                {"name": "back", "origin": [0.0, 0.0, 0.0], "x_dir": [1.0, 0.0, 0.0], "y_dir": [0.0, 1.0, 0.0]}
            )

    def test_to_dict_from_dict_roundtrip_exact_random_frames(self):
        import random

        rng = random.Random(20260601)
        for _ in range(300):
            v = (rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0))
            n = math.sqrt(sum(c * c for c in v))
            if n < 1e-4:
                continue
            x = (v[0] / n, v[1] / n, v[2] / n)
            w = (rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0))
            dot = x[0] * w[0] + x[1] * w[1] + x[2] * w[2]
            y0 = (w[0] - dot * x[0], w[1] - dot * x[1], w[2] - dot * x[2])
            ny = math.sqrt(sum(c * c for c in y0))
            if ny < 1e-4:
                continue
            y = (y0[0] / ny, y0[1] / ny, y0[2] / ny)
            plane = SketchPlane(x_dir=x, y_dir=y)
            restored = SketchPlane.from_dict(plane.to_dict())
            assert restored == plane
