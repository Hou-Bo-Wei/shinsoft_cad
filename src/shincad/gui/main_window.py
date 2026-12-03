"""Main window, laid out like SolidWorks.

Top: menus with the quick-access icons, then the CommandManager (大型按鈕＋文字, tabs below).
Below: the left pane (FeatureManager / PropertyManager / 參數 tabs), the graphics area with the
Heads-up View toolbar, the fly-out tree and the confirmation corner, and the Task Pane's tab
strip at the right edge. Bottom: the status bar (prompt, sketch state, 正在編輯, MMGS).

Mostly wiring: the document lives in ``DocumentController``, file dialogs in ``FileUi``.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QMainWindow,
    QProgressBar,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

import shincad
from shincad.core.solid_features import HOLE_SIZES
from shincad.gui import window_fit
from shincad.gui import windows
from shincad.gui.actions import make_action
from shincad.gui.command_manager import CommandGroup, CommandManager, CommandMenu, CommandStack
from shincad.gui.confirmation_corner import ConfirmationCorner
from shincad.gui.document_controller import DocumentController
from shincad.gui.analysis_tools import AnalysisTools
from shincad.gui.simulation_ui import SimulationTools
from shincad.gui.evaluate import EvaluateTools
from shincad.gui.feature_tree import FeatureTree
from shincad.gui.file_ui import FileUi
from shincad.gui.flyout_tree import FlyoutTree
from shincad.gui.graphics_context import GraphicsContext
from shincad.gui.icons import icon
from shincad.gui.mold_ui import MOLD_TAB, MoldTools
from shincad.gui.sheetmetal import SheetMetalTools
from shincad.gui.shape_tools import ShapeTools
from shincad.gui.body_tools import DIRECT_TAB, BodyTools
from shincad.gui.surface_tools import SURFACE_TAB, SurfaceTools
from shincad.gui.material_ui import MaterialTools
from shincad.gui.appearance_ui import APPEARANCE_TAB, AppearanceTools
from shincad.gui.face_handle import FaceHandle
from shincad.gui.feature_highlight import FeatureHighlight
from shincad.gui.sketch_picture_display import SketchPictureView
from shincad.gui.forming_ui import FormingPlacement
from shincad.gui.thread_ui import ThreadTools
from shincad.gui.weldment_ui import WELDMENT_TAB, WeldmentTools
from shincad.gui.config_tools import ConfigurationTools
from shincad.gui.left_pane import LeftPane
from shincad.gui.model_picker import ModelPicker
from shincad.gui.param_table import ParamTable
from shincad.gui import thumbnails
from shincad.gui.productivity import ProductivityHost
from shincad.gui.property_panel import PropertyPanel
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.selection_sync import SelectionTreeSync
from shincad.gui.sketch.editor import SketchEditor
from shincad.gui.sketch.plane_pick import PlanePicker
from shincad.gui.sketch3d.editor3d import Sketch3DEditor
from shincad.gui.chat_panel import ChatPanel
from shincad.gui.task_pane import PANEL_WIDTH as TASK_PANE_WIDTH, TaskPane
from shincad.gui.tutorial_ui import TutorialUi
from shincad.gui.view_actions import VIEW_SHORTCUTS, VISIBILITY_ITEMS, ViewActions  # noqa: F401  (re-exported)
from shincad.gui.view_hud import ViewHud
from shincad.gui.viewport import ViewportWidget
from shincad.gui.viewport_sync import ViewportSync

DEFAULT_EXTRUDE_DEPTH = 10
DEFAULT_FILLET_RADIUS = 2
DEFAULT_CHAMFER_DISTANCE = 2
DEFAULT_SHELL_THICKNESS = 2
DEFAULT_DRAFT_ANGLE = 3
DEFAULT_RIB_THICKNESS = 3
DEFAULT_DOME_HEIGHT = 5
DEFAULT_PATTERN_SPACING = 20
DEFAULT_PATTERN_COUNT = 3
DEFAULT_CIRCULAR_COUNT = 6
DEFAULT_HOLE_DEPTH = 10
DEFAULT_HOLE_SIZE = "M6"
DEFAULT_REFERENCE_OFFSET = 10
DEFAULT_REFERENCE_ANGLE = 45

#: Default / minimum widths (px) of the left pane.
LEFT_PANE_WIDTH = 320
LEFT_PANE_MIN_WIDTH = 280
UNITS_TEXT = "MMGS"


class MainWindow(QMainWindow):
    """Top-level window: menus and quick access, CommandManager, left pane, graphics area, task pane."""

    def __init__(self, settings: QSettings | None = None, progress: Callable[[str], None] | None = None) -> None:
        super().__init__()
        step = progress or (lambda _text: None)  # start-up splash status line
        self.resize(1280, 800)
        window_fit.install()  # opens inside the screen's available area (also dialogs)
        self._settings = settings
        step("建立文件與指令…")
        self.controller = DocumentController(self)
        self.file_ui = FileUi(self, self.controller)
        self.file_ui.notify = lambda text: self.statusBar().showMessage(text, 5000)
        self.file_ui.open_assembly = lambda path: windows.open_assembly_window(self._settings, path, self) is not None
        self.file_ui.open_drawing = lambda path: windows.open_drawing_window(self._settings, path, self) is not None
        self._rebuild_error_shown = False
        self.selection = SelectionModel(self)
        step("建立圖形視窗與面板…")
        self._build_central()
        self.view_actions = ViewActions(self)
        self.evaluate = EvaluateTools(self)
        self.analysis = AnalysisTools(self)  # Wave AG: 剖面視角, 拔模/底切/曲率/斑馬紋/厚度分析, 幾何檢查
        self.simulation = SimulationTools(self)  # Wave AN: 靜態應力分析
        self.sheetmetal = SheetMetalTools(self)
        self.mold = MoldTools(self)  # Wave AJ
        self.shape_tools = ShapeTools(self)  # Wave AI
        self.bodies = BodyTools(self)
        self.surface_tools = SurfaceTools(self)  # Wave AD
        self.material_tools = MaterialTools(self)
        self.threads = ThreadTools(self)  # Wave AE
        self.weldment = WeldmentTools(self)  # Wave AC
        self.appearance = AppearanceTools(self)
        self._build_menus()
        step("建立選單與選取工具…")
        self.viewport_sync = ViewportSync(self.controller, self.viewport)
        self.picker = ModelPicker(self.viewport, self.selection, self.viewport_sync)
        self.viewport_sync.after_update.append(self.picker.refresh)
        self.analysis.attach(self.viewport_sync)
        self.mold.attach(self.viewport_sync)  # Wave AR: parting line drawn in 3D
        self.picker.refresh()
        self.selection_sync = SelectionTreeSync(self.selection, self.feature_tree, self.controller)
        step("建立草圖編輯器…")
        self.sketch_editor = SketchEditor(self)
        self.plane_picker = PlanePicker(self)  # 草圖 with nothing selected: click a plane (no dialog)
        self.sketch_pictures = SketchPictureView(self)  # Wave AR: sketch pictures in the 3D view
        self.sketch3d_editor = Sketch3DEditor(self)  # Wave AC
        for menu_action in self.menuBar().actions():
            if menu_action.text() == "插入" and menu_action.menu() is not None:
                menu_action.menu().insertAction(self.extrude_boss_action, self.sketch3d_editor.insert_action)
        self.graphics_context = GraphicsContext(self)
        self.face_handle = FaceHandle(self)  # Wave AE: drag arrow for 移動面 / 偏移面
        self.feature_highlight = FeatureHighlight(self)  # Wave BB: box highlights and the yellow preview of a feature form
        self.forming_placement = FormingPlacement(self)  # Wave AR: click placement + rotation handle of 成形工具
        self.dimension_overlay = self.graphics_context.overlay
        self.left_pane.add_property_page(self.property_panel)
        self.left_pane.add_property_page(self.sketch_editor.panel)
        self.left_pane.add_property_page(self.plane_picker.panel)
        self.left_pane.add_property_page(self.sketch3d_editor.panel)
        self.view_actions.add_relations_action(self.sketch_editor.relations_action, self.sketch_editor.toggle_relations)
        step("建立指令列…")
        self._build_status_bar()
        self._build_quick_access()
        self._build_command_manager()
        self._build_hud()
        self._connect_signals()
        self.statusBar().showMessage("就緒")
        self._refresh_state()
        self._update_property_manager()
        self._restore_layout()
        self.productivity = ProductivityHost(  # Wave AH: options, shortcuts, S bar, gestures, recent files, autosave
            self, self.controller, "part", thumbnail=lambda: thumbnails.scene_png(self.viewport.scene),
            file_menu=self.file_menu, tools_menu=self.tools_menu, viewport=self.viewport, task_pane=self.task_pane,
            save_first=self.file_ui.save, open_path=self.open_recent_path, open_ai_settings=self.open_ai_settings,
            sketch_active=lambda: self.sketch_editor.active,
        )

    # -- layout --------------------------------------------------------------------------------

    def _build_central(self) -> None:
        self.viewport = ViewportWidget(self)
        self.feature_tree = FeatureTree(self.controller)
        self.property_panel = PropertyPanel(self.controller)
        self.property_panel.set_selection_model(self.selection)
        self.param_table = ParamTable(self.controller)
        self.config_tools = ConfigurationTools(self, self.controller)
        self.left_pane = LeftPane(self.feature_tree, self.param_table, self.config_tools.manager)
        self.left_pane.setMinimumWidth(LEFT_PANE_MIN_WIDTH)
        self.chat_panel = ChatPanel(self.controller, self.selection)
        self.task_pane = TaskPane()
        self.task_pane.add_tab("AI 助手", self.chat_panel)
        # The CommandManager spans the whole width above the panes, as in SolidWorks.
        self.command_manager = CommandManager(self._settings)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.left_pane)
        self.splitter.addWidget(self.viewport)
        self.splitter.addWidget(self.task_pane)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([LEFT_PANE_WIDTH, 1280 - LEFT_PANE_WIDTH, self.task_pane.collapsed_width()])
        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.command_manager)
        column.addWidget(self.splitter, 1)
        self.setCentralWidget(central)
        self.confirmation_corner = ConfirmationCorner(self.viewport)
        self.flyout = FlyoutTree(self.viewport)
        self.hud = ViewHud(self.viewport)
        self.task_pane.expanded_changed.connect(self._on_task_pane_toggled)
        self.chat_panel.settings_requested.connect(self.open_ai_settings)
        self.chat_panel.can_start = self._ai_blocker

    def _ai_blocker(self) -> str | None:
        """Why the assistant cannot start now: it edits the document, so no sketch or form may be open."""
        if self.sketch_editor.active or self.sketch3d_editor.active:
            return "請先結束草圖，再請 AI 助手建模。"
        if self.property_panel.mode != "idle":
            return "請先完成或取消目前的特徵表單，再請 AI 助手建模。"
        return None

    def _on_task_pane_toggled(self, expanded: bool) -> None:
        """Opening the task pane takes its width from the graphics area, closing gives it back."""
        sizes = self.splitter.sizes()
        collapsed = self.task_pane.collapsed_width()
        target = TASK_PANE_WIDTH + collapsed if expanded else collapsed
        sizes[1] = max(200, sizes[1] + sizes[2] - target)
        sizes[2] = target
        self.splitter.setSizes(sizes)

    def _build_hud(self) -> None:
        """Heads-up View toolbar (the buttons share their actions with the 檢視 menu)."""
        va = self.view_actions
        hud = self.hud
        hud.add_action(va.fit_action)
        hud.add_action(va.box_zoom_action)
        hud.add_action(va.previous_view_action)
        hud.add_separator()
        hud.add_menu("view_orientation", "視角方位", va.orientation_menu)
        hud.add_menu("display_style", "顯示樣式", va.style_menu)
        hud.add_menu("hide_show", "隱藏/顯示項目", va.visibility_menu)
        hud.add_separator()
        hud.add_action(self.analysis.section_tools.action)  # 剖面視角
        hud.present()

    def _build_status_bar(self) -> None:
        """Right side of the status bar: 正在編輯 and the unit system (the sketch editor adds its own)."""
        status = self.statusBar()
        self.editing_label = QLabel("")
        self.units_label = QLabel(UNITS_TEXT)
        self.units_label.setToolTip("單位系統：毫米、公克、秒")
        self.busy_label = QLabel("")
        self.busy_bar = QProgressBar()
        self.busy_bar.setFixedWidth(160)
        self.busy_bar.setTextVisible(False)
        self.busy_label.hide()
        self.busy_bar.hide()
        status.addPermanentWidget(self.busy_label)
        status.addPermanentWidget(self.busy_bar)
        status.addPermanentWidget(self.editing_label)
        status.addPermanentWidget(self.units_label)
        self.controller.busy.attach(self._show_busy, self._hide_busy)

    def _show_busy(self, text: str, value: int, total: int) -> None:
        """Status-bar busy bar 「重新計算中…」; ``total`` 0 means unknown (marquee)."""
        self.busy_label.setText(text)
        self.busy_bar.setRange(0, max(0, total))
        if total > 0:
            self.busy_bar.setValue(value + 1)
        self.busy_label.show()
        self.busy_bar.show()

    def _hide_busy(self) -> None:
        self.busy_label.hide()
        self.busy_bar.hide()

    def _build_quick_access(self) -> None:
        """New / open / save / undo / redo / rebuild / options, left of the menus like SolidWorks' title bar."""
        bar = QToolBar("快速存取")
        bar.setObjectName("快速存取")
        bar.setMovable(False)
        bar.setIconSize(QSize(20, 20))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        for action in (
            self.new_action, self.open_action, self.save_action, None,
            self.undo_action, self.redo_action, self.rebuild_action, None, self.options_action,
        ):
            if action is None:
                bar.addSeparator()
            else:
                bar.addAction(action)
        self.quick_access = bar
        self.menuBar().setCornerWidget(bar, Qt.Corner.TopLeftCorner)
        bar.show()

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("檔案")
        self.file_menu = file_menu
        self.new_action = self._add_enabled(file_menu, "新建", self.new_document, "new", "建立新的零件或組合件", ["Ctrl+N"])
        self.open_action = self._add_enabled(file_menu, "開啟…", self.file_ui.open_any, "open", "開啟既有的零件或組合件", ["Ctrl+O"])
        self.save_action = self._add_enabled(file_menu, "儲存", self.file_ui.save, "save", "儲存目前的文件", ["Ctrl+S"])
        self.save_as_action = self._add_enabled(
            file_menu, "另存新檔…", self.file_ui.save_as, "save_as", "以新的檔名儲存", ["Ctrl+Shift+S"]
        )
        file_menu.addSeparator()
        self.export_action = self._add_enabled(file_menu, "匯出…", self.file_ui.export, "export", "匯出 STL、STEP 或 OBJ")
        self.appearance.add_to_file_menu(file_menu)
        self.drawing_action = self._add_enabled(
            file_menu, "從零件建立工程圖…", self.make_drawing, "drawing", "以這個零件建立工程圖（標準三視圖、尺寸、PDF／DXF 輸出）"
        )
        file_menu.addSeparator()
        self._add_enabled(file_menu, "離開", self.close, "exit", "關閉 ShinCAD")

        edit_menu = self.menuBar().addMenu("編輯")
        self.undo_action = self._add_enabled(edit_menu, "復原", self.controller.undo, "undo", "復原上一個動作", ["Ctrl+Z"])
        self.redo_action = self._add_enabled(
            edit_menu, "重做", self.controller.redo, "redo", "重做被復原的動作", ["Ctrl+Y", "Ctrl+Shift+Z"]
        )
        edit_menu.addSeparator()
        self.rebuild_action = self._add_enabled(
            edit_menu, "重新計算", self.rebuild, "rebuild", "從頭重建所有特徵", ["Ctrl+B"]
        )
        self.delete_action = self._add_enabled(edit_menu, "刪除特徵", self._delete_selected, "delete", "刪除特徵樹中選取的特徵")

        va = self.view_actions
        self.standard_view_actions = va.standard_view_actions
        self.visibility_actions = va.visibility_actions
        self.visibility_menu = va.visibility_menu
        view_menu = self.menuBar().addMenu("檢視")
        view_menu.addAction(va.fit_action)
        view_menu.addAction(va.box_zoom_action)
        view_menu.addAction(va.previous_view_action)
        view_menu.addSeparator()
        view_menu.addMenu(va.orientation_menu)
        view_menu.addMenu(va.style_menu)
        view_menu.addMenu(va.visibility_menu)
        view_menu.addSeparator()
        self.view_animation_action = make_action(
            self, "檢視動畫", "iso_view", "切換視角（正視於、標準視角、進出草圖…）時用 0.35 秒的動畫轉過去",
            self._set_view_animation, checkable=True,
        )
        self.view_animation_action.setChecked(self.viewport.view_animation_enabled)
        view_menu.addAction(self.view_animation_action)
        self._load_view_animation_setting()
        self.task_pane_action = self._add_enabled(
            view_menu, "任務窗格", self.toggle_task_pane, "task_pane", "顯示或收合右側的任務窗格（AI 助手）"
        )

        insert_menu = self.menuBar().addMenu("插入")
        self.sketch_action = self._add_enabled(
            insert_menu, "草圖", self._sketch_clicked, "sketch", "在選取的平面或面上開始畫草圖（沒選時再點一個平面或面）；編輯草圖時按一下結束草圖"
        )
        self.extrude_boss_action = self._add_enabled(
            insert_menu, "伸長填料/基材", lambda: self.insert_extrude("add"), "extrude_boss", "把選取的草圖伸長成實體"
        )
        self.extrude_cut_action = self._add_enabled(
            insert_menu, "伸長除料", lambda: self.insert_extrude("cut"), "extrude_cut", "用選取的草圖在實體上切出凹槽"
        )
        self.revolve_boss_action = self._add_enabled(
            insert_menu, "旋轉填料/基材", lambda: self.insert_revolve("add"), "revolve_boss", "把選取的草圖繞中心線旋轉成實體"
        )
        self.revolve_cut_action = self._add_enabled(
            insert_menu, "旋轉除料", lambda: self.insert_revolve("cut"), "revolve_cut", "用選取的草圖繞中心線旋轉切除"
        )
        insert_menu.addSeparator()
        self.fillet_action = self._add_enabled(
            insert_menu, "圓角", self.insert_fillet, "fillet", "圓角：固定半徑、可變半徑、面圓角、完全圓角（在表單選種類）"
        )
        self.chamfer_action = self._add_enabled(
            insert_menu, "倒角", self.insert_chamfer, "chamfer", "對選取的邊或面倒角"
        )
        self.hole_action = self._add_enabled(
            insert_menu, "異型孔精靈", self.insert_hole, "hole", "在平面上打直孔、柱孔或錐孔"
        )
        self.shell_action = self._add_enabled(
            insert_menu, "薄殼", self.insert_shell, "shell", "移除選取的面並把實體挖空成薄殼"
        )
        self.draft_action = self._add_enabled(
            insert_menu, "拔模", self.insert_draft, "draft", "把選取的面相對中立面傾斜一個角度"
        )
        self.rib_action = self._add_enabled(
            insert_menu, "肋", self.insert_rib, "rib", "用開放的草圖線長出一道肋，直到碰到實體"
        )
        self.dome_action = self._add_enabled(
            insert_menu, "圓頂", self.insert_dome, "dome", "在實體的平面上做凸出或凹陷的圓頂"
        )
        self.sweep_boss_action = self._add_enabled(
            insert_menu, "掃出填料/基材", lambda: self.insert_sweep("add"), "sweep_boss", "把輪廓草圖沿路徑草圖掃出實體"
        )
        self.sweep_cut_action = self._add_enabled(
            insert_menu, "掃出除料", lambda: self.insert_sweep("cut"), "sweep_cut", "把輪廓草圖沿路徑草圖掃出並切除"
        )
        self.loft_boss_action = self._add_enabled(
            insert_menu, "疊層拉伸填料/基材", lambda: self.insert_loft("add"), "loft_boss", "依序通過兩個以上的輪廓草圖放樣成實體"
        )
        self.loft_cut_action = self._add_enabled(
            insert_menu, "疊層拉伸除料", lambda: self.insert_loft("cut"), "loft_cut", "依序通過兩個以上的輪廓草圖放樣並切除"
        )
        insert_menu.addSeparator()
        self.linear_pattern_action = self._add_enabled(
            insert_menu, "直線複製排列", self.insert_linear_pattern, "pattern_linear", "沿一或兩個方向複製排列特徵或實體"
        )
        self.circular_pattern_action = self._add_enabled(
            insert_menu, "環狀複製排列", self.insert_circular_pattern, "pattern_circular", "繞一條軸複製排列特徵或實體"
        )
        self.curve_pattern_action = self._add_enabled(
            insert_menu, "曲線導出複製排列", self.insert_curve_pattern, "pattern_curve", "沿一條草圖曲線或模型邊鏈複製排列特徵或實體"
        )
        self.sketch_pattern_action = self._add_enabled(
            insert_menu, "草圖導出複製排列", self.insert_sketch_pattern, "pattern_sketch", "把特徵或實體複製到草圖的每個點上"
        )
        self.mirror_action = self._add_enabled(
            insert_menu, "鏡射", self.insert_mirror, "mirror", "把特徵或實體對一個平面鏡射"
        )
        insert_menu.addSeparator()
        reference_menu = insert_menu.addMenu("參考幾何")
        self.ref_plane_action = self._add_enabled(
            reference_menu, "基準面", self.insert_reference_plane, "ref_plane", "建立偏移或旋轉角度的基準面"
        )
        self.ref_axis_action = self._add_enabled(
            reference_menu, "基準軸", self.insert_reference_axis, "ref_axis", "由邊、兩點、圓柱面或兩平面建立基準軸"
        )
        self.bodies.add_to_menu(insert_menu)
        self.surface_tools.add_to_menu(insert_menu)
        self.threads.add_to_menu(insert_menu)
        self.weldment.add_to_menu(insert_menu)
        self.sheetmetal.add_to_menu(insert_menu)
        self.mold.add_to_menu(insert_menu)
        self.shape_tools.add_to_menu(insert_menu)
        self.config_tools.add_to_menu(insert_menu)

        routing_menu = insert_menu.addMenu("電氣佈線")
        self.cpoint_action = self._add_enabled(
            routing_menu, "連接點", self.insert_cpoint, "point", "在連接器的出線面建立連接點（方向與腳位）"
        )
        self.rpoint_action = self._add_enabled(
            routing_menu, "佈線點", self.insert_rpoint, "point", "在線夾的環孔建立佈線點（電線穿過的位置）"
        )

        tools_menu = self.menuBar().addMenu("工具")
        self.tools_menu = tools_menu
        evaluate_menu = tools_menu.addMenu("評估")
        evaluate_menu.addAction(self.evaluate.measure_action)
        evaluate_menu.addAction(self.evaluate.mass_properties_action)
        evaluate_menu.addSeparator()
        for item in self.analysis.menu_actions():
            evaluate_menu.addAction(item) if item is not None else evaluate_menu.addSeparator()
        evaluate_menu.addSeparator()
        evaluate_menu.addAction(self.simulation.action)
        dimension_menu = tools_menu.addMenu("尺寸")
        self.dimension_menu_action = self._add_enabled(
            dimension_menu, "智慧型尺寸", self._smart_dimension, "dimension",
            "標註尺寸；選取草圖或平面後也能直接開始（草圖內快速鍵 D）",
        )
        tools_menu.addSeparator()
        self.ai_settings_action = self._add_enabled(
            tools_menu, "AI 助手設定…", self.open_ai_settings, "ai", "設定 Claude 金鑰與模型"
        )
        self.options_action = make_action(
            self, "選項…", "options", "選項：系統選項（背景、顏色、動畫、自動儲存…）與文件屬性（單位、尺寸標準、網格）", self.open_options
        )

        help_menu = self.menuBar().addMenu("說明")
        self.tutorial_ui = TutorialUi(self, "part")  # Wave BF: 新手教學
        help_menu.addAction(self.tutorial_ui.browser_action)
        self._add_enabled(help_menu, "關於", self._about, "info", "顯示版本資訊")

    def _add_enabled(
        self, menu, text: str, slot, icon_name: str | None = None, description: str = "",
        shortcuts: list[str] | None = None,
    ) -> QAction:
        action = make_action(self, text, icon_name or "", description, slot, shortcuts)
        menu.addAction(action)
        return action

    def _build_command_manager(self) -> None:
        """SolidWorks' tab order: 特徵 (boss, cut, dress-up, reference), 草圖, 評估."""
        manager = self.command_manager
        manager.add_tab(
            "特徵",
            [
                self.extrude_boss_action,
                self.revolve_boss_action,
                CommandStack(self.sweep_boss_action, self.loft_boss_action),
                None,
                self.extrude_cut_action,
                self.hole_action,
                CommandStack(self.revolve_cut_action, self.sweep_cut_action, self.loft_cut_action),
                None,
                CommandGroup(self.fillet_action, self.chamfer_action),
                CommandGroup(
                    self.linear_pattern_action, self.circular_pattern_action, self.curve_pattern_action,
                    self.sketch_pattern_action, self.mirror_action,
                ),
                CommandStack(self.draft_action, self.shell_action),
                CommandGroup(self.rib_action, self.dome_action, *self.shape_tools.feature_items()),
                *self.bodies.feature_items(),
                None,
                CommandMenu(
                    "參考幾何", "ref_plane", self.ref_plane_action, self.ref_axis_action,
                    tooltip="參考幾何\n建立基準面或基準軸",
                ),
            ],
        )
        manager.add_tab("草圖", [self.sketch_action, *self.sketch_editor.command_items, None, self.sketch3d_editor.insert_action])
        manager.add_tab("鈑金", self.sheetmetal.command_items())
        manager.add_tab(
            "評估",
            [self.evaluate.measure_action, self.evaluate.mass_properties_action, None, *self.analysis.command_items(), None, *self.simulation.command_items()],
        )
        manager.add_tab(SURFACE_TAB, self.surface_tools.command_items())
        manager.add_tab(DIRECT_TAB, [
            *self.bodies.direct_items(), None, self.threads.replace_face_action, None,
            CommandStack(self.threads.cosmetic_action, self.threads.thread_action),  # kept off 特徵: that row has no room left
        ])
        manager.add_tab(APPEARANCE_TAB, self.appearance.command_items())
        manager.add_tab(WELDMENT_TAB, self.weldment.command_items())
        manager.add_tab(MOLD_TAB, self.mold.command_items())
        manager.set_current_tab("特徵")

    def _load_view_animation_setting(self) -> None:
        """「檢視動畫」: the saved choice wins; without one the viewport default (on) applies."""
        if self._settings is None:
            return
        saved = self._settings.value("view/animate")
        if saved is None:
            return
        enabled = str(saved).lower() in ("1", "true")
        self.viewport.view_animation_enabled = enabled
        self.view_animation_action.setChecked(enabled)

    def _set_view_animation(self, enabled: bool) -> None:
        self.viewport.view_animation_enabled = enabled
        if self._settings is not None:
            self._settings.setValue("view/animate", enabled)
            self._settings.sync()

    # -- window layout ------------------------------------------------------------------------

    def _restore_layout(self) -> None:
        """Default pane widths, then the layout the user left behind (only with explicit settings)."""
        total = max(self.splitter.width(), 1280)
        collapsed = self.task_pane.collapsed_width()
        self.splitter.setSizes([LEFT_PANE_WIDTH, total - LEFT_PANE_WIDTH - collapsed, collapsed])
        if self._settings is None:
            return
        try:
            geometry = self._settings.value("window/geometry")
            splitter = self._settings.value("window/splitter")
            if geometry is not None:
                self.restoreGeometry(geometry)
            if splitter is not None:
                self.splitter.restoreState(splitter)
            self._fix_task_pane_width()
        except Exception:  # noqa: BLE001  (a damaged setting must not stop the app from starting)
            pass

    def _fix_task_pane_width(self) -> None:
        """The task pane starts collapsed whatever width was saved for it."""
        sizes = self.splitter.sizes()
        collapsed = self.task_pane.collapsed_width()
        if sizes[2] != collapsed:
            sizes[1] += sizes[2] - collapsed
            sizes[2] = collapsed
            self.splitter.setSizes(sizes)

    def save_layout(self) -> None:
        """Remember window geometry and the pane widths (called when the window closes)."""
        if self._settings is None:
            return
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._settings.setValue("window/splitter", self.splitter.saveState())
        self._settings.sync()

    def toggle_task_pane(self) -> None:
        if self.task_pane.expanded:
            self.task_pane.collapse()
        else:
            self.task_pane.expand()

    def _connect_signals(self) -> None:
        self.controller.state_changed.connect(self._refresh_state)
        self.controller.changed.connect(self._show_rebuild_errors)
        self.controller.changed.connect(self._update_titles)
        self.controller.error.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.feature_tree.selection_changed.connect(self._refresh_state)
        self.feature_tree.edit_requested.connect(self.edit_feature)
        self.feature_tree.cutlist_requested.connect(self.weldment.show_cut_list)
        self.feature_tree.cutlist_export_requested.connect(self.weldment.export_csv)
        self.feature_tree.material_requested.connect(self.material_tools.edit_material)
        self.property_panel.feature_created.connect(self.feature_tree.select_feature)
        self.property_panel.set_sketch_editing_enabled(True)
        self.property_panel.edit_sketch_requested.connect(self._edit_sketch)
        self.feature_tree.edit_sketch_requested.connect(self._edit_sketch)
        self.feature_tree.sketch_on_plane_requested.connect(
            lambda kind, key: self.sketch_editor.begin_on_pick(Pick(kind, key=key))
        )
        self.feature_tree.selection_changed.connect(self._sync_selected_sketch)
        self.sketch_editor.mode_changed.connect(self._refresh_state)
        self.sketch_editor.mode_changed.connect(self._on_sketch_mode_changed)
        self.plane_picker.mode_changed.connect(self._update_property_manager)
        self.property_panel.mode_changed.connect(self._form_opened)
        self.confirmation_corner.confirmed.connect(self._corner_confirmed)
        self.confirmation_corner.cancelled.connect(self._corner_cancelled)
        self.property_panel.mode_changed.connect(self._update_property_manager)
        self.property_panel.placement_changed.connect(self._set_point_placement)
        self.sketch_editor.mode_changed.connect(lambda active: self.picker.set_enabled(not active))
        self.sketch3d_editor.mode_changed.connect(self._refresh_state)
        self.sketch3d_editor.mode_changed.connect(self._on_sketch3d_mode_changed)
        self.sketch3d_editor.mode_changed.connect(lambda active: self.picker.set_enabled(not active))
        self.controller.view_changed.connect(self.view_actions.sync_visibility)
        self.view_actions.sync_visibility()

    # -- PropertyManager, command manager and confirmation corner ------------------------------------

    def _sketch_clicked(self) -> None:
        """The 草圖 button: start a sketch, or (in one) 結束草圖."""
        if self.sketch_editor.active:
            self.sketch_editor.confirm()
        elif self.plane_picker.active:
            self.plane_picker.cancel()  # pressed again while it waits for a plane: take it back
        else:
            self.sketch_editor.insert_sketch()

    def _form_opened(self) -> None:
        """A feature form took the PropertyManager: a plane no longer has to be chosen for a sketch."""
        if self.property_panel.mode != "idle":
            self.plane_picker.cancel(False)

    def _edit_sketch(self, feature_id: str) -> None:
        """編輯草圖: the 2D or the 3D sketch editor, by the type of the feature."""
        part = self.controller.part
        feature = next((f for f in part.features if f.id == feature_id), None) if part is not None else None
        if feature is not None and feature.type == "sketch3d":
            self.sketch3d_editor.begin_edit(feature_id)
        else:
            self.sketch_editor.begin_edit(feature_id)

    def _on_sketch3d_mode_changed(self, active: bool) -> None:
        """A 3D sketch is open: the PropertyManager shows its panel and everything else is frozen."""
        self.command_manager.setEnabled(not active)
        self.menuBar().setEnabled(not active)
        self._update_property_manager()
        self._update_titles()

    def _smart_dimension(self) -> None:
        self.sketch_editor.start_smart_dimension()

    def _on_sketch_mode_changed(self, active: bool) -> None:
        """Entering a sketch shows the 草圖 tab and turns the 草圖 button into 結束草圖; leaving undoes both."""
        self.command_manager.set_current_tab("草圖" if active else "特徵")
        self.sketch_action.setText("結束草圖" if active else "草圖")
        self.sketch_action.setIcon(icon("sketch_exit" if active else "sketch"))
        self.sketch_action.setToolTip("結束草圖\n儲存草圖並回到零件" if active else "草圖\n在選取的平面或面上開始畫草圖（沒選時再點一個平面或面）")
        self._update_property_manager()
        self._update_titles()

    def _update_property_manager(self) -> None:
        """The PropertyManager replaces the tree while a sketch or a feature form is open."""
        pane = self.left_pane
        if self.sketch_editor.active:
            self.flyout.detach()
            pane.take_back_tree()
            pane.show_property_manager(self.sketch_editor.panel)
        elif self.sketch3d_editor.active:
            self.flyout.detach()
            pane.take_back_tree()
            pane.show_property_manager(self.sketch3d_editor.panel)
        elif self.property_panel.mode != "idle":
            tree = pane.release_tree()
            self.flyout.attach(tree)
            pane.show_property_manager(self.property_panel)
        elif self.plane_picker.active:
            tree = pane.release_tree()  # the planes in the tree are choices too
            self.flyout.attach(tree)
            pane.show_property_manager(self.plane_picker.panel)
        else:
            self.flyout.detach()
            pane.take_back_tree()
            pane.show_feature_manager()
        self._update_confirmation_corner()
        self._update_titles()

    def _update_confirmation_corner(self) -> None:
        """✓ / ✗ at the viewport's top-right while a sketch or a feature form is open."""
        self.confirmation_corner.set_open(
            self.sketch_editor.active or self.sketch3d_editor.active or self.property_panel.mode != "idle"
            or self.plane_picker.active
        )

    def _update_titles(self) -> None:
        part = self.controller.part
        if self.sketch_editor.active:
            name = self.sketch_editor.editing_name()
        elif self.sketch3d_editor.active:
            name = self.sketch3d_editor.editing_name()
        else:
            name = part.name if part is not None else ""
        self.editing_label.setText(f"正在編輯：{name}" if name else "")
        self.flyout.set_title(part.name if part is not None else "")

    def _corner_confirmed(self) -> None:
        if self.sketch_editor.active:
            self.sketch_editor.confirm()
        elif self.sketch3d_editor.active:
            self.sketch3d_editor.confirm()
        elif self.plane_picker.active:
            self.statusBar().showMessage("請先選擇一個基準面或平面", 5000)
        else:
            self.property_panel.apply()

    def _corner_cancelled(self) -> None:
        if self.sketch_editor.active:
            self.sketch_editor.cancel()
        elif self.sketch3d_editor.active:
            self.sketch3d_editor.cancel()
        elif self.plane_picker.active:
            self.plane_picker.cancel()
        else:
            self.property_panel.cancel()

    # -- document-driven UI state --------------------------------------------------------

    def _fit_all(self) -> None:
        if self.sketch_editor.active:
            self.sketch_editor.fit_view()
        elif self.sketch3d_editor.active:
            self.sketch3d_editor.fit_view()
        else:
            self.viewport.fit_all()

    def new_document(self) -> None:
        """新建: ask for 零件 or 組合件; a part replaces this document, an assembly gets its own window."""
        kind = windows.ask_new_kind(self)
        if kind == "assembly":
            windows.open_assembly_window(self._settings, None, self)
        elif kind == "part":
            self.file_ui.new()
        elif kind == "drawing":
            windows.new_drawing_flow(self._settings, self)

    def make_drawing(self) -> None:
        """檔案 → 從零件建立工程圖: the drawing refers to the saved part file, so an unsaved part is saved first."""
        if self.controller.path is None or self.controller.is_dirty:
            if not self.file_ui.save():
                return
        if self.controller.path is not None:
            windows.new_drawing_from_model(self._settings, str(self.controller.path), self)

    def rebuild(self) -> None:
        """重新計算 (Ctrl+B)."""
        self.controller.rebuild()
        self.statusBar().showMessage("已重新計算", 3000)

    def set_item_visible(self, token: str, visible: bool) -> bool:
        """Show or hide a datum item through the ``datum_visibility_set`` command."""
        result = self.controller.execute("datum_visibility_set", {"item": token, "visible": visible})
        if not result.ok:
            self.view_actions.sync_visibility()
        return result.ok

    def _sync_selected_sketch(self) -> None:
        selected = self.feature_tree.selected_feature()
        sketch_id = selected.id if selected is not None and selected.type in ("sketch", "sketch3d") else None
        self.viewport_sync.set_selected_sketch(sketch_id)

    def _refresh_state(self) -> None:
        controller = self.controller
        self.setWindowTitle(controller.window_title())
        self.sheetmetal.refresh_state()
        self.mold.refresh_state()
        self.shape_tools.refresh_state()
        self.bodies.refresh_state()
        self.surface_tools.refresh_state()
        self.threads.refresh_state()
        self.weldment.refresh_state()
        self.appearance.refresh_state()
        self.analysis.refresh_state()
        self.simulation.refresh_state()
        self.config_tools.refresh_state()
        evaluate = self.evaluate
        if self.sketch_editor.active or self.sketch3d_editor.active or controller.locked:
            # The document is frozen while a sketch is open or the AI assistant is editing it.
            for action in (
                self.new_action, self.open_action, self.save_action, self.save_as_action,
                self.export_action, self.undo_action, self.redo_action, self.delete_action, self.rebuild_action,
                self.extrude_boss_action, self.extrude_cut_action,
                self.sweep_boss_action, self.sweep_cut_action, self.loft_boss_action, self.loft_cut_action,
                self.ref_plane_action, self.ref_axis_action, self.cpoint_action, self.rpoint_action,
                *self._sketch_dependent_actions(), *self._solid_actions(),
                evaluate.measure_action, evaluate.mass_properties_action, self.sketch3d_editor.insert_action,
            ):
                action.setEnabled(False)
            self.sketch_action.setEnabled(self.sketch_editor.active)  # it reads 結束草圖 now (a 3D sketch ends in the corner)
            if self.sketch_editor.active and not controller.locked and not self.sketch3d_editor.active:
                self._enable_feature_commands_in_sketch()
            self.feature_tree.setEnabled(False)
            self.param_table.setEnabled(False)
            return
        for action in (
            self.new_action, self.open_action, self.save_action, self.save_as_action,
            self.sketch_action, self.ref_plane_action, self.ref_axis_action, self.cpoint_action, self.rpoint_action,
            self.rebuild_action, evaluate.measure_action, self.sketch3d_editor.insert_action,
        ):
            action.setEnabled(True)
        self.feature_tree.setEnabled(True)
        self.param_table.setEnabled(True)
        self.undo_action.setText(controller.undo_text())
        self.undo_action.setEnabled(controller.session.can_undo)
        self.redo_action.setText(controller.redo_text())
        self.redo_action.setEnabled(controller.session.can_redo)
        selected = self.feature_tree.selected_feature()
        sketch_selected = selected is not None and selected.type == "sketch"
        self.extrude_boss_action.setEnabled(sketch_selected)
        self.extrude_cut_action.setEnabled(sketch_selected)
        for action in self._sketch_dependent_actions():
            action.setEnabled(sketch_selected)
        has_solid = controller.part is not None and controller.part.shape is not None
        for action in self._solid_actions():
            action.setEnabled(has_solid)
        evaluate.mass_properties_action.setEnabled(has_solid)
        sketches = sum(1 for f in (controller.part.features if controller.part else []) if f.type == "sketch")
        for action in (self.sweep_boss_action, self.sweep_cut_action, self.loft_boss_action, self.loft_cut_action):
            action.setEnabled(sketches >= 2)  # a sweep or loft needs at least two sketches
        self.delete_action.setEnabled(selected is not None)
        self.export_action.setEnabled(controller.part is not None)

    def _enable_feature_commands_in_sketch(self) -> None:
        """SolidWorks: a feature command clicked inside a sketch closes the sketch first, so they stay usable."""
        has_solid = self.controller.part is not None and self.controller.part.shape is not None
        for action in (
            self.extrude_boss_action, self.extrude_cut_action, self.sweep_boss_action, self.sweep_cut_action,
            self.loft_boss_action, self.loft_cut_action, self.ref_plane_action, self.ref_axis_action,
            *self._sketch_dependent_actions(),
        ):
            action.setEnabled(True)
        for action in self._solid_actions():
            action.setEnabled(has_solid)

    def _leave_sketch_for_feature(self) -> bool:
        """A feature command was clicked while a sketch is open (or its plane is being chosen).

        The sketch is closed as ✓ would (one undo step, rebuilt) and stays selected, so the feature that
        starts next takes it as its profile. False when the sketch could not be closed (it stays open).
        """
        editor = self.sketch_editor
        if self.plane_picker.active:
            self.plane_picker.cancel(False)
        if not editor.active:
            return True
        feature_id = editor.feature_id
        if not editor.confirm() or editor.active:
            return False
        if feature_id is not None:
            self.feature_tree.select_feature(feature_id)  # an unchanged edit selects nothing by itself
        return True

    def _sketch_dependent_actions(self) -> tuple[QAction, ...]:
        return (self.revolve_boss_action, self.revolve_cut_action)

    def _solid_actions(self) -> tuple[QAction, ...]:
        """Features that work on the solid built so far."""
        return (
            self.fillet_action, self.chamfer_action, self.hole_action, self.shell_action, self.draft_action,
            self.linear_pattern_action, self.circular_pattern_action, self.mirror_action,
            self.curve_pattern_action, self.sketch_pattern_action, self.dome_action, self.rib_action,
        )

    def _show_rebuild_errors(self) -> None:
        errors = self.controller.rebuild_errors()
        if errors:
            _, name, message = errors[0]
            extra = f"（另有 {len(errors) - 1} 個）" if len(errors) > 1 else ""
            self.statusBar().showMessage(f"重建錯誤：{name}：{message}{extra}")
            self._rebuild_error_shown = True
        elif self._rebuild_error_shown:
            self.statusBar().showMessage("就緒")
            self._rebuild_error_shown = False

    # -- actions ---------------------------------------------------------------------------

    def edit_feature(self, feature_id: str) -> None:
        """Show the feature in the PropertyManager (a 3D sketch opens its editor)."""
        part = self.controller.part
        feature = next((f for f in part.features if f.id == feature_id), None) if part is not None else None
        if feature is not None and feature.type == "sketch3d":
            self.sketch3d_editor.begin_edit(feature_id)
            return
        self.property_panel.edit_feature(feature_id)

    def insert_extrude(self, mode: str) -> bool:
        """Open the new-feature form for an extrude of the selected sketch (the open sketch, if any)."""
        if not self._leave_sketch_for_feature():
            return False
        selected = self.feature_tree.selected_feature()
        if selected is None or selected.type != "sketch":
            return False
        initial = {"sketch": selected.id, "mode": mode, "end": "blind", "depth": DEFAULT_EXTRUDE_DEPTH}
        if mode == "cut" and "face_ref" in selected.params:
            # a sketch on a face has its normal pointing out of the solid: cut into it
            initial["reverse"] = True
        return self.property_panel.new_feature("extrude", initial)

    def insert_revolve(self, mode: str) -> bool:
        """Open the new-feature form for a revolve of the selected sketch (the open sketch, if any)."""
        if not self._leave_sketch_for_feature():
            return False
        selected = self.feature_tree.selected_feature()
        if selected is None or selected.type != "sketch":
            return False
        return self._open_new_feature("revolve", {"sketch": selected.id, "mode": mode, "angle": 360})

    def insert_fillet(self) -> bool:
        return self._open_new_feature("fillet", {"radius": DEFAULT_FILLET_RADIUS})

    def insert_chamfer(self) -> bool:
        return self._open_new_feature("chamfer", {"distance": DEFAULT_CHAMFER_DISTANCE})

    def insert_hole(self) -> bool:
        return self._open_new_feature(
            "hole",
            {
                "hole_type": "simple",
                "size": DEFAULT_HOLE_SIZE,
                "diameter": HOLE_SIZES[DEFAULT_HOLE_SIZE].clearance,
                "end": "blind",
                "depth": DEFAULT_HOLE_DEPTH,
            },
        )

    def insert_shell(self) -> bool:
        return self._open_new_feature("shell", {"thickness": DEFAULT_SHELL_THICKNESS})

    def insert_draft(self) -> bool:
        return self._open_new_feature("draft", {"angle": DEFAULT_DRAFT_ANGLE})

    def insert_rib(self) -> bool:
        """肋: the selected sketch (an open curve) is the rib line."""
        if not self._leave_sketch_for_feature():
            return False
        selected = self.feature_tree.selected_feature()
        initial: dict = {"thickness": DEFAULT_RIB_THICKNESS}
        if selected is not None and selected.type == "sketch":
            initial["sketch"] = selected.id
        return self._open_new_feature("rib", initial)

    def insert_dome(self) -> bool:
        return self._open_new_feature("dome", {"height": DEFAULT_DOME_HEIGHT})

    def insert_sweep(self, mode: str) -> bool:
        """掃出: the selected sketch is the profile; the path is picked next."""
        return self._open_new_feature("sweep", {"mode": mode})

    def insert_loft(self, mode: str) -> bool:
        """疊層拉伸: pick the profile sketches in order."""
        return self._open_new_feature("loft", {"mode": mode})

    def insert_linear_pattern(self) -> bool:
        return self._open_new_feature(
            "linear_pattern", {"spacing": DEFAULT_PATTERN_SPACING, "count": DEFAULT_PATTERN_COUNT}
        )

    def insert_circular_pattern(self) -> bool:
        return self._open_new_feature("circular_pattern", {"count": DEFAULT_CIRCULAR_COUNT, "angle": 360})

    def insert_curve_pattern(self) -> bool:
        return self._open_new_feature("curve_pattern", {"count": DEFAULT_PATTERN_COUNT})

    def insert_sketch_pattern(self) -> bool:
        return self._open_new_feature("sketch_pattern", {})

    def insert_mirror(self) -> bool:
        return self._open_new_feature("mirror", {})

    def _set_point_placement(self, on: bool) -> None:
        """Hole form: clicks on a face add hole positions instead of selecting."""
        self.picker.point_placer = self.property_panel.place_hole_point if on else None

    def insert_reference_plane(self) -> bool:
        """插入 → 參考幾何 → 基準面: the form takes the current selection as its base."""
        if not self._leave_sketch_for_feature():
            return False
        kinds = [p.kind for p in self.selection.items()]
        plane_like = any(k in ("face", "datum_plane", "ref_plane") for k in kinds)
        if plane_like and any(k in ("edge", "ref_axis") for k in kinds):
            # a plane plus a line: tilt the plane about the line
            return self._open_new_feature("ref_plane", {"mode": "angle", "angle": DEFAULT_REFERENCE_ANGLE})
        return self._open_new_feature("ref_plane", {"offset": DEFAULT_REFERENCE_OFFSET})

    def insert_reference_axis(self) -> bool:
        """插入 → 參考幾何 → 基準軸: the mode follows what is selected."""
        if not self._leave_sketch_for_feature():
            return False
        picks = self.selection.items()
        kinds = [p.kind for p in picks]
        mode = "edge"
        if kinds.count("vertex") >= 2:
            mode = "points"
        elif kinds and kinds[-1] == "face" and self._is_round_face(picks[-1].index):
            mode = "surface"
        elif sum(k in ("face", "datum_plane", "ref_plane") for k in kinds) >= 2:
            mode = "planes"
        return self._open_new_feature("ref_axis", {"mode": mode})

    def insert_cpoint(self) -> bool:
        """插入 → 電氣佈線 → 連接點: the selected face / circular edge / vertex is where wires attach."""
        return self._open_new_feature("cpoint", {"pins": ["1"], "stub": 10})

    def insert_rpoint(self) -> bool:
        """插入 → 電氣佈線 → 佈線點: the selected ring face / edge is where a route passes through."""
        return self._open_new_feature("rpoint", {"inner_diameter": 6})

    def _is_round_face(self, index: int) -> bool:
        shape = self.controller.display_shape
        if shape is None:
            return False
        try:
            return shape.Faces()[index].geomType() in ("CYLINDER", "CONE")
        except Exception:  # noqa: BLE001
            return False

    def _open_new_feature(self, type_name: str, initial: dict) -> bool:
        if not self._leave_sketch_for_feature():
            return False
        return self.property_panel.new_feature(type_name, initial)

    def _delete_selected(self) -> None:
        feature_id = self.feature_tree.selected_feature_id()
        if feature_id is not None:
            self.feature_tree.act_delete(feature_id)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.chat_panel.shutdown()  # an AI request must end before the document is closed or saved
        self.feature_highlight.shutdown()
        if not self.sketch_editor.request_close() or not self.sketch3d_editor.request_close():
            event.ignore()
            return
        if not self.file_ui.confirm_discard():
            event.ignore()
            return
        self.productivity.on_close()
        self.simulation.shutdown()
        self.save_layout()
        self.viewport.finalize()
        super().closeEvent(event)

    def open_options(self) -> None:
        self.productivity.open_options()

    def open_recent_path(self, path: str) -> bool:
        """檔案 → 最近開啟: a part replaces this document (after the unsaved-changes question), the other kinds open in their windows."""
        if not path.lower().endswith((".shasm", ".shdrw")) and not self.file_ui.confirm_discard():
            return False
        return self.file_ui.open_path(path)

    def open_ai_settings(self) -> None:
        # Imported on first use: showing the main window does not need the LLM package.
        from shincad.gui.ai_settings_dialog import AiSettingsDialog

        dialog = AiSettingsDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.statusBar().showMessage("AI 助手設定已儲存", 5000)
            self.chat_panel.settings_changed()
        else:
            self.chat_panel.refresh_state()
        dialog.deleteLater()

    def _about(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.about(self, "關於", f"ShinCAD {shincad.__version__}")
