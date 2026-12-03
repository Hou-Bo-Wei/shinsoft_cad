"""Mouse tools of the drawing window (SolidWorks 工程圖: select / move, views, smart dimension, symbols, notes)."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt

from shincad.drawing import annotate
from shincad.drawing.model import item_by_id, section_arrow
from shincad.drawing.picking import Pick, component_at, infer_centerline, infer_dimension, pick_in_view
from shincad.drawing.render import view_transform
from shincad.gui.drawing.scene import owner_at_box, pick_owner

if TYPE_CHECKING:
    from shincad.gui.drawing.window import DrawingWindow

PICK_PIXELS = 6.0
SNAP_DEGREES = 4.0


class Tool:
    """A mouse mode. ``hint`` is shown in the left pane and the status bar."""

    key = ""
    title = ""
    hint = ""

    def __init__(self, window: "DrawingWindow") -> None:
        self.win = window

    def activate(self) -> None:
        self.win.scene.clear_preview()

    def deactivate(self) -> None:
        self.win.scene.clear_preview()

    def press(self, x: float, y: float, mods) -> None:  # type: ignore[no-untyped-def]
        pass

    def move(self, x: float, y: float, mods) -> None:  # type: ignore[no-untyped-def]
        pass

    def release(self, x: float, y: float, mods) -> None:  # type: ignore[no-untyped-def]
        pass

    def double(self, x: float, y: float, mods) -> None:  # type: ignore[no-untyped-def]
        pass

    def cancel(self) -> bool:
        """Esc: drop what the tool has collected; True when there was something to drop."""
        return False

    # -- helpers ---------------------------------------------------------------------------------------

    def tol(self) -> float:
        return PICK_PIXELS * self.win.view.mm_per_pixel

    def view_here(self, x: float, y: float) -> dict[str, Any] | None:
        """The view under the sheet point (by its boundary box)."""
        owner = owner_at_box(self.win.render, x, y)
        if not owner:
            return None
        try:
            return item_by_id(self.win.drawing, "views", owner.split(":", 1)[1])
        except KeyError:
            return None

    def local(self, view: dict[str, Any], x: float, y: float) -> tuple[float, float]:
        return self.win.to_local(view, x, y)

    def pick(self, view: dict[str, Any], x: float, y: float) -> Pick | None:
        geometry = self.win.geometry(view)
        if geometry is None:
            return None
        _to_paper, scale = view_transform(self.win.drawing, view, geometry)
        return pick_in_view(geometry, self.local(view, x, y), self.tol() / scale)


# ---------------------------------------------------------------------------------------------------------------------


class SelectTool(Tool):
    key = "select"
    title = "選取"
    hint = "按一下選取視圖、尺寸、註解…；拖曳可移動（投影視圖只能沿對齊軸移動）；在尺寸或註解上按兩下可改文字。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self._drag: dict[str, Any] | None = None

    def _owner_at(self, x: float, y: float) -> str:
        owner = pick_owner(self.win.render, x, y, self.tol())
        return owner or owner_at_box(self.win.render, x, y)

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        owner = self._owner_at(x, y)
        if owner.startswith("viewline:"):
            owner = "view:" + owner.split(":", 1)[1]
        additive = bool(mods & Qt.KeyboardModifier.ControlModifier)
        self.win.select_owner(owner, additive=additive)
        self._drag = None
        if owner and not additive and owner.split(":")[0] in ("view", "dim", "balloon", "note", "table", "anno"):
            self._drag = {"owner": owner, "start": (x, y), "moved": False}

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self._drag is None:
            self.win.set_hover(pick_owner(self.win.render, x, y, self.tol()))
            return
        sx, sy = self._drag["start"]
        dx, dy = self._constrain(self._drag["owner"], x - sx, y - sy)
        if math.hypot(dx, dy) < 0.2 and not self._drag["moved"]:
            return
        self._drag["moved"] = True
        self._drag["delta"] = (dx, dy)
        group = self._group(self._drag["owner"])
        if group is not None:
            group.setPos(dx, -dy)

    def release(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        drag, self._drag = self._drag, None
        if drag is None or not drag["moved"]:
            return
        dx, dy = drag["delta"]
        kind, item_id = drag["owner"].split(":", 1)
        drawing = self.win.drawing
        try:
            if kind == "view":
                view = item_by_id(drawing, "views", item_id)
                px, py = view["position"]
                self.win.run("view_edit", {"view_id": item_id, "position": [px + dx, py + dy]})
            elif kind == "dim":
                dim = item_by_id(drawing, "dimensions", item_id)
                view = item_by_id(drawing, "views", dim["view"])
                scale = self.win.view_scale(view)
                px, py = dim["placement"]
                self.win.run("dimension_edit", {"dimension_id": item_id, "placement": [px + dx / scale, py + dy / scale]})
            elif kind == "balloon":
                balloon = item_by_id(drawing, "balloons", item_id)
                view = item_by_id(drawing, "views", balloon["view"])
                scale = self.win.view_scale(view)
                px, py = balloon["pos"]
                self.win.run("balloon_edit", {"balloon_id": item_id, "position": [px + dx / scale, py + dy / scale]})
            elif kind == "anno":
                anno = item_by_id(drawing, "annotations", item_id)
                view = item_by_id(drawing, "views", anno["view"])
                scale = self.win.view_scale(view)
                px, py = anno["pos"]
                self.win.run("annotation_edit", {"annotation_id": item_id, "position": [px + dx / scale, py + dy / scale]})
            elif kind == "note":
                note = item_by_id(drawing, "notes", item_id)
                self.win.run("note_edit", {"note_id": item_id, "position": [note["pos"][0] + dx, note["pos"][1] + dy]})
            elif kind == "table":
                table = item_by_id(drawing, "tables", item_id)
                self.win.run("table_edit", {"table_id": item_id, "position": [table["pos"][0] + dx, table["pos"][1] + dy]})
        except KeyError:
            self.win.refresh()

    def double(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        owner = pick_owner(self.win.render, x, y, self.tol())
        if owner.startswith(("dim:", "note:", "anno:")):
            self.win.edit_text_of(owner)

    def cancel(self) -> bool:
        if self._drag is not None and self._drag["moved"]:
            group = self._group(self._drag["owner"])
            if group is not None:
                group.setPos(0, 0)
            self._drag = None
            return True
        if self.win.selected:
            self.win.select_owner("")
            return True
        return False

    def _group(self, owner: str):  # type: ignore[no-untyped-def]
        kind, item_id = owner.split(":", 1)
        scene = self.win.scene
        if kind == "view":
            return scene.view_groups.get(item_id)
        for (group, name), item in scene.owner_groups.items():
            if name == owner:
                return item
        return None

    def _constrain(self, owner: str, dx: float, dy: float) -> tuple[float, float]:
        kind, item_id = owner.split(":", 1)
        if kind != "view":
            return dx, dy
        try:
            view = item_by_id(self.win.drawing, "views", item_id)
        except KeyError:
            return dx, dy
        if view["kind"] == "projected":
            return (dx, 0.0) if view["direction"] in ("left", "right") else (0.0, dy)
        if view["kind"] == "section":
            a = section_arrow(view["section"])
            t = dx * a[0] + dy * a[1]
            return a[0] * t, a[1] * t
        return dx, dy


# -- views -------------------------------------------------------------------------------------------------------------


class ModelViewTool(Tool):
    key = "model_view"
    title = "模型視角"
    hint = "在左邊選視角與顯示樣式，再按一下圖紙放置視圖（Esc 取消）。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        params = self.win.model_view_options()
        params.update({"position": [x, y], "sheet_id": self.win.sheet_id})
        if self.win.run("view_add", params).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        self.win.scene.add_preview_dot((x, y))


class ProjectedViewTool(Tool):
    key = "projected"
    title = "投影視圖"
    hint = "先按一下作為來源的視圖，再往想要的方向移動並按一下放置。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.parent_id: str | None = None

    def activate(self) -> None:
        super().activate()
        self.parent_id = None
        picked = self.win.selected_view()
        if picked is not None:
            self.parent_id = picked["id"]
            self.win.status("移動滑鼠到想要的方向，按一下放置投影視圖")

    def _direction(self, x: float, y: float) -> tuple[str, dict[str, Any]] | None:
        if self.parent_id is None:
            return None
        parent = item_by_id(self.win.drawing, "views", self.parent_id)
        px, py = parent["position"]
        dx, dy = x - px, y - py
        if abs(dx) > abs(dy):
            return ("right" if dx > 0 else "left"), parent
        return ("up" if dy > 0 else "down"), parent

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.parent_id is None:
            view = self.view_here(x, y)
            if view is not None:
                self.parent_id = view["id"]
                self.win.select_owner(f"view:{view['id']}")
                self.win.status("移動滑鼠到想要的方向，按一下放置投影視圖")
            return
        found = self._direction(x, y)
        if found is None:
            return
        direction, _parent = found
        if self.win.run("view_projected_add", {"parent_id": self.parent_id, "direction": direction, "position": [x, y]}).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        self.win.scene.clear_preview()
        found = self._direction(x, y)
        if found is None:
            return
        direction, parent = found
        px, py = parent["position"]
        self.win.scene.add_preview_line((px, py), (x if direction in ("left", "right") else px, y if direction in ("up", "down") else py))
        self.win.scene.add_preview_dot((x if direction in ("left", "right") else px, y if direction in ("up", "down") else py))

    def cancel(self) -> bool:
        if self.parent_id is not None:
            self.parent_id = None
            return True
        return False


class SectionViewTool(Tool):
    key = "section"
    title = "剖面視圖"
    hint = (
        "在要剖切的視圖上按兩點畫剖面線（接近水平／垂直會自動吸附），再往箭頭要指的那一側按一下放置。"
        "偏移剖面：畫完第二點後，按住 Shift 再按，依序加入轉折與下一段切割線（共奇數個切割段），最後不按 Shift 按一下放置。"
    )

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.points: list[tuple[float, float]] = []  # sheet coordinates

    def activate(self) -> None:
        super().activate()
        self.view, self.points = None, []

    def _snap(self, x: float, y: float) -> tuple[float, float]:
        (x0, y0) = self.points[0]
        dx, dy = x - x0, y - y0
        if math.hypot(dx, dy) < 1e-9:
            return x, y
        angle = math.degrees(math.atan2(dy, dx)) % 90.0
        if min(angle, 90.0 - angle) < SNAP_DEGREES:
            return (x, y0) if abs(dx) > abs(dy) else (x0, y)
        return x, y

    def _next_vertex(self, x: float, y: float) -> tuple[float, float]:
        """The next vertex of an offset section: the segments alternate cut (along the first one) and jog (across it)."""
        (ax, ay), (bx, by) = self.points[0], self.points[1]
        length = math.hypot(bx - ax, by - ay) or 1.0
        d = ((bx - ax) / length, (by - ay) / length)
        last = self.points[-1]
        jog = len(self.points) % 2 == 0  # points 1->2 is a cut, 2->3 a jog, 3->4 a cut ...
        axis = (-d[1], d[0]) if jog else d
        t = (x - last[0]) * axis[0] + (y - last[1]) * axis[1]
        return (last[0] + axis[0] * t, last[1] + axis[1] * t)

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if not self.points:
            view = self.view_here(x, y)
            if view is None or view["kind"] in ("section", "detail"):
                self.win.status("請在模型視角或投影視圖上按一下，作為剖面線的起點")
                return
            self.view = view
            self.points = [(x, y)]
            return
        if len(self.points) == 1:
            sx, sy = self._snap(x, y)
            if math.dist((sx, sy), self.points[0]) < 1.0:
                return
            self.points.append((sx, sy))
            self.win.status("往箭頭要指的那一側按一下放置剖面視圖；偏移剖面請按住 Shift 再按，加入轉折")
            return
        if mods & Qt.KeyboardModifier.ShiftModifier:
            nx, ny = self._next_vertex(x, y)
            if math.dist((nx, ny), self.points[-1]) < 1.0:
                return
            self.points.append((nx, ny))
            return
        assert self.view is not None
        if len(self.points) % 2 == 1 and len(self.points) > 2:
            self.win.status("偏移剖面線必須以切割線段結尾：請再按住 Shift 加入最後一段")
            return
        local = [list(self.local(self.view, px, py)) for px, py in self.points]
        (ax, ay), (bx, by) = self.points[0], self.points[1]
        # the arrows point to the side of the first segment the placing click is on
        side = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        flip = side < 0  # arrow = left of the line direction; right side -> flipped
        params: dict[str, Any] = {"parent_id": self.view["id"], "flip": flip}
        if len(local) > 2:
            params["path"] = local
        else:
            params.update({"p1": local[0], "p2": local[1]})
        if self.win.run("view_section_add", params).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        for p, q in zip(self.points, self.points[1:]):
            scene.add_preview_line(p, q)
        if len(self.points) == 1:
            sx, sy = self._snap(x, y)
            scene.add_preview_line(self.points[0], (sx, sy))
        elif len(self.points) >= 2:
            if mods & Qt.KeyboardModifier.ShiftModifier:
                scene.add_preview_line(self.points[-1], self._next_vertex(x, y))
                return
            (ax, ay), (bx, by) = self.points[0], self.points[1]
            side = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
            length = math.hypot(bx - ax, by - ay) or 1.0
            nx, ny = (-(by - ay) / length, (bx - ax) / length)
            if side < 0:
                nx, ny = -nx, -ny
            for px, py in (self.points[0], self.points[-1]):
                scene.add_preview_line((px, py), (px + nx * 10, py + ny * 10))

    def cancel(self) -> bool:
        if self.points:
            self.view, self.points = None, []
            self.win.scene.clear_preview()
            return True
        return False


class DetailViewTool(Tool):
    key = "detail"
    title = "細部放大圖"
    hint = "在視圖上按一下圓心，再按一下圓周上的一點決定範圍，最後按一下放置放大圖。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.centre: tuple[float, float] | None = None
        self.radius = 0.0

    def activate(self) -> None:
        super().activate()
        self.view, self.centre, self.radius = None, None, 0.0

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.centre is None:
            view = self.view_here(x, y)
            if view is None or view["kind"] in ("harness", "flat"):
                self.win.status("請在視圖上按一下圓心")
                return
            self.view, self.centre = view, (x, y)
            return
        if self.radius == 0.0:
            self.radius = math.dist(self.centre, (x, y))
            if self.radius < 1.0:
                self.radius = 0.0
                return
            self.win.status("按一下放置細部放大圖")
            return
        assert self.view is not None
        scale = self.win.view_scale(self.view)
        params = {
            "parent_id": self.view["id"], "center": list(self.local(self.view, *self.centre)),
            "radius": self.radius / scale, "position": [x, y],
        }
        if self.win.run("view_detail_add", params).ok:
            self.win.set_tool("select")

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        if self.centre is not None and self.radius == 0.0:
            scene.add_preview_circle(self.centre, math.dist(self.centre, (x, y)))
        elif self.centre is not None:
            scene.add_preview_circle(self.centre, self.radius)
            scene.add_preview_dot((x, y))

    def cancel(self) -> bool:
        if self.centre is not None:
            self.view, self.centre, self.radius = None, None, 0.0
            self.win.scene.clear_preview()
            return True
        return False


# -- annotations --------------------------------------------------------------------------------------------------------


class SmartDimensionTool(Tool):
    key = "dimension"
    title = "智慧型尺寸"
    hint = "按一下邊線（直線＝長度、圓＝直徑、圓弧＝半徑）或兩個點／兩條線，再按一下空白處放置尺寸。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.picks: list[Pick] = []

    def activate(self) -> None:
        super().activate()
        self.view, self.picks = None, []

    def _inferred(self, x: float, y: float) -> dict[str, Any] | None:
        if self.view is None or not self.picks:
            return None
        return infer_dimension(self.picks, self.local(self.view, x, y))

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.view is None:
            view = self.view_here(x, y)
            if view is None:
                return
            self.view = view
        pick = self.pick(self.view, x, y)
        single = len(self.picks) == 1 and self.picks[0].kind in ("circle", "arc")
        if pick is not None and len(self.picks) < 2 and not single:
            self.picks.append(pick)
            if len(self.picks) == 1 and pick.kind in ("circle", "arc"):
                self.win.status("按一下空白處放置尺寸")
            self.move(x, y, mods)
            return
        if not self.picks:
            return
        dim = self._inferred(x, y)
        if dim is None:
            self.win.status("這兩個項目無法標註尺寸，請重新選取")
            self.cancel()
            return
        params = {"view_id": self.view["id"], "placement": list(self.local(self.view, x, y)), **dim}  # type: ignore[index]
        lines = [pick for pick in self.picks if pick.kind == "line"]
        if len(lines) == 1 and len(self.picks) == 1:
            params["edge"] = "length"  # picked one model line: keep the length tied to that edge
        elif len(lines) == 2 and dim["type"] in ("angle", "horizontal", "vertical", "aligned"):
            params["edge"] = "between"  # two model lines: tied to both edges
        elif lines and len(self.picks) == 2:
            params["edge"] = "between"  # a point and a line
        self.win.run("dimension_add", params)
        self.picks = []
        self.win.scene.clear_preview()

    def move(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        scene = self.win.scene
        scene.clear_preview()
        view = self.view or self.view_here(x, y)
        if view is None:
            return
        geometry = self.win.geometry(view)
        if geometry is None:
            return
        to_paper, scale = view_transform(self.win.drawing, view, geometry)
        hover = self.pick(view, x, y)
        if hover is not None:
            self._preview_pick(scene, to_paper, scale, hover)
        for pick in self.picks:
            self._preview_pick(scene, to_paper, scale, pick, strong=True)
        dim = self._inferred(x, y) if self.view is not None else None
        if dim is not None:
            temp = {"id": "preview", "view": view["id"], "placement": list(self.local(view, x, y)), **dim}
            scene.add_preview_prims(annotate.dim_prims(temp, to_paper, scale))

    @staticmethod
    def _preview_pick(scene, to_paper, scale: float, pick: Pick, strong: bool = False) -> None:  # type: ignore[no-untyped-def]
        if pick.kind == "point":
            scene.add_preview_dot(to_paper(pick.pts[0]))
        elif pick.kind == "line":
            scene.add_preview_line(to_paper(pick.pts[0]), to_paper(pick.pts[1]), "#0b5fff" if strong else "#e8820c")
        else:
            scene.add_preview_circle(to_paper(pick.pts[0]), pick.radius * scale, "#0b5fff" if strong else "#e8820c")

    def cancel(self) -> bool:
        if self.picks or self.view is not None:
            self.view, self.picks = None, []
            self.win.scene.clear_preview()
            return True
        return False


class CenterMarkTool(Tool):
    key = "center_mark"
    title = "中心符號線"
    hint = "按一下圓或圓弧邊線加上中心符號線；按住 Ctrl 再點會替視圖中所有圓自動加上。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        view = self.view_here(x, y)
        if view is None:
            return
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.win.run("center_mark_add", {"view_id": view["id"]})
            return
        pick = self.pick(view, x, y)
        if pick is None or pick.kind not in ("circle", "arc"):
            self.win.status("請按一下圓或圓弧的邊線")
            return
        self.win.run("center_mark_add", {"view_id": view["id"], "center": list(pick.pts[0]), "radius": pick.radius})


class CenterlineTool(Tool):
    key = "centerline"
    title = "中心線"
    hint = "按兩條平行的直線（取中間），或兩個圓／點（連起中心）。"

    def __init__(self, window: "DrawingWindow") -> None:
        super().__init__(window)
        self.view: dict[str, Any] | None = None
        self.picks: list[Pick] = []

    def activate(self) -> None:
        super().activate()
        self.view, self.picks = None, []

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.view is None:
            view = self.view_here(x, y)
            if view is None:
                return
            self.view = view
        pick = self.pick(self.view, x, y)
        if pick is None:
            return
        self.picks.append(pick)
        if len(self.picks) < 2:
            return
        ends = infer_centerline(self.picks)
        view_id = self.view["id"]
        self.picks, self.view = [], None
        if ends is None:
            self.win.status("這兩個項目畫不出中心線（直線需平行且有重疊）")
            return
        self.win.run("centerline_add", {"view_id": view_id, "p1": list(ends[0]), "p2": list(ends[1])})

    def cancel(self) -> bool:
        if self.picks:
            self.picks, self.view = [], None
            return True
        return False


class NoteTool(Tool):
    key = "note"
    title = "註解"
    hint = "按一下圖紙放置註解，輸入文字。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        text = self.win.ask_text("註解", "註解文字：", "", True)
        if text:
            self.win.run("note_add", {"text": text, "position": [x, y], "sheet_id": self.win.sheet_id})
            self.win.set_tool("select")


class BalloonTool(Tool):
    key = "balloon"
    title = "零件號球"
    hint = "在組合件視圖上按一下零組件，加上它的零件號球（項次依材料明細表）；按住 Ctrl 再點會替視圖補上所有項次。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        view = self.view_here(x, y)
        if view is None:
            return
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.win.run("balloon_auto_add", {"view_id": view["id"]})
            return
        source = self.win.controller.source
        if not source.components:
            self.win.status("只有組合件工程圖有零件號球")
            return
        local = self.local(view, x, y)
        component = component_at(self.win.drawing, view, source, local)
        if component is None:
            self.win.status("這裡沒有零組件，請按在零組件的範圍內")
            return
        self.win.run("balloon_add", {"view_id": view["id"], "component_id": component.id, "target": list(local)})


class BomTool(Tool):
    key = "bom"
    title = "材料明細表"
    hint = "按一下圖紙放置材料明細表（表格右下角在按下的位置）。"

    def press(self, x, y, mods) -> None:  # type: ignore[no-untyped-def]
        if self.win.run("bom_add", {"position": [x, y], "sheet_id": self.win.sheet_id}).ok:
            self.win.set_tool("select")


TOOLS = (
    SelectTool, ModelViewTool, ProjectedViewTool, SectionViewTool, DetailViewTool, SmartDimensionTool, CenterMarkTool,
    CenterlineTool, NoteTool, BalloonTool, BomTool,
)
