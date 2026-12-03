# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for ShinCAD (onedir Windows build). Run it through packaging\build.ps1.
#
# One launcher: ShinCAD.exe.  It is a console-subsystem program (so that `--selftest` and `--screenshot`
# can print); started by a double click it detaches from its own console and logs to
# %LOCALAPPDATA%\ShinCAD\shincad.log (see shincad/__main__.py).  A separate windowed (runw) exe is not
# built: the antivirus on the build machine deleted it within a minute of creation.
#
# Size notes (the first build was ~840 MB):
#   * `import cadquery` imports casadi and nlopt at the top (assembly / sketch solvers ShinCAD never
#     calls).  They are excluded and `rthook_stubs.py` stands in for them.
#   * numba / scipy / llvmlite are only reachable through cadquery.vis / jupyter_tools (never run),
#     so excluding them is safe.  PIL, matplotlib, trame, ... are not used at all.
#   * `import cadquery` needs a module called `vtk` (OCP.IVtkOCC imports it).  The real one pulls in
#     every VTK module and ~200 MB of DLLs, so the build excludes it and rthook_stubs.py registers a
#     small stand-in.  The GUI imports VTK classes through shincad.gui.vtk_api, so only the VTK
#     modules it names are collected -- never `import vtk` or `vtkmodules.all` in src/.
#   * only the zh_TW / English Qt translations are shipped.

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = Path(SPECPATH).resolve().parent
SRC_ROOT = PROJECT_ROOT / "src"

# Providers are imported by name at run time (shincad._plugins, core.commands, llm.claude_client),
# which static analysis cannot see.
hiddenimports = collect_submodules("shincad")

# Claude SDK and the HTTP stack claude_transport builds on (httpx2 / httpcore2 are the SDK's transport).
# The cloud-provider clients need packages that are not installed and ShinCAD never uses.
hiddenimports += collect_submodules(
    "anthropic",
    filter=lambda name: not any(part in name for part in (".lib.bedrock", ".lib.vertex", ".lib.foundry", ".lib.aws")),
)
hiddenimports += ["httpx2", "httpcore2", "h11", "anyio", "sniffio", "jiter", "truststore"]

hiddenimports += [
    "vtkmodules.qt.QVTKRenderWindowInteractor",
    "vtkmodules.util.numpy_support",
    "PySide6.QtSvg",
    "python_solvespace.slvs",
]

excludes = [
    # imported by cadquery at the top but never used: replaced by rthook_stubs.py
    "casadi",
    "nlopt",
    # the aggregator that imports all of VTK; rthook_stubs.py registers a small `vtk` module instead
    "vtk",
    # only reachable through cadquery.vis / jupyter_tools / nurbs (never executed)
    "numba",
    "llvmlite",
    "scipy",
    "cadquery.vis",
    "cadquery.fig",
    "cadquery.occ_impl.nurbs",
    "cadquery.occ_impl.jupyter_tools",
    # never used
    "PIL",
    "matplotlib",
    "kiwisolver",
    "contourpy",
    "cycler",
    "trame",
    "trame_client",
    "trame_common",
    "trame_components",
    "trame_server",
    "trame_vtk",
    "trame_vuetify",
    "wslink",
    "jupyter",
    "IPython",
    "tkinter",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "wx",
    # Qt modules the GUI never imports (checked against sys.modules after a full selftest)
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "yaml",
    "pygments",
    "aiohttp",
    # development tooling
    "pytest",
    "setuptools",
    "pkg_resources",
    "distutils",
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
    runtime_hooks=[str(Path(SPECPATH) / "rthook_stubs.py")],
    excludes=excludes,
    noarchive=False,
)

_KEPT_TRANSLATIONS = ("_zh_TW.qm", "_en.qm")


def _wanted(entry):
    """Drop Qt translations of languages the UI does not offer."""
    dest = entry[0].replace("\\", "/")
    if "/translations/" in dest and dest.endswith(".qm"):
        return dest.endswith(_KEPT_TRANSLATIONS)
    return True


a.datas = [entry for entry in a.datas if _wanted(entry)]

# Qt plugins drag in whole Qt modules the app does not use (the on-screen keyboard needs Qml and Quick,
# the PDF image format needs Qt6Pdf, the TLS / network-information plugins need Qt6Network).
_UNUSED_QT = (
    "Qt6Quick", "Qt6Qml", "Qt6Pdf", "Qt6VirtualKeyboard", "Qt6Network", "Qt6OpenGL",
    "qtvirtualkeyboardplugin", "qpdf", "qtuiotouchplugin",
    "QtOpenGL.", "QtNetwork.", "QtQml.", "QtQuick.", "QtPdf.",
)
_QT_PLUGIN_DIRS = ("/plugins/tls/", "/plugins/networkinformation/")


def _keep_binary(entry):
    dest = entry[0].replace("\\", "/")
    base = dest.rsplit("/", 1)[-1]
    if "PySide6" not in dest:
        return True
    return not (base.startswith(_UNUSED_QT) or any(folder in dest for folder in _QT_PLUGIN_DIRS))


a.binaries = [entry for entry in a.binaries if _keep_binary(entry)]

pyz = PYZ(a.pure)

_common = dict(
    exclude_binaries=True,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

exe = EXE(pyz, a.scripts, [], name="ShinCAD", console=True, icon=str(Path(SPECPATH) / "shincad.ico"), **_common)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ShinCAD",
)
