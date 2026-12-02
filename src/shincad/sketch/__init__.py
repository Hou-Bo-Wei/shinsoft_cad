"""公開介面匯出（Public API exports）。"""

from .errors import SketchError, SketchProfileError
from .model import (
    CONSTRAINT_SPECS,
    Arc,
    Circle,
    Constraint,
    Line,
    Point,
    RectangleIds,
    Sketch,
    Text,
)
from .plane import SketchPlane
from .solver import SketchSolverError, SolveResult, solve_sketch
from .profiles import (
    Loop,
    LoopSegment,
    Profile,
    ProfileSet,
    find_profiles,
    profile_to_face,
    sketch_to_faces,
    sketch_to_wire,
)
from .features import register_sketch_features

register_sketch_features()

__all__ = [
    "CONSTRAINT_SPECS",
    "Arc",
    "Circle",
    "Constraint",
    "Line",
    "Loop",
    "LoopSegment",
    "Point",
    "Profile",
    "ProfileSet",
    "RectangleIds",
    "Sketch",
    "SketchError",
    "SketchPlane",
    "SketchProfileError",
    "SketchSolverError",
    "SolveResult",
    "Text",
    "find_profiles",
    "profile_to_face",
    "sketch_to_faces",
    "sketch_to_wire",
    "solve_sketch",
    "register_sketch_features",
]
