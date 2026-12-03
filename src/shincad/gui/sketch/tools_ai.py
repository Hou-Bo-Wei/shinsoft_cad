"""Sketch tools of wave AI: slot variants, split entity, equation / intersection curves, pictures and blocks.

Pure Python state machines (no Qt, no VTK) on 2D pointers, like the tools of ``tools_draw``.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable

from shincad.gui.sketch.geometry2d import Snap, Vec2, dist, pick
from shincad.gui.sketch.tools import Option, Pointer, Tool
from shincad.gui.sketch.tools_draw import SlotTool, _MultiClickTool, _pos, slot_outline
from shincad.gui.sketch.workspace import SketchWorkspace, Where
from shincad.sketch import curves as cv
from shincad.sketch import equation, extras
from shincad.sketch.errors import SketchError

TWO_PI = 2.0 * math.pi
CURVE_KINDS = ("line", "circle", "arc", "spline")


def _arc_points(center: Vec2, radius: float, a0: float, sweep: float, count: int = 48) -> list[Vec2]:
    n = max(4, int(count * abs(sweep) / TWO_PI) + 1)
    return [(center[0] + radius * math.cos(a0 + sweep * i / n), center[1] + radius * math.sin(a0 + sweep * i / n)) for i in range(n + 1)]


def arc_slot_outline(center: Vec2, radius: float, a0: float, sweep: float, width: float) -> list[list[Vec2]]:
    """Polylines of a slot round a centre-line arc: outer and inner arcs and a half circle at each end."""
    half = width / 2.0
    a1 = a0 + sweep
    outer = _arc_points(center, radius + half, a0, sweep)
    out = [outer, _arc_points(center, max(radius - half, 1e-9), a0, sweep)]
    s = cv.point_on_circle(center, radius, a0)
    e = cv.point_on_circle(center, radius, a1)
    out.append(_arc_points(s, half, a0, -math.pi, 24))  # bulges against the direction of travel
    out.append(_arc_points(e, half, a1, math.pi, 24))
    out.append(_arc_points(center, radius, a0, sweep))
    return out


# -- slot variants ---------------------------------------------------------------------------------------------


class CenterSlotTool(SlotTool):
    """中心點直槽口: the middle of the slot, the centre of one end, then the width."""

    name = "slot_center"
    label = "中心點直槽口"

    @property
    def prompt(self) -> str:
        return ("點選槽口的中心點", "點選槽口一端的圓心（另一端對稱）", "移動滑鼠決定槽口寬度後點一下")[len(self.points)]

    def build(self, points: list[Where]) -> None:
        self.ws.add_center_slot(points[0], points[1], self._width(_pos(points[2]), points))

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        c = _pos(self.points[0])
        if len(self.points) == 1:
            return [[(2 * c[0] - self.cursor[0], 2 * c[1] - self.cursor[1]), self.cursor]]
        end = _pos(self.points[1])
        other = (2 * c[0] - end[0], 2 * c[1] - end[1])
        width = self._width(self.cursor)
        return [[other, end]] if width < 1e-9 else [*slot_outline(other, end, width / 2.0), [other, end]]


class _ArcSlotBase(_MultiClickTool):
    """Shared width step of the two arc slot tools: the width follows the pointer's distance from the centre-line arc."""

    steps = 4

    def _geometry(self, points: list[Where]) -> tuple[Vec2, float, float, float] | None:
        """(centre, radius, start angle, sweep) of the centre-line arc once three points are known."""
        raise NotImplementedError

    def _width(self, pos: Vec2, points: list[Where] | None = None) -> float:
        found = self._geometry(points if points is not None else self.points)
        if found is None:
            return 0.0
        center, radius, _a0, _sweep = found
        return 2.0 * abs(dist(center, pos) - radius)

    def move(self, p: Pointer) -> None:
        if len(self.points) == 3:
            self._hint = None
            self.cursor = p.pos
            return
        super().move(p)

    def _accept(self, p: Pointer) -> Where | None:
        if len(self.points) == 3:
            return p.pos
        return super()._accept(p)

    def info(self) -> tuple[str, Vec2] | None:
        if len(self.points) == 3 and self.cursor is not None:
            return f"寬 {self._width(self.cursor):.2f}", self.cursor
        return None

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        points = list(self.points)
        if len(points) < 3:
            points = [*points, self.cursor]
            if len(points) < 3:
                return [[_pos(points[0]), self.cursor]]
        found = self._geometry(points[:3])
        if found is None:
            return [[_pos(points[0]), self.cursor]]
        center, radius, a0, sweep = found
        if len(self.points) < 3:
            return [_arc_points(center, radius, a0, sweep)]
        width = self._width(self.cursor)
        if width < 1e-9 or radius - width / 2.0 < 1e-6:
            return [_arc_points(center, radius, a0, sweep)]
        return arc_slot_outline(center, radius, a0, sweep, width)


