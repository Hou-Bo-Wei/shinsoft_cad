"""Application entry point."""

from __future__ import annotations

import argparse
import threading
from collections.abc import Callable

from shincad.gui.scene import Scene
from shincad.kernel.primitives import make_box

import shincad.sketch  # noqa: F401  (registers the sketch/extrude feature types)

_SDK_PRELOAD_DELAY_MS = 200


def show_demo_box(scene: Scene) -> None:
    """Shared demo content: one 100x60x40 box shown in iso view."""
    scene.show_shape(make_box(100.0, 60.0, 40.0))
    scene.reset_camera_iso()


def _selftest_checks() -> list[tuple[str, Callable[[], None]]]:
    """Return the (name, function) checks, built lazily on demand."""
    import tempfile
    from pathlib import Path

    def check_kernel() -> None:
        from shincad.kernel.primitives import make_box as _make_box

        box = _make_box(10.0, 20.0, 30.0)
        expected_volume = 10.0 * 20.0 * 30.0
        assert abs(box.Volume() - expected_volume) < 1e-6, f"volume={box.Volume()}"

    def check_mesh() -> None:
        from shincad.kernel.mesh import tessellate
        from shincad.kernel.primitives import make_box

        _, triangles = tessellate(make_box(10.0, 20.0, 30.0))
        assert triangles.shape[0] >= 12, f"triangles={triangles.shape[0]}"

    def stl_step(tmp: Path) -> None:
        from shincad.kernel.export import export_stl, export_step, import_step
        from shincad.kernel.primitives import make_box

        shape = make_box(10.0, 20.0, 30.0)
        export_stl(shape, tmp / "selftest.stl")
        stl = tmp / "selftest.stl"
        assert stl.is_file(), "STL file not created"
        assert stl.stat().st_size > 84, f"STL size={stl.stat().st_size}"

        export_step(shape, tmp / "selftest.stp")
        reimported = import_step(tmp / "selftest.stp")
        assert abs(reimported.Volume() - shape.Volume()) < 1e-6, (
            f"STP volume mismatch: {reimported.Volume()} vs {shape.Volume()}"
        )

    def check_export() -> None:
        with tempfile.TemporaryDirectory() as td:
            stl_step(Path(td))

    def check_qt() -> None:
        from PySide6.QtWidgets import QApplication, QMainWindow  # noqa: F401
        from vtkmodules.qt.QVTKRenderWindowInteractor import (  # noqa: F401
            QVTKRenderWindowInteractor,
        )

        existing = QApplication.instance()
        if existing is None:
            app = QApplication([])
            assert app is not None
        else:
            assert existing is not None

    def _render_to_pixels(with_box: bool):
        import numpy as np
        from vtkmodules.util.numpy_support import vtk_to_numpy
        from vtkmodules.vtkIOImage import vtkPNGReader

        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "selftest.png"
            scene = Scene()
            if with_box:
                scene.show_shape(make_box(10.0, 20.0, 30.0))
                scene.reset_camera_iso()
            scene.render_to_png(str(png), size=(640, 480))

            reader = vtkPNGReader()
            reader.SetFileName(str(png))
            reader.Update()
            image = reader.GetOutput()
            dims = image.GetDimensions()
            assert (dims[0], dims[1]) == (640, 480), f"unexpected image size: {dims[:2]}"
            scalars = vtk_to_numpy(image.GetPointData().GetScalars())
            return np.asarray(scalars).reshape(dims[1], dims[0], -1)

    def check_vtk() -> None:
        pixels = _render_to_pixels(with_box=True)
        center = pixels[240, 320]
        left = pixels[240, 0]
        assert center.tolist() != left.tolist(), (
            f"center pixel {center.tolist()} equals leftmost pixel "
            f"{left.tolist()} of the same row; nothing is rendered in the middle"
        )

        blank = _render_to_pixels(with_box=False)
        assert blank.shape == pixels.shape, (
            f"image size mismatch: cube={pixels.shape} empty={blank.shape}"
        )
        diff_pct = (pixels != blank).any(axis=-1).mean() * 100.0
        assert diff_pct > 5.0, (
            f"only {diff_pct:.1f}% of pixels differ from an empty-scene render; "
            "the box is not actually drawn"
        )

    def check_solvespace() -> None:
        import math

        from python_solvespace import slvs

        system = slvs.SolverSystem()
        workplane = system.create_2d_base()
        p1 = system.add_point_2d(0.0, 0.0, workplane)
        p2 = system.add_point_2d(10.0, 10.0, workplane)
        system.distance(p1, p2, 50.0)
        result = system.solve()
        assert result == slvs.ResultFlag.OKAY, f"solve result={result!r}"
        coords = [system.params(point.params) for point in (p1, p2)]
        distance = math.dist(*coords)
        assert abs(distance - 50.0) < 1e-6, f"solved distance={distance}"

    def check_ezdxf() -> None:
        import ezdxf

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "selftest.dxf"
            doc = ezdxf.new("R2010")
            doc.modelspace().add_line((0.0, 0.0), (10.0, 20.0))
            doc.saveas(str(path))
            assert path.is_file(), "DXF file not created"
            assert path.stat().st_size > 0, "DXF is empty"

            roundtrip = ezdxf.readfile(str(path))
            entities = list(roundtrip.modelspace())
            assert len(entities) == 1, f"modelspace has {len(entities)} entities"
            assert entities[0].dxftype() == "LINE", (
                f"expected LINE, got {entities[0].dxftype()}"
            )

    return [
        ("kernel", check_kernel),
        ("mesh", check_mesh),
        ("export", check_export),
        ("qt", check_qt),
        ("vtk", check_vtk),
        ("solvespace", check_solvespace),
        ("ezdxf", check_ezdxf),
    ]


