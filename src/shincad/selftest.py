"""End-to-end smoke checks run by ``shincad --selftest`` (also inside the frozen build).

Each check is a plain function that raises on failure.  They cover what a packaging mistake
typically breaks: lazily imported feature/command providers, data files (icons, translations),
the Claude SDK and the Qt plugins -- not geometry correctness, which pytest already covers.
Nothing here touches the network or the user's own files (wire library, API key).
"""

from __future__ import annotations

import importlib
import math
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

_FILLET_RADIUS = 3.0
_BLOCK = (40.0, 30.0, 20.0)


def _ok(result):  # type: ignore[no-untyped-def]
    assert result.ok, result.message
    return result.data


def _qapp():  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _build_block_part(path: Path) -> tuple[float, float]:
    """Sketch + extrude + fillet, saved to ``path``; returns (volume, volume of the unfilleted block)."""
    import shincad.sketch  # noqa: F401  (registers the sketch/extrude feature types)
    from shincad.core.document import Document
    from shincad.core.fileio import load_document, save_document
    from shincad.core.session import Session
    from shincad.kernel.references import edge_reference
    from shincad.kernel.topology import list_edges
    from shincad.kernel.volume import measure_volume
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    width, depth, height = _BLOCK
    document = Document(name="selftest")
    session = Session(document)
    part_id = _ok(session.execute("part_create", {"name": "block"}))["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, width, depth)
    sketch_id = _ok(session.execute("feature_add", {
        "part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}))["feature_id"]
    extrude = _ok(session.execute("feature_add", {
        "part_id": part_id, "type": "extrude", "params": {"sketch": sketch_id, "depth": height, "mode": "add"}}))
    assert extrude["state"] == "ok", extrude
    part = document.parts[0]
    top_edge = next(e.index for e in list_edges(part.shape) if abs(e.center[2] - height) < 1e-6)
    fillet = _ok(session.execute("feature_add", {
        "part_id": part_id, "type": "fillet",
        "params": {"edges": [{"kind": "edge", "selector": edge_reference(part.shape, top_edge)}], "radius": _FILLET_RADIUS}}))
    assert fillet["state"] == "ok", fillet
    volume = measure_volume(part.shape).value
    block = width * depth * height
    assert volume < block - 1.0, f"fillet removed nothing: {volume} vs {block}"

    save_document(document, path)
    loaded = load_document(path)
    loaded.rebuild_all()
    again = measure_volume(loaded.parts[0].shape).value
    assert math.isclose(again, volume, rel_tol=1e-9), f"reopened volume {again} != {volume}"
    return volume, block


@contextmanager
def _workdir() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="shincad_selftest_") as name:
        yield Path(name)


# -- checks ---------------------------------------------------------------------------------------


def check_providers() -> None:
    """Lazily imported packages and command providers really registered (their failures are swallowed)."""
    from shincad import _plugins
    from shincad.core.commands import default_registry
    from shincad.core.features import get_feature_type

    _plugins.ensure_loaded(retry_failed=True)
    assert not _plugins.load_failure_summary(), _plugins.load_failure_summary()
    assert get_feature_type("extrude") is not None
    names = set(default_registry().names())
    for expected in ("feature_add", "component_insert", "mate_add", "route_create", "view_standard_add", "drawing_export_dxf"):
        assert expected in names, f"command {expected!r} is not registered"


def check_part() -> None:
    """Part: sketch, extrude, fillet, save and reopen, then STEP / STL export and STEP re-import."""
    from shincad.kernel.export import export_step, export_stl, import_step

    with _workdir() as tmp:
        volume, _block = _build_block_part(tmp / "block.shcad")
        shape = _rebuilt_shape(tmp / "block.shcad")
        export_step(shape, tmp / "block.stp")
        again = import_step(tmp / "block.stp")
        assert math.isclose(again.Volume(), volume, rel_tol=1e-6), f"STEP volume {again.Volume()} != {volume}"
        export_stl(shape, tmp / "block.stl")
        assert (tmp / "block.stl").stat().st_size > 84


def _rebuilt_shape(path: Path):  # type: ignore[no-untyped-def]
    from shincad.core.fileio import load_document

    document = load_document(path)
    document.rebuild_all()
    return document.parts[0].shape


def check_assembly() -> None:
    """Two components, one plane mate; the mate moves the free component; save and reopen."""
    from shincad.assembly import poses
    from shincad.assembly.fileio import load_assembly, new_assembly_document, save_assembly
    from shincad.assembly.model import get_assembly
    from shincad.core.session import Session

    with _workdir() as tmp:
        _build_block_part(tmp / "base.shcad")
        session = Session(new_assembly_document("selftest"))
        base = _ok(session.execute("component_insert", {"path": str(tmp / "base.shcad")}))["component_id"]
        other = _ok(session.execute("component_insert", {
            "path": str(tmp / "base.shcad"), "position": [100.0, 0.0, 25.0]}))["component_id"]
        _ok(session.execute("mate_add", {"type": "coincident", "alignment": "aligned", "refs": [
            {"kind": "plane", "name": "top", "component": base},
            {"kind": "plane", "name": "top", "component": other}]}))
        assembly = get_assembly(session.document)
        z = poses.from_list(assembly.component(other).transform)[2, 3]
        assert abs(z) < 1e-6, f"the plane mate did not move the component (z={z})"
        save_assembly(session.document, tmp / "asm.shasm")
        loaded = load_assembly(tmp / "asm.shasm")
        assert len(get_assembly(loaded).components) == 2 and len(get_assembly(loaded).mates) == 1


def check_drawing() -> None:
    """A drawing of the part with the standard views: DXF through the command, PDF through Qt."""
    import ezdxf

    from shincad.core.session import Session
    from shincad.drawing.fileio import new_drawing_document, save_drawing

    with _workdir() as tmp:
        _build_block_part(tmp / "part.shcad")
        session = Session(new_drawing_document(str(tmp / "part.shcad")))
        _ok(session.execute("view_standard_add", {}))
        _ok(session.execute("dimension_import_model", {}))
        dxf = tmp / "part.dxf"
        _ok(session.execute("drawing_export_dxf", {"path": str(dxf)}))
        assert len(list(ezdxf.readfile(str(dxf)).modelspace())) > 20, "the DXF has hardly any entities"
        save_drawing(session.document, tmp / "part.shdrw")

        _qapp()
        from shincad.gui.drawing.controller import DrawingController
        from shincad.gui.drawing.pdf import export_pdf

        controller = DrawingController()
        controller.open(tmp / "part.shdrw")
        pdf = export_pdf(controller, tmp / "part.pdf")
        assert pdf.read_bytes().startswith(b"%PDF") and pdf.stat().st_size > 2000, "PDF export produced nothing useful"


def check_routing() -> None:
    """Electrical routing: two connectors, a route through both CPoints and one wire with a length."""
    from shincad.assembly import routing_wires
    from shincad.assembly.fileio import new_assembly_document
    from shincad.assembly.model import get_assembly
    from shincad.assembly.routing_parts import ensure_builtin_parts
    from shincad.assembly.routing_solve import get_routing_result
    from shincad.core.session import Session

    csv = "電線編號,規格,顏色,從 零組件,從 腳位,至 零組件,至 腳位\nW1,AWG22 紅,,J1,1,J2,1\n"
    with _workdir() as tmp:
        original = routing_wires.library_path
        routing_wires.library_path = lambda: tmp / "wires.json"  # never read or write the user's wire library
        try:
            parts = ensure_builtin_parts(tmp / "lib")
            session = Session(new_assembly_document("routing"))
            for name, key, position in (("J1", "connector_2pin", [20, 50, 7]), ("J2", "connector_4pin", [190, 90, 7])):
                _ok(session.execute("component_insert", {
                    "path": str(parts[key]), "position": position, "fixed": True, "name": name}))
            route_id = _ok(session.execute("route_create", {
                "nodes": [{"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "cpoint", "component": "J2", "stub": 20}],
                "bend_radius": 8.0, "mode": "orthogonal"}))["route_id"]
            created = _ok(session.execute("wire_fromto_import", {"text": csv}))
            assert created["created"] == ["W1"] and not created["skipped"], created
            result = get_routing_result(session.document)
            wire = next(iter(result.wires.values()))
            assert wire.length > 100.0, f"wire length {wire.length}"
            assert route_id in result.routes and len(get_assembly(session.document).routing.wires) == 1
        finally:
            routing_wires.library_path = original


def check_claude_sdk() -> None:
    """The Claude SDK and its transport import (nothing is sent, no key is needed)."""
    from shincad.llm import ClaudeClient

    transport = importlib.import_module("shincad.llm.claude_transport")
    assert transport.anthropic.__version__
    assert ClaudeClient.preload_sdk().wait(120), "preloading the SDK timed out"


def check_gui_modules() -> None:
    """The main window, the AI chat panel and the start-up splash import; icons and Qt translations are found."""
    app = _qapp()
    for name in ("shincad.gui.main_window", "shincad.gui.chat_panel", "shincad.gui.splash",
                 "shincad.gui.assembly.window", "shincad.gui.drawing.window"):
        importlib.import_module(name)
    from shincad.gui.icons import available_icons, icon
    from shincad.gui.qt_translation import install_qt_translations
    from PySide6.QtGui import QImageReader

    names = available_icons()
    assert len(names) > 50, f"only {len(names)} icons found (data files missing?)"
    assert not icon(names[0]).isNull()
    assert b"svg" in QImageReader.supportedImageFormats(), "Qt SVG image plugin missing"
    assert install_qt_translations(app), "zh_TW Qt translations not found"


def workflow_checks() -> list[tuple[str, Callable[[], None]]]:
    return [
        ("providers", check_providers),
        ("part", check_part),
        ("assembly", check_assembly),
        ("drawing", check_drawing),
        ("routing", check_routing),
        ("claude_sdk", check_claude_sdk),
        ("gui_modules", check_gui_modules),
    ]