class ArcSlotTool(_ArcSlotBase):
    """3 點圓弧槽口: the two ends of the centre-line arc, a point on it, then the width."""

    name = "slot_arc3"
    label = "3 點圓弧槽口"

    @property
    def prompt(self) -> str:
        return (
            "點選中心弧的起點", "點選中心弧的終點", "點選中心弧經過的一點", "移動滑鼠決定槽口寬度後點一下",
        )[len(self.points)]

    def _geometry(self, points: list[Where]) -> tuple[Vec2, float, float, float] | None:
        start, end, via = _pos(points[0]), _pos(points[1]), _pos(points[2])
        found = cv.circumcircle(start, via, end)
        if found is None:
            return None
        center, radius = found
        a0 = cv.angle_of(center, start)
        sweep_via = (cv.angle_of(center, via) - a0) % TWO_PI
        sweep_end = (cv.angle_of(center, end) - a0) % TWO_PI
        if sweep_via < sweep_end:
            return center, radius, a0, sweep_end
        a0 = cv.angle_of(center, end)
        return center, radius, a0, (cv.angle_of(center, start) - a0) % TWO_PI

    def build(self, points: list[Where]) -> None:
        self.ws.add_arc_slot(_pos(points[0]), _pos(points[1]), _pos(points[2]), self._width(_pos(points[3]), points))


class CenterArcSlotTool(_ArcSlotBase):
    """中心點圓弧槽口: the centre of the arc, the start of the centre-line arc, its end direction, then the width."""

    name = "slot_arc_center"
    label = "中心點圓弧槽口"

    @property
    def prompt(self) -> str:
        return (
            "點選圓弧的圓心", "點選中心弧的起點（決定半徑）", "點選中心弧的終點方向（逆時針）", "移動滑鼠決定槽口寬度後點一下",
        )[len(self.points)]

    def _geometry(self, points: list[Where]) -> tuple[Vec2, float, float, float] | None:
        center, start, end = _pos(points[0]), _pos(points[1]), _pos(points[2])
        radius = dist(center, start)
        if radius < 1e-9:
            return None
        a0 = cv.angle_of(center, start)
        sweep = (cv.angle_of(center, end) - a0) % TWO_PI
        if sweep < 1e-6:
            return None
        return center, radius, a0, sweep

    def build(self, points: list[Where]) -> None:
        self.ws.add_center_arc_slot(points[0], _pos(points[1]), _pos(points[2]), self._width(_pos(points[3]), points))


# -- split entity ---------------------------------------------------------------------------------------------


class SplitEntityTool(Tool):
    """分割圖元: click a line, arc or spline where it should be cut."""

    name = "split_entity"
    label = "分割圖元"

    @property
    def prompt(self) -> str:
        return "點選直線、圓弧或雲形線上要分割的位置（圓請先用修剪切開）"

    def move(self, p: Pointer) -> None:
        self.ws.hover = pick(self.ws.sketch, p.pos, p.tol, CURVE_KINDS)

    def cancel(self) -> bool:
        had = self.ws.hover is not None
        self.ws.hover = None
        return had

    def click(self, p: Pointer) -> None:
        self.message = ""
        target = pick(self.ws.sketch, p.pos, p.tol, CURVE_KINDS)
        if target is None:
            self.message = "這裡沒有可分割的直線、圓弧或雲形線"
            return
        try:
            self.ws.split_entity(target, p.pos)
        except SketchError as exc:
            self._fail(exc)
            return
        self.ws.hover = None


