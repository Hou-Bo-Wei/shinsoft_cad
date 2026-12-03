"""幾何檢查: invalid faces and edges, tiny edges and open shells (``BRepCheck_Analyzer`` and free-edge search)."""

from __future__ import annotations

from dataclasses import dataclass, field

import cadquery
from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape

from shincad.kernel.errors import KernelError

#: Issue kinds with their zh-TW names.
ISSUE_KINDS: dict[str, str] = {
    "invalid_shape": "無效的實體",
    "invalid_face": "無效的面",
    "invalid_edge": "無效的邊",
    "tiny_edge": "過短的邊",
    "free_edge": "開放邊（未封閉的殼）",
}
#: Edges shorter than this (mm) are reported as tiny.
DEFAULT_TINY_EDGE = 0.01


@dataclass(frozen=True)
class CheckIssue:
    """One finding: ``element`` is ``face`` / ``edge`` / ``shape`` and ``index`` its place in ``shape.Faces()`` / ``Edges()``."""

    kind: str
    element: str
    index: int
    message: str


@dataclass(frozen=True)
class CheckResult:
    valid: bool
    issues: list[CheckIssue] = field(default_factory=list)
    faces: int = 0
    edges: int = 0

    def of_kind(self, kind: str) -> list[CheckIssue]:
        return [i for i in self.issues if i.kind == kind]

    def counts(self) -> dict[str, int]:
        return {kind: len(self.of_kind(kind)) for kind in ISSUE_KINDS}

    def summary(self) -> str:
        if not self.issues:
            return f"幾何檢查通過（{self.faces} 個面、{self.edges} 條邊，沒有發現問題）"
        parts = [f"{ISSUE_KINDS[k]} {n}" for k, n in self.counts().items() if n]
        return "發現 " + "，".join(parts)


def _status_names(analyzer: BRepCheck_Analyzer, sub: cadquery.Shape) -> str:
    """Names of the failed checks of one sub-shape (``BRepCheck_Status`` values), empty when not available."""
    try:
        result = analyzer.Result(sub.wrapped)
        if result is None:
            return ""
        names = []
        for status in result.Status():
            text = str(status).rsplit(".", 1)[-1].replace("BRepCheck_", "")
            if text != "NoError":
                names.append(text)
        return "、".join(dict.fromkeys(names))
    except Exception:  # noqa: BLE001  (the detail is a courtesy: the validity flag is what matters)
        return ""


def _free_edge_indices(shape: cadquery.Shape, edges: list[cadquery.Edge]) -> list[int]:
    """Indices (in ``edges``) of the edges bounding only one face of a solid's shell."""
    solids = shape.Solids()
    if not solids:
        return []  # surface bodies (曲面) are open on purpose
    free = TopTools_IndexedMapOfShape()
    for solid in solids:
        bounds = ShapeAnalysis_FreeBounds(solid.wrapped, 1e-6, False, False)
        for compound in (bounds.GetClosedWires(), bounds.GetOpenWires()):
            TopExp.MapShapes_s(compound, TopAbs_EDGE, free)
    return [i for i, edge in enumerate(edges) if free.Contains(edge.wrapped)]


def check_geometry(shape: cadquery.Shape, tiny_edge: float = DEFAULT_TINY_EDGE) -> CheckResult:
    """幾何檢查 of ``shape``: every invalid face and edge, tiny edges (shorter than ``tiny_edge`` mm) and free edges."""
    if shape is None:
        raise KernelError("沒有可檢查的實體")
    faces = shape.Faces()
    edges = shape.Edges()
    analyzer = BRepCheck_Analyzer(shape.wrapped)
    issues: list[CheckIssue] = []
    bad_faces = 0
    for index, face in enumerate(faces):
        if not analyzer.IsValid(face.wrapped):
            bad_faces += 1
            detail = _status_names(analyzer, face)
            issues.append(CheckIssue("invalid_face", "face", index, f"面 {index + 1} 無效" + (f"（{detail}）" if detail else "")))
    bad_edges = 0
    for index, edge in enumerate(edges):
        if not analyzer.IsValid(edge.wrapped):
            bad_edges += 1
            detail = _status_names(analyzer, edge)
            issues.append(CheckIssue("invalid_edge", "edge", index, f"邊 {index + 1} 無效" + (f"（{detail}）" if detail else "")))
    for index, edge in enumerate(edges):
        if BRep_Tool.Degenerated_s(edge.wrapped):
            continue  # a pole of a sphere or cone is a zero-length edge by construction
        length = edge.Length()
        if length < tiny_edge:
            issues.append(CheckIssue("tiny_edge", "edge", index, f"邊 {index + 1} 長度只有 {length:.5f} mm"))
    for index in _free_edge_indices(shape, edges):
        issues.append(CheckIssue("free_edge", "edge", index, f"邊 {index + 1} 只屬於一個面（殼沒有封閉）"))
    if not analyzer.IsValid() and not bad_faces and not bad_edges:
        issues.append(CheckIssue("invalid_shape", "shape", -1, "實體整體無效（殼、實體或公差有問題）"))
    return CheckResult(valid=not issues, issues=issues, faces=len(faces), edges=len(edges))
