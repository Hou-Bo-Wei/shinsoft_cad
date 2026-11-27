# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for ShinCAD (onedir Windows build).
#
# M0: console=True so `ShinCAD.exe --selftest` output is visible.
# M8: switch console to False for the final GUI-only deliverable.

from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).resolve().parent
SRC_ROOT = PROJECT_ROOT / "src"

# casadi / numba / llvmlite / scipy / nlopt must NOT be excluded:
# `import cadquery` pulls them in at top level (cadquery/occ_impl/solver.py
# imports casadi, occ_impl/nurbs.py imports numba/scipy/casadi,
# occ_impl/sketch_solver.py imports nlopt). PyInstaller excludes make the
# import fail at runtime instead of stubbing it, so the whole cadquery
# top-level import would break. If kernel/ later switches to using OCP
# directly, cadquery drops out and these go too (~300+ MB saved).

hiddenimports = [
    "shincad",
    "shincad.app",
    "shincad.__main__",
    "shincad.kernel",
    "shincad.kernel.primitives",
    "shincad.kernel.mesh",
    "shincad.kernel.export",
    "shincad.gui",
    "shincad.gui.scene",
    "shincad.gui.main_window",
    "shincad.gui.viewport",
    # OCP is a huge compiled extension tree; only the top-level package is a
    # single .pyd, but submodules are imported dynamically by cadquery.
    "OCP",
    "cadquery",
    "cadquery.occ_impl.exporters",
    "cadquery.occ_impl.importers",
    "cadquery.occ_impl.shapes",
    "cadquery.occ_impl.geom",
    "numpy",
    "ezdxf",
    "python_solvespace",
    "python_solvespace.slvs",
    "PySide6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "shiboken6",
    "shiboken6.Shiboken",
    "PySide6.support.deprecated",
    # The vtk aggregator imports every vtkmodules.* module...
    "vtkmodules.all",
    # ...and gui/viewport.py uses VTK's Qt interactor widget.
    "vtkmodules.qt.QVTKRenderWindowInteractor",
    "vtkmodules.util.numpy_support",
]

a = Analysis(
    [str(SRC_ROOT / "shincad" / "__main__.py")],
    pathex=[str(SRC_ROOT)],
    binaries=[],
    # The SVG icon set is loaded at run time by shincad.gui.icons (next to the module,
    # or under sys._MEIPASS in a frozen build).
    datas=[(str(SRC_ROOT / "shincad" / "gui" / "icons" / "*.svg"), "shincad/gui/icons")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # VTK web/visual-programming extras that are never used by the desktop
        # app; verified the selftest still passes without them.
        "trame",
        "trame_client",
        "trame_common",
        "trame_components",
        "trame_server",
        "trame_vtk",
        "trame_vuetify",
        "jupyter",
        "IPython",
        "matplotlib",
        "tkinter",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "wx",
        # pytest/doc tooling never runs inside the frozen app.
        "pytest",
        "setuptools",
        "distutils",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ShinCAD",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # M8: change to False for the GUI-only windowed build
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ShinCAD",
)