# -- equation and intersection curves -------------------------------------------------------------------------


class EquationCurveTool(Tool):
    """方程式曲線: type the equation in the panel and press 建立; with an equation curve selected 更新 changes it."""

    name = "equation_curve"
    label = "方程式曲線"
    option_defs = (
        Option("kind", "型式", "choice", "explicit", choices=(("explicit", "函數 y = f(x)"), ("parametric", "參數式 x(t)、y(t)"))),
        Option("expr", "y(x) 運算式", "str", "10*sin(x*6)"),
        Option("x", "x(t) 運算式", "str", "20*cos(t)"),
        Option("y", "y(t) 運算式", "str", "20*sin(t)"),
        Option("start", "起點", "float", 0.0),
        Option("end", "終點", "float", 100.0),
    )

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.finished = False
        self._target: str | None = None

    def begin(self) -> None:
        self._target = None
        for entity_id in self.ws.selection:
            source = self.ws.equation_source(entity_id) if entity_id in self.ws.sketch.entities else None
            if source is not None:
                self._target = entity_id
                self.options["kind"] = source["kind"]
                for key in ("expr", "x", "y"):
                    if key in source:
                        self.options[key] = str(source[key])
                self.options["start"], self.options["end"] = float(source["start"]), float(source["end"])
                break

    @property
    def prompt(self) -> str:
        if self._target:
            return "已選取一條方程式曲線：改完式子後按「更新所選曲線」；或按「建立新曲線」另做一條"
        return "在左側輸入式子與範圍（變數 x 或 t；sin、cos 用「度」；可用 sqrt、pi 與全域參數），再按「建立曲線」"

    def actions(self) -> list[tuple[str, str]]:
        return [("create", "建立新曲線" if self._target else "建立曲線"), *([("update", "更新所選曲線")] if self._target else [])]

    def spec(self) -> dict:
        kind = str(self.options["kind"])
        spec: dict = {"kind": kind, "start": float(self.options["start"]), "end": float(self.options["end"])}  # type: ignore[arg-type]
        if kind == "explicit":
            spec["expr"] = str(self.options["expr"])
        else:
            spec["x"], spec["y"] = str(self.options["x"]), str(self.options["y"])
        return spec

    def invoke(self, key: str) -> None:
        self.message = ""
        try:
            if key == "update" and self._target:
                self.ws.replace_equation_curve(self._target, self.spec())
            elif key == "create":
                self.ws.add_equation_curve(self.spec())
            else:
                return
        except SketchError as exc:
            self._fail(exc)
            return
        self.message = f"已建立方程式曲線：{equation.describe(equation.make_source(self.spec()))}"
        self.finished = True


class IntersectionCurveTool(Tool):
    """交叉曲線: where the sketch plane cuts the model, as linked curves."""

    name = "intersection_curve"
    label = "交叉曲線"

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.finished = False

    @property
    def prompt(self) -> str:
        faces = self.ws.selected_model_faces()
        if faces:
            return f"已選取 {len(faces)} 個模型的面：可只對這些面求交，或對整個模型求交（求出的曲線會隨模型更新）"
        return "按「建立交叉曲線」把草圖平面與模型相交的線轉成草圖圖元（會隨模型更新）；先在 3D 視窗選取面可只對那些面求交"

    def actions(self) -> list[tuple[str, str]]:
        faces = self.ws.selected_model_faces()
        if faces:
            return [("faces", f"只對選取的 {len(faces)} 個面求交"), ("create", "對整個模型求交")]
        return [("create", "建立交叉曲線")]

    def invoke(self, key: str) -> None:
        if key not in ("create", "faces"):
            return
        self.message = ""
        spec = None
        if key == "faces":
            faces = self.ws.selected_model_faces()
            spec = faces[0] if len(faces) == 1 else faces
        try:
            made = self.ws.add_intersection_curves(spec)
        except SketchError as exc:
            self._fail(exc)
            return
        self.message = f"已建立 {len(made)} 條交叉曲線"
        self.finished = True


