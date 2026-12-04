"""Assembly window: FeatureManager of components and mates, graphics area, 結合 PropertyManager,
CommandManager tab 「組合件」 and the 動作研究 panel.

One document per window, as in the part window; 開啟零件 opens the part's own window.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import numpy as np
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QMainWindow,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly import asm_configs, asm_features, lightweight, nested
from shincad.assembly import poses as P
from shincad.assembly.explode import explode_offsets
from shincad.assembly.explode_commands import ANIMATION_FRAMES
from shincad.assembly.fileio import FILE_EXTENSION, FileFormatError
from shincad.assembly.interference import check_interference
from shincad.assembly.library import ASSEMBLY_SUFFIX, library
from shincad.assembly.problem import component_shapes
from shincad.assembly.routing_parts import BUILTIN_PARTS, ensure_builtin_parts
from shincad.assembly.routing_solve import get_routing_result
from shincad.core.options import start_path
from shincad.gui import window_fit
from shincad.gui import file_ui
from shincad.gui.actions import make_action
from shincad.gui.assembly import ai_context
from shincad.gui.assembly.af_display import AfOverlay
from shincad.gui.assembly.af_panel import MODE_TITLES, AfPanel
from shincad.gui.assembly.am_ui import TopDownUi
from shincad.gui.assembly.aq_ui import AqUi
from shincad.gui.assembly.bom_panel import BomPanel
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.datums import ComponentDatumDisplay, DatumItem, component_items, datum_plane_pick, origin_pick
from shincad.gui.assembly.display import AssemblyDisplay
from shincad.gui.assembly.explode_panel import ExplodePanel
from shincad.gui.assembly.explode_triad import ExplodeTriad
from shincad.gui.assembly.interaction import AssemblyInteraction
from shincad.gui.assembly.library_panel import STDPART_MIME, DesignLibraryPanel
from shincad.gui.assembly.mass_dialog import MassPropertiesDialog
from shincad.gui.assembly.mate_panel import MatePanel
from shincad.gui.assembly.measure_ui import AssemblyMeasure
from shincad.gui.assembly.motion_panel import MotionPanel
from shincad.gui.assembly.picker import AssemblyPicker
from shincad.gui.assembly.route_panel import RoutePanel
from shincad.gui.assembly.routing_display import RoutingDisplay
from shincad.gui.assembly.tree import (
    DATUM_KINDS,
    KIND_AFEATURE,
    KIND_COMPONENT,
    KIND_CORIGIN,
    KIND_CPLANE,
    KIND_CREF_AXIS,
    KIND_CREF_PLANE,
    KIND_CURVE,
    KIND_EXPLODE,
    KIND_MATE,
    KIND_ORIGIN,
    KIND_PATTERN,
    KIND_PLANE,
    KIND_ROUTE,
    KIND_SUBCOMP,
    KIND_WIRE,
    KIND_XSTEP,
    AssemblyTree,
)
from shincad.gui.assembly.wire_dialogs import WireDialog, WireLibraryDialog
from shincad.gui.chat_panel import ChatPanel
from shincad.gui.command_manager import CommandGroup, CommandManager
from shincad.gui.confirmation_corner import ConfirmationCorner
from shincad.gui.datum import PLANE_COLORS
from shincad.gui.flyout_tree import FlyoutTree
from shincad.gui.pick_scene import View
from shincad.gui.scroll_stack import ScrollStack
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.task_pane import PANEL_WIDTH as TASK_PANE_WIDTH, TaskPane
from shincad.gui import thumbnails
from shincad.gui.productivity import ProductivityHost
from shincad.gui.tutorial_ui import TutorialUi
from shincad.gui.units_ui import units_of_controller
from shincad.gui.analysis_section_ui import SectionTools
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

LEFT_WIDTH = 320
EXPLODE_FRAME_MS = 30
_ASSEMBLY_PLANES = ("top", "front", "right")
PART_FILTER = "ShinCAD 零件或子組合件 (*.shcad *.shasm);;ShinCAD 零件 (*.shcad);;ShinCAD 組合件 (*.shasm)"
ASSEMBLY_FILTER = f"ShinCAD 組合件 (*{FILE_EXTENSION})"


def _pick_part_path(parent: QWidget) -> str:
    """The 插入零組件 file dialog (module level so tests can replace it)."""
    tutorial = getattr(parent, "tutorial_ui", None)  # a running lesson keeps its part files in its own folder
    folder = str(tutorial.host.workdir) if tutorial is not None and tutorial.active and tutorial.host is not None else ""
    path, _ = QFileDialog.getOpenFileName(parent, "插入零組件", folder, PART_FILTER)
    return path


def _pick_assembly_open(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "開啟組合件", start_path("open"), file_ui.OPEN_FILTER)
    return path


def _pick_assembly_save(parent: QWidget, suggested: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "另存組合件", start_path("save", suggested), ASSEMBLY_FILTER)
    return path


class AssemblyWindow(QMainWindow):
    """Top-level window of one assembly document."""

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self._settings = settings
        self.resize(1280, 800)
        window_fit.install()  # opens inside the screen's available area (also dialogs)
        self.controller = AssemblyController(self)
        self.selection = SelectionModel(self)
        self.last_interferences: list = []
        self.interference_panel = None  # Wave BE: the 干涉檢查 result panel (created on first use)
        self._fit_next = True
        self._stale_check_enabled = True

        self.viewport = ViewportWidget(self)
        self.display = AssemblyDisplay(self.viewport)
        self.section_tools = SectionTools(self, self.viewport)  # Wave AG: 剖面視角 with per-component caps
        self.display.pose_listeners.append(lambda shown: self.section_tools.view.refresh())
        self.component_datums = ComponentDatumDisplay(self.viewport.scene.renderer)
        #: nested id -> (body id, matrix) of the parts inside rigid subassemblies (their reference geometry follows the body)
        self._nested_alias: dict[str, tuple[str, np.ndarray]] = {}
        self.display.pose_listeners.append(lambda shown: self.component_datums.set_poses(self._datum_poses(shown)))
        self.explode_triad = ExplodeTriad(self.viewport)
        #: The small arrow of an angle mate's reference direction (the mate form shows it, 「反向」 turns it around).
        self.reference_arrow = ExplodeTriad(self.viewport)
        self.mass_dialog: MassPropertiesDialog | None = None
        self._datum_cache: dict[str, tuple[object, list[DatumItem]]] = {}
        #: Offsets the open 爆炸視圖 form wants shown (None: show the stored explosion).
        self._explode_preview: dict | None = None
        self._triad_drag: dict | None = None
        #: While the explode animation runs: how far the parts are shown (0..1); None otherwise.
        self._anim_scale: float | None = None
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(EXPLODE_FRAME_MS)
        self._anim_timer.timeout.connect(self._animation_tick)
        self._anim: dict | None = None
        #: The explode animation can be switched off (tests do, through the same variable as the view animation).
        self.explode_animation_enabled = os.environ.get("SHINCAD_VIEW_ANIMATION") != "0"
        self.routing_display = RoutingDisplay(self.viewport)
        self._via_drag: dict | None = None
        self._refreshing = False
        self.display.pose_listeners.append(self._poses_drawn)
        self.picker = AssemblyPicker(self.viewport, self.selection)
        self.picker.assembly_source = lambda: self.controller.assembly
        self.picker.on_drag_poses = self.display.set_poses
        self.picker.on_drag_finished = self._drag_finished
        self.picker.on_drag_error = lambda text: self.statusBar().showMessage(text, 6000)
        self.tree = AssemblyTree(self.controller)
        self.mate_panel = MatePanel(self.controller, self.selection)
        self.explode_panel = ExplodePanel(self.controller, self.selection)
        self.af_panel = AfPanel(self.controller, self.selection, hit_point=lambda: self.picker.last_hit)
        self.af_overlay = AfOverlay(self.viewport)
        self.route_panel = RoutePanel(self.controller)
        self.wire_dialog: WireDialog | None = None
        self.motion_panel = MotionPanel(self.controller, self.display)
        self.motion_panel.hide()
        self.bom_panel = BomPanel(self.controller)
        self.bom_panel.hide()
        #: 碰撞偵測 while dragging: "off" | "stop" | "highlight" (see ``assembly.drag``).
        self.collision_mode = "off"
        self.command_manager = CommandManager(settings)
        self.confirmation_corner = ConfirmationCorner(self.viewport)
        self.flyout = FlyoutTree(self.viewport)
        self.chat_panel = ChatPanel(
            self.controller, self.selection, assembly=True,
            context_provider=lambda: ai_context.selection_text(self.controller, self.selection),
        )
        self.chat_panel.can_start = self._ai_blocker
        self.task_pane = TaskPane()
        self.task_pane.add_tab("AI 助手", self.chat_panel)
        self.library_panel = DesignLibraryPanel(self.controller, self.selection)
        self.library_panel.toward_provider = self.toward_viewer
        self.library_panel.placement_starter = self._begin_insert
        self.viewport.setAcceptDrops(True)
        self.viewport.installEventFilter(self)
        self.task_pane.add_tab("設計庫", self.library_panel)
        self.topdown = TopDownUi(self)  # Wave AM: SmartMates, new part, edit in context, 組態, large assemblies
        self.task_pane.add_tab("組態", self.topdown.config_panel)
        self.aq = AqUi(self)  # Wave AQ: 結合診斷, 間隙驗證, 孔對正, SpeedPak, 面的外部參考
        self.interaction = AssemblyInteraction(self)  # Wave BC: insert ghost, mate glide, view right-click, armed commands
        self.measure = AssemblyMeasure(self)  # Wave BD: 量測 with dimension graphics in the view

        self._build_layout()
        self._build_actions()
        self._build_menus()
        self._build_command_manager()
        self._connect()
        self.refresh()
        self.productivity = ProductivityHost(  # Wave AH: options, shortcuts, S bar, gestures, recent files, autosave
            self, self.controller, "assembly", thumbnail=lambda: thumbnails.scene_png(self.viewport.scene),
            file_menu=self.file_menu, tools_menu=self.tools_menu, viewport=self.viewport, task_pane=self.task_pane,
            save_first=self.save, open_path=self.open_recent_path, open_ai_settings=self.open_ai_settings,
        )
        self.tutorial_ui = TutorialUi(self, "assembly")  # Wave BF: 說明 → 新手教學…
        self.tutorial_ui.install_help_menu(self.menuBar())

    def open_recent_path(self, path: str) -> bool:
        """檔案 → 最近開啟: always a window of its own (this one keeps its assembly)."""
        from shincad.gui import windows

        return windows.open_any_path(self._settings, path, self) is not None

    # -- layout --------------------------------------------------------------------------------

    def _build_layout(self) -> None:
        self.left_stack = ScrollStack()  # panels scroll; the window stays usable at 720 px height
        self.left_stack.addWidget(self.tree)
        self.left_stack.addWidget(self.mate_panel)
        self.left_stack.addWidget(self.route_panel)
        self.left_stack.addWidget(self.explode_panel)
        self.left_stack.addWidget(self.af_panel)
        self.left_stack.setMinimumWidth(280)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.left_stack)
        self.splitter.addWidget(self.viewport)
        self.splitter.addWidget(self.task_pane)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([LEFT_WIDTH, 1280 - LEFT_WIDTH - self.task_pane.collapsed_width(), self.task_pane.collapsed_width()])
        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.command_manager)
        column.addWidget(self.splitter, 1)
        column.addWidget(self.motion_panel)
        column.addWidget(self.bom_panel)
        self.setCentralWidget(central)
        self.editing_label = QLabel("")
        self.dof_label = QLabel("")
        self.statusBar().addPermanentWidget(self.dof_label)
        self.statusBar().addPermanentWidget(self.editing_label)
        self.statusBar().addPermanentWidget(QLabel("MMGS"))

    def _build_actions(self) -> None:
        def action(text: str, icon_name: str, tip: str, slot, shortcuts=None, checkable=False) -> QAction:  # type: ignore[no-untyped-def]
            return make_action(self, text, icon_name, tip, slot, shortcuts, checkable=checkable)

        self.new_action = action("新建", "new", "建立新的零件或組合件", self.new_document, ["Ctrl+N"])
        self.open_action = action("開啟…", "open", "開啟零件或組合件", self.open_any, ["Ctrl+O"])
        self.save_action = action("儲存", "save", "儲存組合件", self.save, ["Ctrl+S"])
        self.save_as_action = action("另存新檔…", "save_as", "以新的檔名儲存組合件", self.save_as, ["Ctrl+Shift+S"])
        self.undo_action = action("復原", "undo", "復原上一個動作", self.controller.undo, ["Ctrl+Z"])
        self.redo_action = action("重做", "redo", "重做被復原的動作", self.controller.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.rebuild_action = action("重新計算", "rebuild", "重新讀取零件檔並重新求解所有結合", self.rebuild, ["Ctrl+B"])
        self.delete_action = action("刪除", "delete", "刪除選取的零組件或結合", self.delete_selected, ["Delete"])
        self.insert_action = action("插入零組件", "insert_component", "從檔案插入零件；第一個零組件固定在原點", self.insert_component)
        self.mate_action = action("結合", "mate", "在選取的兩個實體之間加入結合", self.begin_mate)
        self.move_action = action("移動零組件", "move_component", "在圖形區拖曳浮動的零組件；結合允許的自由度內才會動", self.use_move_tool, checkable=True)
        self.rotate_action = action("旋轉零組件", "rotate_component", "在圖形區拖曳以旋轉浮動的零組件", self.use_rotate_tool, checkable=True)
        self.move_action.setChecked(True)
        self.cut_action = action("組合件除料", "extrude_cut", "在組合件裡用輪廓切除穿過的零組件（只存在組合件，可選擇傳播到零件）", lambda: self.begin_af("cut"))
        self.hole_action = action("組合件孔", "hole", "在零組件的平面上打孔，穿過幾個零組件就切幾個", lambda: self.begin_af("hole"))
        self.pattern_linear_action = action("線性零組件排列", "pattern_linear", "把零組件沿一個（或兩個）方向複製排列", lambda: self.begin_af("linear"))
        self.pattern_circular_action = action("環狀零組件排列", "pattern_circular", "把零組件繞軸複製排列", lambda: self.begin_af("circular"))
        self.pattern_feature_action = action("特徵驅動零組件排列", "pattern_linear", "零組件跟著零件上相同的孔排列（例如螺釘跟著孔陣列）", lambda: self.begin_af("feature"))
        self.mirror_action = action("鏡射零組件", "mirror", "把零組件對稱放到鏡射面的另一側", lambda: self.begin_af("mirror"))
        self.fastener_action = action("智慧扣件", "hole", "在選取的孔（或孔陣列）裡一次放入螺釘、墊圈與螺帽（設定在右側的設計庫）", self.begin_smart_fasteners)
        self.curve_action = action("由邊建立曲線", "sweep_boss", "把選取的邊串成一條組合件曲線，可當路徑結合的路徑", self.curve_from_selected_edges)
        self.interference_action = action("干涉檢查", "interference", "找出體積互相重疊的零組件", self.check_interference)
        self.collision_action = action(
            "碰撞偵測", "interference", "拖曳零組件時偵測碰撞：停止在碰撞處，或把碰撞的區域標成紅色", self.toggle_collision, checkable=True
        )
        self.collision_stop_action = action(
            "停止於碰撞", "move_component", "勾選：碰到其他零組件就停住；取消勾選：不阻擋，只把碰撞區域標成紅色（碰撞偵測開啟時才有作用）",
            self._collision_options_changed, checkable=True,
        )
        self.collision_stop_action.setChecked(True)
        self.mass_action = action("質量屬性", "bom", "計算組合件的質量、質心與慣性矩（依各零件的材質）", self.show_mass_properties)
        self.bom_action = action("材料明細表", "bom", "顯示或隱藏材料明細表（頂層、縮排、僅零件；可匯出 CSV）", self.toggle_bom, checkable=True)
        self.motor_action = action("旋轉馬達", "motor", "為選取的圓柱面或圓形邊所屬的零組件加旋轉馬達", self.add_motor)
        self.linear_motor_action = action(
            "線性馬達", "linear_motor", "為選取的圓柱面（軸線）或直線邊所屬的零組件加線性馬達，沿著它平移", self.add_linear_motor
        )
        self.motion_action = action("動作研究", "motion", "顯示或隱藏動作研究面板（播放馬達或結合的動畫）", self.toggle_motion, checkable=True)
        self.fit_action = action("縮放至適當大小", "fit_all", "把整個組合件放進視窗", self.viewport.fit_all, ["F"])
        self.exit_action = action("離開", "exit", "關閉這個組合件視窗", self.close)
        self.route_action = action("開始佈線", "sweep_boss", "依序點選連接點與線夾的佈線點，建立 3D 佈線路徑", self.begin_route)
        self.auto_route_action = action(
            "自動佈線", "sweep_boss", "點選兩個連接點，自動以水平／垂直線段連接並圓角，並避開其他零組件（可經過線夾；在表單可關閉或調整間隙）", self.begin_auto_route
        )
        self.wires_action = action("電線指派", "distance", "指派電線（從腳位到腳位）、匯入／匯出從／至清單與電線清單", self.edit_wires)
        self.wire_library_action = action("電線庫", "point", "編輯電線與電纜的規格（外徑、顏色、最小彎折半徑）", self.edit_wire_library)
        self.wire_list_action = action("匯出電線清單", "save_as", "把電線（含 3D 長度）匯出成 CSV", lambda: self.wire_dialog_for().export_wire_list())
        self.flatten_action = action("匯出攤平佈線", "save_as", "把線束攤平成 2D 並匯出 DXF", lambda: self.wire_dialog_for().export_flatten())
        self.drawing_action = action("從組合件建立工程圖…", "drawing", "以這個組合件建立工程圖（標準三視圖、材料明細表、零件號球）", self.make_drawing)
        self.explode_action = action("爆炸視圖", "explode", "建立或編輯爆炸步驟：選零組件、拖曳箭頭或輸入距離", self.begin_explode)
        self.explode_toggle_action = action("爆炸", "explode", "切換成爆炸／解除爆炸狀態（只改變顯示，結合不受影響）", self.toggle_explode)
        self.explode_animate_action = action("動畫爆炸", "explode", "以動畫過渡到爆炸或收合的狀態", self.animate_explode_toggle)
        self.view_planes_action = action("檢視基準面", "plane_top", "顯示或隱藏組合件的前／上／右基準面", lambda on: self._set_view("planes", on), checkable=True)
        self.view_origin_action = action("檢視原點", "origin", "顯示或隱藏組合件的原點", lambda on: self._set_view("origin", on), checkable=True)
        self.view_axes_action = action("檢視基準軸", "ref_axis", "顯示或隱藏組合件的座標軸", lambda on: self._set_view("axes", on), checkable=True)
        self.view_comp_planes_action = action("檢視零組件基準面", "plane_front", "顯示或隱藏每個零組件的前／上／右基準面（可點選基準面的邊框做結合）", lambda on: self._set_view("comp_planes", on), checkable=True)
        self.view_comp_origin_action = action("檢視零組件原點", "origin", "顯示或隱藏每個零組件的原點", lambda on: self._set_view("comp_origin", on), checkable=True)
        self.view_comp_reference_action = action("檢視零組件參考幾何", "ref_plane", "顯示或隱藏零件裡的基準面與基準軸特徵", lambda on: self._set_view("comp_reference", on), checkable=True)
        self.explode_lines_action = action("顯示爆炸直線", "distance", "爆炸時畫出零組件從原位置到爆炸位置的虛線", self._toggle_explode_lines, checkable=True)
        for toggle in (self.view_planes_action, self.view_origin_action, self.view_axes_action):
            toggle.setChecked(True)
        self.task_pane_action = action("任務窗格", "task_pane", "顯示或收合右側的任務窗格（AI 助手）", self.toggle_task_pane)

    def _build_menus(self) -> None:
        menus = self.menuBar()
        file_menu = menus.addMenu("檔案")
        self.file_menu = file_menu
        for item in (self.new_action, self.open_action, self.save_action, self.save_as_action):
            file_menu.addAction(item)
        file_menu.addSeparator()
        file_menu.addAction(self.drawing_action)
        file_menu.addSeparator()
        file_menu.addAction(self.exit_action)
        edit_menu = menus.addMenu("編輯")
        for item in (self.undo_action, self.redo_action, self.rebuild_action, self.delete_action):
            edit_menu.addAction(item)
        edit_menu.addSeparator()
        edit_menu.addAction(self.topdown.edit_part_action)
        view_menu = menus.addMenu("檢視")
        view_menu.addAction(self.fit_action)
        view_menu.addSeparator()
        for item in (
            self.view_planes_action, self.view_origin_action, self.view_axes_action,
            self.view_comp_planes_action, self.view_comp_origin_action, self.view_comp_reference_action,
            self.explode_lines_action,
        ):
            view_menu.addAction(item)
        view_menu.addSeparator()
        view_menu.addAction(self.task_pane_action)
        insert_menu = menus.addMenu("插入")
        for item in (
            self.insert_action, self.topdown.new_part_action, self.mate_action, self.topdown.smart_action,
            self.explode_action, self.motor_action,
        ):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        for item in (
            self.cut_action, self.hole_action, self.pattern_linear_action, self.pattern_circular_action,
            self.pattern_feature_action, self.mirror_action, self.fastener_action, self.curve_action,
        ):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        self.electrical_menu = insert_menu.addMenu("電氣零件")
        self.electrical_actions: dict[str, QAction] = {}
        for item in BUILTIN_PARTS:
            electrical = make_action(
                self, item.label, "part", f"插入內建的電氣零件「{item.label}」",
                lambda _checked=False, key=item.key: self.insert_electrical_part(key),
            )
            self.electrical_menu.addAction(electrical)
            self.electrical_actions[item.key] = electrical
        routing_menu = menus.addMenu("佈線")
        for item in (
            self.route_action, self.auto_route_action, self.wires_action, self.wire_library_action,
            self.wire_list_action, self.flatten_action,
        ):
            routing_menu.addAction(item)
        tools_menu = menus.addMenu("工具")
        self.tools_menu = tools_menu
        evaluate_menu = tools_menu.addMenu("評估")
        evaluate_menu.addAction(self.measure.measure_action)
        evaluate_menu.addAction(self.interference_action)
        evaluate_menu.addAction(self.collision_action)
        evaluate_menu.addAction(self.collision_stop_action)
        evaluate_menu.addAction(self.bom_action)
        evaluate_menu.addAction(self.mass_action)
        evaluate_menu.addAction(self.aq.clearance_action)
        evaluate_menu.addAction(self.aq.holes_action)
        tools_menu.addAction(self.aq.matexpert_action)
        tools_menu.addAction(self.topdown.ext_refs_action)
        tools_menu.addAction(self.aq.face_ref_action)
        evaluate_menu.addSeparator()
        evaluate_menu.addAction(self.section_tools.action)
        evaluate_menu.addAction(self.section_tools.edit_action)
        tools_menu.addAction(self.linear_motor_action)
        tools_menu.addAction(self.motion_action)

    def _build_command_manager(self) -> None:
        manager = self.command_manager
        manager.add_tab(
            "組合件",
            [
                CommandGroup(self.insert_action, self.topdown.new_part_action),
                CommandGroup(self.mate_action, self.topdown.smart_action),
                self.topdown.edit_part_action,
                None,
                CommandGroup(self.explode_action, self.explode_toggle_action, self.explode_animate_action),
                None,
                CommandGroup(self.move_action, self.rotate_action),
                CommandGroup(self.collision_action, self.collision_stop_action),
                None,
                CommandGroup(self.motor_action, self.linear_motor_action, self.motion_action),
                None,
                CommandGroup(self.interference_action, self.bom_action, self.mass_action),
                CommandGroup(self.aq.matexpert_action, self.aq.clearance_action, self.aq.holes_action),
                None,
                CommandGroup(self.cut_action, self.hole_action),
                CommandGroup(
                    self.pattern_linear_action, self.pattern_circular_action, self.pattern_feature_action, self.mirror_action
                ),
                self.fastener_action,
                self.curve_action,
            ],
        )
        manager.add_tab(
            "佈線",
            [
                self.route_action,
                self.auto_route_action,
                None,
                self.wires_action,
                self.wire_library_action,
                None,
                self.wire_list_action,
                self.flatten_action,
            ],
        )
        manager.add_tab(
            "評估",
            [
                self.measure.measure_action, self.interference_action, self.collision_action, self.bom_action, self.mass_action, None,
                self.aq.clearance_action, self.aq.holes_action, self.aq.matexpert_action, None, self.section_tools.action,
            ],
        )
        manager.set_current_tab("組合件")

    def _connect(self) -> None:
        controller = self.controller
        controller.changed.connect(self.refresh)
        controller.state_changed.connect(self._refresh_state)
        controller.error.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.tree.item_chosen.connect(self._tree_chosen)
        self.tree.open_part_requested.connect(self.open_part)
        self.tree.edit_mate_requested.connect(self.edit_mate)
        self.tree.edit_explode_requested.connect(lambda step_id: self.begin_explode(step_id or None))
        self.tree.animate_explode_requested.connect(self.animate_explode)
        self.tree.edit_feature_requested.connect(self.edit_af_feature)
        self.tree.edit_pattern_requested.connect(self.edit_af_pattern)
        self.tree.edit_context_requested.connect(self.topdown.edit_in_context)
        self.tree.resolve_requested.connect(lambda cid: self.topdown.resolve([cid]))
        self.tree.new_part_requested.connect(lambda: self.topdown.insert_new_part())
        self.tree.ext_refs_requested.connect(self.topdown.show_external_references)
        self.tree.speedpak_requested.connect(self.aq.on_speedpak)
        self.tree.smart_fasteners_requested.connect(lambda _cid: self.begin_smart_fasteners())
        self.tree.edit_feature_in_context_requested.connect(self.topdown.show_context_feature)
        self.picker.on_smart_drop = self.topdown.on_smart_drop
        self.af_panel.finished.connect(self._af_finished)
        self.af_panel.preview_changed.connect(self.af_overlay.set_tool)
        self.explode_panel.finished.connect(self._explode_finished)
        self.explode_panel.preview_changed.connect(self._explode_preview_changed)
        self.explode_panel.triad_changed.connect(self._triad_changed)
        self.selection.changed.connect(self._selection_changed)
        self.mate_panel.finished.connect(self._mate_finished)
        self.mate_panel.preview_changed.connect(self._preview)
        self.mate_panel.reference_changed.connect(self._reference_changed)
        self.library_panel.message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.confirmation_corner.confirmed.connect(self._corner_confirm)
        self.confirmation_corner.cancelled.connect(self._corner_cancel)
        self.tree.edit_route_requested.connect(self.edit_route)
        self.tree.edit_wires_requested.connect(self.edit_wires)
        self.route_panel.finished.connect(self._route_finished)
        self.picker.handle_begin = self._handle_begin
        self.picker.handle_move = self._handle_move
        self.picker.handle_end = self._handle_end
        self.picker.offset_of = self._offset_of
        self.motion_panel.message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.motion_panel.export_requested.connect(self.export_animation)
        self.bom_panel.message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.picker.on_drag_collision = self._drag_collision
        self.motion_panel.running_changed.connect(self._motion_running)
        self.picker.click_override = self._click_override
        self.picker.on_clear.append(self.cancel_placement)
        self.task_pane.expanded_changed.connect(self._on_task_pane_toggled)
        self.chat_panel.settings_requested.connect(self.open_ai_settings)

    # -- AI assistant ---------------------------------------------------------------------------------

    def _ai_blocker(self) -> str | None:
        """Why the assistant cannot start now: it edits the assembly, so no mate form or motion may be open."""
        if self.mate_panel.mode != "idle":
            return "請先完成或取消目前的結合，再請 AI 助手操作。"
        if self.route_panel.mode != "idle":
            return "請先完成或取消目前的佈線，再請 AI 助手操作。"
        if self.explode_panel.mode != "idle":
            return "請先完成或取消目前的爆炸視圖，再請 AI 助手操作。"
        if self.af_panel.mode != "idle":
            return "請先完成或取消目前的組合件特徵／排列，再請 AI 助手操作。"
        if self.motion_panel.playing:
            return "請先停止動作研究，再請 AI 助手操作。"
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

    # -- display -----------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Redraw after a document change: components, picking, titles and the enabled commands."""
        self.interaction.animator.stop()  # what is drawn now is the stored state, not a half-way glide
        assembly = self.controller.assembly
        document = self.controller.document
        needed = lightweight.shapes_needed(document, assembly)  # 輕量化: only the components the mates touch are loaded
        shapes, _errors = component_shapes(assembly, only=needed)
        meshes = None
        if needed is not None:
            meshes = {cid: m for cid, m in lightweight.display_meshes(document).items() if shapes.get(cid) is None and m is not None}
        poses = nested.stored_poses(assembly)
        had = bool(self.display.drawn())
        self.display.clear_overlaps()
        self._refreshing = True
        try:
            # assembly features cut what is drawn (not what is picked: mates keep the part's own faces)
            self.display.sync(self._drawn_shapes(assembly, shapes, poses), poses, meshes)
            self.display.set_looks(asm_configs.display_effective(assembly))  # 顯示狀態
            self._sync_explode(render=False)
        finally:
            self._refreshing = False
        self._sync_route_visibility()
        self._sync_datums(shapes)
        self.af_overlay.sync_curves(assembly, {p.key for p in self.selection.items() if p.kind == "curve"})
        self._refresh_picking(shapes, meshes)
        if lightweight.is_lightweight(self.controller.document) and assembly.routing.is_empty():
            self.routing_display.clear()  # looking for routing points would open every part file
        else:
            self.routing_display.sync(assembly, get_routing_result(self.controller.document))
        if self._fit_next and self.display.drawn():
            self.viewport.scene.reset_camera_iso()
            self._fit_next = False
        elif not had and self.display.drawn():
            self.viewport.scene.reset_camera_iso()
        self.viewport.render()
        self._refresh_state()
        self.topdown.notify_contexts()
        self.aq.after_refresh()

    @staticmethod
    def _drawn_shapes(assembly, shapes: dict, poses: dict) -> dict:  # type: ignore[no-untyped-def]
        """The shapes to draw: the parts with the assembly features cut out of them."""
        if not assembly.features:
            return shapes
        try:
            return asm_features.effective_shapes(assembly, shapes, poses)
        except Exception:  # noqa: BLE001  (a broken feature must not blank the view)
            _logger.exception("assembly features could not be applied")
            return shapes

    def _poses_drawn(self, _shown: dict) -> None:
        """The display moved the components (a drag, the motion study, an explosion): routes follow live.

        While exploded the routes are hidden (they follow the solved, unexploded positions); otherwise the routes
        that the moved components touch are redrawn as cheap centre lines, at most ~30 times a second. The
        full solve (tube, lengths, bend checks) happens when the move is committed."""
        if self._refreshing:
            return
        if not self._sync_route_visibility():
            self.routing_display.request_preview(self.display.poses(), render=False)

    def _sync_route_visibility(self) -> bool:
        """Hide the routes while the assembly is shown exploded; returns True when they are hidden."""
        exploded = bool(self.display.explode_offsets) and self.display.explode_scale > 0.0
        self.routing_display.set_hidden(exploded)
        return exploded

    def _refresh_picking(self, shapes: dict | None = None, meshes: dict | None = None) -> None:
        """Rebuild what can be clicked from the poses as drawn (explosion included); hidden components cannot be clicked."""
        if shapes is None:
            shapes, _ = component_shapes(self.controller.assembly, only=lightweight.shapes_needed(self.controller.document, self.controller.assembly))
        items, shown = self._world_datum_items(shapes)
        curves = {Pick("curve", key=c.id): np.array(c.polyline(), dtype=float) for c in self.controller.assembly.curves}
        hidden = self.display.hidden_ids()
        self.picker.refresh(
            {cid: s for cid, s in shapes.items() if cid not in hidden}, self.display.shown_poses(), items, shown, curves,
            {cid: m for cid, m in (meshes or {}).items() if cid not in hidden},
        )

    # -- reference geometry ------------------------------------------------------------------------------

    def _datum_owners(self, shapes: dict) -> list[tuple[str, object, str, str]]:
        """(id, shape, part path, config) of everything that carries reference geometry: the components and the parts of
        subassemblies (``comp3/comp1``)."""
        owners: list[tuple[str, object, str, str]] = []
        assembly = self.controller.assembly
        for component in assembly.components:
            shape = shapes.get(component.id)
            if shape is not None:
                owners.append((component.id, shape, component.part_path, component.config))
            if component.suppressed or not component.part_path.lower().endswith(ASSEMBLY_SUFFIX):
                continue
            for node in nested.walk(component.id, component.part_path):
                if node.is_sub:
                    continue
                part = shapes.get(node.id)
                if part is None:
                    part = library.load(node.part_path, node.config)[0]
                if part is not None:
                    owners.append((node.id, part, node.part_path, node.config))
        return owners

    def _datum_poses(self, shown: dict | None = None) -> dict[str, np.ndarray]:
        """Shown poses plus those of the parts inside rigid subassemblies (the subassembly's pose times their own)."""
        shown = dict(self.display.shown_poses() if shown is None else shown)
        for nested_id, (body, matrix) in self._nested_alias.items():
            if nested_id not in shown and body in shown:
                shown[nested_id] = shown[body] @ matrix
        return shown

    def _sync_datums(self, shapes: dict) -> None:
        entries: dict[str, tuple[object, list[DatumItem]]] = {}
        keep: set[str] = set()
        self._nested_alias = dict(nested.alias_matrices(self.controller.assembly))
        for cid, shape, part_path, config in self._datum_owners(shapes):
            datums = library.datums(part_path, config)
            key = (id(shape), datums)
            cached = self._datum_cache.get(cid)
            if cached is None or cached[0] != key:
                cached = (key, component_items(cid, shape, datums))
                self._datum_cache[cid] = cached
            entries[cid] = cached
            keep.add(cid)
        for cid in list(self._datum_cache):
            if cid not in keep:
                del self._datum_cache[cid]
        self.component_datums.sync(entries)
        self.component_datums.set_poses(self._datum_poses())

    def _world_datum_items(self, shapes: dict) -> tuple[list[DatumItem], set[Pick]]:
        """Every selectable piece of reference geometry in world coordinates, and which of them are drawn now."""
        datum = self.viewport.scene.datum
        items: list[DatumItem] = []
        shown: set[Pick] = set()
        for name in _ASSEMBLY_PLANES:
            fill, border = PLANE_COLORS[name]
            corners = np.array(datum.plane_corners(name), dtype=float)
            item = DatumItem(datum_plane_pick(None, name), "plane", "planes", corners=corners, fill=fill, border=border)
            items.append(item)
            if datum.is_visible("planes") and datum.is_plane_visible(name):
                shown.add(item.pick)
        origin = DatumItem(origin_pick(None), "origin", "origin", point=np.zeros(3))
        items.append(origin)
        if datum.is_visible("origin"):
            shown.add(origin.pick)
        poses = self._datum_poses()
        for cid, (_key, local) in self._datum_cache.items():
            if cid not in poses:
                continue
            for item in local:
                moved = item.moved(poses[cid])
                items.append(moved)
                if self.component_datums.is_visible(item.group):
                    shown.add(moved.pick)
        return items, shown

    def _set_view(self, which: str, visible: bool) -> None:
        if which in ("planes", "origin", "axes"):
            self.viewport.set_datum_visible(which, visible)
        else:
            self.component_datums.set_visible({"comp_planes": "planes", "comp_origin": "origin", "comp_reference": "reference"}[which], visible)
        self._refresh_picking()
        self.viewport.render()

    def _toggle_explode_lines(self, visible: bool) -> None:
        self.display.set_explode_lines(visible)

    # -- exploded view -----------------------------------------------------------------------------------

    def _offset_of(self, component_id: str) -> np.ndarray:
        offset = self.display.explode_offsets.get(component_id)
        return np.zeros(3) if offset is None else offset * self.display.explode_scale

    def _sync_explode(self, render: bool = True) -> None:
        """Make the display follow the stored explosion (or the open form's preview, or the animation)."""
        assembly = self.controller.assembly
        if self._explode_preview is not None:
            offsets, scale = self._explode_preview, 1.0
        else:
            offsets = {} if assembly.explode.is_empty() else explode_offsets(assembly)
            scale = 1.0 if (assembly.explode.active and not assembly.explode.is_empty()) else 0.0
            if self._anim_scale is not None:
                scale = self._anim_scale
        if offsets:  # the parts of a flexible subassembly move with their subassembly
            offsets = dict(offsets)
            for plan in nested.plans_of(assembly).values():
                if plan.top.flexible and plan.top.id in offsets:
                    for node in plan.bodies:
                        offsets[node.id] = offsets[plan.top.id]
        self.display.set_explode(offsets, scale, render=render)

    def begin_explode(self, step_id: str | None = None) -> None:
        """爆炸視圖: the PropertyManager for 爆炸步驟 (pick components, drag the triad or type the distance)."""
        if self._busy_forms() or self.controller.locked or not self.controller.assembly.components:
            return
        self.stop_animation()
        self._tree_to_flyout()
        self.left_stack.setCurrentWidget(self.explode_panel)
        self.picker.drag_enabled = False
        self.picker.additive = True
        self.picker.keep_on_empty_click = True
        self.confirmation_corner.set_open(True)
        self.explode_panel.open(step_id)  # components picked before the command are taken over
        self._refresh_state()

    def _explode_preview_changed(self, offsets: object) -> None:
        self._explode_preview = offsets  # type: ignore[assignment]
        if offsets is None:
            return
        self.display.set_explode(offsets, 1.0)  # type: ignore[arg-type]
        if self._triad_drag is None:
            self._refresh_picking()

    def _triad_changed(self, info: object) -> None:
        if info is None:
            self.explode_triad.hide()
            return
        self.explode_triad.show(info["anchor"], info["length"], info["axes"], info["active"])  # type: ignore[index]

    def _explode_finished(self, accepted: bool) -> None:
        self._explode_preview = None
        self._triad_drag = None
        self.explode_triad.hide(render=False)
        self.picker.additive = False
        self.picker.keep_on_empty_click = False
        self.picker.drag_enabled = True
        self._tree_from_flyout()
        self.confirmation_corner.set_open(False)
        self.selection.clear()
        self.refresh()

    def toggle_explode(self) -> None:
        """爆炸／解除爆炸."""
        if self.controller.assembly.explode.is_empty():
            self.statusBar().showMessage("還沒有爆炸步驟，請先建立爆炸視圖", 5000)
            return
        self.stop_animation()
        self.controller.execute("explode_toggle", {})

    def animate_explode_toggle(self) -> None:
        self.animate_explode(not self.controller.assembly.explode.active)

    def animate_explode(self, exploded: bool) -> bool:
        """動畫爆炸／動畫解除爆炸: the parts glide to the exploded (True) or collapsed (False) position."""
        if self.controller.assembly.explode.is_empty():
            self.statusBar().showMessage("還沒有爆炸步驟，請先建立爆炸視圖", 5000)
            return False
        self.stop_animation()
        start = self.display.explode_scale
        self._anim_scale = start  # the refresh the command causes must not jump to the end state
        result = self.controller.execute("explode_animate", {"exploded": exploded})
        if not result.ok:
            self._anim_scale = None
            self.refresh()
            return False
        frames = int(result.data.get("frames", ANIMATION_FRAMES))
        if not self.explode_animation_enabled:
            self._anim_scale = None
            self.refresh()
            return True
        self._anim = {"start": start, "end": 1.0 if exploded else 0.0, "frame": 0, "frames": max(1, frames)}
        self._anim_timer.start()
        return True

    @property
    def animating(self) -> bool:
        return self._anim is not None

    def _animation_tick(self) -> None:
        anim = self._anim
        if anim is None:
            self._anim_timer.stop()
            return
        anim["frame"] += 1
        t = min(1.0, anim["frame"] / anim["frames"])
        eased = t * t * (3.0 - 2.0 * t)
        self._anim_scale = anim["start"] + (anim["end"] - anim["start"]) * eased
        self.display.set_explode(self.display.explode_offsets, self._anim_scale)
        if t >= 1.0:
            self.stop_animation()
            self.refresh()

    def stop_animation(self) -> None:
        """End a running explode animation where it stands (the stored state is already the end state)."""
        self._anim_timer.stop()
        self._anim = None
        if self._anim_scale is not None:
            self._anim_scale = None
            self._sync_explode()

    def _busy_forms(self) -> bool:
        return (
            self.mate_panel.mode != "idle" or self.route_panel.mode != "idle" or self.explode_panel.mode != "idle"
            or self.af_panel.mode != "idle"
        )

    # -- the tree as a fly-out while a PropertyManager form is open ----------------------------------------

    def _tree_to_flyout(self) -> None:
        self.left_stack.removeWidget(self.tree)
        self.flyout.set_title(self.controller.display_name)
        self.flyout.attach(self.tree)

    def _tree_from_flyout(self) -> None:
        self.flyout.detach()
        if self.left_stack.indexOf(self.tree) < 0:
            self.left_stack.insertWidget(0, self.tree)
        self.left_stack.setCurrentWidget(self.tree)

    def _refresh_state(self) -> None:
        controller = self.controller
        self.setWindowTitle(controller.window_title())
        self.undo_action.setText(controller.undo_text())
        self.redo_action.setText(controller.redo_text())
        locked = controller.locked
        self.undo_action.setEnabled(controller.session.can_undo and not locked)
        self.redo_action.setEnabled(controller.session.can_redo and not locked)
        status = controller.status
        count = len(controller.assembly.components)
        busy = self._busy_forms() or locked
        self.mate_action.setEnabled(count >= 2 and not busy)
        for widget in (self.cut_action, self.hole_action, self.pattern_linear_action, self.pattern_circular_action,
                       self.pattern_feature_action, self.mirror_action):
            widget.setEnabled(count >= 1 and not busy)
        self.fastener_action.setEnabled(count >= 1 and not busy)
        self.curve_action.setEnabled(count >= 1 and not busy)
        stepped = not controller.assembly.explode.is_empty()
        exploded = stepped and controller.assembly.explode.active
        self.explode_action.setEnabled(count >= 1 and not busy)
        self.explode_toggle_action.setEnabled(stepped and not busy)
        self.explode_toggle_action.setText("解除爆炸" if exploded else "爆炸")
        self.explode_animate_action.setEnabled(stepped and not busy)
        self.explode_animate_action.setText("動畫解除爆炸" if exploded else "動畫爆炸")
        self.insert_action.setEnabled(not busy)
        self.electrical_menu.setEnabled(not busy)
        for action in (self.route_action, self.auto_route_action):
            action.setEnabled(count >= 1 and not busy)
        self.wires_action.setEnabled(count >= 1 and not locked)
        self.wire_list_action.setEnabled(not locked and bool(self.controller.assembly.routing.wires))
        self.flatten_action.setEnabled(not locked and bool(self.controller.assembly.routing.routes))
        self.interference_action.setEnabled(count >= 2)
        self.editing_label.setText(f"正在編輯：{controller.display_name}")
        if status.solved:
            self.dof_label.setText(f"自由度：{status.total_dof}" if count else "")
        else:
            self.dof_label.setText("結合有衝突")
        if status.messages:
            self.statusBar().showMessage(status.messages[-1])

    def _drag_finished(self, component_id: str, pose: np.ndarray) -> None:
        """A mouse drag ended: store the result as one undoable ``component_move``."""
        start = nested.stored_poses(self.controller.assembly).get(component_id)
        if start is not None and np.allclose(start, pose, atol=1e-6):  # the mates leave it no way to go there
            self.statusBar().showMessage("這個零組件被結合完全限制，拖不動（可先抑制或刪除限制它的結合）", 6000)
            self.refresh()
            return
        result = self.controller.execute(
            "component_move", {"component_id": component_id, "transform": P.to_list(pose)}, report=True
        )
        if not result.ok:
            self.refresh()

    # -- selection ------------------------------------------------------------------------------------

    @staticmethod
    def _pick_of_tree(kind: str, value: str) -> Pick | None:
        if kind == KIND_COMPONENT:
            return Pick("component", key=value)
        if kind == KIND_SUBCOMP:
            return Pick("component", key=value) if nested.is_nested(value) else None
        if kind == KIND_CURVE:
            return Pick("curve", key=value)
        if kind == KIND_ORIGIN:
            return Pick("origin", key="")
        if kind == KIND_PLANE:
            return Pick("datum_plane", key=value)
        if kind == KIND_CORIGIN:
            return Pick("origin", key=value)
        if kind == KIND_CPLANE:
            return Pick("datum_plane", key=value)
        if kind == KIND_CREF_PLANE:
            return Pick("ref_plane", key=value)
        if kind == KIND_CREF_AXIS:
            return Pick("ref_axis", key=value)
        return None

    @staticmethod
    def _tree_key_of(pick: Pick) -> tuple[str, str] | None:
        if pick.kind == "component":
            return (KIND_SUBCOMP, pick.key) if nested.is_nested(pick.key) else (KIND_COMPONENT, pick.key)
        if pick.kind == "curve":
            return KIND_CURVE, pick.key
        if pick.kind == "origin":
            return (KIND_CORIGIN, pick.key) if pick.key else (KIND_ORIGIN, "")
        if pick.kind == "datum_plane":
            return (KIND_CPLANE, pick.key) if ":" in pick.key else (KIND_PLANE, pick.key)
        if pick.kind == "ref_plane":
            return KIND_CREF_PLANE, pick.key
        if pick.kind == "ref_axis":
            return KIND_CREF_AXIS, pick.key
        return None

    def _tree_chosen(self, kind: str, value: str) -> None:
        pick = self._pick_of_tree(kind, value)
        if pick is not None:
            # while a form collects picks, the tree adds to the selection (like Ctrl＋click in the view)
            if self.mate_panel.mode == "new" or self.explode_panel.mode == "open" or self.af_panel.mode in ("cut", "hole", "linear", "circular", "feature", "mirror"):
                self.selection.toggle(pick)
            else:
                self.selection.set([pick])
        highlight = value if kind == KIND_ROUTE else None
        if highlight != self.routing_display.highlight and self.route_panel.mode == "idle":
            self.routing_display.set_highlight(highlight)
            self.refresh()

    def _selection_changed(self) -> None:
        picks = self.selection.items()
        if self._busy_forms():  # a form needs faces and edges: a picked lightweight component is loaded in full
            for pick in picks:
                if self.topdown.resolve_for_pick(pick):
                    return
        topology = [p for p in picks if p.kind in ("face", "edge", "vertex")]
        datums = [p for p in picks if p.kind in ("datum_plane", "origin", "ref_plane", "ref_axis", "curve")]
        if datums and (key := self._tree_key_of(datums[-1])) is not None:
            self.tree.select_item(*key)
        elif topology:
            self.tree.select_component(topology[-1].key)
        elif not any(p.kind == "component" for p in picks):
            self.tree.select_component(None)

    # -- file commands -----------------------------------------------------------------------------------

    def open_path(self, path: str | Path) -> None:
        self.controller.open(path)
        self._fit_next = True
        self.refresh()

    def new_document(self) -> None:
        from shincad.gui import windows

        windows.new_document_flow(self._settings, self)

    def make_drawing(self) -> None:
        """檔案 → 從組合件建立工程圖 (an unsaved assembly is saved first: the drawing refers to the file)."""
        from shincad.gui import windows

        if self.controller.path is None or self.controller.is_dirty:
            if not self.save():
                return
        if self.controller.path is not None:
            windows.new_drawing_from_model(self._settings, str(self.controller.path), self)

    def open_any(self) -> bool:
        from shincad.gui import windows

        path = _pick_assembly_open(self)
        return bool(path) and windows.open_any_path(self._settings, path, self) is not None

    def confirm_discard(self) -> bool:
        if not self.controller.is_dirty:
            return True
        answer = file_ui._ask_save(self, self.controller.display_name)
        if answer == file_ui.SAVE:
            return self.save()
        return answer == file_ui.DISCARD

    def save(self) -> bool:
        if self.controller.path is None:
            return self.save_as()
        return self._write(None)

    def save_as(self) -> bool:
        current = self.controller.path
        suggested = str(current) if current else f"{self.controller.display_name}{FILE_EXTENSION}"
        path = _pick_assembly_save(self, suggested)
        return bool(path) and self._write(path)

    def _write(self, path: str | None) -> bool:
        try:
            saved = self.controller.save(path)
        except (FileFormatError, ValueError) as exc:
            file_ui._show_error(self, "儲存失敗", str(exc))
            return False
        self.statusBar().showMessage(f"已儲存 {saved}", 5000)
        return True

    # -- assembly commands --------------------------------------------------------------------------------

    def insert_component(self) -> bool:
        """插入零組件: pick a part file; then click in the view to drop it (the first one is fixed at the origin)."""
        path = _pick_part_path(self)
        if not path:
            return False
        return self._begin_insert(path)

    def insert_electrical_part(self, key: str) -> bool:
        """插入 → 電氣零件: one of the built-in connectors / clips / terminal blocks."""
        try:
            path = str(ensure_builtin_parts()[key])
        except Exception as exc:  # noqa: BLE001  (a read-only profile folder must not crash the window)
            self.statusBar().showMessage(f"無法建立內建電氣零件：{exc}", 8000)
            return False
        return self._begin_insert(path)

    def _begin_insert(self, path: str) -> bool:
        if not self.controller.assembly.components:
            return self.controller.execute("component_insert", {"path": path}).ok
        return self.interaction.begin_insert(path)

    def _click_override(self, x: float, y_top: float) -> bool:
        return self._explode_click(x, y_top) or self.interaction.click(x, y_top) or self._routing_click(x, y_top)

    def finish_placement(self, position: list[float] | None) -> bool:
        """Drop the pending part at ``position`` (None: the default spot beside the others)."""
        return self.interaction.finish_placement(position)

    def cancel_placement(self) -> None:
        self.interaction.cancel_placement()

    def keyPressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self.interaction.key_press(event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    def begin_mate(self) -> None:
        """結合: open the PropertyManager on the current selection."""
        if self._busy_forms():
            return
        self._tree_to_flyout()
        self.left_stack.setCurrentWidget(self.mate_panel)
        self.picker.drag_enabled = False
        self.picker.additive = True  # the second entity needs no Ctrl; a stray click on empty space keeps the box
        self.picker.keep_on_empty_click = True
        self.confirmation_corner.set_open(True)
        self.mate_panel.open_new()
        self._refresh_state()

    def edit_mate(self, mate_id: str) -> None:
        if self.mate_panel.mode != "idle":
            return
        self._tree_to_flyout()
        self.left_stack.setCurrentWidget(self.mate_panel)
        self.picker.drag_enabled = False
        self.confirmation_corner.set_open(True)
        self.mate_panel.open_edit(mate_id)
        self._refresh_state()

    def _mate_finished(self, accepted: bool) -> None:
        self._tree_from_flyout()
        self.picker.drag_enabled = True
        self.picker.additive = False
        self.picker.keep_on_empty_click = False
        self.confirmation_corner.set_open(False)
        if accepted:
            self.selection.clear()
        self.refresh()

    # -- assembly features, component patterns, smart fasteners, curves (Wave AF) ----------------------------------

    def begin_af(self, mode: str) -> None:
        """組合件除料／孔 or a component pattern: the PropertyManager reads what is selected, then ✓."""
        if self._busy_forms() or self.controller.locked or not self.controller.assembly.components:
            return
        self._open_af_panel()
        self.af_panel.open_new(mode)
        self.statusBar().showMessage(MODE_TITLES[mode] + "：" + self.af_panel.prompt.text(), 8000)
        self._refresh_state()

    def edit_af_feature(self, feature_id: str) -> None:
        if self._busy_forms() or self.controller.locked:
            return
        self._open_af_panel()
        self.af_panel.open_edit_feature(feature_id)
        self._refresh_state()

    def edit_af_pattern(self, pattern_id: str) -> None:
        if self._busy_forms() or self.controller.locked:
            return
        self._open_af_panel()
        self.af_panel.open_edit_pattern(pattern_id)
        self._refresh_state()

    def _open_af_panel(self) -> None:
        self._tree_to_flyout()
        self.left_stack.setCurrentWidget(self.af_panel)
        self.picker.drag_enabled = False
        self.picker.additive = True
        self.picker.keep_on_empty_click = True
        self.confirmation_corner.set_open(True)

    def _af_finished(self, accepted: bool) -> None:
        self._tree_from_flyout()
        self.picker.drag_enabled = True
        self.picker.additive = False
        self.picker.keep_on_empty_click = False
        self.confirmation_corner.set_open(False)
        self.af_overlay.set_tool(None)
        self.selection.clear()
        self.refresh()

    def toward_viewer(self) -> list[float] | None:
        """The direction from the model towards the camera (what 智慧扣件 and a drop on a hole use to pick the head side)."""
        camera = self.viewport.scene.renderer.GetActiveCamera()
        vector = np.array(camera.GetPosition(), dtype=float) - np.array(camera.GetFocalPoint(), dtype=float)
        norm = float(np.linalg.norm(vector))
        return None if norm < 1e-9 else [float(v) for v in vector / norm]

    def begin_smart_fasteners(self) -> None:
        """智慧扣件: the options live on the 設計庫 page; open it, and fill the selected hole when there is one."""
        self.task_pane.expand("設計庫")
        hole, _stop = self.library_panel.fastener_picks()
        if hole is None:
            self.statusBar().showMessage("智慧扣件：先在圖形區選一個孔（圓柱面），設定好選項後按「智慧扣件」", 8000)
            return
        self.library_panel.smart_fasteners()

    def curve_from_selected_edges(self) -> bool:
        """由邊建立曲線: the selected edges become one 3D curve of the assembly (a path for 路徑結合)."""
        edges = []
        for pick in self.selection.items():
            if pick.kind == "edge" and pick.key:
                component_id, index = nested.locate(self.controller.assembly, pick.key, "edge", pick.index)
                edges.append({"component": component_id, "index": index})
        if not edges:
            self.statusBar().showMessage("請先在圖形區選取要串成曲線的邊", 6000)
            return False
        result = self.controller.execute("assembly_curve_from_edges", {"edges": edges}, report=True)
        if result.ok:
            self.selection.clear()
            self.statusBar().showMessage(f"已建立曲線「{result.data['name']}」，可在結合的路徑選它", 6000)
        return result.ok

    def drop_standard_part(self, params: dict, x: float, y_top: float) -> bool:
        """A standard part dropped on the view at pixel (x, y_top) (from the 設計庫): onto a hole it is inserted and mated."""
        pick = self.picker.pick_at(x, y_top)
        if pick is None or pick.kind != "face" or not pick.key:
            self.statusBar().showMessage("請把標準件拖到孔的圓柱面上", 6000)
            return False
        return self.drop_standard_part_on(params, pick)

    def drop_standard_part_on(self, params: dict, pick: Pick) -> bool:
        from shincad.kernel.topology import list_faces

        assembly = self.controller.assembly
        component_id, index = nested.locate(assembly, pick.key, "face", pick.index)
        try:
            record = nested.component_record(assembly, component_id)
            faces = list_faces(library.load(record.part_path, record.config)[0])
            cylinder = faces[index].surface_type == "cylinder"
        except (KeyError, IndexError, TypeError):
            cylinder = False
        if not cylinder:
            self.statusBar().showMessage("請把標準件拖到孔的圓柱面上", 6000)
            return False
        return self.library_panel.drop_on_hole(params, {"component": component_id, "index": index}, self.toward_viewer())

    def eventFilter(self, watched, event) -> bool:  # type: ignore[no-untyped-def]
        """Standard parts dragged from the 設計庫 onto the view."""
        from PySide6.QtCore import QEvent

        if watched is self.viewport and event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            data = event.mimeData()
            if data.hasFormat(STDPART_MIME):
                if event.type() == QEvent.Type.Drop:
                    import json

                    try:
                        params = json.loads(bytes(data.data(STDPART_MIME)).decode("utf-8"))
                    except ValueError:
                        params = {}
                    point = event.position()
                    if params and not self._busy_forms():
                        self.drop_standard_part(params, float(point.x()), float(point.y()))
                event.acceptProposedAction()
                return True
            files = self._dropped_part_files(data)
            if files:  # part / subassembly files dragged in from a file manager
                if event.type() == QEvent.Type.Drop and not self._busy_forms() and not self.controller.locked:
                    point = event.position()
                    self.drop_part_files(files, float(point.x()), float(point.y()))
                event.acceptProposedAction()
                return True
        return super().eventFilter(watched, event)

    @staticmethod
    def _dropped_part_files(data) -> list[str]:  # type: ignore[no-untyped-def]
        if not data.hasUrls():
            return []
        files = [u.toLocalFile() for u in data.urls() if u.isLocalFile()]
        return [f for f in files if f.lower().endswith((".shcad", ASSEMBLY_SUFFIX))]

    def drop_part_files(self, files: list[str], x: float, y_top: float) -> bool:
        """Part files dropped on the view at pixel (x, y_top): the first goes under the cursor, the rest beside the others
        (the very first component of an empty assembly goes to the origin and is fixed)."""
        ratio = self.viewport.input_widget.devicePixelRatioF()
        position = None if not self.controller.assembly.components else self.interaction.placement.position_at(x * ratio, y_top * ratio)
        ok = True
        for i, path in enumerate(files):
            params: dict = {"path": path}
            if i == 0 and position is not None:
                params["position"] = position
            ok = self.controller.execute("component_insert", params).ok and ok
        return ok

    # -- electrical routing -------------------------------------------------------------------------------

    def begin_route(self, mode: str = "orthogonal") -> None:
        """開始佈線: pick the connection / routing points in order, then the confirmation corner."""
        if self._busy_forms() or self.controller.locked:
            return
        self._open_route_panel()
        self.route_panel.begin_new(mode if isinstance(mode, str) else "orthogonal")
        self.statusBar().showMessage("依序點選連接點（藍）與佈線點（綠），在路徑旁點一下可加入經過點", 8000)
        self._refresh_state()

    def begin_auto_route(self) -> None:
        """自動佈線: the same form, orthogonal with filleted corners, 避開零組件 on."""
        self.begin_route("orthogonal")

    def edit_route(self, route_id: str) -> None:
        if self.route_panel.mode != "idle" or self.mate_panel.mode != "idle" or self.controller.locked:
            return
        self._open_route_panel()
        if not self.route_panel.begin_edit(route_id):
            self._route_finished(False)
            return
        self.routing_display.set_highlight(route_id)
        self._refresh_state()
        self.refresh()

    def _open_route_panel(self) -> None:
        self.left_stack.setCurrentWidget(self.route_panel)
        self.picker.drag_enabled = False
        self.confirmation_corner.set_open(True)

    def _route_finished(self, accepted: bool) -> None:
        self.left_stack.setCurrentWidget(self.tree)
        self.picker.drag_enabled = True
        self.confirmation_corner.set_open(False)
        self.routing_display.set_highlight(None)
        self.refresh()

    def _corner_confirm(self) -> None:
        if self.route_panel.mode != "idle":
            self.route_panel.accept()
        elif self.explode_panel.mode != "idle":
            self.explode_panel.accept()
        elif self.af_panel.mode != "idle":
            self.af_panel.accept()
        else:
            self.mate_panel.accept()

    def _corner_cancel(self) -> None:
        if self.route_panel.mode != "idle":
            self.route_panel.cancel()
        elif self.explode_panel.mode != "idle":
            self.explode_panel.cancel()
        elif self.af_panel.mode != "idle":
            self.af_panel.cancel()
        else:
            self.mate_panel.cancel()

    # -- mouse: the explode triad and route via points ----------------------------------------------------

    def _handle_begin(self, x: float, y_top: float) -> bool:
        if self.explode_panel.mode == "open" and self.explode_triad.visible:
            axis = self.explode_triad.pick_axis(x, y_top)
            if axis is not None:
                t = self.explode_triad.parameter_at(x, y_top, axis)
                if t is not None:
                    current = self.explode_panel.distance_spin.value()
                    same = self.explode_triad.active == axis
                    self._triad_drag = {"axis": axis, "press": t, "start": current if same else 0.0}
                    return True
        return self._via_drag_begin(x, y_top)

    def _handle_move(self, x: float, y_top: float) -> None:
        drag = self._triad_drag
        if drag is None:
            self._via_drag_move(x, y_top)
            return
        t = self.explode_triad.parameter_at(x, y_top, drag["axis"])
        if t is None:
            return
        along_arrow = drag["start"] + (t - drag["press"])
        flipped = drag["axis"] in ("x", "y", "z") and self.explode_panel.reverse_check.isChecked() and self.explode_triad.active == drag["axis"]
        self.explode_panel.drag_axis(drag["axis"], -along_arrow if flipped else along_arrow)

    def _handle_end(self) -> None:
        if self._triad_drag is None:
            self._via_drag_end()
            return
        self._triad_drag = None
        self._refresh_picking()

    def _explode_click(self, x: float, y_top: float) -> bool:
        """A click on a triad arrow chooses its axis (no drag needed)."""
        if self.explode_panel.mode != "open" or not self.explode_triad.visible:
            return False
        axis = self.explode_triad.pick_axis(x, y_top)
        if axis in ("x", "y", "z"):
            self.explode_panel.drag_axis(axis, self.explode_panel.distance_spin.value())
        return axis is not None

    def _routing_click(self, x: float, y_top: float) -> bool:
        """A click while a route is being made picks its points; otherwise it selects the route under the cursor."""
        display = self.routing_display
        if self.route_panel.mode != "idle":
            marker = display.pick_marker(x, y_top)
            if marker is not None:
                self.route_panel.add_marker(marker)
                return True
            hit = display.pick_route(x, y_top)
            if hit is not None:
                self.route_panel.add_via([float(c) for c in hit[1]])
            return True  # no component picking while the form is open
        marker = display.pick_marker(x, y_top, kinds=("via",))
        route_id = marker.route if marker is not None else None
        if route_id is None:
            hit = display.pick_route(x, y_top)
            route_id = hit[0] if hit is not None else None
        if route_id is not None:
            self.tree.select_route(route_id)
            display.set_highlight(route_id)
            self.refresh()
            return True
        if display.highlight is not None:
            display.set_highlight(None)
            self.refresh()
        return False

    def _via_drag_begin(self, x: float, y_top: float) -> bool:
        marker = self.routing_display.pick_marker(x, y_top, kinds=("via",))
        if marker is None or marker.route is None or self.controller.locked:
            return False
        view = View(self.viewport.scene.renderer)
        self._via_drag = {
            "marker": marker, "origin": np.array(marker.position), "normal": view.direction.copy(), "target": None,
        }
        return True

    def _via_drag_move(self, x: float, y_top: float) -> None:
        drag = self._via_drag
        if drag is None:
            return
        view = View(self.viewport.scene.renderer)
        ray_origin, ray_dir = view.ray(x, view.height - 1 - y_top)
        denominator = float(ray_dir @ drag["normal"])
        if abs(denominator) < 1e-9:
            return
        # the via stays in the plane through it that faces the camera, so a drag never changes its depth
        target = ray_origin + ray_dir * float((drag["origin"] - ray_origin) @ drag["normal"] / denominator)
        drag["target"] = target
        marker = drag["marker"]
        self.routing_display.set_via_position(marker, target)
        self.routing_display.request_preview(vias={(marker.route, marker.index): target})

    def _via_drag_end(self) -> None:
        drag, self._via_drag = self._via_drag, None
        if drag is None or drag["target"] is None:
            return
        marker = drag["marker"]
        result = self.controller.execute(
            "route_move_via",
            {"route_id": marker.route, "index": marker.index, "position": [round(float(c), 3) for c in drag["target"]]},
            report=True,
        )
        if self.route_panel.mode == "edit":
            self.route_panel.reload()
        if not result.ok:
            self.refresh()

    def wire_dialog_for(self) -> WireDialog:
        if self.wire_dialog is None:
            self.wire_dialog = WireDialog(self.controller, self)
        self.wire_dialog.refresh()
        return self.wire_dialog

    def edit_wires(self) -> None:
        """電線指派: the wire list dialog (non-modal, so the view can still be turned)."""
        dialog = self.wire_dialog_for()
        dialog.show()
        dialog.raise_()

    def edit_wire_library(self) -> None:
        dialog = WireLibraryDialog(self)
        dialog.exec()
        dialog.deleteLater()
        if self.wire_dialog is not None:
            self.wire_dialog.refresh()

    def _preview(self, poses: object) -> None:
        """Show the solved result of the mate being made (None: back to the real positions); the parts glide there."""
        self.interaction.preview(poses)

    def _reference_changed(self, info: object) -> None:
        """The angle mate's reference direction as a small arrow in the view (None: hidden)."""
        if info is None:
            if self.reference_arrow.visible:
                self.reference_arrow.hide()
            return
        origin, direction = info  # type: ignore[misc]
        bounds = self.viewport.scene.renderer.ComputeVisiblePropBounds()
        size = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4]) if bounds[0] <= bounds[1] else 100.0
        self.reference_arrow.show(origin, max(size * 0.18, 5.0), {"ref": direction}, "ref")

    def set_flexible(self, component_id: str, flexible: bool) -> None:
        """彈性子組合件 on / off for one subassembly component."""
        self.controller.execute("component_flexible", {"component_id": component_id, "flexible": flexible})

    def show_mass_properties(self) -> None:
        """質量屬性: the dialog with mass, centre of mass and inertia of the whole assembly."""
        if self.mass_dialog is None:
            self.mass_dialog = MassPropertiesDialog(self)
            from shincad.gui.mass_display import MassAnnotator

            self.mass_dialog.annotator = MassAnnotator(self.viewport)  # Wave BE: centre of mass and principal axes in the view
        self.mass_dialog.units = units_of_controller(self.controller)
        name = self.controller.path.stem if self.controller.path else "組合件"
        self.mass_dialog.show_for(lambda: self.controller.assembly, name)
        from shincad.gui.view_annotations import place_right

        place_right(self.mass_dialog, self.viewport)

    def use_move_tool(self) -> None:
        self.picker.drag_tool = "move"
        self.move_action.setChecked(True)
        self.rotate_action.setChecked(False)

    def use_rotate_tool(self) -> None:
        self.picker.drag_tool = "rotate"
        self.rotate_action.setChecked(True)
        self.move_action.setChecked(False)

    def delete_selected(self) -> None:
        key = self.tree.chosen()
        if key is None:
            return
        kind, value = key
        if kind == KIND_COMPONENT:
            self.tree.act_delete_component(value)
        elif kind == KIND_MATE:
            self.tree.act_delete_mate(value)
        elif kind == KIND_ROUTE:
            self.controller.execute("route_delete", {"route_id": value})
        elif kind == KIND_WIRE:
            self.controller.execute("wire_delete", {"wire_id": value})
        elif kind == KIND_AFEATURE:
            self.controller.execute("assembly_feature_delete", {"feature_id": value})
        elif kind == KIND_PATTERN:
            self.controller.execute("component_pattern_delete", {"pattern_id": value})
        elif kind == KIND_CURVE:
            self.controller.execute("assembly_curve_delete", {"curve_id": value})

    def rebuild(self) -> None:
        """重新計算: reload part files and solve again."""
        result = self.controller.execute("assembly_rebuild", {})
        if result.ok:
            self.statusBar().showMessage("已重新計算", 3000)

    def open_part(self, component_id: str) -> None:
        """開啟零件: the component's part in its own window."""
        from shincad.gui import windows

        component = self.controller.assembly.component(component_id)
        if component.part_path.lower().endswith(ASSEMBLY_SUFFIX):
            windows.open_any_path(self._settings, component.part_path, self)
            return
        windows.open_part_window(self._settings, component.part_path, self)

    # -- evaluation and motion ------------------------------------------------------------------------------

    def check_interference(self) -> list:
        """干涉檢查: the overlapping pairs are listed in a panel and drawn in the view (red volumes with volume tags)."""
        assembly = self.controller.assembly
        found = check_interference(assembly)
        self.last_interferences = found
        if self.interference_panel is None:
            from shincad.gui.assembly.interference_panel import InterferencePanel

            self.interference_panel = InterferencePanel(self)
        self.interference_panel.show_result(found)
        self.statusBar().showMessage(f"發現 {len(found)} 組干涉" if found else "沒有發現干涉", 8000 if found else 5000)
        return found

    def toggle_collision(self) -> None:
        """碰撞偵測 on / off for the drag tools."""
        self._collision_options_changed()
        self.statusBar().showMessage(
            {"off": "已關閉碰撞偵測", "stop": "碰撞偵測：拖曳時碰到其他零組件就停住",
             "highlight": "碰撞偵測：拖曳時把碰撞的區域標成紅色"}[self.collision_mode], 5000,
        )

    def _collision_options_changed(self) -> None:
        if not self.collision_action.isChecked():
            self.collision_mode = "off"
        else:
            self.collision_mode = "stop" if self.collision_stop_action.isChecked() else "highlight"
        self.picker.collision_mode = self.collision_mode

    def _drag_collision(self, drag) -> None:  # type: ignore[no-untyped-def]
        """Mark where the dragged component collides (red regions) and say so; ``None``: the drag ended."""
        hits = [] if drag is None else drag.hits
        if not hits:
            if self.display.overlap_count:
                self.display.clear_overlaps()
                self.viewport.render()
            return
        names = {c.id: c.name for c in self.controller.assembly.components}
        moving = names.get(drag.component_id, "?")
        others = "、".join(f"「{names.get(h.other, '?')}」" for h in hits)
        state = "已停止於碰撞" if drag.blocked else "碰撞"
        self.statusBar().showMessage(f"{state}：「{moving}」與 {others} 干涉")
        self.display.show_overlaps([h.shape for h in hits if h.shape is not None])

    def toggle_bom(self) -> None:
        """材料明細表 panel on / off."""
        visible = self.bom_action.isChecked()
        self.bom_panel.setVisible(visible)
        if visible:
            self.bom_panel.refresh()

    def add_motor(self) -> bool:
        return self._add_motor("rotary")

    def _add_motor(self, kind: str) -> bool:
        """旋轉馬達 / 線性馬達: the selected cylindrical face, circular edge (or, for linear, straight edge) gives the axis."""
        for pick in self.selection.items():
            if pick.kind in ("face", "edge"):
                params = {"component_id": pick.key, "axis": {"kind": pick.kind, "index": pick.index}}
                if kind == "linear":
                    params.update(kind="linear", speed=20.0, start=0.0, end=100.0)
                result = self.controller.execute("motor_add", params)
                if result.ok:
                    self.motion_action.setChecked(True)
                    self.toggle_motion()
                    self.motion_panel.select_driver("motor", result.data["motor_id"])
                return result.ok
        what = "圓柱面或直線邊" if kind == "linear" else "圓柱面或圓形邊"
        self.interaction.arm(  # click the motor first, then the entity: it waits for the pick
            f"請在圖形區點選馬達要{'沿著' if kind == 'linear' else '繞'}的{what}",
            lambda: any(p.kind in ("face", "edge") for p in self.selection.items()), lambda: self._add_motor(kind),
        )
        return False

    def add_linear_motor(self) -> bool:
        return self._add_motor("linear")

    def export_animation(self) -> None:
        """匯出動畫: PNG sequence / GIF of one run of the 動作研究 panel."""
        from shincad.gui.assembly.motion_export import MotionExportDialog

        dialog = MotionExportDialog(self.motion_panel, self)
        dialog.exec()

    def toggle_motion(self) -> None:
        visible = self.motion_action.isChecked()
        self.motion_panel.setVisible(visible)
        if not visible:
            self.motion_panel.stop()

    def _motion_running(self, running: bool) -> None:
        for widget in (self.insert_action, self.mate_action):
            widget.setEnabled(not running)
        self.picker.drag_enabled = not running

    # -- window events ------------------------------------------------------------------------------------

    def event(self, event) -> bool:  # type: ignore[no-untyped-def]
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.WindowActivate and self._stale_check_enabled:
            self.reload_changed_parts()
        return super().event(event)

    def reload_changed_parts(self) -> bool:
        """When a part file changed on disk since it was loaded, reload it and solve again."""
        if self._busy_forms() or self.motion_panel.playing:
            return False
        if not any(library.is_stale(c.part_path) for c in self.controller.assembly.components):
            return False
        self.rebuild()
        self.statusBar().showMessage("零件檔已變更，組合件已更新", 6000)
        return True

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.chat_panel.shutdown()  # an AI request must end before the document is closed or saved
        self.motion_panel.stop()
        self.stop_animation()
        if self.wire_dialog is not None:
            self.wire_dialog.close()
        if not self.confirm_discard():
            event.ignore()
            return
        self.productivity.on_close()
        self.viewport.finalize()
        super().closeEvent(event)
