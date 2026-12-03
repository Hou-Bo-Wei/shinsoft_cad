"""Mouse tools of Wave W: auxiliary / aligned-section / broken-out / broken / crop views, symbols and tables."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt

from shincad.core.units import format_length, parse_length
from shincad.drawing import clip2d
from shincad.drawing.render import view_transform
from shincad.gui.drawing.tools import Tool
from shincad.gui.units_ui import units_of_controller

if TYPE_CHECKING:
    from shincad.gui.drawing.window import DrawingWindow

__all__ = ["TOOLS"]

_PARENT_KINDS = ("model", "projected", "section", "auxiliary")


class AuxiliaryViewTool(Tool):
    key = "auxiliary"
    title = "輔助視圖"
    hint = "先按一下視圖上的一條邊線作為參考邊，再往想放置的那一側移動並按一下；新視圖垂直於該邊線看過去。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.edge: tuple[tuple[float, float], tuple[float, float]] | None = None  # view coordinates

    def activate(self) -> None:
        super().activate()
        self.view, self.edge = None, None

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.edge is None:
            view = self.view_here(x, y)
            if view is None or view["kind"] in ("detail", "harness", "flat"):
                self.win.status("請在模型視角、投影視圖或剖面視圖上按一下參考邊")
                return
            pick = self.pick(view, x, y)
            if pick is None or pick.kind != "line":
                self.win.status("請按一下直線邊線作為參考邊")
                return
            self.view, self.edge = view, (tuple(pick.pts[0]), tuple(pick.pts[1]))  # type: ignore[assignment]
            self.win.status("往想放置輔助視圖的那一側移動，按一下放置")
            return
        assert self.view is not None
        p1, p2 = self.edge
        params = {"parent_id": self.view["id"], "p1": list(p1), "p2": list(p2), "position": [x, y]}
        if self.win.run("view_auxiliary_add", params).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        if self.view is None or self.edge is None:
            return
        geometry = self.win.geometry(self.view)
        if geometry is None:
            return
        to_paper, _scale = view_transform(self.win.drawing, self.view, geometry)
        a, b = to_paper(self.edge[0]), to_paper(self.edge[1])
        scene.add_preview_line(a, b, "#0b5fff")
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        d = (b[0] - a[0], b[1] - a[1])
        n = math.hypot(*d) or 1.0
        normal = (-d[1] / n, d[0] / n)
        side = ((x - mid[0]) * normal[0] + (y - mid[1]) * normal[1]) >= 0
        sign = 1.0 if side else -1.0
        scene.add_preview_line(mid, (mid[0] + normal[0] * sign * 14, mid[1] + normal[1] * sign * 14))
        scene.add_preview_dot((x, y))

    def cancel(self) -> bool:
        if self.edge is not None:
            self.view, self.edge = None, None
            self.win.scene.clear_preview()
            return True
        return False


class AlignedSectionTool(Tool):
    key = "aligned_section"
    title = "對齊剖面"
    hint = (
        "在視圖上依序按三點：剖面線起點、旋轉中心、斜切面的終點；再往箭頭要指的那一側按一下放置。"
        "斜切面會繞旋轉中心轉到與第一段切面同一平面。要多折幾段（3 點以上）時，第三點之後按住 Shift 繼續按點。"
    )

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.points: list[tuple[float, float]] = []  # sheet coordinates

    def activate(self) -> None:
        super().activate()
        self.view, self.points = None, []

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if not self.points:
            view = self.view_here(x, y)
            if view is None or view["kind"] in ("detail", "harness", "section", "flat"):
                self.win.status("請在模型視角、投影視圖或輔助視圖上按一下，作為剖面線的起點")
                return
            self.view, self.points = view, [(x, y)]
            return
        extend = bool(mods & Qt.KeyboardModifier.ShiftModifier) and len(self.points) >= 3
        if len(self.points) < 3 or extend:
            if math.dist((x, y), self.points[-1]) < 1.0:
                return
            self.points.append((x, y))
            if len(self.points) >= 3:
                self.win.status("往箭頭要指的那一側按一下放置剖面視圖（按住 Shift 再按＝再加一個轉折點）")
            return
        assert self.view is not None
        (ax, ay), (bx, by) = self.points[0], self.points[1]
        flip = (bx - ax) * (y - ay) - (by - ay) * (x - ax) < 0
        local = [list(self.local(self.view, px, py)) for px, py in self.points]
        params: dict[str, Any] = {"parent_id": self.view["id"], "flip": flip, "position": [x, y]}
        if len(local) == 3:
            params.update({"p1": local[0], "center": local[1], "p2": local[2]})
        else:
            params["path"] = local
        if self.win.run("view_aligned_section_add", params).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        for p, q in zip(self.points, self.points[1:]):
            scene.add_preview_line(p, q)
        if 1 <= len(self.points) < 3 or (len(self.points) >= 3 and mods & Qt.KeyboardModifier.ShiftModifier):
            scene.add_preview_line(self.points[-1], (x, y))
        elif len(self.points) >= 3:
            (ax, ay), (bx, by) = self.points[0], self.points[1]
            length = math.hypot(bx - ax, by - ay) or 1.0
            nx, ny = (-(by - ay) / length, (bx - ax) / length)
            if (bx - ax) * (y - ay) - (by - ay) * (x - ax) < 0:
                nx, ny = -nx, -ny
            for px, py in (self.points[0], self.points[-1]):
                scene.add_preview_line((px, py), (px + nx * 10, py + ny * 10))

    def cancel(self) -> bool:
        if self.points:
            self.view, self.points = None, []
            self.win.scene.clear_preview()
            return True
        return False


class ProfileTool(Tool):
    """Collect a closed profile in a view: a circle (centre, then a point on it) or, with Shift on the first click, a closed
    spline through the clicked points (double-click or Enter to close). Subclasses say what to do with it."""

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.mode = ""
        self.points: list[tuple[float, float]] = []  # sheet coordinates

    def activate(self) -> None:
        super().activate()
        self.reset()

    def reset(self) -> None:
        self.view, self.mode, self.points = None, "", []

    def finish(self, view: dict[str, Any], profile: dict[str, Any]) -> bool:  # pragma: no cover - overridden
        raise NotImplementedError

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.view is None:
            view = self.view_here(x, y)
            if view is None or view["kind"] in ("harness", "flat"):
                self.win.status("請在視圖上按一下")
                return
            self.view = view
            self.mode = "spline" if mods & Qt.KeyboardModifier.ShiftModifier else "circle"
            self.points = [(x, y)]
            self.win.status("按一下圓周上的一點決定範圍" if self.mode == "circle" else "依序按下封閉範圍的各點，按兩下結束")
            return
        if self.mode == "circle":
            if math.dist(self.points[0], (x, y)) < 1.0:
                return
            centre = self.local(self.view, *self.points[0])
            radius = math.dist(self.points[0], (x, y)) / self.win.view_scale(self.view)
            self.done({"kind": "circle", "center": list(centre), "radius": radius})
            return
        if math.dist(self.points[-1], (x, y)) >= 0.5:
            self.points.append((x, y))

    def double(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.mode == "spline" and self.view is not None:
            self.close_spline()

    def key_enter(self) -> bool:
        if self.mode == "spline" and self.view is not None:
            self.close_spline()
            return True
        return False

    def close_spline(self) -> None:
        # a double-click adds its point twice: drop duplicates
        pts: list[tuple[float, float]] = []
        for p in self.points:
            if not pts or math.dist(p, pts[-1]) >= 0.5:
                pts.append(p)
        if len(pts) < 3:
            self.win.status("封閉範圍至少要三個點")
            return
        assert self.view is not None
        self.done({"kind": "spline", "pts": [list(self.local(self.view, px, py)) for px, py in pts]})

    def done(self, profile: dict[str, Any]) -> None:
        view = self.view
        assert view is not None
        self.reset()
        self.win.scene.clear_preview()
        if self.finish(view, profile):
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        if self.view is None:
            return
        if self.mode == "circle":
            scene.add_preview_circle(self.points[0], math.dist(self.points[0], (x, y)))
            return
        pts = self.points + [(x, y)]
        polygon = clip2d.spline_polygon(pts, 10) if len(pts) >= 3 else pts
        for p, q in zip(polygon, polygon[1:] + polygon[:1] if len(pts) >= 3 else polygon[1:]):
            scene.add_preview_line(p, q)

    def cancel(self) -> bool:
        if self.view is not None:
            self.reset()
            self.win.scene.clear_preview()
            return True
        return False


class BrokenOutSectionTool(ProfileTool):
    key = "broken_out"
    title = "局部剖視"
    hint = "在視圖上按圓心再按圓周上的一點，畫出要切開的圓形範圍；按住 Shift 再按第一點＝改畫封閉雲形線（逐點按，按兩下結束）。然後輸入切除深度。"

    def finish(self, view: dict[str, Any], profile: dict[str, Any]) -> bool:
        units = units_of_controller(self.win.controller)  # typed in the drawing's units; 5 mm stays the default
        text = self.win.ask_text("局部剖視", f"切除深度（{units.length}，從視圖最前面的表面往內算）：", format_length(5.0, units), False)
        if not text:
            return False
        try:
            depth = parse_length(text, units)
        except ValueError:
            self.win.status("深度必須是數字")
            return False
        return self.win.run("view_broken_out_add", {"view_id": view["id"], "profile": profile, "depth": depth}).ok


class CropViewTool(ProfileTool):
    key = "crop"
    title = "裁剪視圖"
    hint = "在視圖上按圓心再按圓周上的一點，只保留圓內的線條；按住 Shift 再按第一點＝改畫封閉雲形線（逐點按，按兩下結束）。"

    def finish(self, view: dict[str, Any], profile: dict[str, Any]) -> bool:
        return self.win.run("view_crop_set", {"view_id": view["id"], "profile": profile}).ok


class BreakViewTool(Tool):
    key = "break_view"
    title = "斷裂視圖"
    hint = "在要斷裂的視圖上按兩點決定要拿掉的長條範圍（左右拖曳＝拿掉一段寬度，上下拖曳＝拿掉一段高度）。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.first: tuple[float, float] | None = None

    def activate(self) -> None:
        super().activate()
        self.view, self.first = None, None

    def _band(self, x: float, y: float) -> tuple[str, float, float] | None:
        assert self.view is not None and self.first is not None
        a, b = self.local(self.view, *self.first), self.local(self.view, x, y)
        if abs(b[0] - a[0]) >= abs(b[1] - a[1]):
            return ("x", a[0], b[0]) if abs(b[0] - a[0]) > 1e-6 else None
        return ("y", a[1], b[1]) if abs(b[1] - a[1]) > 1e-6 else None

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.first is None:
            view = self.view_here(x, y)
            if view is None or view["kind"] not in _PARENT_KINDS:
                self.win.status("請在模型視角、投影視圖、剖面或輔助視圖上按一下")
                return
            self.view, self.first = view, (x, y)
            return
        band = self._band(x, y)
        view = self.view
        assert view is not None
        if band is None:
            self.win.status("兩點不可重合")
            return
        axis, start, end = band
        self.view, self.first = None, None
        self.win.scene.clear_preview()
        if self.win.run("view_break_add", {"view_id": view["id"], "axis": axis, "start": start, "end": end}).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        if self.view is None or self.first is None:
            return
        fx, fy = self.first
        if abs(x - fx) >= abs(y - fy):
            for px in (fx, x):
                scene.add_preview_line((px, fy - 30), (px, fy + 30))
        else:
            for py in (fy, y):
                scene.add_preview_line((fx - 30, py), (fx + 30, py))

    def cancel(self) -> bool:
        if self.first is not None:
            self.view, self.first = None, None
            self.win.scene.clear_preview()
            return True
        return False


# -- symbols --------------------------------------------------------------------------------------------------------------------------


def _anchor_on_edge(tool: Tool, view: dict[str, Any], x: float, y: float) -> tuple[tuple[float, float], tuple[float, float] | None]:
    """The point of the view under the click (snapped onto the edge there) and the outward normal at it, when there is an edge."""
    here = tool.local(view, x, y)
    pick = tool.pick(view, x, y)
    geometry = tool.win.geometry(view)
    box = geometry.bbox() if geometry is not None else None
    centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) if box else (0.0, 0.0)
    if pick is None:
        return here, None
    if pick.kind == "point":
        return tuple(pick.pts[0]), None  # type: ignore[return-value]
    if pick.kind == "line":
        a, b = pick.pts
        dx, dy = b[0] - a[0], b[1] - a[1]
        n2 = dx * dx + dy * dy or 1.0
        t = max(0.0, min(1.0, ((here[0] - a[0]) * dx + (here[1] - a[1]) * dy) / n2))
        foot = (a[0] + t * dx, a[1] + t * dy)
        normal = (-dy, dx)
        length = math.hypot(*normal) or 1.0
        normal = (normal[0] / length, normal[1] / length)
        if (foot[0] - centre[0]) * normal[0] + (foot[1] - centre[1]) * normal[1] < 0:
            normal = (-normal[0], -normal[1])
        return foot, normal
    c = pick.pts[0]
    d = (here[0] - c[0], here[1] - c[1])
    length = math.hypot(*d) or 1.0
    foot = (c[0] + d[0] / length * pick.radius, c[1] + d[1] / length * pick.radius)
    normal = (d[0] / length, d[1] / length)
    return foot, normal


class SurfaceFinishTool(Tool):
    key = "surface_finish"
    title = "表面粗糙度"
    hint = "按一下邊線放置表面粗糙度符號（符號尖端在邊線上、朝向遠離視圖中心的一側）；放好後在左側屬性欄改 Ra 值與加工方式。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        view = self.view_here(x, y)
        if view is None:
            return
        foot, normal = _anchor_on_edge(self, view, x, y)
        angle = math.degrees(math.atan2(normal[1], normal[0])) if normal else 90.0
        result = self.win.run(
            "surface_finish_add", {"view_id": view["id"], "position": list(foot), "angle": angle, "ra": "3.2", "machining": "required"}
        )
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"anno:{result.data['annotation_id']}")


class _TargetThenPlace(Tool):
    """Click the feature the symbol refers to, then click where the symbol goes."""

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.target: tuple[float, float] | None = None  # view coordinates
        self.target_sheet: tuple[float, float] | None = None

    def activate(self) -> None:
        super().activate()
        self.view, self.target, self.target_sheet = None, None, None

    def place(self, view: dict[str, Any], target: tuple[float, float], position: tuple[float, float]) -> bool:  # pragma: no cover
        raise NotImplementedError

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.target is None:
            view = self.view_here(x, y)
            if view is None:
                return
            foot, _normal = _anchor_on_edge(self, view, x, y)
            geometry = self.win.geometry(view)
            if geometry is not None:
                to_paper, _s = view_transform(self.win.drawing, view, geometry)
                self.target_sheet = to_paper(foot)
            self.view, self.target = view, foot
            self.win.status("按一下放置符號的位置")
            return
        assert self.view is not None
        view, target = self.view, self.target
        self.view, self.target, self.target_sheet = None, None, None
        self.win.scene.clear_preview()
        if self.place(view, target, self.local(view, x, y)):
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if self.target_sheet is not None:
            self.win.scene.add_preview_dot(self.target_sheet)
            self.win.scene.add_preview_line(self.target_sheet, (x, y))

    def cancel(self) -> bool:
        if self.target is not None:
            self.view, self.target, self.target_sheet = None, None, None
            self.win.scene.clear_preview()
            return True
        return False


class GdtTool(_TargetThenPlace):
    key = "gdt"
    title = "幾何公差"
    hint = "先按一下要標註的邊線（引線指向的位置），再按一下放置特徵控制框；放好後在左側屬性欄改符號、公差值與基準。"

    def place(self, view: dict[str, Any], target: tuple[float, float], position: tuple[float, float]) -> bool:
        result = self.win.run(
            "gdt_add",
            {
                "view_id": view["id"], "position": list(position), "target": list(target), "symbol": "position", "tolerance": "0.1",
                "diameter": True, "datums": [{"label": "A"}],
            },
        )
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"anno:{result.data['annotation_id']}")
        return False  # the tool already switched


class DatumTool(_TargetThenPlace):
    key = "datum"
    title = "基準特徵符號"
    hint = "先按一下要當基準的邊線，再按一下放置方框（代號自動接續 A、B、C…，可在左側屬性欄修改）。"

    def place(self, view: dict[str, Any], target: tuple[float, float], position: tuple[float, float]) -> bool:
        result = self.win.run("datum_add", {"view_id": view["id"], "position": list(position), "target": list(target)})
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"anno:{result.data['annotation_id']}")
        return False


# -- tables ---------------------------------------------------------------------------------------------------------------------------


class HoleTableTool(Tool):
    key = "hole_table"
    title = "孔表"
    hint = "先在視圖上按一下孔位座標的原點（吸附到端點或圓心），再按一下放置表格（左上角）。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.target: tuple[float, float] | None = None  # the origin, view coordinates

    def activate(self) -> None:
        super().activate()
        self.view, self.target = None, None

    def cancel(self) -> bool:
        if self.target is not None:
            self.view, self.target = None, None
            self.win.scene.clear_preview()
            return True
        return False

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.target is None:
            view = self.view_here(x, y)
            if view is None:
                return
            pick = self.pick(view, x, y)
            origin = tuple(pick.pts[0]) if pick is not None and pick.kind in ("point", "circle", "arc") else self.local(view, x, y)
            self.view, self.target = view, origin  # type: ignore[assignment]
            self.win.status("按一下放置孔表（表格左上角）")
            return
        assert self.view is not None
        view, origin = self.view, self.target
        self.view, self.target = None, None
        result = self.win.run("hole_table_add", {"view_id": view["id"], "origin": list(origin), "position": [x, y]})
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"table:{result.data['table_id']}")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if self.view is not None and self.target is not None:
            geometry = self.win.geometry(self.view)
            if geometry is not None:
                to_paper, _s = view_transform(self.win.drawing, self.view, geometry)
                self.win.scene.add_preview_dot(to_paper(self.target))
            self.win.scene.add_preview_dot((x, y))


class RevisionTableTool(Tool):
    key = "revision_table"
    title = "修訂表"
    hint = "按一下圖紙放置修訂表（表格右上角在按下的位置）；在左側屬性欄按「新增修訂列」加入修訂紀錄。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        result = self.win.run("revision_table_add", {"position": [x, y], "sheet_id": self.win.sheet_id})
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"table:{result.data['table_id']}")


class GeneralTableTool(Tool):
    key = "general_table"
    title = "一般表格"
    hint = "按一下圖紙放置表格（左上角），輸入列數與欄數；之後在左側屬性欄直接編輯儲存格。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        text = self.win.ask_text("一般表格", "列數 x 欄數（列數不含標題列，例如 3x3）：", "3x3", False)
        if not text:
            return
        try:
            rows, columns = (int(part) for part in text.lower().replace("×", "x").split("x"))
        except ValueError:
            self.win.status("請用「列數x欄數」的寫法，例如 3x3")
            return
        result = self.win.run("general_table_add", {"rows": rows, "columns": columns, "position": [x, y], "sheet_id": self.win.sheet_id})
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"table:{result.data['table_id']}")


TOOLS = (
    AuxiliaryViewTool, AlignedSectionTool, BrokenOutSectionTool, BreakViewTool, CropViewTool, SurfaceFinishTool, GdtTool, DatumTool,
    HoleTableTool, RevisionTableTool, GeneralTableTool,
)
