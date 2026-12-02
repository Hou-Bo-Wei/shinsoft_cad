"""Sketch text (文字): glyph outlines of a ``Text`` entity, computed with OpenCASCADE (no Qt).

A ``Text`` entity holds the string and its style; the outlines are rebuilt from the system's TrueType
fonts whenever they are needed (extrusion, drawing in the sketch editor, bounding boxes). The default font is
Microsoft JhengHei (微軟正黑體); characters the chosen font does not have (Chinese in a Latin font, ...) fall back
to the next font of ``FALLBACK_FONTS`` that has them, so Traditional Chinese always renders when any CJK font is
installed.

Coordinates are sketch coordinates (the glyph origin of the first line sits on the baseline at the anchor point,
y up). Text laid out along a curve (``Text.curve``) is placed glyph by glyph: each glyph keeps its shape and is
moved and turned to the tangent of the curve.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Any

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.Font import Font_FontAspect, Font_FontMgr
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.NCollection import NCollection_Utf8String
from OCP.StdPrs import StdPrs_BRepFont
from OCP.TopAbs import TopAbs_REVERSED
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from .errors import SketchError

if TYPE_CHECKING:  # pragma: no cover
    from .model import Sketch, Text

__all__ = [
    "DEFAULT_FONT",
    "FALLBACK_FONTS",
    "available_fonts",
    "font_has_glyph",
    "text_bbox",
    "text_faces",
    "text_loops",
]

DEFAULT_FONT = "Microsoft JhengHei"
#: Tried in this order for characters the chosen font lacks (the first installed font that has the glyph wins).
FALLBACK_FONTS = ("Microsoft JhengHei", "Microsoft YaHei", "MingLiU", "SimSun", "Arial", "Segoe UI")

_ITALIC_SHEAR = 0.2126  # tan(12 deg): synthetic italic for fonts without an italic file
_DEFLECTION_RATIO = 0.01  # outline polyline deflection relative to the text height
_MAX_CHARS = 2000

_lock = threading.RLock()
_system_fonts: dict[str, Any] | None = None
_font_cache: "OrderedDict[tuple, StdPrs_BRepFont]" = OrderedDict()
_cmap_cache: dict[tuple[str, int], frozenset[int] | None] = {}
_FONT_CACHE_MAX = 24

_ASPECTS = {
    (False, False): Font_FontAspect.Font_FontAspect_Regular,
    (True, False): Font_FontAspect.Font_FontAspect_Bold,
    (False, True): Font_FontAspect.Font_FontAspect_Italic,
    (True, True): Font_FontAspect.Font_FontAspect_BoldItalic,
}


def _fonts() -> dict[str, Any]:
    global _system_fonts
    with _lock:
        if _system_fonts is None:
            found: dict[str, Any] = {}
            for font in Font_FontMgr.GetInstance_s().GetAvailableFonts():
                found.setdefault(font.FontName().ToCString(), font)
            _system_fonts = found
        return _system_fonts


def available_fonts() -> list[str]:
    """Family names of the installed fonts, the default font first."""
    names = sorted(_fonts(), key=str.casefold)
    if DEFAULT_FONT in names:
        names.remove(DEFAULT_FONT)
        names.insert(0, DEFAULT_FONT)
    return names


def _find_font(family: str, bold: bool, italic: bool) -> tuple[str, int, bool] | None:
    """``(file, face id, needs synthetic italic)`` of ``family`` or None when it is not installed."""
    system = _fonts().get(family)
    if system is None:
        return None
    synthetic = False
    aspect = _ASPECTS[(bold, italic)]
    if not system.HasFontAspect(aspect):
        if italic and system.HasFontAspect(_ASPECTS[(bold, False)]):
            aspect, synthetic = _ASPECTS[(bold, False)], True
        elif system.HasFontAspect(_ASPECTS[(False, italic)]):
            aspect = _ASPECTS[(False, italic)]
        else:
            aspect, synthetic = _ASPECTS[(False, False)], italic
    path = system.FontPath(aspect).ToCString() or system.FontPathAny(aspect).ToCString()
    if not path:
        return None
    return path, int(system.FontFaceId(aspect)), synthetic


def _brep_font(path: str, face_id: int, size: float, width: float) -> StdPrs_BRepFont:
    key = (path, face_id, round(size, 6), round(width, 6))
    with _lock:
        font = _font_cache.get(key)
        if font is not None:
            _font_cache.move_to_end(key)
            return font
        font = StdPrs_BRepFont(NCollection_Utf8String(path), float(size), int(face_id))
        font.SetWidthScaling(float(width))
        _font_cache[key] = font
        while len(_font_cache) > _FONT_CACHE_MAX:
            _font_cache.popitem(last=False)
        return font


def font_has_glyph(family: str, char: str) -> bool:
    """True when the installed font ``family`` can draw ``char``."""
    found = _find_font(family, False, False)
    if found is None:
        return False
    path, face_id, _ = found
    return _brep_font(path, face_id, 10.0, 1.0).FTFont().HasSymbol(char)


class _Face:
    """One font file chosen for a run of characters."""

    def __init__(self, path: str, face_id: int, synthetic: bool, size: float, width: float) -> None:
        self.font = _brep_font(path, face_id, size, width)
        self.synthetic = synthetic

    def has(self, char: str) -> bool:
        return bool(self.font.FTFont().HasSymbol(char))


def _chain(family: str, bold: bool, italic: bool, size: float, width: float) -> list[_Face]:
    names = [family or DEFAULT_FONT, *FALLBACK_FONTS]
    chain: list[_Face] = []
    seen: set[tuple[str, int]] = set()
    for name in names:
        found = _find_font(name, bold, italic)
        if found is None or (found[0], found[1]) in seen:
            continue
        seen.add((found[0], found[1]))
        chain.append(_Face(found[0], found[1], found[2], size, width))
    if not chain:  # no listed font is installed: any installed one
        for name in _fonts():
            found = _find_font(name, bold, italic)
            if found is not None:
                chain.append(_Face(found[0], found[1], found[2], size, width))
                break
    if not chain:
        raise SketchError("系統找不到任何可用的 TrueType 字型，無法建立文字")
    return chain


def _pick(chain: list[_Face], char: str) -> _Face:
    return next((face for face in chain if face.has(char)), chain[0])


# -- placement ------------------------------------------------------------------------------------------------


def _transform(shape: Any, angle: float, dx: float, dy: float, shear: float = 0.0) -> Any:
    """``shape`` rotated by ``angle`` (rad) about the origin then moved by (dx, dy)."""
    if shear:
        matrix = cq.Matrix([[1.0, shear, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]])
        shape = shape.transformGeometry(matrix)
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), angle)
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(dx, dy, 0.0))
    move.Multiply(trsf)
    return cq.Shape.cast(BRepBuilderAPI_Transform(shape.wrapped, move, True).Shape())


def _faces_of(shape: Any) -> list[cq.Face]:
    return [face for face in shape.Faces() if face.Area() > 0.0]


class _Path:
    """Arc-length parametrised polyline with straight extensions beyond both ends."""

    def __init__(self, points: list[tuple[float, float]], closed: bool) -> None:
        pts = [points[0]]
        for p in points[1:]:
            if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-12:
                pts.append(p)
        if len(pts) < 2:
            raise SketchError("文字所沿的曲線長度為零")
        self.points = pts
        self.closed = closed
        self.cumulative = [0.0]
        for a, b in zip(pts, pts[1:]):
            self.cumulative.append(self.cumulative[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self.length = self.cumulative[-1]

    def locate(self, s: float) -> tuple[float, float, float]:
        """Point and tangent angle at arc length ``s`` (wrapping when closed, extending a tangent when open)."""
        if self.closed:
            s %= self.length
        cum, pts = self.cumulative, self.points
        if s <= 0.0:
            index, t = 0, s
        elif s >= self.length:
            index, t = len(pts) - 2, s - cum[-2]
        else:
            lo, hi = 0, len(cum) - 1
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if cum[mid] <= s:
                    lo = mid
                else:
                    hi = mid
            index, t = lo, s - cum[lo]
        a, b = pts[index], pts[index + 1]
        seg = cum[index + 1] - cum[index]
        ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
        return a[0] + ux * t, a[1] + uy * t, math.atan2(uy, ux)

    def project(self, x: float, y: float) -> float:
        """Arc length of the point of the path closest to (x, y)."""
        best, best_s = math.inf, 0.0
        for i, (a, b) in enumerate(zip(self.points, self.points[1:])):
            dx, dy = b[0] - a[0], b[1] - a[1]
            seg2 = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / seg2))
            d = math.hypot(a[0] + dx * t - x, a[1] + dy * t - y)
            if d < best:
                best, best_s = d, self.cumulative[i] + t * math.sqrt(seg2)
        return best_s


def _curve_path(sketch: "Sketch", curve_id: str, flip: bool) -> _Path:
    from .profiles import SketchProfileError, _curve_of

    try:
        entity = sketch.get(curve_id)
        curve = _curve_of(sketch, entity)  # type: ignore[arg-type]
    except (SketchError, SketchProfileError) as exc:
        raise SketchError(f"文字所沿的曲線 {curve_id} 無法使用：{exc}") from None
    if curve.kind == "line":
        pts = [curve.a, curve.b]
        closed = False
    elif curve.kind == "arc":
        steps = max(8, int(curve.sweep / (2.0 * math.pi) * 180) + 1)
        pts = [
            (curve.center[0] + curve.radius * math.cos(curve.a0 + curve.sweep * i / steps),
             curve.center[1] + curve.radius * math.sin(curve.a0 + curve.sweep * i / steps))
            for i in range(steps + 1)
        ]
        closed = curve.is_full_circle
    else:
        pts = list(curve.pts)
        closed = math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-9
    if flip:
        pts.reverse()
    return _Path(pts, closed)


# -- layout ----------------------------------------------------------------------------------------------------


def _line_glyphs(line: str, chain: list[_Face], spacing: float) -> tuple[list[tuple[Any, float, float, bool]], float]:
    """Glyph shapes of one line: ``(shape, x of the glyph origin, advance, synthetic italic)`` and the line width."""
    glyphs: list[tuple[Any, float, float, bool]] = []
    x = 0.0
    chars = list(line)
    for index, char in enumerate(chars):
        face = _pick(chain, char)
        following = chars[index + 1] if index + 1 < len(chars) and _pick(chain, chars[index + 1]) is face else char
        advance = face.font.AdvanceX(char, following) * spacing
        if not char.isspace():
            shape = face.font.RenderGlyph(char)
            if shape is not None and not shape.IsNull():
                glyphs.append((cq.Shape.cast(shape), x, advance, face.synthetic))
                x += advance
                continue
        glyphs.append((None, x, advance, False))
        x += advance
    return glyphs, x


def _check(text: "Text") -> None:
    if len(text.text) > _MAX_CHARS:
        raise SketchError(f"文字最多 {_MAX_CHARS} 個字元")


def text_faces(sketch: "Sketch", text: "Text") -> list[cq.Face]:
    """The glyph faces of ``text`` in sketch coordinates (planar faces at z = 0, one per glyph contour)."""
    _check(text)
    anchor = sketch.get(text.anchor)
    ax, ay = anchor.x, anchor.y  # type: ignore[union-attr]
    chain = _chain(text.font, text.bold, text.italic, text.height, text.width_factor / 100.0)
    spacing = text.spacing / 100.0
    line_height = text.height * 1.3
    angle = math.radians(text.angle)
    path = _curve_path(sketch, text.curve, text.flip) if text.curve else None
    faces: list[cq.Face] = []
    for number, line in enumerate(text.text.split("\n")):
        if not line:
            continue
        glyphs, width = _line_glyphs(line, chain, spacing)
        shift = {"left": 0.0, "center": -width / 2.0, "right": -width}[text.halign]
        drop = -number * line_height
        if path is None:
            for shape, x, _, synthetic in glyphs:
                if shape is not None:
                    placed = _place_flat(shape, angle, ax, ay, shift + x, drop, synthetic)
                    faces.extend(_faces_of(placed))
            continue
        s0 = path.project(ax, ay) + shift
        for shape, x, advance, synthetic in glyphs:
            if shape is None:
                continue
            # the glyph keeps its shape; its middle sits on the curve and it turns with the tangent
            px, py, theta = path.locate(s0 + x + advance / 2.0)
            local = _transform(shape, 0.0, -advance / 2.0, drop, _ITALIC_SHEAR if synthetic else 0.0)
            faces.extend(_faces_of(_transform(local, theta, px, py)))
    return faces


def _place_flat(shape: Any, angle: float, ax: float, ay: float, x: float, y: float, synthetic: bool) -> Any:
    shape = _transform(shape, 0.0, x, y, _ITALIC_SHEAR if synthetic else 0.0)
    return _transform(shape, angle, ax, ay)


def _discretize(wire: cq.Wire, deflection: float) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    explorer = BRepTools_WireExplorer(wire.wrapped)
    while explorer.More():
        edge = explorer.Current()
        adaptor = BRepAdaptor_Curve(edge)
        sampler = GCPnts_QuasiUniformDeflection(adaptor, deflection)
        edge_pts = [(sampler.Value(i).X(), sampler.Value(i).Y()) for i in range(1, sampler.NbPoints() + 1)] if sampler.IsDone() else []
        if not edge_pts:
            a, b = adaptor.Value(adaptor.FirstParameter()), adaptor.Value(adaptor.LastParameter())
            edge_pts = [(a.X(), a.Y()), (b.X(), b.Y())]
        if edge.Orientation() == TopAbs_REVERSED:
            edge_pts.reverse()
        pts.extend(edge_pts if not pts else edge_pts[1:])
        explorer.Next()
    return pts


_loops_cache: "OrderedDict[tuple, list[list[tuple[float, float]]]]" = OrderedDict()
_LOOPS_CACHE_MAX = 64


def text_loops(sketch: "Sketch", text: "Text") -> list[list[tuple[float, float]]]:
    """Closed outline polylines (sketch coordinates, last point = first) of every glyph contour of ``text``.

    The sketch editor asks for them on every mouse move, so the last results are kept (keyed by everything the
    outline depends on: the text, its anchor and the polyline of the curve it follows).
    """
    anchor = sketch.get(text.anchor)
    curve_key = None
    if text.curve:
        path = _curve_path(sketch, text.curve, text.flip)
        curve_key = tuple((round(x, 7), round(y, 7)) for x, y in path.points)
    key = (text, round(anchor.x, 9), round(anchor.y, 9), curve_key)  # type: ignore[union-attr]
    with _lock:
        cached = _loops_cache.get(key)
        if cached is not None:
            _loops_cache.move_to_end(key)
            return [list(loop) for loop in cached]
    deflection = max(text.height * _DEFLECTION_RATIO, 1e-4)
    loops: list[list[tuple[float, float]]] = []
    for face in text_faces(sketch, text):
        for wire in (face.outerWire(), *face.innerWires()):
            pts = _discretize(wire, deflection)
            if len(pts) >= 2:
                if pts[0] != pts[-1]:
                    pts.append(pts[0])
                loops.append(pts)
    with _lock:
        _loops_cache[key] = [list(loop) for loop in loops]
        while len(_loops_cache) > _LOOPS_CACHE_MAX:
            _loops_cache.popitem(last=False)
    return loops


def text_bbox(sketch: "Sketch", text: "Text") -> tuple[float, float, float, float] | None:
    """``(xmin, ymin, xmax, ymax)`` of the glyphs, or None when the text has no outline (only blanks)."""
    faces = text_faces(sketch, text)
    if not faces:
        return None
    boxes = [face.BoundingBox() for face in faces]
    return (
        min(b.xmin for b in boxes), min(b.ymin for b in boxes),
        max(b.xmax for b in boxes), max(b.ymax for b in boxes),
    )
