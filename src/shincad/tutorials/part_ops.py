"""More demo operations for part lessons (no Qt): sketch drawing with shared points, relations, sketch edits, sketches on
reference planes, and the forms the extra command buttons open.

The sketch operations run against a *sketch workspace* (``shincad.gui.sketch.workspace.SketchWorkspace``: pure Python, the
same object the real sketch editor edits), so the headless host and the window do exactly the same thing. A host gives the
mixin ``_demo_edit()`` (a context manager yielding the workspace), ``_demo_convert_pairs()`` and ``_demo_begin_on_plane()``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from shincad.sketch.errors import SketchError
from shincad.tutorials import sketch_ops
from shincad.tutorials.host import DemoError

__all__ = ["HeadlessPartOps", "PART_ACTION_FORMS", "PART_OPS", "PartDemoOps"]

#: ``(name, doc, params, one_of)`` of the operations below (``ui_ops`` turns them into ``UiOp`` entries).
PART_OPS: list[tuple[str, str, dict[str, str], tuple[tuple[str, ...], ...]]] = [
    (
        "sketch_draw",
        "在開啟的草圖畫圖元，端點會和已存在的點共用（連成一串）。entity: polyline {points, closed?}（連續直線）、"
        "line {p1,p2,construction?}、centerline {p1,p2}（中心線＝建構線）、arc_3pt {start,mid,end}（三點圓弧）、"
        "circle {center,radius,construction?}。",
        {"entity": "圖元種類", "points?": "[[x,y],...]", "closed?": "true＝首尾相連", "p1?": "[x,y]", "p2?": "[x,y]",
         "start?": "[x,y]", "mid?": "[x,y]", "end?": "[x,y]", "center?": "[x,y]", "radius?": "mm", "construction?": "true＝建構線"},
        (),
    ),
    (
        "sketch_relation",
        "加入（或 remove=true 刪除）限制條件。type: horizontal、vertical、coincident、equal、tangent、parallel、perpendicular、"
        "point_on、midpoint、collinear、concentric…；entities 是圖元代號：origin、line:0（第幾條非建構線）、cline:0（建構線）、"
        "circle:0、arc:0、point:0，加 .p1 .p2 .center 取端點（例 line:0.p1）。remove=true 且 entities 為空＝刪除最後一個這種限制條件。",
        {"type": "限制條件種類", "entities": "圖元代號清單", "remove?": "true＝刪除"},
        (),
    ),
    (
        "sketch_edit",
        "編輯草圖。action: trim {entity, at}（修剪圖元：在座標 at 點到的那一段）、extend {entity, at}（延伸）、"
        "fillet {corner, radius}（草圖圓角：corner 是角點座標）、offset {entities, distance, side, chain?}（偏移圖元；side 是偏向的一側座標；chain 預設 true＝整條連續的鏈一起偏移）、"
        "construction {entities, flag?}（切換建構線）、convert_face {}（轉換圖元：草圖所在面的邊線）。",
        {"action": "動作", "entity?": "圖元代號", "entities?": "圖元代號清單", "at?": "[x,y]", "corner?": "[x,y]",
         "radius?": "mm", "distance?": "mm", "side?": "[x,y]", "flag?": "true/false", "chain?": "true＝偏移整條連續的鏈（預設）"},
        (),
    ),
    (
        "view", "改變視角讓結果看得到（不影響模型）：fit＝縮放到適合大小、iso＝等角視、front／top／right＝標準視角。",
        {"name": "fit | iso | front | top | right"}, (),
    ),
    (
        "sketch_begin_on",
        "在參考基準面上開始草圖（等於在特徵管理員選取基準面後按「草圖」）。feature 是基準面特徵 id（可用 ${ref_plane_1}）。",
        {"feature": "基準面特徵 id"},
        (),
    ),
]

VIEW_NAMES = ("fit", "iso", "front", "top", "right")

#: What the extra command buttons open (headless host): action id -> (feature type, initial form values), as in the window.
PART_ACTION_FORMS: dict[str, tuple[str, dict[str, Any]]] = {
    "sweep_boss": ("sweep", {"mode": "add"}),
    "sweep_cut": ("sweep", {"mode": "cut"}),
    "loft_boss": ("loft", {"mode": "add"}),
    "loft_cut": ("loft", {"mode": "cut"}),
    "rib": ("rib", {"thickness": 3}),
    "hole": ("hole", {"hole_type": "simple", "size": "M6", "diameter": 6.6, "end": "blind", "depth": 10}),
    "linear_pattern": ("linear_pattern", {"spacing": 20, "count": 3}),
    "circular_pattern": ("circular_pattern", {"count": 6, "angle": 360}),
    "mirror": ("mirror", {}),
    "ref_plane": ("ref_plane", {"offset": 10}),
    "threads.cosmetic": ("cosmetic_thread", {"end": "blind", "length": 10}),
}


def _where(ws, xy):  # type: ignore[no-untyped-def]
    """A drawing position: the origin or an existing point when ``xy`` is exactly there (so lines chain), else free."""
    from shincad.gui.sketch.geometry2d import Snap

    x, y = float(xy[0]), float(xy[1])
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return Snap("origin", (0.0, 0.0))
    for point in ws.sketch.points:
        if abs(point.x - x) < 1e-6 and abs(point.y - y) < 1e-6:
            return Snap("point", (point.x, point.y), point_id=point.id)
    return (x, y)


def _ids(ws, tokens: Any) -> list[str]:  # type: ignore[no-untyped-def]
    if not isinstance(tokens, (list, tuple)):
        raise DemoError("entities 要是圖元代號清單，例如 [\"line:0\", \"line:1\"]")
    return [sketch_ops.resolve_token(ws.sketch, str(token)) for token in tokens]


class PartDemoOps:
    """The ``op_*`` methods; a host mixes this in and provides the three ``_demo_*`` hooks."""

    # -- hooks -------------------------------------------------------------------------------------------------

    def _demo_edit(self):  # type: ignore[no-untyped-def]
        """Context manager: yields the open sketch's workspace and publishes the result afterwards."""
        raise NotImplementedError

    def _demo_convert_pairs(self, ws):  # type: ignore[no-untyped-def]
        """``(curve, source)`` pairs of the edges of the face the open sketch lies on."""
        raise NotImplementedError

    def _demo_begin_on_plane(self, feature_id: str) -> None:
        raise NotImplementedError

    # -- operations --------------------------------------------------------------------------------------------

    def op_sketch_draw(self, entity: str, **p: Any) -> None:
        construction = bool(p.get("construction", False))
        with self._demo_edit() as ws:
            if entity == "polyline":
                points = p.get("points") or []
                if len(points) < 2:
                    raise DemoError("polyline 至少要兩個點")
                count = len(points) if p.get("closed") else len(points) - 1
                for index in range(count):
                    ws.add_line(_where(ws, points[index]), _where(ws, points[(index + 1) % len(points)]), construction)
            elif entity in ("line", "centerline"):
                ws.add_line(_where(ws, p["p1"]), _where(ws, p["p2"]), construction or entity == "centerline")
            elif entity == "arc_3pt":
                ws.add_arc_three_points(_where(ws, p["start"]), _where(ws, p["end"]), (float(p["mid"][0]), float(p["mid"][1])))
            elif entity == "circle":
                ws.add_circle(_where(ws, p["center"]), float(p["radius"]))
                if construction:
                    ws.sketch.set_construction(ws.sketch.circles[-1].id, True)
            else:
                raise DemoError(f"不認得的草圖圖元 {entity!r}（polyline、line、centerline、arc_3pt、circle）")

    def op_sketch_relation(self, type: str, entities: list, remove: bool = False) -> None:  # noqa: A002
        with self._demo_edit() as ws:
            refs = tuple(_ids(ws, entities))
            if not remove:
                ws.add_constraint(type, refs)
                return
            matches = [c for c in ws.sketch.constraints if c.type == type and (not refs or set(c.refs) == set(refs))]
            if not matches:
                raise DemoError(f"草圖裡沒有要刪除的「{type}」限制條件")
            with ws.transaction():
                ws.sketch.remove_constraint(matches[-1].id)

    def op_sketch_edit(self, action: str, **p: Any) -> None:
        with self._demo_edit() as ws:
            if action in ("trim", "extend"):
                target = sketch_ops.resolve_token(ws.sketch, p["entity"])
                at = (float(p["at"][0]), float(p["at"][1]))
                (ws.trim if action == "trim" else ws.extend)(target, at)
            elif action == "fillet":
                snap = _where(ws, p["corner"])
                point_id = getattr(snap, "point_id", None)
                if point_id is None:
                    raise DemoError(f"座標 {p['corner']} 沒有角點可以做草圖圓角")
                ws.fillet(point_id, float(p["radius"]))
            elif action == "offset":
                side = (float(p["side"][0]), float(p["side"][1]))
                ids = _ids(ws, p["entities"])
                if p.get("chain", True):  # the tool's 「選擇鏈」 option: the whole connected chain follows one picked entity
                    from shincad.sketch import ops

                    ids = list(dict.fromkeys(member for entity_id in ids for member in ops.expand_chain(ws.sketch, entity_id)))
                ws.offset(ids, float(p["distance"]), side)
            elif action == "construction":
                ws.selection = _ids(ws, p["entities"])
                ws.set_construction(bool(p.get("flag", True)))
                ws.selection = []
            elif action == "convert_face":
                pairs = self._demo_convert_pairs(ws)
                if not pairs:
                    raise DemoError("這張草圖不是畫在模型的面上，沒有邊線可以轉換")
                ws.convert_linked(pairs)
            else:
                raise DemoError(f"不認得的草圖編輯動作 {action!r}（trim、extend、fillet、offset、construction、convert_face）")

    def op_sketch_begin_on(self, feature: str) -> None:
        self._demo_begin_on_plane(feature)

    def op_view(self, name: str) -> None:
        if name not in VIEW_NAMES:
            raise DemoError(f"不認得的視角 {name!r}（{'、'.join(VIEW_NAMES)}）")
        self._demo_view(name)

    def _demo_view(self, name: str) -> None:
        """The headless host has no camera: nothing to do."""


