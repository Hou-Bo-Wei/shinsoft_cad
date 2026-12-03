"""Mouse tools of Wave AL: drawing sketch (line, rectangle, circle, arc, text, hatch region), weld symbols, cut-list table,
and the tools of 編輯圖頁格式 (line, text, logo), plus the select tool that also moves sketch and format items."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from shincad.drawing import sheet_format
from shincad.drawing.model import item_by_id
from shincad.gui.drawing.tools import SelectTool, Tool
from shincad.gui.drawing.tools_w import _TargetThenPlace

if TYPE_CHECKING:
    from shincad.gui.drawing.window import DrawingWindow

__all__ = ["FORMAT_KINDS", "TOOLS", "pick_image"]

FORMAT_KINDS = ("fline", "ftext", "fimg")
_MOVABLE = ("dsk", *FORMAT_KINDS)


def pick_image(parent) -> str:  # type: ignore[no-untyped-def]
    """Module level so tests can replace it: the logo file to put into the sheet format ('' when cancelled)."""
    path, _ = QFileDialog.getOpenFileName(parent, "選擇標誌圖片", "", "圖片 (*.png *.jpg *.jpeg *.bmp *.gif)")
    return path


# -- select (also moves sketch entities and format items) ------------------------------------------------------------------------------


class AlSelectTool(SelectTool):
    hint = "按一下選取視圖、尺寸、註解、草圖圖元…；拖曳可移動（投影視圖只能沿對齊軸移動）；在尺寸、註解或文字上按兩下可改文字。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        super().press(x, y, mods)
        if self._drag is None and not mods & Qt.KeyboardModifier.ControlModifier:
            owner = self._owner_at(x, y)
            if owner.split(":")[0] in _MOVABLE:
                self._drag = {"owner": owner, "start": (x, y), "moved": False}

    def release(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        drag = self._drag
        if drag is None or not drag["moved"] or drag["owner"].split(":")[0] not in _MOVABLE:
            return super().release(x, y, mods)
        self._drag = None
        dx, dy = drag["delta"]
        kind, item_id = drag["owner"].split(":", 1)
        drawing = self.win.drawing
        try:
            if kind == "dsk":
                item = item_by_id(drawing, "sketch_items", item_id)
                scale = self.win.view_scale(item_by_id(drawing, "views", item["view"])) if item.get("view") else 1.0
                self.win.run("drawing_sketch_edit", {"item_id": item_id, "move": [dx / scale, dy / scale]})
                return
            sheet = item_by_id(drawing, "sheets", self.win.sheet_id)
            fmt = sheet.get("format") or {}
            base = {"sheet_id": sheet["id"], "item_id": item_id}
            if kind == "fline":
                line = next(i for i in fmt["lines"] if i["id"] == item_id)
                a = sheet_format.to_sheet(sheet, line["a"])
                self.win.run("sheet_format_item_edit", {**base, "position": [a[0] + dx, a[1] + dy]})
            else:
                key = "texts" if kind == "ftext" else "images"
                item = next(i for i in fmt[key] if i["id"] == item_id)
                p = sheet_format.to_sheet(sheet, item["pos"])
                self.win.run("sheet_format_item_edit", {**base, "position": [p[0] + dx, p[1] + dy]})
        except (KeyError, StopIteration):
            self.win.refresh()

    def double(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        from shincad.gui.drawing.scene import pick_owner

        owner = pick_owner(self.win.render, x, y, self.tol())
        if owner.startswith(("ftext:", "dsk:")):
            self.win.al.edit_text_of(owner)
            return
        super().double(x, y, mods)


# -- sketch ---------------------------------------------------------------------------------------------------------------------------------


class _SketchTool(Tool):
    """Base of the sketch tools: the first click decides whether the entity lives in a view (it moves with it) or on the sheet."""

    kind = ""

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.points: list[tuple[float, float]] = []  # in the target's coordinates
        self.sheet_points: list[tuple[float, float]] = []

    def activate(self) -> None:
        super().activate()
        self._reset()

    def _reset(self) -> None:
        self.view, self.points, self.sheet_points = None, [], []
        self.win.scene.clear_preview()

    def cancel(self) -> bool:
        if self.points:
            self._reset()
            return True
        return False

    def _coords(self, x: float, y: float) -> tuple[float, float]:
        return self.local(self.view, x, y) if self.view is not None else (x, y)

    def _target_params(self) -> dict[str, Any]:
        return {"view_id": self.view["id"]} if self.view is not None else {"sheet_id": self.win.sheet_id}

    def _first(self, x: float, y: float) -> None:
        self.view = self.view_here(x, y)

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if not self.points:
            self._first(x, y)
        self.points.append(self._coords(x, y))
        self.sheet_points.append((x, y))
        self.advance(x, y)

    def advance(self, x: float, y: float) -> None:  # pragma: no cover
        raise NotImplementedError

    def finish(self, params: dict[str, Any]) -> bool:
        result = self.win.run("drawing_sketch_add", {"kind": self.kind, **self._target_params(), **params})
        if result.ok:
            self.win.select_owner(f"dsk:{result.data['item_id']}")
        return result.ok


class LineSketchTool(_SketchTool):
    key, kind, title = "sk_line", "line", "草圖直線"
    hint = "按一下起點，再按一下終點（可連續畫，Esc 結束）。在視圖範圍內開始畫，圖元會跟著視圖移動。"

    def advance(self, x: float, y: float) -> None:
        if len(self.points) < 2:
            return
        a, b = self.points[-2], self.points[-1]
        if math.dist(a, b) < 1e-6:
            self.points.pop()
            self.sheet_points.pop()
            return
        self.finish({"p1": list(a), "p2": list(b)})
        self.points, self.sheet_points = [b], [self.sheet_points[-1]]

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if self.sheet_points:
            self.win.scene.add_preview_line(self.sheet_points[-1], (x, y))


class RectSketchTool(_SketchTool):
    key, kind, title = "sk_rect", "rect", "草圖矩形"
    hint = "按一下一個角，再按一下對角。"

    def advance(self, x: float, y: float) -> None:
        if len(self.points) == 2:
            a, b = self.points
            if abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6:
                self.points.pop()
                self.sheet_points.pop()
                return
            self.finish({"p1": list(a), "p2": list(b)})
            self._reset()

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if self.sheet_points:
            (x0, y0) = self.sheet_points[0]
            self.win.scene.add_preview_rect(min(x0, x), min(y0, y), max(x0, x), max(y0, y))


class CircleSketchTool(_SketchTool):
    key, kind, title = "sk_circle", "circle", "草圖圓"
    hint = "按一下圓心，再按一下圓周上的點。"

    def advance(self, x: float, y: float) -> None:
        if len(self.points) == 2:
            c, p = self.points
            radius = math.dist(c, p)
            if radius < 1e-6:
                self.points.pop()
                self.sheet_points.pop()
                return
            self.finish({"center": list(c), "radius": radius})
            self._reset()

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if self.sheet_points:
            self.win.scene.add_preview_circle(self.sheet_points[0], math.dist(self.sheet_points[0], (x, y)))


class ArcSketchTool(_SketchTool):
    key, kind, title = "sk_arc", "arc", "草圖圓弧"
    hint = "按一下圓心，再按一下圓弧的起點（決定半徑），最後按一下終點方向（逆時針畫弧）。"

    def advance(self, x: float, y: float) -> None:
        if len(self.points) == 2:
            self.win.status("再按一下圓弧的終點方向")
            return
        if len(self.points) == 3:
            c, p1, p2 = self.points
            radius = math.dist(c, p1)
            a0 = math.degrees(math.atan2(p1[1] - c[1], p1[0] - c[0]))
            a1 = math.degrees(math.atan2(p2[1] - c[1], p2[0] - c[0]))
            if radius < 1e-6 or abs((a1 - a0) % 360.0) < 1e-6:
                self.points.pop()
                self.sheet_points.pop()
                return
            self.finish({"center": list(c), "radius": radius, "start": a0, "end": a1})
            self._reset()

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if len(self.sheet_points) == 1:
            self.win.scene.add_preview_line(self.sheet_points[0], (x, y))
        elif len(self.sheet_points) == 2:
            self.win.scene.add_preview_circle(self.sheet_points[0], math.dist(self.sheet_points[0], self.sheet_points[1]))
            self.win.scene.add_preview_line(self.sheet_points[0], (x, y))


class TextSketchTool(_SketchTool):
    key, kind, title = "sk_text", "text", "草圖文字"
    hint = "按一下放置位置，輸入文字。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self._first(x, y)
        text = self.win.ask_text("草圖文字", "文字：", "", False)
        if text and text.strip() and self.finish({"position": list(self._coords(x, y)), "text": text}):
            self.win.set_tool("select")
        self._reset()

    def advance(self, x: float, y: float) -> None:  # pragma: no cover
        pass


class HatchSketchTool(_SketchTool):
    key, kind, title = "sk_hatch", "hatch", "填充範圍"
    hint = "依序按一下封閉範圍的角點，按兩下或 Enter 完成（至少三點）；填充線的角度與間距在左側屬性欄修改。"

    def advance(self, x: float, y: float) -> None:
        pass

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        pts = self.sheet_points
        for a, b in zip(pts, pts[1:]):
            self.win.scene.add_preview_line(a, b)
        if pts:
            self.win.scene.add_preview_line(pts[-1], (x, y))

    def double(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.key_enter()  # the double click replaces the second press, so every corner is in already

    def key_enter(self) -> bool:
        if len(self.points) < 3:
            return False
        ok = self.finish({"points": [list(p) for p in self.points]})
        self._reset()
        if ok:
            self.win.set_tool("select")
        return True


# -- weld symbol ----------------------------------------------------------------------------------------------------------------------------------


class WeldSymbolTool(_TargetThenPlace):
    key = "weld"
    title = "熔接符號"
    hint = "先按一下要熔接的接頭位置（箭頭指向），再按一下放置基準線；放好後在左側屬性欄改焊道類型、尺寸、全周／現場焊。"

    def place(self, view: dict[str, Any], target: tuple[float, float], position: tuple[float, float]) -> bool:
        result = self.win.run(
            "weld_symbol_add", {"view_id": view["id"], "position": list(position), "target": list(target), "arrow_side": "fillet", "arrow_size": "a4"}
        )
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"anno:{result.data['annotation_id']}")
        return False


class CutlistTableTool(Tool):
    key = "cutlist_table"
    title = "除料清單表"
    hint = "按一下圖紙放置熔接件的除料清單表（表格右下角在按下的位置）；零件需有結構構件。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.win.run("cutlist_table_add", {"position": [x, y], "sheet_id": self.win.sheet_id}).ok:
            self.win.set_tool("select")


# -- sheet format editing -----------------------------------------------------------------------------------------------------------------------


class FormatLineTool(Tool):
    key = "fmt_line"
    title = "圖頁格式：線"
    hint = "按一下起點，再按一下終點，在圖頁格式加一條線（Esc 結束）。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.start: tuple[float, float] | None = None

    def activate(self) -> None:
        super().activate()
        self.start = None

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.start is None:
            self.start = (x, y)
            return
        if math.dist(self.start, (x, y)) > 0.5:
            self.win.run("sheet_format_line_add", {"sheet_id": self.win.sheet_id, "p1": list(self.start), "p2": [x, y]})
        self.start = None
        self.win.scene.clear_preview()

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        if self.start is not None:
            self.win.scene.add_preview_line(self.start, (x, y))

    def cancel(self) -> bool:
        if self.start is not None:
            self.start = None
            self.win.scene.clear_preview()
            return True
        return False


class FormatTextTool(Tool):
    key = "fmt_text"
    title = "圖頁格式：文字"
    hint = '按一下放置文字；文字可含連結屬性，例如 $PRP:"材質"（也可放好後在左側屬性欄插入連結屬性）。'

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        text = self.win.ask_text("圖頁格式文字", '文字（連結屬性寫成 $PRP:"材質"）：', "", False)
        if text and text.strip():
            result = self.win.run("sheet_format_text_add", {"sheet_id": self.win.sheet_id, "position": [x, y], "text": text, "height": 3.5})
            if result.ok:
                self.win.set_tool("select")
                self.win.select_owner(f"ftext:{result.data['item_id']}")


class FormatLogoTool(Tool):
    key = "fmt_logo"
    title = "圖頁格式：標誌圖片"
    hint = "按一下放置標誌圖片的左下角，再選擇圖檔（PNG、JPEG、BMP、GIF，3 MB 以內）；放好後在屬性欄調整大小。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        path = pick_image(self.win)
        if not path:
            return
        result = self.win.run("sheet_format_image_add", {"sheet_id": self.win.sheet_id, "path": path, "position": [x, y], "width": 30})
        if result.ok:
            self.win.set_tool("select")
            self.win.select_owner(f"fimg:{result.data['item_id']}")


TOOLS = (
    LineSketchTool, RectSketchTool, CircleSketchTool, ArcSketchTool, TextSketchTool, HatchSketchTool, WeldSymbolTool, CutlistTableTool,
    FormatLineTool, FormatTextTool, FormatLogoTool,
)
