"""A ``TutorialHost`` without any window: the lesson tests (and ``make_tutorial_docs`` dry runs) use it (no Qt).

It keeps a ``Document`` and a ``Session`` like the real window, plus a small model of what the real window shows: the sketch
being edited, the open form, the selection and the open panels. Its UI operations have the same effect as the window's.
"""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Any

from shincad.core.commands import CommandResult
from shincad.core.document import Document
from shincad.core.session import Session
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.solver import solve_sketch
from shincad.tutorials import sketch_ops
from shincad.tutorials.host import DemoError
from shincad.tutorials.part_ops import PART_ACTION_FORMS, HeadlessPartOps

__all__ = ["ACTION_FORMS", "HeadlessHost", "blank_document", "load_document_of", "save_document_of"]

#: What the window's command buttons open: action id -> (feature type, initial form values).
ACTION_FORMS: dict[str, tuple[str, dict[str, Any]]] = {
    "extrude_boss": ("extrude", {"mode": "add", "end": "blind", "depth": 10}),
    "extrude_cut": ("extrude", {"mode": "cut", "end": "blind", "depth": 10}),
    "revolve_boss": ("revolve", {"mode": "add", "angle": 360}),
    "revolve_cut": ("revolve", {"mode": "cut", "angle": 360}),
    "fillet": ("fillet", {"radius": 2}),
    "chamfer": ("chamfer", {"distance": 2}),
    "shell": ("shell", {"thickness": 2}),
}
ACTION_FORMS.update(PART_ACTION_FORMS)  # sweep, loft, rib, hole, patterns, mirror, reference plane, cosmetic thread
#: Forms, result panels and dialogs the assembly window opens (``open_panel`` / ``panel_open`` ids).
ASSEMBLY_PANELS: tuple[str, ...] = (
    "mate", "explode", "motion", "interference", "mass_properties", "measure", "clearance",
)
#: Forms that start from the last sketch.
_SKETCH_FORMS = ("extrude", "revolve")


def blank_document(kind: str) -> Document:
    """The document a new window of ``kind`` starts with."""
    if kind == "part":
        document = Document(name="未命名")
        result = Session(document).execute("part_create", {"name": "零件1"})
        if not result.ok:
            raise RuntimeError(result.message)
        return document
    if kind == "assembly":
        from shincad.assembly.fileio import new_assembly_document

        return new_assembly_document("未命名組合件")
    if kind == "drawing":
        from shincad.drawing.fileio import new_drawing_document

        return new_drawing_document("", "未命名工程圖")
    raise ValueError(f"unknown document kind {kind!r}")


def load_document_of(path: str | Path) -> tuple[str, Document]:
    """``(kind, document)`` of a part, assembly or drawing file."""
    suffix = Path(path).suffix.lower()
    if suffix == ".shasm":
        from shincad.assembly.fileio import load_assembly

        return "assembly", load_assembly(path)
    if suffix == ".shdrw":
        from shincad.drawing.fileio import load_drawing

        return "drawing", load_drawing(path)
    from shincad.core.fileio import load_document

    return "part", load_document(path)


def save_document_of(kind: str, document: Document, path: Path) -> Path:
    """Write ``document`` to ``path`` (the extension of its kind is added)."""
    if kind == "assembly":
        from shincad.assembly.fileio import FILE_EXTENSION, save_assembly as save
    elif kind == "drawing":
        from shincad.drawing.fileio import FILE_EXTENSION, save_drawing as save
    else:
        from shincad.core.fileio import FILE_EXTENSION, save_document as save
    if path.suffix != FILE_EXTENSION:
        path = path.with_suffix(FILE_EXTENSION)
    save(document, path)
    return path


