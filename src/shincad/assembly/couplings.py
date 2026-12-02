"""Advanced and mechanical mates: 寬度, 對稱, 齒輪, 齒條與小齒輪, 螺旋 and 路徑.

They plug into the rigid-body solver as extra residual types (``solver.residual`` hands them over here).

* ``width`` / ``symmetric`` / ``path`` are plain geometric relations of up to four entities.
* ``gear`` / ``rack_pinion`` / ``screw`` couple a rotation to another rotation or to a translation. A pose
  only knows an angle modulo a turn, so each coupled constraint keeps a :class:`Coupling` with the *unwrapped*
  angles of the last solved state (``anchors``); every residual evaluation unwraps the measured angle to the
  value nearest its anchor, and :func:`solver.commit_couplings` moves the anchors after each converged solve.
  That keeps a motor that turns the first gear through several revolutions continuous, whatever the ratio.

Angles are measured about *fixed world axes* stored with the mate (``axes``, captured when it was made), so a
gear that is later placed upside down still reads its own rotation consistently.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

import numpy as np

from shincad.assembly.solver import Constraint, Entity, _pose_of, _world

__all__ = ["Coupling", "TYPE_LABELS_HELP", "build_coupling", "chain_curve", "default_ratio", "residual"]

TYPE_LABELS_HELP = {
    "gear": "齒輪：兩個圓柱面／圓形邊，比率＝第二個轉幾圈／第一個轉一圈",
    "rack_pinion": "齒條與小齒輪：第一個是小齒輪（圓柱面／圓形邊），第二個是齒條的直線邊或軸；值＝每轉一圈齒條移動的 mm",
    "screw": "螺旋：第一個是旋轉的螺桿軸，第二個是沿軸移動的螺帽軸；值＝螺距 mm／圈",
}
_TWO_PI = 2.0 * math.pi
_MAX_WINDINGS = 24


def _perp(direction: np.ndarray) -> np.ndarray:
    helper = np.array([1.0, 0.0, 0.0]) if abs(direction[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    perp = np.cross(direction, helper)
    return perp / float(np.linalg.norm(perp))


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / max(float(np.linalg.norm(vector)), 1e-15)


def _angle(pose: np.ndarray, axis_local: np.ndarray, axis_world: np.ndarray) -> float:
    """Rotation (rad, wrapped) of a body about the fixed world axis ``axis_world``; 0 = its identity orientation."""
    v = pose[:3, :3] @ _perp(axis_local)
    e1 = _perp(axis_world)
    e2 = np.cross(axis_world, e1)
    return math.atan2(float(e2 @ v), float(e1 @ v))


def _unwrap(angle: float, anchor: float) -> float:
    return angle + _TWO_PI * round((anchor - angle) / _TWO_PI)


def _travel(pose: np.ndarray, entity: Entity, direction_world: np.ndarray) -> float:
    """Position (mm) of the entity's reference point along the fixed world direction."""
    return float(direction_world @ (pose[:3, :3] @ entity.point + pose[:3, 3]))


def _eye(pose: np.ndarray | None) -> np.ndarray:
    return np.eye(4) if pose is None else pose


