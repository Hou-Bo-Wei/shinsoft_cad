"""Graphics scene of a drawing sheet: primitives become vector items (paper mm, y flipped), plus the view widget."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsItemGroup,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QWidget,
)

from shincad.drawing.prims import Prim, SheetRender

SCREEN_COLORS = {
    "VISIBLE": "#1a1a1a", "HIDDEN": "#6b7280", "CENTER": "#c0392b", "DIMENSIONS": "#1d4e89", "HATCH": "#4b5563",
    "TEXT": "#111111", "BORDER": "#111111", "TABLE": "#111111", "DANGLING": "#8a7a1e",
}
SELECTED_COLOR = "#0b5fff"
HOVER_COLOR = "#e8820c"
#: Dash patterns in units of the pen width.
_DASHES = {"dashed": [12.0, 6.0], "center": [48.0, 10.0, 8.0, 10.0]}
_FONT_PX = 100
_CAP = 0.72  # cap height of the font as a fraction of its pixel size
_font: QFont | None = None


def _text_font() -> QFont:
    global _font
    if _font is None:
        _font = QFont("Microsoft JhengHei")
        _font.setPixelSize(_FONT_PX)
        _font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return _font


def text_path(prim: Prim) -> QPainterPath:
    """Outline of the text placed on the sheet (scene coordinates: y down)."""
    path = QPainterPath()
    path.addText(0.0, 0.0, _text_font(), prim.text)
    width = path.boundingRect().width() if not path.isEmpty() else 0.0
    k = prim.height / (_FONT_PX * _CAP)
    v, h = prim.anchor[0], prim.anchor[1]
    dx = {"l": 0.0, "c": -width / 2, "r": -width}[h]
    dy = {"b": 0.0, "m": _FONT_PX * _CAP / 2, "t": _FONT_PX * _CAP}[v]
    transform = QTransform()
    px, py = prim.pts[0]
    transform.translate(px, -py)
    transform.rotate(-prim.rotation)
    transform.scale(k, k)
    transform.translate(dx, dy)
    return transform.map(path)


def _arc_path(prim: Prim) -> QPainterPath:
    cx, cy = prim.pts[0]
    r = prim.r
    sweep = (prim.a1 - prim.a0) % 360.0 or 360.0
    path = QPainterPath()
    path.arcMoveTo(QRectF(cx - r, -cy - r, 2 * r, 2 * r), prim.a0)
    path.arcTo(QRectF(cx - r, -cy - r, 2 * r, 2 * r), prim.a0, sweep)
    return path


class SheetScene(QGraphicsScene):
    """One rendered sheet. Items of a view live in a group (so a view moves as a whole); every owner has a sub-group."""

    def __init__(self, parent=None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.render_data: SheetRender | None = None
        self.print_mode = False
        self.selected: set[str] = set()
        self.hover: str = ""
        self.layer_colors: dict[str, str] = {}
        self.view_groups: dict[str, QGraphicsItemGroup] = {}
        self.owner_groups: dict[tuple[str, str], QGraphicsItemGroup] = {}
        self._preview: list[QGraphicsItem] = []

    # -- content -------------------------------------------------------------------------------------

    def load(self, render: SheetRender | None, *, print_mode: bool = False) -> None:
        """Replace the scene content with ``render`` (selection and hover are kept)."""
        self.render_data = render
        self.print_mode = print_mode
        self.layer_colors = {name: layer.get("color", "#000000") for name, layer in (render.layers.items() if render is not None else ())}
        self._build()

    def refresh_colors(self) -> None:
        self._build()

    def _build(self) -> None:
        self.clear()
        self._preview = []
        self.view_groups = {}
        self.owner_groups = {}
        render = self.render_data
        if render is None:
            return
        w, h = render.width, render.height
        margin = 0.0 if self.print_mode else 30.0
        self.setSceneRect(QRectF(-margin, -h - margin, w + 2 * margin, h + 2 * margin))
        if not self.print_mode:
            shadow = self.addRect(QRectF(3, -h + 3, w, h), QPen(Qt.PenStyle.NoPen), QBrush(QColor(0, 0, 0, 40)))
            shadow.setZValue(-3)
        paper = self.addRect(QRectF(0, -h, w, h), QPen(QColor("#999999"), 0.2) if not self.print_mode else QPen(Qt.PenStyle.NoPen), QBrush(Qt.GlobalColor.white))
        paper.setZValue(-2)
        order = {"HATCH": 0, "TABLE": 1, "BORDER": 1, "HIDDEN": 2, "VISIBLE": 3, "CENTER": 4, "DIMENSIONS": 5, "DANGLING": 5, "TEXT": 6}
        for prim in sorted(render.prims, key=lambda p: order.get(p.layer, 3)):
            item = self._item_for(prim)
            if item is None:
                continue
            if prim.owner in render.dangling:
                item.setToolTip(f"懸置：{render.dangling[prim.owner]}")
            self._owner_group(prim).addToGroup(item)

    def _owner_group(self, prim: Prim) -> QGraphicsItemGroup:
        parent: QGraphicsItemGroup | None = None
        if prim.group:
            parent = self.view_groups.get(prim.group)
            if parent is None:
                parent = QGraphicsItemGroup()
                self.addItem(parent)
                self.view_groups[prim.group] = parent
        key = (prim.group, prim.owner)
        group = self.owner_groups.get(key)
        if group is None:
            group = QGraphicsItemGroup()
            if parent is not None:
                parent.addToGroup(group)
            else:
                self.addItem(group)
            self.owner_groups[key] = group
        return group

    def _color(self, prim: Prim) -> QColor:
        if prim.owner == "preview":
            return QColor(HOVER_COLOR)
        if self.print_mode:
            return QColor("#000000") if prim.layer != "HIDDEN" else QColor("#222222")
        if prim.owner and prim.owner in self.selected:
            return QColor(SELECTED_COLOR)
        if prim.owner and prim.owner == self.hover:
            return QColor(HOVER_COLOR)
        return QColor(SCREEN_COLORS.get(prim.layer) or self.layer_colors.get(prim.layer, "#000000"))

    def _pen(self, prim: Prim) -> QPen:
        pen = QPen(self._color(prim))
        pen.setWidthF(max(prim.width, 0.05))
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if prim.style in _DASHES:
            pen.setDashPattern(_DASHES[prim.style])
        return pen

    def _item_for(self, prim: Prim) -> QGraphicsItem | None:
        kind = prim.kind
        if kind == "line":
            (x1, y1), (x2, y2) = prim.pts
            item: QGraphicsItem = QGraphicsLineItem(x1, -y1, x2, -y2)
            item.setPen(self._pen(prim))  # type: ignore[attr-defined]
        elif kind == "poly":
            path = QPainterPath()
            path.moveTo(prim.pts[0][0], -prim.pts[0][1])
            for x, y in prim.pts[1:]:
                path.lineTo(x, -y)
            if prim.closed:
                path.closeSubpath()
            item = QGraphicsPathItem(path)
            item.setPen(self._pen(prim))  # type: ignore[attr-defined]
        elif kind == "circle":
            (cx, cy), r = prim.pts[0], prim.r
            item = QGraphicsEllipseItem(cx - r, -cy - r, 2 * r, 2 * r)
            item.setPen(self._pen(prim))  # type: ignore[attr-defined]
        elif kind == "arc":
            item = QGraphicsPathItem(_arc_path(prim))
            item.setPen(self._pen(prim))  # type: ignore[attr-defined]
        elif kind == "solid":
            item = QGraphicsPolygonItem(QPolygonF([QPointF(x, -y) for x, y in prim.pts]))
            color = self._color(prim)
            item.setPen(QPen(Qt.PenStyle.NoPen))  # type: ignore[attr-defined]
            item.setBrush(QBrush(color))  # type: ignore[attr-defined]
        elif kind == "fill":  # 帶邊線塗彩: all triangles of a face at one shade as one path (no seams between them)
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.WindingFill)
            for i in range(0, len(prim.pts) - 2, 3):
                path.addPolygon(QPolygonF([QPointF(x, -y) for x, y in prim.pts[i:i + 3]]))
                path.closeSubpath()
            item = QGraphicsPathItem(path)
            item.setPen(QPen(Qt.PenStyle.NoPen))  # type: ignore[attr-defined]
            item.setBrush(QBrush(QColor(prim.text)))  # type: ignore[attr-defined]
        elif kind == "image":  # a picture of the sheet format (logo)
            entry = self.render_data.images.get(prim.text) if self.render_data is not None else None
            pixmap = QPixmap()
            if entry is None or not pixmap.loadFromData(entry[0]) or pixmap.isNull():
                return None
            (x0, y0), (x1, y1) = prim.pts
            item = QGraphicsPixmapItem(pixmap)
            item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)  # type: ignore[attr-defined]
            item.setTransform(QTransform.fromScale(abs(x1 - x0) / pixmap.width(), abs(y1 - y0) / pixmap.height()))
            item.setPos(min(x0, x1), -max(y0, y1))
        elif kind == "text":
            if not prim.text:
                return None
            item = QGraphicsPathItem(text_path(prim))
            item.setPen(QPen(Qt.PenStyle.NoPen))  # type: ignore[attr-defined]
            item.setBrush(QBrush(self._color(prim)))  # type: ignore[attr-defined]
        else:
            return None
        return item

    # -- selection / hover ---------------------------------------------------------------------------

    def set_selected(self, owners: set[str]) -> None:
        if owners != self.selected:
            self.selected = set(owners)
            self._build()

    def set_hover(self, owner: str) -> None:
        if owner != self.hover:
            self.hover = owner
            self._build()

    # -- tool previews ---------------------------------------------------------------------------------

    def clear_preview(self) -> None:
        for item in self._preview:
            self.removeItem(item)
        self._preview = []

    def add_preview_line(self, a: tuple[float, float], b: tuple[float, float], color: str = HOVER_COLOR) -> None:
        item = self.addLine(a[0], -a[1], b[0], -b[1], QPen(QColor(color), 0.35, Qt.PenStyle.DashLine))
        item.setZValue(50)
        self._preview.append(item)

    def add_preview_circle(self, c: tuple[float, float], r: float, color: str = HOVER_COLOR) -> None:
        item = self.addEllipse(c[0] - r, -c[1] - r, 2 * r, 2 * r, QPen(QColor(color), 0.35, Qt.PenStyle.DashLine))
        item.setZValue(50)
        self._preview.append(item)

    def add_preview_rect(self, x0: float, y0: float, x1: float, y1: float, color: str = HOVER_COLOR) -> None:
        item = self.addRect(QRectF(x0, -y1, x1 - x0, y1 - y0), QPen(QColor(color), 0.35, Qt.PenStyle.DashLine))
        item.setZValue(50)
        self._preview.append(item)

    def add_preview_prims(self, prims: list[Prim]) -> None:
        for prim in prims:
            item = self._item_for(replace(prim, owner="preview"))
            if item is not None:
                item.setZValue(50)
                self.addItem(item)
                self._preview.append(item)

    def add_preview_dot(self, p: tuple[float, float], color: str = HOVER_COLOR) -> None:
        item = QGraphicsRectItem(p[0] - 0.8, -p[1] - 0.8, 1.6, 1.6)
        item.setPen(QPen(QColor(color), 0.3))
        item.setBrush(QBrush(QColor(color)))
        item.setZValue(51)
        self.addItem(item)
        self._preview.append(item)


class DrawingView(QGraphicsView):
    """Pan (middle button), zoom (wheel, under the cursor) and tool events in paper millimetres (y up)."""

    #: Left button events: kind ("press" / "move" / "release" / "double"), x, y (mm, y up), modifiers.
    mouse_event = Signal(str, float, float, object)
    key_pressed = Signal(object)

    def __init__(self, scene: SheetScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setBackgroundBrush(QBrush(QColor("#7d8590")))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._panning = False
        self._pan_last = QPointF()
        self.fit_pending = True

    def sheet_point(self, pos) -> tuple[float, float]:  # type: ignore[no-untyped-def]
        p = self.mapToScene(pos)
        return (p.x(), -p.y())

    @property
    def mm_per_pixel(self) -> float:
        return 1.0 / max(self.transform().m11(), 1e-9)

    def fit_sheet(self) -> None:
        scene = self.scene()
        assert isinstance(scene, SheetScene)
        if scene.render_data is None:
            return
        rect = QRectF(0, -scene.render_data.height, scene.render_data.width, scene.render_data.height)
        self.fitInView(rect.adjusted(-8, -8, 8, 8), Qt.AspectRatioMode.KeepAspectRatio)
        self.fit_pending = False

    def zoom_by(self, factor: float) -> None:
        self.scale(factor, factor)

    def wheelEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        delta = event.angleDelta().y()
        if delta:
            self.zoom_by(1.15 ** (delta / 120.0))
            self.fit_pending = False
        event.accept()

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        if self.fit_pending:
            self.fit_sheet()

    def mousePressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_last = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            x, y = self.sheet_point(event.position().toPoint())
            self.mouse_event.emit("press", x, y, event.modifiers())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.LeftButton:
            x, y = self.sheet_point(event.position().toPoint())
            self.mouse_event.emit("double", x, y, event.modifiers())
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._panning:
            delta = event.position() - self._pan_last
            self._pan_last = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(delta.y()))
            event.accept()
            return
        x, y = self.sheet_point(event.position().toPoint())
        self.mouse_event.emit("move", x, y, event.modifiers())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.MiddleButton and self._panning:
            self._panning = False
            self.unsetCursor()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            x, y = self.sheet_point(event.position().toPoint())
            self.mouse_event.emit("release", x, y, event.modifiers())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.key_pressed.emit(event)
        if not event.isAccepted():
            super().keyPressEvent(event)


def distance_to_prim(prim: Prim, x: float, y: float) -> float:
    """Distance (mm) from a sheet point to the prim's outline (text: to its box; solids: 0 inside)."""
    kind = prim.kind
    if kind == "line":
        return _seg(prim.pts[0], prim.pts[1], x, y)
    if kind == "poly":
        pts = list(prim.pts) + ([prim.pts[0]] if prim.closed else [])
        return min((_seg(a, b, x, y) for a, b in zip(pts, pts[1:])), default=math.inf)
    if kind == "circle":
        return abs(math.dist(prim.pts[0], (x, y)) - prim.r)
    if kind == "arc":
        cx, cy = prim.pts[0]
        ang = math.degrees(math.atan2(y - cy, x - cx)) % 360.0
        sweep = (prim.a1 - prim.a0) % 360.0 or 360.0
        if (ang - prim.a0) % 360.0 <= sweep:
            return abs(math.dist((cx, cy), (x, y)) - prim.r)
        return min(
            math.dist((cx + prim.r * math.cos(math.radians(a)), cy + prim.r * math.sin(math.radians(a))), (x, y))
            for a in (prim.a0, prim.a1)
        )
    if kind == "text":
        px, py = prim.pts[0]
        width = len(prim.text) * prim.height * 0.7
        h = prim.height
        left = px - {"l": 0.0, "c": width / 2, "r": width}[prim.anchor[1]]
        bottom = py - {"b": 0.0, "m": h / 2, "t": h}[prim.anchor[0]]
        dx = max(left - x, 0.0, x - (left + width))
        dy = max(bottom - y, 0.0, y - (bottom + h))
        return math.hypot(dx, dy)
    if kind == "solid":
        return min((_seg(a, b, x, y) for a, b in zip(prim.pts, prim.pts[1:] + prim.pts[:1])), default=math.inf)
    return math.inf


