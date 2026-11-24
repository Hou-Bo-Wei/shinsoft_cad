"""Application entry point."""

from __future__ import annotations

import argparse

from shincad.gui.scene import Scene
from shincad.kernel.primitives import make_box


def show_demo_box(scene: Scene) -> None:
    """Shared demo content: one 100x60x40 box shown in iso view."""
    scene.show_shape(make_box(100.0, 60.0, 40.0))
    scene.reset_camera_iso()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shincad")
    parser.add_argument("--screenshot", metavar="PATH", help="render demo box to PNG and exit")
    args = parser.parse_args(argv)

    if args.screenshot:
        scene = Scene()
        show_demo_box(scene)
        scene.render_to_png(args.screenshot)
        print(f"SCREENSHOT OK {args.screenshot}")
        return 0

    from PySide6.QtWidgets import QApplication

    from shincad.gui.main_window import MainWindow

    app = QApplication(argv or [])
    window = MainWindow()
    window.show()
    return app.exec()