# -- sketch picture --------------------------------------------------------------------------------------------


class PictureTool(Tool):
    """草圖圖片: put an image on the plane to trace; the settings edit the current picture, a click moves it."""

    name = "sketch_picture"
    label = "草圖圖片"
    option_defs = (
        Option("x", "中心 X", "float", 0.0, "mm"),
        Option("y", "中心 Y", "float", 0.0, "mm"),
        Option("width", "寬度", "float", 100.0, "mm", minimum=0.001),
        Option("angle", "旋轉角度", "float", 0.0, "°"),
        Option("opacity", "不透明度（0～1）", "float", 0.5, minimum=0.0),
    )

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.current: str | None = None

    def begin(self) -> None:
        pictures = self.ws.pictures
        if pictures:
            self._load(next(reversed(pictures)))

    def _load(self, picture_id: str) -> None:
        record = self.ws.pictures[picture_id]
        self.current = picture_id
        for key in ("x", "y", "width", "angle", "opacity"):
            self.options[key] = float(record[key])

    @property
    def prompt(self) -> str:
        if self.current is None:
            return "按「選擇圖片…」挑一個 PNG／JPG 檔，放在草圖平面上當描圖底圖"
        name = self.ws.pictures[self.current]["name"]
        return f"正在調整「{name}」：改左側欄位，或在圖面點一下把圖片中心移到那裡"

    def actions(self) -> list[tuple[str, str]]:
        buttons = [("add", "選擇圖片…")]
        if self.current is not None:
            buttons += [("next", "切換下一張"), ("toggle", "隱藏／顯示"), ("remove", "刪除這張圖片")]
        return buttons

    def option_changed(self, key: str) -> None:
        if self.current is None or self.current not in self.ws.pictures:
            return
        record = self.ws.pictures[self.current]
        value = float(self.options[key])  # type: ignore[arg-type]
        changes: dict = {key: value}
        if key == "width":  # the height follows (the aspect ratio stays)
            changes["height"] = record["height"] * value / record["width"]
        try:
            self.ws.set_picture(self.current, **changes)
        except SketchError as exc:
            self._fail(exc)
            self._load(self.current)

    def click(self, p: Pointer) -> None:
        if self.current is None or self.current not in self.ws.pictures:
            return
        self.options["x"], self.options["y"] = p.pos
        try:
            self.ws.set_picture(self.current, x=p.pos[0], y=p.pos[1])
        except SketchError as exc:
            self._fail(exc)

    def invoke(self, key: str) -> None:
        self.message = ""
        try:
            if key == "add":
                found = self.ws.ask_image() if self.ws.ask_image is not None else None
                if found is None:
                    return
                data, name = found
                picture_id = self.ws.add_picture(
                    data, name=name, x=float(self.options["x"]), y=float(self.options["y"]),  # type: ignore[arg-type]
                    width=float(self.options["width"]), angle=float(self.options["angle"]),  # type: ignore[arg-type]
                    opacity=float(self.options["opacity"]),  # type: ignore[arg-type]
                )
                self._load(picture_id)
            elif key == "next" and self.current is not None:
                ids = list(self.ws.pictures)
                self._load(ids[(ids.index(self.current) + 1) % len(ids)])
            elif key == "toggle" and self.current is not None:
                self.ws.set_picture(self.current, visible=not self.ws.pictures[self.current].get("visible", True))
            elif key == "remove" and self.current is not None:
                self.ws.remove_picture(self.current)
                self.current = None
                if self.ws.pictures:
                    self._load(next(reversed(self.ws.pictures)))
        except SketchError as exc:
            self._fail(exc)


