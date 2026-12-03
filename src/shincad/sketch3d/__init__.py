"""3D sketch (3D 草圖): points, lines, 3-point arcs and splines in model space with relations."""

from shincad.sketch3d.model import (
    CONSTRAINT3_SPECS,
    Arc3,
    Constraint3,
    Curve3,
    Line3,
    Point3,
    Sketch3D,
    Sketch3DError,
    Spline3,
)
from shincad.sketch3d.solver import Solve3Result, solve_sketch3d
from shincad.sketch3d.features import register_sketch3d_features
from shincad.sketch3d.member_features import register_member_features

register_sketch3d_features()
register_member_features()

__all__ = [
    "CONSTRAINT3_SPECS",
    "Arc3",
    "Constraint3",
    "Curve3",
    "Line3",
    "Point3",
    "Sketch3D",
    "Sketch3DError",
    "Solve3Result",
    "Spline3",
    "register_sketch3d_features",
    "solve_sketch3d",
]