@dataclass
class Coupling:
    """State of one gear / rack / screw mate (see the module docstring)."""

    kind: str
    #: World axes captured at creation: [rotation axis of the first body, rotation axis (gear) or travel direction (others)].
    axes: list[np.ndarray]
    #: Orientation of the coupling at creation (+1 / -1), without ``flip``.
    sign: float
    #: Constant of the relation, see :meth:`k`.
    phase: float
    magnitude: float
    flip: bool = False
    anchors: list[float] = field(default_factory=list)

    @property
    def k(self) -> float:
        """Signed coefficient: gear ``θb = k·θa + phase``; rack and screw ``travel = k·θa + phase`` (mm/rad)."""
        direction = -self.sign if self.flip else self.sign
        scale = self.magnitude if self.kind == "gear" else self.magnitude / _TWO_PI
        return direction * scale

    def data(self) -> dict[str, Any]:
        return {"axes": [[float(v) for v in a] for a in self.axes], "sign": self.sign, "phase": self.phase}

    # -- state ---------------------------------------------------------------------------------

    def raw(self, c: Constraint, poses: Any) -> tuple[float, float | None]:
        """Wrapped angle of the rotating first body and, for a gear, of the second (``None`` otherwise)."""
        assert c.ea is not None and c.eb is not None and c.ea.direction is not None
        ta = _angle(_eye(_pose_of(poses, c.a)), c.ea.direction, self.axes[0])
        if self.kind != "gear":
            return ta, None
        assert c.eb.direction is not None
        return ta, _angle(_eye(_pose_of(poses, c.b)), c.eb.direction, self.axes[1])

    def begin(self, c: Constraint, poses: Any) -> None:
        """Pick the winding of the stored relation that matches the poses we start from."""
        ta, tb = self.raw(c, poses)
        k = self.k
        if self.kind == "gear":
            assert tb is not None
            best_n, best = 0, None
            windings = range(-_MAX_WINDINGS, _MAX_WINDINGS + 1) if abs(k - round(k)) > 1e-9 else (0,)
            for n in windings:
                miss = (tb - k * (ta + _TWO_PI * n) - self.phase + math.pi) % _TWO_PI - math.pi
                if best is None or abs(miss) < abs(best) - 1e-12 or (abs(abs(miss) - abs(best)) <= 1e-12 and abs(n) < abs(best_n)):
                    best_n, best = n, miss
            anchor_a = ta + _TWO_PI * best_n
            want_b = k * anchor_a + self.phase
            self.anchors = [anchor_a, tb + _TWO_PI * round((want_b - tb) / _TWO_PI)]
            return
        travel = _travel(_eye(_pose_of(poses, c.b)), c.eb, self.axes[1])  # type: ignore[arg-type]
        n = round((((travel - self.phase) / k) - ta) / _TWO_PI) if abs(k) > 1e-12 else 0
        self.anchors = [ta + _TWO_PI * n]

    def commit(self, c: Constraint, poses: Any) -> None:
        """Move the anchors to the (unwrapped) state of ``poses``."""
        if not self.anchors:
            self.begin(c, poses)
            return
        ta, tb = self.raw(c, poses)
        self.anchors[0] = _unwrap(ta, self.anchors[0])
        if tb is not None and len(self.anchors) > 1:
            self.anchors[1] = _unwrap(tb, self.anchors[1])

    def residual(self, c: Constraint, poses: Any) -> np.ndarray:
        ta, tb = self.raw(c, poses)
        ta = _unwrap(ta, self.anchors[0])
        if self.kind == "gear":
            assert tb is not None
            return np.array([_unwrap(tb, self.anchors[1]) - self.k * ta - self.phase])
        assert c.eb is not None
        travel = _travel(_eye(_pose_of(poses, c.b)), c.eb, self.axes[1])
        return np.array([travel - self.phase - self.k * ta])


def _world_axis(pose: np.ndarray | None, entity: Entity) -> np.ndarray:
    assert entity.direction is not None
    return _unit(_eye(pose)[:3, :3] @ entity.direction)


def build_coupling(
    kind: str, ea: Entity, eb: Entity, pose_a: np.ndarray | None, pose_b: np.ndarray | None, *,
    value: float, flip: bool, data: dict[str, Any] | None,
) -> Coupling:
    """The coupling of a gear / rack / screw mate: from the stored ``data`` or, for a new mate, the current poses."""
    if kind not in ("gear", "rack_pinion", "screw"):
        raise ValueError(f"未知的耦合結合 {kind!r}")
    magnitude = abs(float(value))
    if data and "axes" in data:
        axes = [np.array(a, dtype=float) for a in data["axes"]]
        coupling = Coupling(kind, axes, float(data.get("sign", 1.0)), float(data.get("phase", 0.0)), magnitude, flip)
        return coupling
    wa, wb = _world_axis(pose_a, ea), _world_axis(pose_b, eb)
    if kind == "gear":
        sign = -1.0 if float(wa @ wb) >= 0.0 else 1.0
    elif kind == "screw":
        sign = 1.0 if float(wa @ wb) >= 0.0 else -1.0
    else:
        pa, pb = _eye(pose_a), _eye(pose_b)
        center = pa[:3, :3] @ ea.point + pa[:3, 3]
        on_rack = pb[:3, :3] @ eb.point + pb[:3, 3]
        reach = on_rack - center
        reach = reach - (reach @ wa) * wa
        reach = reach - (reach @ wb) * wb
        if float(np.linalg.norm(reach)) < 1e-9:
            sign = 1.0
        else:
            sign = 1.0 if float(np.cross(wa, reach) @ wb) >= 0.0 else -1.0
    coupling = Coupling(kind, [wa, wb], sign, 0.0, magnitude, flip)
    # phase: the relation holds exactly at the poses the mate is made in
    ta = _angle(_eye(pose_a), ea.direction, wa)  # type: ignore[arg-type]
    if kind == "gear":
        tb = _angle(_eye(pose_b), eb.direction, wb)  # type: ignore[arg-type]
        coupling.phase = tb - coupling.k * ta
    else:
        coupling.phase = _travel(_eye(pose_b), eb, wb) - coupling.k * ta
    return coupling