# -- blocks -----------------------------------------------------------------------------------------------------


class MakeBlockTool(Tool):
    """製作區塊: the selected entities become a block; one instance stays where they were."""

    name = "make_block"
    label = "製作區塊"
    option_defs = (Option("name", "區塊名稱", "str", ""),)

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.finished = False

    @property
    def prompt(self) -> str:
        count = len(self.ws.selected_entities())
        if not count:
            return "先在圖面選取要做成區塊的圖元（用選取工具框選），再按「製作區塊」"
        return f"已選取 {count} 個圖元；輸入名稱後按「製作區塊」"

    def actions(self) -> list[tuple[str, str]]:
        return [("make", "製作區塊")]

    def invoke(self, key: str) -> None:
        if key != "make":
            return
        self.message = ""
        ids = self.ws.selected_entities()
        try:
            block, _inst = self.ws.make_block(ids, str(self.options["name"]))
        except SketchError as exc:
            self._fail(exc)
            return
        self.message = f"已製作區塊「{self.ws.blocks[block]['name']}」，可用「插入區塊」放置更多實例"
        self.finished = True


class InsertBlockTool(Tool):
    """插入區塊: click to place another instance of a block."""

    name = "insert_block"
    label = "插入區塊"

    def __init__(self, ws: SketchWorkspace) -> None:
        choices = tuple((bid, str(b["name"])) for bid, b in ws.blocks.items())
        self.option_defs = (
            Option("block", "區塊", "choice", choices[0][0] if choices else "", choices=choices),
            Option("angle", "旋轉角度", "float", 0.0, "°"),
            Option("scale", "縮放", "float", 1.0, minimum=0.001),
        )
        super().__init__(ws)
        self.cursor: Vec2 | None = None

    @property
    def prompt(self) -> str:
        if not self.option_defs[0].choices:
            return "這張草圖還沒有區塊：先選取圖元並用「製作區塊」做一個"
        return "點選要放置區塊的位置（可連續放置，Esc 結束）；旋轉與縮放在左側設定"

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos

    def click(self, p: Pointer) -> None:
        self.message = ""
        block = str(self.options["block"])
        if not block:
            self.message = "還沒有區塊可以插入"
            return
        snap = self._snap(p)
        x, y = snap.xy if snap is not None else p.pos
        try:
            self.ws.insert_block(block, x, y, float(self.options["angle"]), float(self.options["scale"]))  # type: ignore[arg-type]
        except SketchError as exc:
            self._fail(exc)

    def preview(self) -> list[list[Vec2]]:
        block = str(self.options["block"])
        if self.cursor is None or not block or len(self.ws.sketch.entities) > 600:
            return []
        trial = copy.deepcopy(self.ws.sketch)
        try:
            inst = extras.add_instance(trial, block, self.cursor[0], self.cursor[1], float(self.options["angle"]), float(self.options["scale"]))  # type: ignore[arg-type]
            expanded = trial.expanded()
        except SketchError:
            return []
        from shincad.gui.sketch.geometry2d import entity_polylines
        from shincad.sketch.model import Point

        lines: list[list[Vec2]] = []
        for entity_id, entity in expanded.entities.items():
            if entity_id.startswith(f"{inst}~") and not isinstance(entity, Point):
                lines.extend(entity_polylines(expanded, entity_id))
        return lines

    def cancel(self) -> bool:
        had = self.cursor is not None
        self.cursor = None
        return had


