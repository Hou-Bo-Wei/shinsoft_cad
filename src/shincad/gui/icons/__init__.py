"""Icon set of the GUI: SVG files next to this module, loaded as cached ``QIcon``s.

The SVGs are drawn on a 32x32 grid; they are rasterised once per size (with a
greyed copy for the disabled state, which Qt's own auto-grey makes muddy) so the
same artwork serves toolbar buttons, menus, tree items and the in-view glyphs.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

#: Raster sizes added to every icon; Qt picks the closest for the requested size.
ICON_SIZES = (16, 20, 24, 32, 48, 64)


def _icon_dirs() -> list[Path]:
    dirs = [Path(__file__).resolve().parent]
    bundle = getattr(sys, "_MEIPASS", None)  # PyInstaller onedir/onefile data root
    if bundle:
        dirs.append(Path(bundle) / "shincad" / "gui" / "icons")
    return dirs


def icon_path(name: str) -> Path | None:
    """Path of the SVG called ``name`` (without extension), or None if it does not exist."""
    for directory in _icon_dirs():
        path = directory / f"{name}.svg"
        if path.is_file():
            return path
    return None


def available_icons() -> list[str]:
    """Names of every icon shipped with the application."""
    names: set[str] = set()
    for directory in _icon_dirs():
        if directory.is_dir():
            names.update(p.stem for p in directory.glob("*.svg"))
    return sorted(names)


@lru_cache(maxsize=None)
def _renderer(name: str) -> QSvgRenderer | None:
    path = icon_path(name)
    if path is None:
        return None
    renderer = QSvgRenderer(QByteArray(path.read_bytes()))
    return renderer if renderer.isValid() else None


def render_image(name: str, size: int, *, background: QColor | None = None) -> QImage:
    """The icon rasterised to a ``size`` x ``size`` ARGB image (transparent unless ``background``)."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    renderer = _renderer(name)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if background is not None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.18, size * 0.18)
    if renderer is not None:
        margin = size * 0.08 if background is not None else 0.0
        renderer.render(painter, QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
    painter.end()
    return image


def _greyed(image: QImage) -> QImage:
    """Desaturated, half-transparent copy used for the disabled state."""
    source = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = source.width(), source.height()
    data = np.frombuffer(source.constBits(), dtype=np.uint8).reshape(height, source.bytesPerLine() // 4, 4)[:, :width]
    grey = (0.3 * data[..., 0] + 0.59 * data[..., 1] + 0.11 * data[..., 2]).astype(np.uint8)
    out = np.empty((height, width, 4), dtype=np.uint8)
    out[..., 0] = out[..., 1] = out[..., 2] = grey
    out[..., 3] = (data[..., 3] * 0.45).astype(np.uint8)
    result = QImage(out.tobytes(), width, height, width * 4, QImage.Format.Format_RGBA8888)
    return result.copy()  # own the pixels: the buffer above is temporary


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """The cached icon ``name``; an empty icon when the file does not exist."""
    result = QIcon()
    if _renderer(name) is None:
        return result
    for size in ICON_SIZES:
        image = render_image(name, size)
        result.addPixmap(QPixmap.fromImage(image), QIcon.Mode.Normal)
        result.addPixmap(QPixmap.fromImage(_greyed(image)), QIcon.Mode.Disabled)
    return result


@lru_cache(maxsize=None)
def overlay_icon(name: str, overlay: str) -> QIcon:
    """``name`` with the (smaller) ``overlay`` icon in its lower-right corner (error/suppressed marks)."""
    result = QIcon()
    if _renderer(name) is None:
        return result
    for size in ICON_SIZES:
        image = render_image(name, size)
        small = render_image(overlay, max(8, int(size * 0.56)))
        painter = QPainter(image)
        painter.drawImage(size - small.width(), size - small.height(), small)
        painter.end()
        result.addPixmap(QPixmap.fromImage(image), QIcon.Mode.Normal)
        result.addPixmap(QPixmap.fromImage(_greyed(image)), QIcon.Mode.Disabled)
    return result


@lru_cache(maxsize=None)
def faded_icon(name: str) -> QIcon:
    """The icon drawn like a hidden item (greyed in the normal state too)."""
    result = QIcon()
    if _renderer(name) is None:
        return result
    for size in ICON_SIZES:
        result.addPixmap(QPixmap.fromImage(_greyed(render_image(name, size))), QIcon.Mode.Normal)
    return result