class HeadlessHost(HeadlessPartOps):
    """The lesson runs against this instead of a window."""

    def __init__(self, kind: str = "part", workdir: Path | None = None, document: Document | None = None) -> None:
        self.kind = kind
        self._workdir = workdir
        self._document = document or blank_document(kind)
        self.session = Session(self._document)
        self._sketch: Sketch | None = None
        self._sketch_face_ref: dict | None = None
        self._form: tuple[str, dict[str, Any]] | None = None
        self._selection: list[tuple[str, str]] = []
        self._panels: set[str] = set()
        self._tab = "特徵" if kind == "part" else ""
        self._tool: str | None = None
        self._saved_path: Path | None = None
        self._saved_state: dict = self._document.to_dict(with_view=True)

    # -- TutorialHost: document ---------------------------------------------------------------------------------

    @property
    def document(self) -> Document:
        return self._document

    @property
    def workdir(self) -> Path:
        if self._workdir is None:
            self._workdir = Path(tempfile.mkdtemp(prefix="shincad_tutorial_"))
        return self._workdir

    def execute(self, name: str, params: dict[str, Any]) -> CommandResult:
        return self.session.execute(name, params)

    @property
    def part_id(self) -> str | None:
        return self._document.parts[0].id if self._document.parts else None

    # -- TutorialHost: what is on screen ------------------------------------------------------------------------

    def sketch(self) -> Sketch | None:
        return self._sketch

    def sketch_fully_defined(self) -> bool:
        return self._sketch is not None and solve_sketch(self._sketch, apply=False).fully_defined

    def sketch_tool(self) -> str | None:
        return self._tool if self._sketch is not None else None

    def form(self) -> str | None:
        return self._form[0] if self._form is not None else None

    def form_value(self, key: str) -> Any:
        return self._form[1].get(key) if self._form is not None else None

    def selection(self) -> list[tuple[str, str]]:
        return list(self._selection)

    def panel_open(self, panel_id: str) -> bool:
        return panel_id in self._panels

    def current_tab(self) -> str:
        return self._tab

    def saved_path(self) -> str | None:
        return str(self._saved_path) if self._saved_path is not None else None

    def is_dirty(self) -> bool:
        return self._document.to_dict(with_view=True) != self._saved_state

    # -- UI operations ------------------------------------------------------------------------------------------

    def run_ui(self, op: str, params: dict[str, Any]) -> None:
        method = getattr(self, f"op_{op}", None)
        if method is None:
            raise DemoError(f"示範用的 UI 操作 {op!r} 在這個環境沒有實作")
        try:
            method(**params)
        except DemoError:
            raise
        except (SketchError, ValueError, KeyError) as exc:
            raise DemoError(f"UI 操作 {op!r} 失敗：{exc}") from exc

    def _first_face(self, spec: dict) -> int:
        from shincad.kernel.selectors import select_faces

        part = self._document.parts[0] if self._document.parts else None
        if part is None or part.shape is None:
            raise DemoError("零件還沒有實體，無法選面")
        return select_faces(part.shape, spec)[0]

    def op_select(
        self, plane: str | None = None, face: dict | None = None, edges: list | None = None, feature: str | None = None,
        clear: bool | None = None,
    ) -> None:
        if plane is not None:
            self._selection = [("datum_plane", plane)]
        elif face is not None:
            self._selection = [("face", str(self._first_face(face)))]
        elif edges is not None:
            from shincad.kernel.selectors import select_edges

            part = self._document.parts[0]
            found: list[tuple[str, str]] = []
            for spec in edges:
                found += [("edge", str(index)) for index in select_edges(part.shape, spec)]
            self._selection = found
        elif feature is not None:
            self._selection = [("feature", feature)]
        else:
            self._selection = []

    def op_sketch_begin(self, plane: str | None = None, face: dict | None = None) -> None:
        if self._sketch is not None:
            raise DemoError("已經有草圖正在編輯")
        if plane is not None:
            self._sketch = Sketch(SketchPlane.named(plane))
            self._sketch_face_ref = None
        else:
            from shincad.kernel import references as refs

            part = self._document.parts[0]
            index = self._first_face(face)  # type: ignore[arg-type]
            frame = refs.face_plane_frame(part.shape, index)
            self._sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir))
            self._sketch_face_ref = {"kind": "face", "selector": refs.face_reference(part.shape, index)}
        self._tool = "select"
        self._selection = []

    def _open_sketch(self) -> Sketch:
        if self._sketch is None:
            raise DemoError("沒有開啟的草圖")
        return self._sketch

    def op_sketch_add(self, entity: str, **p: Any) -> None:
        sketch = self._open_sketch()
        if entity == "center_rectangle":
            sketch_ops.add_center_rectangle(sketch, float(p["width"]), float(p["height"]))
        elif entity == "rectangle":
            sketch.add_rectangle(*p["corner1"], *p["corner2"])
        elif entity == "line":
            sketch.add_line_xy(*p["p1"], *p["p2"])
        elif entity == "circle":
            center = p["center"]
            if abs(center[0]) < 1e-9 and abs(center[1]) < 1e-9:
                sketch.add_circle(sketch_ops.ensure_origin(sketch), float(p["radius"]))
            else:
                sketch.add_circle_xy(center[0], center[1], float(p["radius"]))
        else:
            raise DemoError(f"不認得的草圖圖元 {entity!r}（center_rectangle、rectangle、line、circle）")
        self._tool = "select"

    def op_sketch_dimension(self, **p: Any) -> None:
        sketch = self._open_sketch()
        kind, refs, value = sketch_ops.dimension_spec(sketch, p)
        sketch.add_constraint(kind, list(refs), value)
        solve_sketch(sketch, apply=True)  # the window solves after every change; stored coordinates must follow the dimensions

    def op_sketch_exit(self) -> None:
        sketch = self._open_sketch()
        params: dict[str, Any] = {"sketch": sketch.to_dict()}
        if self._sketch_face_ref is not None:
            params["face_ref"] = self._sketch_face_ref
        result = self.execute("feature_add", {"part_id": self.part_id, "type": "sketch", "params": params})
        if not result.ok:
            raise DemoError(f"草圖無法儲存：{result.message}")
        self._sketch = None
        self._sketch_face_ref = None
        self._tool = None
        self._selection = [("feature", result.data["feature_id"])]

    def op_sketch_cancel(self) -> None:
        self._open_sketch()
        self._sketch = None
        self._tool = None

    def _last_feature_id(self, type_name: str) -> str | None:
        part = self._document.parts[0]
        ids = [f.id for f in part.features if f.type == type_name]
        return ids[-1] if ids else None

    def op_form_open(self, action: str) -> None:
        if action not in ACTION_FORMS:
            raise DemoError(f"headless 環境不知道指令 {action!r} 會打開哪個表單（ACTION_FORMS：{'、'.join(ACTION_FORMS)}）")
        if self._sketch is not None:
            self.op_sketch_exit()  # a feature command clicked inside a sketch closes it first
        type_name, initial = ACTION_FORMS[action]
        values = copy.deepcopy(initial)
        if type_name in _SKETCH_FORMS:
            sketch_id = next((k for (kind, k) in self._selection if kind == "feature"), None) or self._last_feature_id("sketch")
            if sketch_id is None:
                raise DemoError("要先有草圖才能打開這個表單")
            values["sketch"] = sketch_id
            if values.get("mode") == "cut" and "face_ref" in self._document.parts[0].find(sketch_id).params:
                values["reverse"] = True
        self._form = (type_name, values)

    def op_form_set(self, values: dict[str, Any]) -> None:
        if self._form is None:
            raise DemoError("沒有開著的表單")
        self._form[1].update(copy.deepcopy(values))

    def op_form_apply(self) -> None:
        if self._form is None:
            raise DemoError("沒有開著的表單")
        type_name, values = self._form
        result = self.execute("feature_add", {"part_id": self.part_id, "type": type_name, "params": dict(values)})
        if not result.ok or result.data.get("state") == "error":
            if result.ok:
                self.session.undo()
            raise DemoError(f"特徵無法建立：{result.message or result.data.get('message', '')}")
        self._form = None
        self._selection = []

    def op_form_cancel(self) -> None:
        self._form = None

    def op_open_panel(self, id: str) -> None:  # noqa: A002
        if self.kind == "assembly":  # forms, result panels and dialogs of the assembly window
            if id not in ASSEMBLY_PANELS:
                raise DemoError(f"不認得的面板 {id!r}（{'、'.join(ASSEMBLY_PANELS)}）")
            self._panels.add(id)
            return
        if id in ("mass_properties", "measure"):
            part = self._document.parts[0] if self._document.parts else None
            if id == "mass_properties" and (part is None or part.shape is None):
                raise DemoError("沒有實體可計算質量屬性")
        else:
            raise DemoError(f"不認得的面板 {id!r}（mass_properties、measure）")
        self._panels.add(id)

    def op_close_panel(self, id: str) -> None:  # noqa: A002
        self._panels.discard(id)

    def op_set_tab(self, name: str) -> None:
        self._tab = name

    def op_select_faces(self, faces: list) -> None:
        self._selection = [("face", str(component)) for component, _index in faces]

    def op_fit_view(self) -> None:
        """Nothing to do without a 3D view."""

    def op_save(self, name: str) -> None:
        self._saved_path = save_document_of(self.kind, self._document, self.workdir / name)
        self._saved_state = self._document.to_dict(with_view=True)

    def op_drawing_export(self, kind: str, name: str) -> None:
        """Export the first sheet. DXF is the real export; the PDF is a minimal one-page placeholder (the real writer needs Qt)."""
        if self.kind != "drawing":
            raise DemoError("只有工程圖視窗能匯出 PDF／DXF")
        target = self.workdir / f"{name}.{kind}"
        self.workdir.mkdir(parents=True, exist_ok=True)
        if kind == "dxf":
            result = self.execute("drawing_export_dxf", {"path": str(target)})
            if not result.ok:
                raise DemoError(f"匯出 DXF 失敗：{result.message}")
        elif kind == "pdf":
            target.write_bytes(
                b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 842 595]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
            )
        else:
            raise DemoError(f"不認得的匯出格式 {kind!r}（pdf、dxf）")