class _InstanceTool(Tool):
    """Base of the tools that act on the block instance under the pointer (or on a selected one)."""

    def _instance_at(self, p: Pointer) -> str | None:
        ws = self.ws
        hit = pick(ws.sketch.expanded(), p.pos, p.tol) if ws.sketch.instances else None
        return ws.instance_of(hit) if hit else None

    def _selected_instance(self) -> str | None:
        for entity_id in self.ws.selection:
            inst = self.ws.instance_of(entity_id)
            if inst:
                return inst
        return None

    def move(self, p: Pointer) -> None:
        inst = self._instance_at(p)
        self.ws.hover = self.ws.instances[inst]["anchor"] if inst else None

    def cancel(self) -> bool:
        had = self.ws.hover is not None
        self.ws.hover = None
        return had


class EditBlockTool(_InstanceTool):
    """編輯區塊: open the block of an instance; 確認 (or the button) stores it and every instance follows."""

    name = "edit_block"
    label = "編輯區塊"

    @property
    def prompt(self) -> str:
        if self.ws.block_editing:
            return "正在編輯區塊：用其他工具修改圖元，完成後按「完成區塊編輯」（或「確認」）；所有實例會一起更新"
        return "點選一個區塊實例（它的線或原點），或先選取再按「編輯所選區塊」"

    def actions(self) -> list[tuple[str, str]]:
        if self.ws.block_editing:
            return [("finish", "完成區塊編輯"), ("abandon", "放棄變更")]
        return [("edit", "編輯所選區塊")]

    def _open(self, inst: str) -> None:
        self.ws.hover = None
        self.ws.begin_block_edit(self.ws.instances[inst]["block"])

    def click(self, p: Pointer) -> None:
        self.message = ""
        if self.ws.block_editing:
            return
        inst = self._instance_at(p)
        if inst is None:
            self.message = "這裡沒有區塊實例"
            return
        try:
            self._open(inst)
        except SketchError as exc:
            self._fail(exc)

    def move(self, p: Pointer) -> None:
        if not self.ws.block_editing:
            super().move(p)

    def invoke(self, key: str) -> None:
        self.message = ""
        try:
            if key == "edit":
                inst = self._selected_instance()
                if inst is None:
                    self.message = "請先選取一個區塊實例"
                    return
                self._open(inst)
            elif key == "finish":
                self.ws.finish_block_edit()
                self.message = "已更新區塊與所有實例"
            elif key == "abandon":
                self.ws.cancel_block_edit()
        except SketchError as exc:
            self._fail(exc)


class ExplodeBlockTool(_InstanceTool):
    """分解區塊: turn an instance into ordinary entities."""

    name = "explode_block"
    label = "分解區塊"

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.finished = False

    @property
    def prompt(self) -> str:
        return "點選要分解的區塊實例，或先選取再按「分解所選區塊」（分解後成為一般圖元，不再隨區塊更新）"

    def actions(self) -> list[tuple[str, str]]:
        return [("explode", "分解所選區塊")]

    def _explode(self, inst: str) -> None:
        self.ws.hover = None
        made = self.ws.explode_block(inst)
        self.message = f"已分解成 {len(made)} 個圖元"

    def click(self, p: Pointer) -> None:
        self.message = ""
        inst = self._instance_at(p)
        if inst is None:
            self.message = "這裡沒有區塊實例"
            return
        try:
            self._explode(inst)
        except SketchError as exc:
            self._fail(exc)

    def invoke(self, key: str) -> None:
        if key != "explode":
            return
        self.message = ""
        inst = self._selected_instance()
        if inst is None:
            self.message = "請先選取一個區塊實例"
            return
        try:
            self._explode(inst)
        except SketchError as exc:
            self._fail(exc)


TOOLS: dict[str, Callable[[SketchWorkspace], Tool]] = {
    "slot_center": CenterSlotTool,
    "slot_arc3": ArcSlotTool,
    "slot_arc_center": CenterArcSlotTool,
    "split_entity": SplitEntityTool,
    "equation_curve": EquationCurveTool,
    "intersection_curve": IntersectionCurveTool,
    "sketch_picture": PictureTool,
    "make_block": MakeBlockTool,
    "insert_block": InsertBlockTool,
    "edit_block": EditBlockTool,
    "explode_block": ExplodeBlockTool,
}