# ---------------------------------------------------------------------------
# residuals


def _closest_on_path(point: np.ndarray, path: np.ndarray) -> np.ndarray:
    start, end = path[:-1], path[1:]
    seg = end - start
    length2 = np.maximum(np.einsum("ij,ij->i", seg, seg), 1e-18)
    t = np.clip(np.einsum("ij,ij->i", point - start, seg) / length2, 0.0, 1.0)
    nearest = start + seg * t[:, None]
    index = int(np.argmin(np.einsum("ij,ij->i", nearest - point, nearest - point)))
    return nearest[index]


def _mirror(plane_point: np.ndarray, normal: np.ndarray) -> tuple[Any, Any]:
    def point(x: np.ndarray) -> np.ndarray:
        return x - 2.0 * normal * float(normal @ (x - plane_point))

    def direction(d: np.ndarray) -> np.ndarray:
        return d - 2.0 * normal * float(normal @ d)

    return point, direction


def residual(c: Constraint, poses: Any) -> np.ndarray:
    """Residual of an extended mate (zero when it holds)."""
    t = c.type
    if t in ("gear", "rack_pinion", "screw"):
        assert isinstance(c.coupling, Coupling)
        return c.coupling.residual(c, poses)
    assert c.ea is not None and c.eb is not None
    pa, pb = _pose_of(poses, c.a), _pose_of(poses, c.b)
    p1, d1 = _world(c.ea, pa)
    if t == "path":
        # the first entity is a point, the second the curve (an edge chain) of another body
        assert c.eb.path is not None
        rot, shift = (np.eye(3), np.zeros(3)) if pb is None else (pb[:3, :3], pb[:3, 3])
        world = c.eb.path @ rot.T + shift
        return p1 - _closest_on_path(p1, world)
    p2, d2 = _world(c.eb, pb)
    if t == "width":
        # w1, w2: the two faces of the slot (c.ea, c.eb); the tab faces are c.others
        (b3, e3), (b4, e4) = c.others
        p3, d3 = _world(e3, _pose_of(poses, b3))
        p4, d4 = _world(e4, _pose_of(poses, b4))
        assert d1 is not None and d2 is not None and d3 is not None and d4 is not None
        slot = 0.5 * (float(d1 @ p1) + float(d1 @ p2))
        tab = 0.5 * (float(d1 @ p3) + float(d1 @ p4))
        return np.concatenate([np.cross(d1, d2), np.cross(d1, d3), np.cross(d1, d4), [slot - tab]])
    if t == "symmetric":
        (bp, plane), = c.others
        pp, normal = _world(plane, _pose_of(poses, bp))
        assert normal is not None
        mirror_point, mirror_dir = _mirror(pp, normal)
        mp = mirror_point(p1)
        kinds = c.ea.kind
        if kinds == "point":
            return mp - p2
        assert d1 is not None and d2 is not None
        md = mirror_dir(d1)
        if kinds == "plane":
            sign = 1.0 if c.aligned else -1.0
            return np.concatenate([d2 - sign * md, [d2 @ (mp - p2)]])
        return np.concatenate([np.cross(d2, md), np.cross(d2, mp - p2)])
    raise ValueError(f"未知的結合類型 {t!r}")


# ---------------------------------------------------------------------------
# edge chains (路徑)


def chain_curve(polylines: list[np.ndarray]) -> np.ndarray:
    """Join the sampled edges into one polyline: greedy end-to-end chaining, reversing edges where needed."""
    pieces = [np.asarray(p, dtype=float) for p in polylines if len(p) >= 2]
    if not pieces:
        raise ValueError("沒有可用的邊")
    chain = pieces.pop(0)
    while pieces:
        best = None
        for i, piece in enumerate(pieces):
            for flip_chain in (False, True):
                for flip_piece in (False, True):
                    end = chain[0] if flip_chain else chain[-1]
                    begin = piece[-1] if flip_piece else piece[0]
                    gap = float(np.linalg.norm(end - begin))
                    if best is None or gap < best[0]:
                        best = (gap, i, flip_chain, flip_piece)
        assert best is not None
        _, i, flip_chain, flip_piece = best
        piece = pieces.pop(i)
        left = chain[::-1] if flip_chain else chain
        right = piece[::-1] if flip_piece else piece
        chain = np.vstack([left, right[1:]])
    return chain


def default_ratio(ea: Entity, eb: Entity) -> float | None:
    """Gear ratio from the two radii (teeth are proportional to them), ``None`` when a radius is unknown."""
    if ea.radius and eb.radius:
        return float(Fraction(ea.radius / eb.radius).limit_denominator(1000))
    return None

