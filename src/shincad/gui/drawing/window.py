"""Drawing window: sheet graphics area, FeatureManager-like tree, property forms, CommandManager tab 「工程圖」.

One document per window, as in the part and assembly windows. All edits go through ``shincad.drawing.commands``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QDialog,
    QDialogButtonBox,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from shincad.core.commands import CommandResult
from shincad.core.options import start_path
from shincad.drawing.fileio import FILE_EXTENSION, FileFormatError
from shincad.drawing.model import item_by_id, view_scale
from shincad.drawing.render import view_inverse
from shincad.drawing.views import ViewGeometry, compute_view
from shincad.gui import window_fit
from shincad.gui.scroll_stack import scrollable
from shincad.gui import file_ui
from shincad.gui.actions import make_action
from shincad.gui.chat_panel import ChatPanel
from shincad.gui.command_manager import CommandGroup, CommandManager
from shincad.gui.drawing import ai_context, al_forms, tools as tools_module, tools_w
from shincad.gui.drawing.al_install import WaveAL
from shincad.gui.drawing.controller import DrawingController
from shincad.gui.drawing.panels import DrawingTree, PropertiesPanel, ToolPanel
from shincad.gui.drawing.scene import DrawingView, SheetScene
from shincad.gui import thumbnails
from shincad.gui.productivity import ProductivityHost
from shincad.gui.tutorial_ui import TutorialUi
from shincad.gui.task_pane import PANEL_WIDTH as TASK_PANE_WIDTH, TaskPane

_logger = logging.getLogger("shincad.gui")

LEFT_WIDTH = 320
DRAWING_FILTER = f"ShinCAD 工程圖 (*{FILE_EXTENSION})"
DXF_FILTER = "DXF 檔 (*.dxf)"
PDF_FILTER = "PDF 檔 (*.pdf)"


def _is_sheet_metal(part: Any) -> bool:
    """Whether the loaded part has a built sheet-metal feature (so it has a flat pattern)."""
    from shincad.core.sheetmetal_features import part_settings

    try:
        return part_settings(part) is not None
    except Exception:  # noqa: BLE001
        return False


def _pick_open_path(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "開啟", start_path("open"), file_ui.OPEN_FILTER + f";;工程圖 (*{FILE_EXTENSION})")
    return path


def _pick_save_path(parent: QWidget, suggested: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "另存工程圖", start_path("save", suggested), DRAWING_FILTER)
    return path


def _pick_export_path(parent: QWidget, title: str, suggested: str, file_filter: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, title, suggested, file_filter)
    return path


def _ask_text(parent: QWidget, title: str, label: str, text: str, multiline: bool) -> str | None:
    """Module level so tests can replace it; None when cancelled."""
    if not multiline:
        value, ok = QInputDialog.getText(parent, title, label, text=text)
        return value if ok else None
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(label))
    edit = QPlainTextEdit(text)
    layout.addWidget(edit)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    box.button(QDialogButtonBox.StandardButton.Ok).setText("確定")
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    try:
        return edit.toPlainText() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()


class DrawingWindow(QMainWindow):
    """Top-level window of one drawing document."""

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self._settings = settings
        self.resize(1280, 800)
        window_fit.install()  # opens inside the screen's available area (also dialogs)
        self.controller = DrawingController(self)
        self.scene = SheetScene(self)
        self.view = DrawingView(self.scene)
        self.render = None
        self.sheet_id: str = self.controller.drawing["sheets"][0]["id"]
        self.selected: set[str] = set()
        self._source_key: tuple | None = None
        self._refreshing = False
        self.tree = DrawingTree(self.controller)
        self.properties = PropertiesPanel(self.controller)
        self.tool_panel = ToolPanel()
        self.command_manager = CommandManager(settings)
        self.sheet_tabs = QTabBar()
        self.sheet_tabs.setShape(QTabBar.Shape.RoundedSouth)
        self.sheet_tabs.setExpanding(False)
        self.chat_panel = ChatPanel(
            self.controller, None, drawing=True,
            context_provider=lambda: ai_context.selection_text(self.controller, self.sheet_id, self.selected, self.tool.title),
        )
        self.chat_panel.can_start = self._ai_blocker
        self.task_pane = TaskPane()
        self.task_pane.add_tab("AI 助手", self.chat_panel)
        self.tools = {cls.key: cls(self) for cls in (*tools_module.TOOLS, *tools_w.TOOLS)}
        self.tool = self.tools["select"]
        #: Replaceable by tests: (title, label, text, multiline) -> text or None.
        self.text_asker = lambda title, label, text, multiline: _ask_text(self, title, label, text, multiline)

        self._build_layout()
        self._build_actions()
        self.al = WaveAL(self)  # Wave AL: sheet format, layers, drawing sketch, weld symbols, auto balloons
        self._build_menus()
        self._build_command_manager()
        self._connect()
        self.refresh()
        self.productivity = ProductivityHost(  # Wave AH: options, shortcuts, S bar, gestures, recent files, autosave
            self, self.controller, "drawing", thumbnail=lambda: thumbnails.graphics_scene_png(self.scene),
            file_menu=self.file_menu, tools_menu=self.tools_menu, gesture_widget=self.view.viewport(), task_pane=self.task_pane,
            save_first=self.save, open_path=self.open_recent_path, open_ai_settings=self.open_ai_settings,
        )
        self.tutorial_ui = TutorialUi(self, "drawing")  # Wave BF: 說明 → 新手教學…
        self.tutorial_ui.install_help_menu(self.menuBar())

    def open_recent_path(self, path: str) -> bool:
        """檔案 → 最近開啟: always a window of its own (this one keeps its drawing)."""
        from shincad.gui import windows

        return windows.open_any_path(self._settings, path, self) is not None

    # -- layout --------------------------------------------------------------------------------------------

    def _build_layout(self) -> None:
        manager_page = QSplitter(Qt.Orientation.Vertical)
        manager_page.addWidget(self.tree)
        manager_page.addWidget(scrollable(self.properties))  # the forms are tall: scroll them instead of growing the window
        manager_page.setStretchFactor(0, 3)
        manager_page.setStretchFactor(1, 2)
        manager_page.setSizes([280, 320])  # the tree's size hint is tall: without this the form below it shows only one row
        self.left_stack = QStackedWidget()
        self.left_stack.addWidget(manager_page)
        self.left_stack.addWidget(self.tool_panel)
        self.left_stack.setMinimumWidth(280)
        center = QWidget()
        column = QVBoxLayout(center)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.view, 1)
        column.addWidget(self.sheet_tabs)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.left_stack)
        self.splitter.addWidget(center)
        self.splitter.addWidget(self.task_pane)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([LEFT_WIDTH, 1280 - LEFT_WIDTH - self.task_pane.collapsed_width(), self.task_pane.collapsed_width()])
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.command_manager)
        outer.addWidget(self.splitter, 1)
        self.setCentralWidget(holder)
        self.coords_label = QLabel("")
        self.model_label = QLabel("")
        self.statusBar().addPermanentWidget(self.coords_label)
        self.statusBar().addPermanentWidget(self.model_label)
        self.statusBar().addPermanentWidget(QLabel("MMGS"))

    def _build_actions(self) -> None:
        def action(text: str, icon_name: str, tip: str, slot, shortcuts=None, checkable=False) -> QAction:  # type: ignore[no-untyped-def]
            return make_action(self, text, icon_name, tip, slot, shortcuts, checkable=checkable)

        self.new_action = action("新建", "new", "建立新的零件、組合件或工程圖", self.new_document, ["Ctrl+N"])
        self.open_action = action("開啟…", "open", "開啟零件、組合件或工程圖", self.open_any, ["Ctrl+O"])
        self.save_action = action("儲存", "save", "儲存工程圖", self.save, ["Ctrl+S"])
        self.save_as_action = action("另存新檔…", "save_as", "以新的檔名儲存工程圖", self.save_as, ["Ctrl+Shift+S"])
        self.pdf_action = action("匯出 PDF…", "export_pdf", "把所有圖頁匯出成向量 PDF（紙張大小與比例正確）", self.export_pdf)
        self.dxf_action = action("匯出 DXF…", "export", "把目前的圖頁匯出成 DXF（R2000，單位 mm）", self.export_dxf)
        self.undo_action = action("復原", "undo", "復原上一個動作", self.controller.undo, ["Ctrl+Z"])
        self.redo_action = action("重做", "redo", "重做被復原的動作", self.controller.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.rebuild_action = action("重新計算", "rebuild", "重新讀取零件或組合件檔，重新計算所有視圖", self.rebuild, ["Ctrl+B"])
        self.delete_action = action("刪除", "delete", "刪除選取的視圖、尺寸或註解", self.delete_selected, ["Delete"])
        self.fit_action = action("縮放至適當大小", "fit_all", "把整張圖紙放進視窗", self.fit, ["F"])
        self.exit_action = action("離開", "exit", "關閉這個工程圖視窗", self.close)
        self.select_action = action("選取", "select", "選取與移動視圖、尺寸、註解", lambda: self.set_tool("select"))
        self.model_view_action = action("模型視角", "drawing_view", "放置模型的視圖（前、後、左、右、上、下、等角）", lambda: self.set_tool("model_view"))
        self.standard_action = action("標準三視圖", "standard_views", "一次放前視、上視、右視（依投影法排列）與等角視", self.add_standard_views)
        self.projected_action = action("投影視圖", "projected_view", "由選取的視圖往某個方向投影出新視圖", lambda: self.set_tool("projected"))
        self.section_action = action("剖面視圖", "section_view", "畫剖面線並產生剖面視圖（含剖面線）", lambda: self.set_tool("section"))
        self.detail_action = action("細部放大圖", "detail_view", "圈出一塊範圍並以較大的比例畫出", lambda: self.set_tool("detail"))
        self.dimension_action = action("智慧型尺寸", "dimension", "在視圖的邊線或點上標註尺寸（水平、垂直、對齊、直徑、半徑、角度）", lambda: self.set_tool("dimension"))
        self.model_items_action = action("模型項目", "model_items", "把零件草圖與伸長的尺寸匯入視圖", self.import_model_items)
        self.center_mark_action = action("中心符號線", "center_mark", "在圓上加十字中心符號", lambda: self.set_tool("center_mark"))
        self.centerline_action = action("中心線", "centerline", "在兩條平行線或兩個圓之間畫中心線", lambda: self.set_tool("centerline"))
        self.note_action = action("註解", "note", "在圖紙上加文字註解", lambda: self.set_tool("note"))
        self.balloon_action = action("零件號球", "balloon", "在組合件視圖上為零組件加項次號球", lambda: self.set_tool("balloon"))
        self.bom_action = action("材料明細表", "bom", "依組合件的零組件產生材料明細表", lambda: self.set_tool("bom"))
        self.aux_view_action = action("輔助視圖", "aux_view", "垂直於一條參考邊線的視圖（看斜面的真實形狀）", lambda: self.set_tool("auxiliary"))
        self.aligned_section_action = action("對齊剖面", "aligned_section", "兩段剖面線，斜切面轉到與第一段同一平面再投影", lambda: self.set_tool("aligned_section"))
        self.broken_out_action = action("局部剖視", "broken_out", "在視圖上圈一塊範圍，往內切開到指定深度", lambda: self.set_tool("broken_out"))
        self.break_view_action = action("斷裂視圖", "break_view", "拿掉長零件中間一段，兩半靠攏並畫斷裂線（尺寸仍顯示真實長度）", lambda: self.set_tool("break_view"))
        self.crop_action = action("裁剪視圖", "crop_view", "只保留視圖中圓形或封閉雲形線範圍內的線條", lambda: self.set_tool("crop"))
        self.surface_finish_action = action("表面粗糙度", "surface_finish", "在邊線上標註表面粗糙度符號", lambda: self.set_tool("surface_finish"))
        self.gdt_action = action("幾何公差", "gdt", "標註幾何公差特徵控制框（符號、公差、最多三個基準）", lambda: self.set_tool("gdt"))
        self.datum_action = action("基準特徵符號", "datum", "標註基準特徵符號（A、B、C）", lambda: self.set_tool("datum"))
        self.hole_table_action = action("孔表", "hole_table", "依視圖上的孔產生孔表（標籤、X、Y、尺寸）", lambda: self.set_tool("hole_table"))
        self.revision_table_action = action("修訂表", "revision_table", "放置修訂表（版次、說明、日期、核准）", lambda: self.set_tool("revision_table"))
        self.general_table_action = action("一般表格", "table", "放置可編輯儲存格的一般表格", lambda: self.set_tool("general_table"))
        self.harness_action = action("攤平佈線", "harness", "把組合件的線束攤平成 2D 線束圖並附電線清單", self.add_harness)
        self.flat_view_action = action("平板型式", "flat_view", "把鈑金零件的展開圖（含彎折線與彎折表）放到工程圖上", self.add_flat_view)
        self.add_sheet_action = action("新增圖頁", "sheet", "在工程圖加一張圖頁", self.add_sheet)
        self.delete_sheet_action = action("刪除圖頁", "delete", "刪除目前的圖頁", self.delete_sheet)
        self.task_pane_action = action("任務窗格", "task_pane", "顯示或收合右側的任務窗格（AI 助手）", self.toggle_task_pane)

    def _build_menus(self) -> None:
        menus = self.menuBar()
        file_menu = menus.addMenu("檔案")
        self.file_menu = file_menu
        for item in (self.new_action, self.open_action, self.save_action, self.save_as_action):
            file_menu.addAction(item)
        file_menu.addSeparator()
        file_menu.addAction(self.pdf_action)
        file_menu.addAction(self.dxf_action)
        file_menu.addSeparator()
        file_menu.addAction(self.exit_action)
        edit_menu = menus.addMenu("編輯")
        for item in (self.undo_action, self.redo_action, self.rebuild_action, self.delete_action):
            edit_menu.addAction(item)
        view_menu = menus.addMenu("檢視")
        view_menu.addAction(self.fit_action)
        view_menu.addAction(self.task_pane_action)
        insert_menu = menus.addMenu("插入")
        for item in (
            self.model_view_action, self.standard_action, self.projected_action, self.section_action, self.detail_action,
        ):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        for item in (
            self.model_items_action, self.dimension_action, self.center_mark_action, self.centerline_action, self.note_action,
            self.balloon_action, self.bom_action,
        ):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        for item in (self.aux_view_action, self.aligned_section_action, self.broken_out_action, self.break_view_action, self.crop_action):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        for item in (
            self.surface_finish_action, self.gdt_action, self.datum_action, self.hole_table_action, self.revision_table_action,
            self.general_table_action,
        ):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        insert_menu.addAction(self.harness_action)
        insert_menu.addAction(self.flat_view_action)
        sheet_menu = menus.addMenu("圖頁")
        sheet_menu.addAction(self.add_sheet_action)
        sheet_menu.addAction(self.delete_sheet_action)
        self.al.extend_menus(insert_menu, sheet_menu)
        self.tools_menu = menus.addMenu("工具")  # 選項 and 自訂 are added by the productivity host

    def _build_command_manager(self) -> None:
        manager = self.command_manager
        manager.add_tab(
            "工程圖",
            [
                self.select_action,
                None,
                CommandGroup(self.model_view_action, self.standard_action, self.projected_action),
                CommandGroup(self.section_action, self.aligned_section_action),
                CommandGroup(self.detail_action, self.broken_out_action),
                CommandGroup(self.aux_view_action, self.break_view_action, self.crop_action),
                None,
                self.dimension_action,
                self.model_items_action,
                CommandGroup(self.center_mark_action, self.centerline_action),
                CommandGroup(self.note_action, self.balloon_action),
                self.bom_action,
                None,
                CommandGroup(self.harness_action, self.flat_view_action),
            ],
        )
        manager.add_tab(
            "註記",
            [
                self.surface_finish_action, self.gdt_action, self.datum_action, None, self.hole_table_action, self.revision_table_action,
                self.general_table_action, None, *self.al.annotation_actions,
            ],
        )
        self.al.add_tabs(manager)
        manager.add_tab("輸出", [self.pdf_action, self.dxf_action])
        manager.set_current_tab("工程圖")

    def _connect(self) -> None:
        controller = self.controller
        controller.changed.connect(self.refresh)
        controller.state_changed.connect(self._refresh_state)
        controller.replaced.connect(self._replaced)
        controller.error.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.tree.item_chosen.connect(self._tree_chosen)
        self.view.mouse_event.connect(self._mouse)
        self.view.key_pressed.connect(self._key)
        self.sheet_tabs.currentChanged.connect(self._tab_changed)
        self.tool_panel.cancelled.connect(lambda: self.set_tool("select"))
        self.task_pane.expanded_changed.connect(self._on_task_pane_toggled)
        self.chat_panel.settings_requested.connect(self.open_ai_settings)

    # -- AI assistant -------------------------------------------------------------------------------------------------------

    def _ai_blocker(self) -> str | None:
        """The assistant edits the drawing through commands: drop whatever the active tool has half collected first."""
        if self.tool.key != "select":  # the select tool's cancel would drop the selection the assistant is told about
            self.tool.cancel()
        return None

    def _on_task_pane_toggled(self, expanded: bool) -> None:
        sizes = self.splitter.sizes()
        collapsed = self.task_pane.collapsed_width()
        target = TASK_PANE_WIDTH + collapsed if expanded else collapsed
        sizes[1] = max(200, sizes[1] + sizes[2] - target)
        sizes[2] = target
        self.splitter.setSizes(sizes)

    def toggle_task_pane(self) -> None:
        if self.task_pane.expanded:
            self.task_pane.collapse()
        else:
            self.task_pane.expand()

    def open_ai_settings(self) -> None:
        from shincad.gui.ai_settings_dialog import AiSettingsDialog

        dialog = AiSettingsDialog(self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.statusBar().showMessage("AI 助手設定已儲存", 5000)
            self.chat_panel.settings_changed()
        else:
            self.chat_panel.refresh_state()
        dialog.deleteLater()

    # -- accessors for the tools -----------------------------------------------------------------------------------

    @property
    def drawing(self) -> dict[str, Any]:
        return self.controller.drawing

    def run(self, name: str, params: dict | None = None) -> CommandResult:
        result = self.controller.execute(name, params)
        if not result.ok:
            self.statusBar().showMessage(result.message, 8000)
        return result

    def status(self, text: str) -> None:
        self.statusBar().showMessage(text, 6000)

    def ask_text(self, title: str, label: str, text: str, multiline: bool) -> str | None:
        return self.text_asker(title, label, text, multiline)

    def geometry(self, view: dict[str, Any]) -> ViewGeometry | None:
        geometry = compute_view(self.drawing, view, self.controller.source)
        return None if geometry.error else geometry

    def view_scale(self, view: dict[str, Any]) -> float:
        return view_scale(self.drawing, view)

    def to_local(self, view: dict[str, Any], x: float, y: float) -> tuple[float, float]:
        """Sheet point -> the view's model coordinates."""
        return view_inverse(self.drawing, view, self.geometry(view))((x, y))

    def model_view_options(self) -> dict[str, Any]:
        return self.tool_panel.view_options()

    def selected_view(self) -> dict[str, Any] | None:
        for owner in sorted(self.selected):
            if owner.startswith("view:"):
                try:
                    return item_by_id(self.drawing, "views", owner.split(":", 1)[1])
                except KeyError:
                    return None
        return None

    # -- tools and mouse --------------------------------------------------------------------------------------------

    def set_tool(self, key: str) -> None:
        self.tool.deactivate()
        self.tool = self.tools[key]
        self.tool.activate()
        for name, act in (
            ("select", self.select_action), ("model_view", self.model_view_action), ("projected", self.projected_action),
            ("section", self.section_action), ("detail", self.detail_action), ("dimension", self.dimension_action),
            ("center_mark", self.center_mark_action), ("centerline", self.centerline_action), ("note", self.note_action),
            ("balloon", self.balloon_action), ("bom", self.bom_action), ("auxiliary", self.aux_view_action),
            ("aligned_section", self.aligned_section_action), ("broken_out", self.broken_out_action),
            ("break_view", self.break_view_action), ("crop", self.crop_action), ("surface_finish", self.surface_finish_action),
            ("gdt", self.gdt_action), ("datum", self.datum_action), ("hole_table", self.hole_table_action),
            ("revision_table", self.revision_table_action), ("general_table", self.general_table_action),
        ):
            act.setCheckable(True)
            act.setChecked(name == key)
        self.al.sync_checked(key)
        if key == "select":
            self.left_stack.setCurrentIndex(0)
            self.view.unsetCursor()
        else:
            self.tool_panel.show_tool(self.tool.title, self.tool.hint, key == "model_view")
            self.left_stack.setCurrentIndex(1)
            self.view.setCursor(Qt.CursorShape.CrossCursor)
            self.status(self.tool.hint)

    def _mouse(self, kind: str, x: float, y: float, mods) -> None:  # type: ignore[no-untyped-def]
        self.coords_label.setText(f"X {x:.1f}  Y {y:.1f} mm")
        handler = {"press": self.tool.press, "move": self.tool.move, "release": self.tool.release, "double": self.tool.double}[kind]
        handler(x, y, mods)

    def _key(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.key() == Qt.Key.Key_Escape:
            if not self.tool.cancel():
                if self.tool.key != "select":
                    self.set_tool("select")
            event.accept()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if getattr(self.tool, "key_enter", lambda: False)():
                event.accept()
        elif event.key() == Qt.Key.Key_Delete:
            self.delete_selected()
            event.accept()

    # -- selection ------------------------------------------------------------------------------------------------------

    def select_owner(self, owner: str, *, additive: bool = False) -> None:
        owners = set(self.selected) if additive else set()
        if owner:
            if additive and owner in owners:
                owners.discard(owner)
            else:
                owners.add(owner)
        self._set_selected(owners)

    def _set_selected(self, owners: set[str]) -> None:
        self.selected = owners
        self.scene.set_selected(owners)
        single = next(iter(owners)) if len(owners) == 1 else ""
        kind, _, item_id = single.partition(":")
        if kind == "viewline":
            kind = "view"
        if kind in ("view", "dim", "mark", "note", "balloon", "table", "anno", *al_forms.KINDS) and item_id:
            self.tree.choose(kind, item_id)
            self.properties.set_selection(kind, item_id)
        else:
            self.tree.clear_choice()
            self.properties.set_selection("", "")

    def set_hover(self, owner: str) -> None:
        self.scene.set_hover(owner if owner not in self.selected else "")

    def _tree_chosen(self, kind: str, item_id: str) -> None:
        if kind == "sheet":
            self._switch_sheet(item_id)
            self.properties.set_selection("sheet", item_id)
            self.selected = set()
            self.scene.set_selected(set())
            return
        if kind in ("view", "dim", "mark", "note", "balloon", "table", "anno", "dsk"):
            owner = f"{kind}:{item_id}"
            self.selected = {owner}
            self.scene.set_selected(self.selected)
            self.properties.set_selection(kind, item_id)
            return
        self.selected = set()
        self.scene.set_selected(set())
        self.properties.set_selection("", "")

    def edit_text_of(self, owner: str) -> None:
        kind, item_id = owner.split(":", 1)
        if kind == "dim":
            dim = item_by_id(self.drawing, "dimensions", item_id)
            text = self.ask_text("尺寸文字", "取代文字（<DIM> 代表量測值，留空還原）：", dim.get("text", ""), False)
            if text is not None:
                self.run("dimension_edit", {"dimension_id": item_id, "text": text})
        elif kind == "anno":
            anno = item_by_id(self.drawing, "annotations", item_id)
            key, label = {"surface_finish": ("ra", "Ra 值："), "gdt": ("tolerance", "公差值："), "datum": ("label", "基準代號：")}[anno["kind"]]
            text = self.ask_text("符號標註", label, str(anno.get(key, "")), False)
            if text is not None and (text or anno["kind"] == "surface_finish"):
                self.run("annotation_edit", {"annotation_id": item_id, key: text})
        elif kind == "note":
            note = item_by_id(self.drawing, "notes", item_id)
            text = self.ask_text("註解", "註解文字：", note["text"], True)
            if text:
                self.run("note_edit", {"note_id": item_id, "text": text})
        elif kind in ("ftext", "dsk"):
            self.al.edit_text_of(owner)

    def delete_selected(self) -> None:
        for owner in sorted(self.selected):
            kind, _, item_id = owner.partition(":")
            if kind in ("fline", "ftext", "fimg"):  # the items of the sheet format being edited
                self.run("sheet_format_item_delete", {"sheet_id": self.sheet_id, "item_id": item_id})
                continue
            command = {
                "dsk": ("drawing_sketch_delete", "item_id"), "view": ("view_delete", "view_id"), "dim": ("dimension_delete", "dimension_id"), "mark": ("mark_delete", "mark_id"),
                "note": ("note_delete", "note_id"), "balloon": ("balloon_delete", "balloon_id"), "table": ("table_delete", "table_id"),
                "anno": ("annotation_delete", "annotation_id"),
            }.get(kind)
            if command is not None:
                self.run(command[0], {command[1]: item_id})
        self.selected = set()
        self.scene.set_selected(set())

    # -- sheets ------------------------------------------------------------------------------------------------------------

    def _sheets(self) -> list[dict[str, Any]]:
        return self.drawing["sheets"]

    def _switch_sheet(self, sheet_id: str) -> None:
        if sheet_id != self.sheet_id and any(s["id"] == sheet_id for s in self._sheets()):
            self.sheet_id = sheet_id
            self.view.fit_pending = True
            self.refresh()

    def _tab_changed(self, index: int) -> None:
        if self._refreshing or index < 0 or index >= len(self._sheets()):
            return
        self._switch_sheet(self._sheets()[index]["id"])

    def add_sheet(self) -> None:
        result = self.run("sheet_add", {})
        if result.ok:
            self._switch_sheet(result.data["sheet_id"])

    def delete_sheet(self) -> None:
        self.run("sheet_delete", {"sheet_id": self.sheet_id})

    # -- display ----------------------------------------------------------------------------------------------------------

    def _replaced(self) -> None:
        self.sheet_id = self.drawing["sheets"][0]["id"]
        self.selected = set()
        self.view.fit_pending = True
        self.set_tool("select")

    def refresh(self) -> None:
        """Redraw the current sheet from the document (view geometry is cached, so this is cheap after the first time)."""
        if self._refreshing:
            return
        self._refreshing = True
        try:
            sheets = self._sheets()
            if not any(s["id"] == self.sheet_id for s in sheets):
                self.sheet_id = sheets[0]["id"]
            self.sheet_tabs.blockSignals(True)
            while self.sheet_tabs.count():
                self.sheet_tabs.removeTab(0)
            for sheet in sheets:
                self.sheet_tabs.addTab(sheet["name"])
            self.sheet_tabs.setCurrentIndex(next(i for i, s in enumerate(sheets) if s["id"] == self.sheet_id))
            self.sheet_tabs.blockSignals(False)
            self.render = self.controller.render(self.sheet_id, edit_format=self.al.editing_format)
            self.selected = {o for o in self.selected if self._owner_exists(o)}
            self.scene.selected = set(self.selected)
            self.scene.load(self.render)
            page = (self.sheet_id, self.render.width, self.render.height)
            if page != getattr(self, "_page", page):  # another paper size (or sheet): show the whole page again
                self.view.fit_pending = True
            self._page = page
            if self.view.fit_pending:
                self.view.fit_sheet()
            for problem in self.render.problems[:1]:
                self.statusBar().showMessage(problem, 10000)
            if self.render.dangling and not self.render.problems:
                self.statusBar().showMessage(
                    f"有 {len(self.render.dangling)} 個尺寸或符號懸置（模型中對應的幾何已不存在，以橄欖色顯示）：{next(iter(self.render.dangling.values()))}", 10000
                )
            self._source_key = self.controller.source.key
            self._refresh_state()
        finally:
            self._refreshing = False

    def _owner_exists(self, owner: str) -> bool:
        if self.render is None:
            return False
        if owner.startswith(("view:", "viewline:")):
            return any(v["id"] == owner.split(":", 1)[1] for v in self.drawing["views"])
        return any(p.owner == owner for p in self.render.prims)

    def _refresh_state(self) -> None:
        controller = self.controller
        self.setWindowTitle(controller.window_title())
        self.undo_action.setText(controller.undo_text())
        self.redo_action.setText(controller.redo_text())
        self.undo_action.setEnabled(controller.session.can_undo and not controller.locked)
        self.redo_action.setEnabled(controller.session.can_redo and not controller.locked)
        source = controller.source
        has_model = source.shape is not None
        self.model_label.setText(f"模型：{Path(source.path).name}" if source.path else "（沒有模型）")
        self.model_view_action.setEnabled(has_model)
        self.standard_action.setEnabled(has_model)
        has_views = bool(self.drawing["views"])
        for act in (
            self.projected_action, self.section_action, self.detail_action, self.dimension_action, self.center_mark_action, self.centerline_action,
            self.aux_view_action, self.aligned_section_action, self.broken_out_action, self.break_view_action, self.crop_action,
            self.surface_finish_action, self.gdt_action, self.datum_action, self.hole_table_action,
        ):
            act.setEnabled(has_views)
        self.model_items_action.setEnabled(source.part is not None and has_views)
        assembly = bool(source.components)
        self.balloon_action.setEnabled(assembly and has_views)
        self.bom_action.setEnabled(assembly)
        self.harness_action.setEnabled(source.assembly is not None and bool(source.assembly.routing.routes))
        self.flat_view_action.setEnabled(source.part is not None and _is_sheet_metal(source.part))
        self.delete_sheet_action.setEnabled(len(self._sheets()) > 1)
        self.al.refresh_state()

    def fit(self) -> None:
        self.view.fit_sheet()

    def event(self, event) -> bool:  # type: ignore[no-untyped-def]
        if event.type() == QEvent.Type.WindowActivate and self.render is not None:
            if self.controller.source.key != self._source_key:
                self.refresh()
        return super().event(event)

    # -- model commands ---------------------------------------------------------------------------------------------------

    def add_standard_views(self) -> None:
        result = self.run("view_standard_add", {"sheet_id": self.sheet_id})
        if result.ok:
            self.status(f"已加入標準三視圖，比例 {result.data['scale']}")

    def import_model_items(self) -> None:
        selected = self.selected_view()
        result = self.run("dimension_import_model", {"view_id": selected["id"]} if selected else {})
        if result.ok:
            data = result.data
            self.status(f"模型項目：新增 {data['added']}、更新 {data['updated']}、移除 {data['removed']} 個尺寸")

    def add_harness(self) -> None:
        result = self.run("harness_view_add", {})
        if result.ok:
            self._switch_sheet(result.data["sheet_id"])

    def add_flat_view(self) -> None:
        result = self.run("flat_view_add", {})
        if result.ok:
            self.status(f"平板型式：{result.data['bends']} 道彎折，展開 {result.data['size'][0]:.2f} x {result.data['size'][1]:.2f} mm")

    def rebuild(self) -> None:
        self.controller.recompute()
        dangling = len(self.render.dangling) if self.render is not None else 0
        self.statusBar().showMessage("已重新計算" + (f"；{dangling} 個尺寸或符號懸置（橄欖色，可刪除或重新吸附）" if dangling else ""), 8000 if dangling else 3000)

    # -- files ---------------------------------------------------------------------------------------------------------------

    def open_path(self, path: str | Path) -> None:
        self.controller.open(path)

    def new_document(self) -> None:
        from shincad.gui import windows

        windows.new_document_flow(self._settings, self)

    def open_any(self) -> bool:
        from shincad.gui import windows

        path = _pick_open_path(self)
        return bool(path) and windows.open_any_path(self._settings, path, self) is not None

    def confirm_discard(self) -> bool:
        if not self.controller.is_dirty:
            return True
        answer = file_ui._ask_save(self, self.controller.display_name)
        if answer == file_ui.SAVE:
            return self.save()
        return answer == file_ui.DISCARD

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.chat_panel.shutdown()  # an AI request must end before the document is closed or saved
        if self.confirm_discard():
            self.productivity.on_close()
            event.accept()
        else:
            event.ignore()

    def save(self) -> bool:
        if self.controller.path is None:
            return self.save_as()
        return self._write(None)

    def save_as(self) -> bool:
        current = self.controller.path
        suggested = str(current) if current else f"{self.controller.display_name}{FILE_EXTENSION}"
        path = _pick_save_path(self, suggested)
        return bool(path) and self._write(path)

    def _write(self, path: str | None) -> bool:
        try:
            saved = self.controller.save(path)
        except (FileFormatError, ValueError, OSError) as exc:
            file_ui._show_error(self, "儲存失敗", str(exc))
            return False
        self.statusBar().showMessage(f"已儲存 {saved}", 5000)
        return True

    def _export_suggestion(self, suffix: str) -> str:
        base = self.controller.path.with_suffix(suffix) if self.controller.path else Path(f"{self.controller.display_name}{suffix}")
        return str(base)

    def export_pdf(self, path: str | None = None) -> bool:
        from shincad.gui.drawing.pdf import export_pdf

        target = path or _pick_export_path(self, "匯出 PDF", self._export_suggestion(".pdf"), PDF_FILTER)
        if not target:
            return False
        try:
            export_pdf(self.controller, target)
        except Exception as exc:  # noqa: BLE001  (a locked or read-only target must not crash the window)
            file_ui._show_error(self, "匯出失敗", f"無法寫入 PDF：{exc}")
            return False
        self.statusBar().showMessage(f"已匯出 {target}", 5000)
        return True

    def export_dxf(self, path: str | None = None) -> bool:
        target = path or _pick_export_path(self, "匯出 DXF", self._export_suggestion(".dxf"), DXF_FILTER)
        if not target:
            return False
        result = self.controller.execute("drawing_export_dxf", {"path": target, "sheet_id": self.sheet_id})
        if not result.ok:
            file_ui._show_error(self, "匯出失敗", result.message)
            return False
        self.statusBar().showMessage(f"已匯出 {target}", 5000)
        return True
