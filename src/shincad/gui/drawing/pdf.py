"""PDF export: every sheet becomes a page of its own paper size, drawn as vectors from the same scene as on screen."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter

from shincad.drawing.layers import printable
from shincad.gui.drawing.scene import SheetScene

__all__ = ["export_pdf"]

RESOLUTION = 1200  # dpi of the page coordinate system; the content stays vector


def export_pdf(controller, path: str | Path) -> Path:  # type: ignore[no-untyped-def]
    """Write all sheets of the drawing in ``controller`` to ``path`` (black lines, no screen colours)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(target))
    writer.setResolution(RESOLUTION)
    writer.setTitle(controller.display_name)
    writer.setCreator("ShinCAD")
    painter: QPainter | None = None
    try:
        for sheet in controller.drawing["sheets"]:
            render = printable(controller.render(sheet["id"]))  # layers whose 列印 flag is off stay out of the PDF
            size = QPageSize(QSizeF(render.width, render.height), QPageSize.Unit.Millimeter)
            if painter is None:
                writer.setPageSize(size)
                writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
                painter = QPainter(writer)
                if not painter.isActive():
                    raise OSError(f"無法寫入 '{target}'")
            else:
                writer.setPageSize(size)
                writer.newPage()
            scene = SheetScene()
            scene.load(render, print_mode=True)
            scene.render(
                painter, QRectF(0, 0, writer.width(), writer.height()), QRectF(0, -render.height, render.width, render.height),
                Qt.AspectRatioMode.IgnoreAspectRatio,
            )
            scene.deleteLater()
    finally:
        if painter is not None:
            painter.end()
    return target