class HeadlessPartOps(PartDemoOps):
    """Hooks for ``HeadlessHost`` (it keeps the open sketch in ``self._sketch``)."""

    @contextmanager
    def _demo_edit(self) -> Iterator[Any]:
        from shincad.gui.sketch.workspace import SketchWorkspace

        ws = SketchWorkspace(self._open_sketch())  # type: ignore[attr-defined]
        try:
            yield ws
        except SketchError as exc:
            raise DemoError(f"草圖操作失敗：{exc}") from exc
        finally:
            self._sketch = ws.sketch  # type: ignore[attr-defined]
            self._tool = "select"  # type: ignore[attr-defined]

    def _demo_convert_pairs(self, ws):  # type: ignore[no-untyped-def]
        from shincad.kernel import projection, references as refs
        from shincad.sketch import external

        face_ref = self._sketch_face_ref  # type: ignore[attr-defined]
        part = self._document.parts[0]  # type: ignore[attr-defined]
        if not face_ref or face_ref.get("kind") != "face" or part.shape is None:
            return []
        index = refs.resolve_face_reference(part.shape, face_ref["selector"])
        plane = ws.sketch.plane
        pairs: list = []
        for edge in projection.project_shape_edges(part.shape, plane):
            if index in edge.faces:
                pairs += external.convert_sources_for_edge(part.shape, plane, edge.index, edge.curves)
        return pairs

    def _demo_begin_on_plane(self, feature_id: str) -> None:
        from shincad.kernel import references as refs
        from shincad.sketch.model import Sketch
        from shincad.sketch.plane import SketchPlane

        if self._sketch is not None:  # type: ignore[attr-defined]
            raise DemoError("已經有草圖正在編輯")
        part = self._document.parts[0]  # type: ignore[attr-defined]
        data = part.resolved.get(feature_id)
        if data is None or data.get("kind") != "plane":
            raise DemoError(f"{feature_id} 不是可用的基準面（建構失敗或被抑制）")
        frame = refs.PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))
        self._sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir))  # type: ignore[attr-defined]
        self._sketch_face_ref = {"kind": "plane_feature", "feature": feature_id}  # type: ignore[attr-defined]
        self._tool = "select"  # type: ignore[attr-defined]
        self._selection = []  # type: ignore[attr-defined]
