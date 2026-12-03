"""The small preview pictures stored in the files (offscreen renders of the model or the sheet)."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from shincad.core.thumbnail import THUMBNAIL_SIZE

__all__ = ["graphics_scene_png", "image_png", "scene_png"]


def image_png(image: QImage) -> bytes | None:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    ok = image.save(buffer, "PNG")
    buffer.close()
    return bytes(data) if ok else None


def scene_png(scene) -> bytes | None:  # type: ignore[no-untyped-def]
    """PNG of a VTK ``Scene``'s model, rendered offscreen at thumbnail size; None when the scene shows no model."""
    if not scene.export_actors():
        return None
    from shincad.gui.image_export import ImageOptions, render_image_array

    width, height = THUMBNAIL_SIZE
    pixels = render_image_array(scene, ImageOptions(width * 2, height * 2, "gradient", 1))
    h, w, _ = pixels.shape
    image = QImage(pixels.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    return image_png(image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))


def graphics_scene_png(scene) -> bytes | None:  # type: ignore[no-untyped-def]
    """PNG of a ``QGraphicsScene`` (the drawing sheet), the whole scene rectangle scaled to fit."""
    rect = scene.sceneRect()
    if rect.isEmpty():
        return None
    width, height = THUMBNAIL_SIZE
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("#7d8590"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scene.render(painter, QRectF(0, 0, width, height), rect, Qt.AspectRatioMode.KeepAspectRatio)
    painter.end()
    return image_png(image)