def run_selftest() -> int:
    """Run all selftest checks, printing one line per check."""
    ok = True
    for name, check in _selftest_checks():
        try:
            check()
            print(f"[ok] {name}", flush=True)
        except Exception as exc:  # keep running remaining checks after a failure
            ok = False
            print(f"[FAIL] {name}: {exc}", flush=True)

    if ok:
        print("SELFTEST OK", flush=True)
        return 0
    print("SELFTEST FAIL", flush=True)
    return 1


def _preload_llm_sdk() -> None:
    """Start importing the Claude SDK on a background thread; nothing is sent.

    Even ``import shincad.llm`` is slow, so it too happens on that thread; the
    daemon flag keeps a quick exit from waiting for it.
    """

    def run() -> None:
        from shincad.llm import ClaudeClient

        ClaudeClient.preload_sdk()

    threading.Thread(target=run, name="shincad-llm-preload", daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shincad")
    parser.add_argument("--screenshot", metavar="PATH", help="render demo box to PNG and exit")
    parser.add_argument("--selftest", action="store_true", help="verify all heavy dependencies and exit")
    args = parser.parse_args(argv)

    if args.selftest:
        return run_selftest()

    if args.screenshot:
        scene = Scene()
        show_demo_box(scene)
        scene.render_to_png(args.screenshot)
        print(f"SCREENSHOT OK {args.screenshot}")
        return 0

    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    from shincad.gui.main_window import MainWindow
    from shincad.gui.qt_translation import install_qt_translations

    # Reusing an existing instance lets a caller set up the application first.
    app = QApplication.instance() or QApplication(argv or [])
    install_qt_translations(app)
    window = MainWindow(QSettings("ShinSoft", "ShinCAD"))
    window.show()
    # Importing the SDK takes seconds, so the first request should not have to do it.
    # Waiting until the window has painted keeps the import out of the way of start-up.
    QTimer.singleShot(_SDK_PRELOAD_DELAY_MS, _preload_llm_sdk)
    return app.exec()