def _seg(a, b, x: float, y: float) -> float:  # type: ignore[no-untyped-def]
    dx, dy = b[0] - a[0], b[1] - a[1]
    n2 = dx * dx + dy * dy
    if n2 < 1e-12:
        return math.hypot(x - a[0], y - a[1])
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / n2))
    return math.hypot(x - (a[0] + t * dx), y - (a[1] + t * dy))


def pick_owner(render: SheetRender | None, x: float, y: float, tol: float, accept: Callable[[str], bool] | None = None) -> str:
    """The owner of the prim nearest to the point (annotations beat view lines); '' when nothing is within ``tol``."""
    if render is None:
        return ""
    best: tuple[float, int, str] | None = None
    priority = {
        "dim": 0, "balloon": 0, "note": 0, "anno": 0, "dsk": 0, "ftext": 0, "fline": 0, "fimg": 0, "mark": 1, "table": 1, "viewline": 1, "view": 2,
    }
    for prim in render.prims:
        if not prim.owner or prim.owner == "frame":
            continue
        if accept is not None and not accept(prim.owner):
            continue
        d = distance_to_prim(prim, x, y)
        if d > tol:
            continue
        rank = priority.get(prim.owner.split(":")[0], 3)
        key = (rank, d)
        if best is None or key < (best[1], best[0]):
            best = (d, rank, prim.owner)
    return best[2] if best else ""


def owner_at_box(render: SheetRender | None, x: float, y: float) -> str:
    """The view whose drawing box contains the point (SolidWorks selects a view by clicking inside its boundary)."""
    if render is None:
        return ""
    best: tuple[float, str] | None = None
    for view_id, (x0, y0, x1, y1) in render.view_boxes.items():
        if x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2:
            area = (x1 - x0) * (y1 - y0)
            if best is None or area < best[0]:
                best = (area, f"view:{view_id}")
    return best[1] if best else ""
