"""profiles.py 突變存活缺口的存活測試（任務 3.1 fix3c）。

涵蓋缺口：P01（大 sweep 弧）、P03（角度域端點容差）、P06（點到弧距離）、
P08（線段到弧距離）、P10（弧的角度域把關）、P11（同心相鄰弧重疊）、
P12（相鄰弧第二交點）、P37（相鄰共線折返）、P51（相鄰弧/非相鄰交點的
單側性）、P52（角區間重疊回繞）、P79（排序確定性）、12a（嵌套外環取捨）、
12b（法向量翻轉）。
"""

from __future__ import annotations

import math
import random

import pytest

import shincad.sketch.profiles as P
from shincad.sketch.errors import SketchProfileError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import Loop, LoopSegment, Profile, find_profiles, profile_to_face


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _closed_polygon(sk: Sketch, pts: list[tuple[float, float]]) -> None:
    """依序加點與線段形成閉合多邊形。"""
    ids = [sk.add_point(float(x), float(y)) for x, y in pts]
    n = len(ids)
    for i in range(n):
        sk.add_line(ids[i], ids[(i + 1) % n])


def _tangent_segment(
    center: tuple[float, float],
    radius: float,
    theta: float,
    length: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """過角 theta 的圓周點、沿切線延伸 length 的線段端點。"""
    base = (center[0] + radius * math.cos(theta), center[1] + radius * math.sin(theta))
    dx = -math.sin(theta)
    dy = math.cos(theta)
    return base, (base[0] + length * dx, base[1] + length * dy)


# ---------------------------------------------------------------------------
# P03：_point_arc_distance 角度域端點容差
# ---------------------------------------------------------------------------

class TestP03AngleInRange:
    """圓周點/域外點與端點容差的行為面。"""

    @pytest.mark.parametrize(
        "q,a0,sweep",
        [
            (0.0, 0.0, math.pi),  # 起點附近為真
            (math.pi, 0.0, math.pi),  # 端點含在域內（<=）
            (math.pi + 1e-12, 0.0, math.pi),  # 端點上方 1e-12 仍在域內（加法容差）
        ],
    )
    def test_angle_in_range_boundaries(self, q: float, a0: float, sweep: float) -> None:
        assert P._angle_in_range(q, a0, sweep) is True

    @pytest.mark.parametrize(
        "q,a0,sweep",
        [
            (-1e-12, 0.0, math.pi),  # 經 2pi 回繞後落在終點之外 → 域外
            (2 * math.pi - 1e-12, 0.0, math.pi),
        ],
    )
    def test_angle_wrap_out_of_range(self, q: float, a0: float, sweep: float) -> None:
        assert P._angle_in_range(q, a0, sweep) is False

    def test_angle_out_of_range(self) -> None:
        # 端上方超過容差 → 域外
        assert P._angle_in_range(math.pi + 1e-9, 0.0, math.pi) is False
        # 反向超過容差也為域外
        assert P._angle_in_range(-1e-9, 0.0, math.pi) is False


# ---------------------------------------------------------------------------
# P06：_point_arc_distance
# 域內：|dc - r|；域外：端點距離。角度域外不得拿半徑差/垂足距代替。
# ---------------------------------------------------------------------------

class TestP06PointArcDistance:
    CURVE = P._Curve("u", "arc", (5.0, 0.0), (0.0, 5.0), (0.0, 0.0), 5.0, 0.0, math.pi / 2)

    @pytest.mark.parametrize(
        "pt,expected",
        [
            ((5.0, 0.0), 0.0),  # 端點 a 附近（域內 rim）
            ((2.0, 2.0), 2.1715728752538097),  # 域內圓內點
            ((3.0, 5.0), 0.8309518948453007),  # 域內圓外點
            ((0.0, 0.0), 5.0),  # 圓心
            ((-5.0, 0.0), 7.0710678118654755),  # 域外（反側）：端點距離
            ((10.0, 10.0), 9.142135623730951),  # 域外遠點：端點距離
        ],
    )
    def test_point_arc_distance(self, pt: tuple[float, float], expected: float) -> None:
        assert P._point_arc_distance(pt, self.CURVE) == pytest.approx(expected, abs=1e-12)


# ---------------------------------------------------------------------------
# P08：_seg_arc_distance
# 切線/割線/域外切線/rim 端點接觸，以及 t_star 角度門。
# ---------------------------------------------------------------------------

class TestP08SegArcDistance:
    U = P._Curve("u", "arc", (5.0, 0.0), (-5.0, 0.0), (0.0, 0.0), 5.0, 0.0, math.pi)
    V = P._Curve("v", "arc", (0.0, 3.0), (3.0, 0.0), (0.0, 0.0), 3.0, 0.0, math.pi / 2)

    def test_in_range_tangency(self) -> None:
        km, b = _tangent_segment((0.0, 0.0), 5.0, math.pi / 4, 10.0)
        assert P._seg_arc_distance(km, b, self.U) == 0.0

    def test_out_of_range_tangency(self) -> None:
        km, b = _tangent_segment((0.0, 0.0), 5.0, -0.5, 10.0)
        assert P._seg_arc_distance(km, b, self.U) == pytest.approx(0.6120871905481376, abs=1e-12)

    def test_external_line_closest_point(self) -> None:
        # x+y=10 線：最近點對弧 (5,5) 在 t_star 上、角度位於域內
        assert P._seg_arc_distance((10.0, 0.0), (0.0, 10.0), self.U) == pytest.approx(
            2.0710678118654755, abs=1e-12
        )

    def test_rim_endpoint_on_line(self) -> None:
        assert P._seg_arc_distance((-10.0, 0.0), (10.0, 0.0), self.U) == 0.0

    def test_r3_in_range_tangency(self) -> None:
        km, b = _tangent_segment((0.0, 0.0), 3.0, math.pi / 4, 8.0)
        assert P._seg_arc_distance(km, b, self.V) == pytest.approx(0.0, abs=1e-12)

    def test_killer_below_domain_rim_t_star(self) -> None:
        # 與 Circ(U) 交於域外角度 -0.5（s=5 落在半徑 5 上），角度門略過後
        # 距離只剩 rim 端點 (5,0) 到線段的 t_star 垂距 = |5*sin(0.5)|
        import math as m

        q0 = (10.0 * m.cos(-0.5), 10.0 * m.sin(-0.5))
        assert P._seg_arc_distance((0.0, 0.0), q0, self.U) == pytest.approx(
            2.3971276930210146, abs=1e-9
        )
        # sanity：同構造但角度 pi/4 落在域內 → 相交 0.0
        q1 = (8.0 * m.cos(math.pi / 4), 8.0 * m.sin(math.pi / 4))
        assert P._seg_arc_distance(q1, (0.0, 0.0), self.U) == 0.0

    def test_r3_out_of_range_tangency(self) -> None:
        # x=-3 垂直線切於角度 pi，不在 [0, pi/2] 內 → 端點距離 3.0
        assert P._seg_arc_distance((-3.0, -8.0), (-3.0, 8.0), self.V) == pytest.approx(3.0)

    def test_r3_secant_in_range(self) -> None:
        assert P._seg_arc_distance((2.0, -8.0), (2.0, 8.0), self.V) == 0.0

    def test_r3_secant_out_range_rim_endpoint(self) -> None:
        # x=-2 與弧圓交於域外角度（被跳過），rim 端點 (0,3) 落在線上 → 2.0
        assert P._seg_arc_distance((-2.0, -8.0), (-2.0, 8.0), self.V) == 2.0


# ---------------------------------------------------------------------------
# P52：_sweep_overlap 的回繞
# ---------------------------------------------------------------------------

class TestP52SweepOverlap:
    @pytest.mark.parametrize(
        "a0,sa,b0,sb,expected",
        [
            (0.0, 1.0, 2.0, 0.5, 0.0),
            (0.0, 2.0, 0.5, 0.5, 0.5),
            (0.0, 1.0, 0.5, 1.0, 0.5),
            (-0.5, 1.0, 0.2, 0.5, 0.3),
            (-1.0, 2.0, 5.5, 1.0, 1.0),
            (0.0, 1.0, 1.0, 1.0, 0.0),  # 相接不重疊
            (0.5, 2 * math.pi, 1.0, 1.0, 1.0),  # full circle
            # --- 回繞：B 跨 2pi 邊界 ---
            (0.0, 1.0, 5.8, 0.7, 0.2168146928204138),
            (0.0, 1.0, 2 * math.pi - 0.5, 1.0, 0.5),
            (0.0, 0.5, 2 * math.pi - 0.5, 1.2, 0.5),
        ],
    )
    def test_sweep_overlap_values(self, a0: float, sa: float, b0: float, sb: float, expected: float) -> None:
        assert P._sweep_overlap(a0, sa, b0, sb) == pytest.approx(expected, abs=1e-12)


# ---------------------------------------------------------------------------
# P10：跨 rim 的矩形（在弧域外 → OK；域內 → 相交錯誤）
# ---------------------------------------------------------------------------

class TestP10ArcSweepGating:
    def _build(self, top: bool) -> Sketch:
        sk = _sketch()
        pc = sk.add_point(0.0, 0.0)
        pa = sk.add_point(10.0, 0.0)
        pl = sk.add_point(-10.0, 0.0)
        if top:
            sk.add_arc(pc, pa, pl)  # 上半 [0..pi]
        else:
            sk.add_arc(pc, pl, pa)  # 下半 [pi..2pi]
        sk.add_line_xy(-10.0, 0.0, 10.0, 0.0)
        sk.add_rectangle(8.0, -8.0, 13.0, -2.0)
        return sk

    def test_top_pie_ok(self) -> None:
        sk = self._build(True)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 2
        areas = sorted(pr.area for pr in ps.profiles)
        assert areas == pytest.approx([30.0, 157.07963267948966], rel=1e-9)

    def test_bottom_pie_err(self) -> None:
        # 矩形頂邊 y=-2 割下半弧（域 [pi..2pi] 內）→ 相交錯誤
        sk = self._build(False)
        with pytest.raises(SketchProfileError, match="輪廓相交或接觸"):
            find_profiles(sk)


# ---------------------------------------------------------------------------
# P11：同心相鄰弧重疊
# ---------------------------------------------------------------------------

class TestP11ConcentricOverlap:
    def test_concentric_identical_arcs_overlap_error(self) -> None:
        sk = _sketch()
        c0 = sk.add_point(0.0, 0.0)
        p1 = sk.add_point(5.0, 0.0)
        p2 = sk.add_point(0.0, 5.0)
        p3 = sk.add_point(-5.0, 0.0)
        sk.add_arc(c0, p1, p3)  # A [0..pi]
        sk.add_arc(c0, p2, p3)  # B [pi/2..pi]（同心同半徑，重疊 π/2）
        sk.add_line(p2, p1)
        with pytest.raises(
            SketchProfileError, match="同心同半徑弧重疊"
        ) as exc_info:
            find_profiles(sk)
        assert "1.571e+00" in str(exc_info.value)

    def test_concentric_adjacent_quarters_ok(self) -> None:
        sk = _sketch()
        c0 = sk.add_point(0.0, 0.0)
        p1 = sk.add_point(5.0, 0.0)
        p2 = sk.add_point(0.0, -5.0)
        p3 = sk.add_point(-5.0, 0.0)
        sk.add_arc(c0, p1, p3)  # A [0..pi]
        sk.add_arc(c0, p3, p2)  # B [pi..3pi/2]
        sk.add_line(p2, p1)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(71.40486225480862, rel=1e-12)

    def test_pie_sanity(self) -> None:
        sk = _sketch()
        c0 = sk.add_point(0.0, 0.0)
        p1 = sk.add_point(5.0, 0.0)
        p3 = sk.add_point(-5.0, 0.0)
        sk.add_arc(c0, p1, p3)
        sk.add_line(p3, p1)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(39.269908169872416, rel=1e-12)


# ---------------------------------------------------------------------------
# P12：相鄰弧的第二交點（非接合點）必觸發自交錯誤；鏡射與順序對調都觸發
# ---------------------------------------------------------------------------

class TestP12AdjacentArcCrossing:
    def _pts(self, sk: Sketch) -> dict:
        c1 = sk.add_point(5.0, 0.0)
        a1 = sk.add_point(10.0, 0.0)
        j = sk.add_point(0.0, 0.0)
        c2 = sk.add_point(0.0, 5.0)
        v2 = sk.add_point(0.0, 10.0)
        w1 = sk.add_point(-15.0, 15.0)
        w2 = sk.add_point(-15.0, -15.0)
        w3 = sk.add_point(15.0, -15.0)
        sk.add_arc(c1, a1, j)  # U top half
        sk.add_arc(c2, j, v2)  # V right half
        sk.add_line(v2, w1)
        sk.add_line(w1, w2)
        sk.add_line(w2, w3)
        sk.add_line(w3, a1)
        return None

    def test_u_top_v_right_errs(self) -> None:
        sk = _sketch()
        self._pts(sk)
        with pytest.raises(SketchProfileError, match="相鄰弧交於非接合點.*(5, 5)") as exc:
            find_profiles(sk)
        assert "(5, 5)" in str(exc.value)

    def test_mirrored_y_negative_errs(self) -> None:
        # p12m：鏡射 y -> -y：U = (0,0)->(10,0) 下半？ 實際上 arc(c1,j,a1) 下半
        sk = _sketch()
        c1 = sk.add_point(5.0, 0.0)
        j = sk.add_point(0.0, 0.0)
        a1 = sk.add_point(10.0, 0.0)
        c2 = sk.add_point(0.0, -5.0)
        vb = sk.add_point(0.0, -10.0)
        w1 = sk.add_point(15.0, 15.0)
        w2 = sk.m2_3 = sk.add_point(-15.0, 15.0)
        w3 = sk.add_point(-15.0, -15.0)
        sk.add_arc(c1, j, a1)  # 下半弧 [pi..2pi]... 實際 sweep 方向 ccw j->a1 會經 (5,-5)
        sk.add_arc(c2, vb, j)  # 下半 [-pi..0] 經 (5,-5)
        sk.add_line(a1, w1)
        sk.add_line(w1, w2)
        sk.add_line(w2, w3)
        sk.add_line(w3, vb)
        with pytest.raises(SketchProfileError, match="相鄰弧交於非接合點") as exc:
            find_profiles(sk)
        assert "(5, -5)" in str(exc.value)

    def test_swapped_creation_order_errs(self) -> None:
        sk = _sketch()
        c1 = sk.add_point(5.0, 0.0)
        a1 = sk.add_point(10.0, 0.0)
        j = sk.add_point(0.0, 0.0)
        c2 = sk.add_point(0.0, 5.0)
        v2 = sk.add_point(0.0, 10.0)
        w1 = sk.add_point(-15.0, 15.0)
        w2 = sk.add_point(-15.0, -15.0)
        w3 = sk.add_point(15.0, -15.0)
        sk.add_arc(c2, j, v2)  # 先建 V（先跑 add_arc 先拿到 ar1）
        sk.add_arc(c1, a1, j)  # U 後（ar2）
        sk.add_line(v2, w1)
        sk.add_line(w1, w2)
        sk.add_line(w2, w3)
        sk.add_line(w3, a1)
        with pytest.raises(SketchProfileError, match="相鄰弧交於非接合點") as exc:
            find_profiles(sk)
        assert "(5, 5)" in str(exc.value)

    def test_companion_left_half_ok(self) -> None:
        sk = _sketch()
        c1 = sk.add_point(5.0, 0.0)
        a1 = sk.add_point(10.0, 0.0)
        j = sk.add_point(0.0, 0.0)
        c2 = sk.add_point(0.0, 5.0)
        v0 = sk.add_point(0.0, 10.0)
        w1 = sk.add_point(-15.0, 15.0)
        w2 = sk.add_point(-15.0, -15.0)
        w3 = sk.add_point(15.0, -15.0)
        sk.add_arc(c1, a1, j)  # U top [0..pi]
        sk.add_arc(c2, v0, j)  # V left half：僅在接合點 (0,0) 相交
        sk.add_line(v0, w1)
        sk.add_line(w1, w2)
        sk.add_line(w2, w3)
        sk.add_line(w3, a1)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(600.0, rel=1e-12)


# ---------------------------------------------------------------------------
# spec-6 / P51e：同圓兩 pies 相觸 → 輪廓相交或接觸；弦段迴圈 OK 对照
# ---------------------------------------------------------------------------

class TestSpec6PieContact:
    def test_two_squares_ok(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 10.0, 10.0)
        sk.add_rectangle(30.0, 0.0, 40.0, 10.0)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 2
        assert [pr.area for pr in ps.profiles] == pytest.approx([100.0, 100.0])

    def test_same_circle_pies_touch_errs(self) -> None:
        sk = _sketch()
        c = sk.add_point(0.0, 0.0)
        p1 = sk.add_point(5.0, 0.0)
        p2 = sk.add_point(-5.0, 0.0)
        sk.add_arc(c, p1, p2)  # A top half [0..pi]
        sk.add_line(p2, p1)  # A diameter
        pa = sk.add_point(0.0, -5.0)
        pb = sk.add_point(0.0, 5.0)
        sk.add_arc(c, pa, pb)  # B right half
        l1 = sk.add_point(0.0, -15.0)
        l2 = sk.add_point(30.0, -15.0)
        l3 = sk.add_point(30.0, 15.0)
        l4 = sk.add_point(0.0, 15.0)
        sk.add_line(pa, l1)
        sk.add_line(l1, l2)
        sk.add_line(l2, l3)
        sk.add_line(l3, l4)
        sk.add_line(l4, pb)
        with pytest.raises(SketchProfileError, match="輪廓相交或接觸.*0\\.000e\\+00"):
            find_profiles(sk)

    def test_disjoint_chord_loops_ok(self) -> None:
        sk = _sketch()
        c = sk.add_point(0.0, 0.0)
        p1 = sk.add_point(5.0, 0.0)
        p2 = sk.add_point(0.0, 5.0)
        sk.add_arc(c, p1, p2)
        sk.add_line(p2, p1)
        a = math.pi + 0.3
        s2 = 3 * math.pi / 2 - 0.3 - a
        p3 = sk.add_point(5.0 * math.cos(a), 5.0 * math.sin(a))
        p4 = sk.add_point(5.0 * math.cos(s2 + a), 5.0 * math.sin(s2 + a))
        sk.add_arc(c, p3, p4)
        sk.add_line(p4, p3)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 2
        areas = sorted(pr.area for pr in ps.profiles)
        assert areas == pytest.approx([1.818259, 7.134954], rel=1e-6)


# ---------------------------------------------------------------------------
# P12 續/ lens: 兩相鄰弧共享兩端點；其實交孔? 一交點為 shared 傳接點
# ---------------------------------------------------------------------------

class TestP51LensAndOrGate:
    def test_lens_two_adjacent_arcs_ok(self) -> None:
        sk = _sketch()
        pa = sk.add_point(3.0, 4.0)
        pb = sk.add_point(3.0, -4.0)
        c1 = sk.add_point(0.0, 0.0)
        c2 = sk.add_point(6.0, 0.0)
        sk.add_arc(c1, pa, pb)
        sk.add_arc(c2, pb, pa)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(134.71487177940904, rel=1e-12)
        assert ps.open_entities == []

    def test_p51f_or_gate_companion_ok(self) -> None:
        # 閉環 A+B+C：兩圓交點一個是接合點 (3,4)，另一個 (3,-4) 只是 A 的起點
        # （僅單側域內）→ 必須 OK。殺 and→or。
        sk = _sketch()
        p_bot = sk.add_point(3.0, -4.0)
        p_top = sk.add_point(3.0, 4.0)
        p_end = sk.add_point(1.0, 0.0)
        c1 = sk.add_point(0.0, 0.0)
        c2 = sk.add_point(6.0, 0.0)
        sk.add_arc(c1, p_bot, p_top)  # A [..-0.927..0.927] ccw
        sk.add_arc(c2, p_top, p_end)  # B [2.2148..pi] ccw
        sk.add_line(p_end, p_bot)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(20.773570675, rel=1e-9)


# ---------------------------------------------------------------------------
# P37：相鄰共線折返、非相鄰真交、面積近零
# ---------------------------------------------------------------------------

class TestP37CollinearFoldBack:
    def test_open_chain_no_profiles(self) -> None:
        sk = _sketch()
        sk.add_line_xy(0.0, 0.0, 10.0, 0.0)
        sk.add_line_xy(10.0, 0.0, 3.0, 0.0)
        sk.add_line_xy(3.0, 0.0, 3.0, 8.0)
        ps = find_profiles(sk)
        assert ps.profiles == []
        assert ps.open_entities == ["ln1", "ln2", "ln3"]

    def test_close_back_over_same_line_errs(self) -> None:
        sk = _sketch()
        sk.add_line_xy(0.0, 0.0, 10.0, 0.0)
        sk.add_line_xy(10.0, 0.0, 2.0, 0.0)
        sk.add_line_xy(2.0, 0.0, 2.0, 8.0)
        sk.add_line_xy(2.0, 8.0, 0.0, 0.0)  # fold-back over ln1
        with pytest.raises(SketchProfileError, match="相鄰線段共線重疊 8\\.000e\\+00 mm"):
            find_profiles(sk)

    def test_slot_disjoint_collinear_edges_ok(self) -> None:
        # slot 8 邊形：ln3 與 ln7 同在 y=10 上但 x 區間分離且互不相鄰 → OK
        sk = _sketch()
        sk.add_line_xy(0.0, 0.0, 10.0, 0.0)
        sk.add_line_xy(10.0, 0.0, 10.0, 10.0)
        sk.add_line_xy(10.0, 10.0, 7.0, 10.0)
        sk.add_line_xy(7.0, 10.0, 7.0, 4.0)
        sk.add_line_xy(7.0, 4.0, 5.0, 4.0)
        sk.add_line_xy(5.0, 4.0, 5.0, 10.0)
        sk.add_line_xy(5.0, 10.0, 0.0, 10.0)
        sk.add_line_xy(0.0, 10.0, 0.0, 0.0)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(88.0, rel=1e-12)

    def test_bowtie_zero_area_errs(self) -> None:
        sk = _sketch()
        _closed_polygon(sk, [(0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 10.0)])
        with pytest.raises(SketchProfileError, match="面積接近 0"):
            find_profiles(sk)

    def test_swimmer_self_cross_errs(self) -> None:
        sk = _sketch()
        _closed_polygon(sk, [(0.0, 0.0), (0.0, 10.0), (-5.0, 1.0), (10.0, 0.0)])
        with pytest.raises(SketchProfileError, match="實體 ln3 與 ln1（距離 0\\.000e\\+00）"):
            find_profiles(sk)


# ---------------------------------------------------------------------------
# P79／12a：確定性與嵌套
# ---------------------------------------------------------------------------

def _build_random_sketch(rng: random.Random) -> Sketch:
    sk = _sketch()
    items = [
        ("rect1", (0.0, 0.0, 40.0, 30.0)),
        ("c1", (20.0, 15.0, 8.0)),
        ("rect2", (15.0, 12.0, 25.0, 18.0)),
        ("c2", (20.0, 15.0, 1.0)),
    ]
    rng.shuffle(items)
    for _, spec in items:
        if len(spec) == 3:
            sk.add_circle_xy(spec[0], spec[1], spec[2])
        else:  # len 4
            sk.add_rectangle(spec[0], spec[1], spec[2], spec[3])
    return sk


def _fingerprint(ps) -> tuple:
    profile_fp = tuple(
        sorted(
            (
                round(pr.outer.area, 9),
                tuple(sorted(round(h.area, 9) for h in pr.holes)),
            )
            for pr in ps.profiles
        )
    )
    return (
        len(ps.profiles),
        tuple(sorted(round(pr.area, 9) for pr in ps.profiles)),
        tuple(sorted(sum(1 for _ in pr.holes) for pr in ps.profiles)),
        tuple(sorted(round(h.area, 9) for pr in ps.profiles for h in pr.holes)),
        profile_fp,
    )


class TestP79Determinism:
    def test_insertion_order_independent(self) -> None:
        rng = random.Random(5)
        fps = {_fingerprint(find_profiles(_build_random_sketch(rng))) for _ in range(20)}
        assert len(fps) == 1
        (fp,) = fps
        assert fp[0] == 2
        assert fp[2] == (1, 1)
        # 洞為 c2 (r=1) 在 rect2、洞為 c1 (r=8) 在 rect1（嵌套於 rect1）
        areas = fp[1]
        assert pytest.approx(60.0 - 3.141592653589793, abs=1e-6) in areas
        assert pytest.approx(1200.0 - 201.06192982974675, abs=1e-6) in areas

    def test_repeat_call_same_loop_start(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 10.0, 10.0)
        sk.add_circle_xy(5.0, 5.0, 1.0)
        ps1 = find_profiles(sk)
        ps2 = find_profiles(sk)
        assert ps1.profiles[0].outer.segments[0].entity_id == ps2.profiles[0].outer.segments[0].entity_id
        assert ps1.profiles[0].area == pytest.approx(96.8584073464102, rel=1e-12)

    def test_two_disc_fingerprinted(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 10.0, 12.0)
        sk.add_circle_xy(5.0, 5.0, 1.0)
        p = find_profiles(sk).profiles[0]
        assert p.outer.segments[0].entity_id == "ln1"


class Test12aNesting:
    def test_nesting_reversed_construction(self) -> None:
        # 反序建立（先小後大）時外環不可取「最後一個容器」
        for order in ("forward", "reversed"):
            sk = _sketch()
            if order == "forward":
                sk.add_rectangle(0.0, 0.0, 40.0, 30.0)
                sk.add_circle_xy(20.0, 15.0, 8.0)
                sk.add_rectangle(15.0, 12.0, 25.0, 18.0)
                sk.add_circle_xy(20.0, 15.0, 1.0)
            else:
                sk.add_circle_xy(20.0, 15.0, 1.0)
                sk.add_rectangle(15.0, 12.0, 25.0, 18.0)
                sk.add_circle_xy(20.0, 15.0, 8.0)
                sk.add_rectangle(0.0, 0.0, 40.0, 30.0)
            ps = find_profiles(sk)
            assert len(ps.profiles) == 2
            by_area = sorted(ps.profiles, key=lambda pr: pr.outer.area)
            assert by_area[0].outer.area == pytest.approx(60.0, rel=1e-9)
            assert by_area[1].outer.area == pytest.approx(1200.0, rel=1e-9)
            assert len(by_area[0].holes) == 1 and len(by_area[1].holes) == 1
            assert by_area[0].holes[0].area == pytest.approx(3.141592653589793, rel=1e-9)
            assert by_area[1].holes[0].area == pytest.approx(201.06192982974675, rel=1e-9)


# ---------------------------------------------------------------------------
# 12b：翻轉（法向量對齊平面）
# ---------------------------------------------------------------------------

class Test12bFlip:
    @pytest.mark.parametrize(
        "plane",
        [
            SketchPlane.named("top"),
            SketchPlane.named("front"),
            SketchPlane.named("right"),
            SketchPlane(origin=(1.0, 2.0, 3.0), x_dir=(1.0, 0.0, 1.0), y_dir=(-1.0, 0.0, 1.0)),
        ],
    )
    def test_flip_makes_normal_align(self, monkeypatch: pytest.MonkeyPatch, plane: SketchPlane) -> None:
        import cadquery as cq

        s = Sketch(plane)
        s.add_rectangle(0.0, 0.0, 10.0, 6.0)
        profile = find_profiles(s).profiles[0]
        raw = cq.Face.makeFromWires(
            cq.Wire.assembleEdges([P._edge_for(s, eid) for eid in profile.outer.entity_ids]), []
        )
        assert raw.isValid()
        pn = s.plane.normal
        raw_n = raw.normalAt()
        raw_dot = raw_n.x * pn[0] + raw_n.y * pn[1] + raw_n.z * pn[2]
        # 防呆：各平面自然 raw face 與平面法向同向（dot>0，自訂平面為 1.0）
        assert raw_dot > 0.0, "sanity: raw face should initially align with plane normal"

        monkeypatch.setattr(
            cq.Face,
            "makeFromWires",
            staticmethod(lambda outer, holes=[]: cq.Face(raw.wrapped.Reversed())),
        )
        face = profile_to_face(profile, s)
        n = face.normalAt()
        assert n.x * pn[0] + n.y * pn[1] + n.z * pn[2] == pytest.approx(1.0, abs=1e-9)
        assert face.Area() == pytest.approx(60.0, rel=1e-9)
