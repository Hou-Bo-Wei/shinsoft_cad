"""``TutorialHost`` for a real window: lesson checks read it, demos drive it (the part, assembly and drawing windows).

The UI operations (``op_<name>``, see ``shincad.tutorials.ui_ops``) do through the window's own objects what the user would
do with the mouse: the sketch editor's workspace, the PropertyManager form, the tree, the command buttons.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QWidget

from shincad.core.commands import CommandResult
from shincad.core.document import Document
from shincad.gui.selection import Pick
from shincad.gui.shortcuts import ActionRegistry
from shincad.gui.sketch.geometry2d import Snap
from shincad.gui.tutorial_part_ops import GuiPartOps
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch
from shincad.tutorials import sketch_ops
from shincad.tutorials.host import DemoError

__all__ = ["GuiHost", "PANELS"]

#: Result panels a lesson can open or check: panel id -> action id that opens it.
PANELS: dict[str, str] = {"mass_properties": "evaluate.mass_properties", "measure": "evaluate.measure"}
#: The same for the assembly window (its forms, result panels and dialogs have their own commands).
ASSEMBLY_PANELS: dict[str, str] = {
    "mate": "mate", "explode": "explode", "motion": "motion", "interference": "interference", "mass_properties": "mass",
    "measure": "measure.measure", "clearance": "aq.clearance",
}


class GuiHost(GuiPartOps):
    """The lesson's view of one window."""

    def __init__(self, window: QWidget, kind: str, workdir: Path) -> None:
        self.window = window
        self.kind = kind
        self.workdir = workdir
        self._registry: ActionRegistry | None = None

    # -- shortcuts into the window --------------------------------------------------------------------------------

    @property
    def controller(self):  # type: ignore[no-untyped-def]
        return self.window.controller  # type: ignore[attr-defined]

    @property
    def editor(self):  # type: ignore[no-untyped-def]
        return getattr(self.window, "sketch_editor", None)

    @property
    def panel(self):  # type: ignore[no-untyped-def]
        return getattr(self.window, "property_panel", None)

    def action(self, action_id: str):  # type: ignore[no-untyped-def]
        if self._registry is None:
            self._registry = ActionRegistry(self.window)
        else:
            self._registry.rescan()
        found = self._registry.action(action_id)
        if found is None:
            raise DemoError(f"這個視窗沒有指令按鈕 {action_id!r}")
        return found

    # -- TutorialHost -----------------------------------------------------------------------------------------------

    @property
    def document(self) -> Document:
        return self.controller.document

    def execute(self, name: str, params: dict[str, Any]) -> CommandResult:
        return self.controller.execute(name, params, report=False)

    def sketch(self) -> Sketch | None:
        editor = self.editor
        return editor.ws.sketch if editor is not None and editor.active else None

    def sketch_fully_defined(self) -> bool:
        editor = self.editor
        return editor is not None and editor.active and bool(editor.ws.fully_defined)

    def sketch_tool(self) -> str | None:
        editor = self.editor
        return editor.tool.name if editor is not None and editor.active and editor.tool is not None else None

    def form(self) -> str | None:
        panel = self.panel
        return panel.feature_type_name if panel is not None and panel.mode != "idle" else None

    def form_value(self, key: str) -> Any:
        panel = self.panel
        if panel is None or panel.mode == "idle" or key not in panel.field_keys():
            return None
        return panel.field_value(key)

    def selection(self) -> list[tuple[str, str]]:
        model = getattr(self.window, "selection", None)
        if model is None:
            return []
        return [(pick.kind, pick.key if pick.key else str(pick.index)) for pick in model.items()]

    def _assembly_panel_open(self, panel_id: str) -> bool:
        w = self.window
        if panel_id == "mate":
            return w.mate_panel.mode != "idle"  # type: ignore[attr-defined]
        if panel_id == "explode":
            return w.explode_panel.mode != "idle"  # type: ignore[attr-defined]
        if panel_id == "motion":
            return bool(w.motion_panel.isVisible())  # type: ignore[attr-defined]
        if panel_id == "measure":
            tool = w.measure._tool  # type: ignore[attr-defined]
            return tool is not None and bool(tool.active)
        widget = {
            "interference": getattr(w, "interference_panel", None), "mass_properties": getattr(w, "mass_dialog", None),
            "clearance": w.aq.clearance_dialog,  # type: ignore[attr-defined]
        }.get(panel_id)
        return widget is not None and widget.isVisible()

    def panel_open(self, panel_id: str) -> bool:
        if self.kind == "assembly":
            return self._assembly_panel_open(panel_id)
        if panel_id == "mass_properties":
            dialog = getattr(getattr(self.window, "evaluate", None), "_mass_dialog", None)
            return dialog is not None and dialog.isVisible()
        if panel_id == "measure":
            tool = getattr(getattr(self.window, "evaluate", None), "_measure_tool", None)
            return tool is not None and bool(tool.active)
        return False

    def current_tab(self) -> str:
        manager = getattr(self.window, "command_manager", None)
        return manager.current_tab() if manager is not None else ""

    def saved_path(self) -> str | None:
        path = self.controller.path
        return str(path) if path is not None else None

    def is_dirty(self) -> bool:
        return bool(self.controller.is_dirty)

    def run_ui(self, op: str, params: dict[str, Any]) -> None:
        method = getattr(self, f"op_{op}", None)
        if method is None:
            raise DemoError(f"示範用的 UI 操作 {op!r} 在這個視窗沒有實作")
        try:
            method(**params)
        except DemoError:
            raise
        except (SketchError, ValueError, KeyError) as exc:
            raise DemoError(f"UI 操作 {op!r} 失敗：{exc}") from exc

    # -- UI operations -----------------------------------------------------------------------------------------------

    def _first_face(self, spec: dict) -> int:
        from shincad.kernel.selectors import select_faces

        part = self.controller.part
        if part is None or part.shape is None:
            raise DemoError("零件還沒有實體，無法選面")
        return select_faces(part.shape, spec)[0]

    def op_select(
        self, plane: str | None = None, face: dict | None = None, edges: list | None = None, feature: str | None = None,
        clear: bool | None = None,
    ) -> None:
        selection = self.window.selection  # type: ignore[attr-defined]
        tree = self.window.feature_tree  # type: ignore[attr-defined]
        if plane is not None:
            from shincad.gui.feature_tree import KIND_PLANE

            item = tree.item_for_key((KIND_PLANE, plane))
            if item is None:
                raise DemoError(f"特徵管理員裡沒有 {plane} 基準面")
            tree.setCurrentItem(item)
        elif face is not None:
            selection.set([Pick("face", index=self._first_face(face))])
        elif edges is not None:
            from shincad.kernel.selectors import select_edges

            picks = []
            for spec in edges:
                picks += [Pick("edge", index=index) for index in select_edges(self.controller.part.shape, spec)]
            selection.set(picks)
        elif feature is not None:
            if not tree.select_feature(feature):
                raise DemoError(f"特徵管理員裡沒有特徵 {feature}")
        else:
            selection.clear()

    def op_sketch_begin(self, plane: str | None = None, face: dict | None = None) -> None:
        editor = self.editor
        if editor is None or editor.active:
            raise DemoError("請先結束目前的草圖")
        if plane is not None:
            started = editor.begin_new(plane)
        else:
            started = editor.begin_on_face(self._first_face(face))  # type: ignore[arg-type]
        if not started:
            raise DemoError("草圖無法開始")

    def _workspace(self):  # type: ignore[no-untyped-def]
        editor = self.editor
        if editor is None or not editor.active:
            raise DemoError("沒有開啟的草圖")
        return editor.ws

    def op_sketch_add(self, entity: str, **p: Any) -> None:
        ws = self._workspace()
        origin = Snap("origin", (0.0, 0.0))
        if entity == "center_rectangle":
            ws.add_center_rectangle(origin, (float(p["width"]) / 2, float(p["height"]) / 2))
        elif entity == "rectangle":
            ws.add_rectangle(tuple(p["corner1"]), tuple(p["corner2"]))
        elif entity == "line":
            ws.add_line(tuple(p["p1"]), tuple(p["p2"]))
        elif entity == "circle":
            center = tuple(p["center"])
            ws.add_circle(origin if center == (0, 0) or center == (0.0, 0.0) else center, float(p["radius"]))
        else:
            raise DemoError(f"不認得的草圖圖元 {entity!r}（center_rectangle、rectangle、line、circle）")
        self.editor.set_tool("select")
        self.editor.refresh()

    def op_sketch_dimension(self, **p: Any) -> None:
        ws = self._workspace()
        kind, refs, value = sketch_ops.dimension_spec(ws.sketch, p)
        ws.set_dimension(kind, refs, value, None)
        self.editor.refresh()

    def op_sketch_exit(self) -> None:
        editor = self.editor
        if editor is None or not editor.active:
            raise DemoError("沒有開啟的草圖")
        if not editor.confirm() or editor.active:
            raise DemoError("草圖無法儲存")

    def op_sketch_cancel(self) -> None:
        editor = self.editor
        if editor is None or not editor.active:
            raise DemoError("沒有開啟的草圖")
        editor.cancel(ask=False)

    def op_form_open(self, action: str) -> None:
        self.action(action).trigger()
        if self.form() is None:
            raise DemoError(f"按「{action}」沒有打開表單（要先選好草圖或平面嗎？）")

    def op_form_set(self, values: dict[str, Any]) -> None:
        panel = self.panel
        if panel is None or panel.mode == "idle":
            raise DemoError("沒有開著的表單")
        for key, value in values.items():
            if key not in panel.field_keys():
                raise DemoError(f"表單沒有欄位 {key!r}")
            panel.set_field(key, value)

    def op_form_apply(self) -> None:
        panel = self.panel
        if panel is None or panel.mode == "idle":
            raise DemoError("沒有開著的表單")
        if not panel.apply():
            raise DemoError(f"特徵無法建立：{panel.error_label.text()}")

    def op_form_cancel(self) -> None:
        if self.panel is not None:
            self.panel.cancel()

    def op_open_panel(self, id: str) -> None:  # noqa: A002
        if self.kind == "assembly":
            if id not in ASSEMBLY_PANELS:
                raise DemoError(f"不認得的面板 {id!r}（{'、'.join(ASSEMBLY_PANELS)}）")
            if not self.panel_open(id):  # the 動作研究 button toggles, so never press it for a panel that is already open
                self.action(ASSEMBLY_PANELS[id]).trigger()
            if not self.panel_open(id):
                raise DemoError(f"面板 {id} 沒有打開")
            return
        if id not in PANELS:
            raise DemoError(f"不認得的面板 {id!r}（{'、'.join(PANELS)}）")
        self.action(PANELS[id]).trigger()
        if not self.panel_open(id):
            raise DemoError(f"面板 {id} 沒有打開")

    def op_close_panel(self, id: str) -> None:  # noqa: A002
        if self.kind == "assembly":
            self._close_assembly_panel(id)
            return
        dialog = getattr(getattr(self.window, "evaluate", None), "_mass_dialog", None)
        if id == "mass_properties" and dialog is not None:
            dialog.close()
        elif id == "measure":
            tool = getattr(getattr(self.window, "evaluate", None), "_measure_tool", None)
            if tool is not None and tool.active:
                tool.stop()

    def _close_assembly_panel(self, panel_id: str) -> None:
        w = self.window
        if not self.panel_open(panel_id):
            return
        if panel_id == "mate":
            w.mate_panel.cancel()  # type: ignore[attr-defined]
        elif panel_id == "explode":
            w.explode_panel.accept()  # type: ignore[attr-defined]  # ✓ keeps the steps the learner already added
        elif panel_id == "motion":
            w.motion_action.trigger()  # type: ignore[attr-defined]
        elif panel_id == "measure":
            w.measure._tool.stop()  # type: ignore[attr-defined]
        elif panel_id == "clearance":
            w.aq.clearance_dialog.close()  # type: ignore[attr-defined]
        else:
            getattr(w, "interference_panel" if panel_id == "interference" else "mass_dialog").close()

    def op_set_tab(self, name: str) -> None:
        manager = getattr(self.window, "command_manager", None)
        if manager is None or not manager.set_current_tab(name):
            raise DemoError(f"沒有指令分頁 {name!r}")

    def op_select_faces(self, faces: list) -> None:
        self.window.selection.set([Pick("face", index=int(index), key=str(component)) for component, index in faces])  # type: ignore[attr-defined]

    def op_fit_view(self) -> None:
        viewport = getattr(self.window, "viewport", None)
        if viewport is None:
            raise DemoError("這個視窗沒有 3D 視圖")
        viewport.fit_all()

    def op_save(self, name: str) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.controller.save(self.workdir / name)

    def op_drawing_export(self, kind: str, name: str) -> None:
        window = self.window
        if self.kind != "drawing" or not hasattr(window, "export_pdf"):
            raise DemoError("只有工程圖視窗能匯出 PDF／DXF")
        self.workdir.mkdir(parents=True, exist_ok=True)
        if kind not in ("pdf", "dxf"):
            raise DemoError(f"不認得的匯出格式 {kind!r}（pdf、dxf）")
        done = window.export_pdf(str(self.workdir / f"{name}.pdf")) if kind == "pdf" else window.export_dxf(str(self.workdir / f"{name}.dxf"))
        if not done:
            raise DemoError("匯出失敗")
