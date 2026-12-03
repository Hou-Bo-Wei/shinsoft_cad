"""Sketch editing mode of the main window.

``SketchEditor`` owns one editing session at a time: it turns the camera normal
to the sketch plane, routes mouse and keyboard input to the active tool, keeps
the display up to date and, on 確認, stores the result with one document command.
"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
)

from shincad.core import doc_props
from shincad.core.units import format_length
from shincad.core.params import ParameterError
from shincad.core.builtin_commands import default_feature_name
from shincad.core.features import get_feature_type
from shincad.gui import units_ui
from shincad.gui.actions import make_action
from shincad.gui.command_manager import CommandGroup, CommandStack
from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.inline_edit import InlineValueBox
from shincad.gui.icons import icon
from shincad.gui.sketch.geometry2d import nice_grid_spacing, pick
from shincad.gui.sketch.picking import PlaneProjector
from shincad.gui.sketch.render import SketchRenderer
from shincad.gui.sketch.panel import FORM_TITLES, SketchPanel
from shincad.gui.sketch.tools import LineTool, Pointer, SelectTool, Tool, edit_dimension, make_tool
from shincad.gui.sketch.tools_edit import ConvertContext, ConvertItem
from shincad.gui.sketch.relations import relation_label_for
from shincad.gui.sketch.workspace import SketchWorkspace, relation_label
from shincad.kernel import projection
from shincad.kernel import references as refs
from shincad.sketch import external, ops
from shincad.sketch.errors import SketchError
from shincad.sketch.features import effective_sketch_data, external_env_for_part
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline, Text
from shincad.sketch.plane import SketchPlane

#: Pixels within which the pointer snaps to / hits an entity.
PICK_TOLERANCE_PX = 8.0
#: Visible height of the view when the sketch is empty (mm); the view is 100 mm tall.
DEFAULT_VIEW_HALF_HEIGHT = 50.0
#: Share of the view the sketch fills when it is fitted.
FIT_FILL = 0.7
CAMERA_DISTANCE = 500.0

PLANE_LABELS = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}
#: Sketch tools: name -> (Chinese name, one-line description).
TOOL_INFO = {
    "select": ("選取", "選取、拖曳點與線，雙擊尺寸可修改數值；按住滑鼠拖出方框可框選（由左向右＝完全包含，由右向左＝碰到即選）"),
    "line": ("直線", "連續畫線；按住 Shift 把角度吸附到 15° 的倍數，雙擊或 Esc 結束"),
    "centerline": ("中心線", "連續畫建構用的中心線（可當鏡射軸或旋轉軸），雙擊或 Esc 結束"),
    "rectangle": ("矩形", "以兩個對角點畫矩形"),
    "center_rectangle": ("中心矩形", "由中心點與一個角點畫矩形"),
    "rect_3pt": ("3 點矩形", "先點一邊的兩個角，再決定高度，畫出任意角度的矩形"),
    "parallelogram": ("平行四邊形", "點選三個角，第四個角自動產生"),
    "circle": ("圓", "點選圓心，再點圓周上的一點"),
    "circle_3pt": ("周邊圓", "點選圓周上的三個點"),
    "arc": ("圓弧", "依序點選圓心、起點、終點方向"),
    "arc_3pt": ("三點圓弧", "依序點選圓弧的起點、終點與圓弧上的一點"),
    "arc_tangent": ("切線弧", "點選直線或圓弧的端點，再點終點，畫出與它相切的圓弧"),
    "slot": ("直槽口", "點選槽口兩端的圓心，再移動滑鼠決定寬度"),
    "polygon": ("多邊形", "點選中心，再決定大小與方向；邊數與圓的種類在左側「工具」設定"),
    "point": ("點", "在要放置點的位置點一下"),
    "text": ("文字", "點選文字的起點，再在左側欄位輸入內容、字型與大小；可沿曲線排列，也能直接伸長或除料成浮凸／雕刻"),
    "ellipse": ("橢圓", "依序點選中心、長軸端點、短軸端點；長短軸以建構線保留，可標註半徑與角度"),
    "ellipse_partial": ("部分橢圓", "依序點選中心、長軸端點、短軸端點，再點圓弧的起點與終點（逆時針）"),
    "spline": ("雲形線", "依序點選曲線經過的點，雙擊或 Esc 完成；再點第一個點可封閉；在點上按右鍵可加切線控制"),
    "trim": ("修剪圖元", "點選或拖曳劃過要刪除的線段，修剪到最近的交點；另有「邊角」方式"),
    "extend": ("延伸", "把直線或圓弧的一端延伸到下一個碰到的圖元"),
    "offset": ("偏移圖元", "把選取的圖元（可整條鏈）偏移指定距離，並做出平行與距離限制"),
    "mirror_sketch": ("鏡射圖元", "先選圖元，再選一條直線或中心線作為鏡射軸，鏡射的點以對稱限制連結"),
    "fillet_sketch": ("草圖圓角", "在兩條直線相接的角上倒圓角（相切弧，附半徑尺寸）"),
    "chamfer_sketch": ("草圖倒角", "在兩條直線相接的角上倒斜角（距離－距離或角度－距離）"),
    "pattern_linear_sketch": ("直線草圖複製排列", "把選取的圖元沿一個方向（可兩個方向）複製排列"),
    "pattern_circular_sketch": ("環狀草圖複製排列", "把選取的圖元繞中心（預設原點）環狀複製排列"),
    "move_entities": ("移動圖元", "移動選取的圖元；點基準點與目標點，或輸入位移"),
    "copy_entities": ("複製圖元", "複製選取的圖元；點基準點與目標點，或輸入位移"),
    "rotate_entities": ("旋轉圖元", "繞指定中心旋轉選取的圖元"),
    "scale_entities": ("縮放圖元", "以指定基準點縮放選取的圖元"),
    "convert_entities": ("轉換圖元", "把模型的邊線（或 3D 選取的面、其他草圖）投影成這張草圖的固定圖元"),
    "slot_center": ("中心點直槽口", "點選槽口的中心點與一端的圓心（另一端對稱），再移動滑鼠決定寬度"),
    "slot_arc3": ("3 點圓弧槽口", "點選中心弧的起點、終點與經過的一點，再移動滑鼠決定寬度"),
    "slot_arc_center": ("中心點圓弧槽口", "點選圓心、中心弧的起點與終點方向，再移動滑鼠決定寬度"),
    "split_entity": ("分割圖元", "在直線、圓弧或雲形線上點一下，把它從那裡切成兩段（共用新點）"),
    "equation_curve": ("方程式曲線", "輸入 y = f(x) 或參數式 x(t)、y(t) 與範圍，產生曲線（可用全域參數；選取後可更新式子）"),
    "intersection_curve": ("交叉曲線", "把草圖平面與模型相交的線轉成草圖圖元，會隨模型更新"),
    "sketch_picture": ("草圖圖片", "把 PNG／JPG 圖片放在草圖平面上當描圖底圖；可調位置、大小、旋轉與透明度，圖片存在檔案裡"),
    "make_block": ("製作區塊", "把選取的圖元做成區塊；之後可用「插入區塊」放更多實例"),
    "insert_block": ("插入區塊", "點選位置放置區塊的實例，可設定旋轉與縮放；編輯區塊後所有實例一起更新"),
    "edit_block": ("編輯區塊", "打開區塊的內容修改，完成後所有實例一起更新"),
    "explode_block": ("分解區塊", "把區塊實例分解成一般圖元"),
    "dimension": ("智慧型尺寸", "點選圖元後移動滑鼠預覽，再點一下放置並輸入數值；在草圖外選了草圖或平面也可直接開始標註"),
}
#: Layout of the command manager's 草圖 tab after the 草圖 button: tool names (a tuple = one drop-down
#: group, ``STACK`` first = small stacked buttons), None = separator. SolidWorks' order; 選取 is reached with
#: Esc or the right-click menu. Related tools share drop-downs so the whole tab, names included, fits 1280 px.
STACK = "*stack*"
TOOL_LAYOUT = (
    ("dimension",),
    ("line", "centerline"), ("rectangle", "center_rectangle", "rect_3pt", "parallelogram"),
    ("slot", "slot_center", "slot_arc3", "slot_arc_center"),
    ("circle", "circle_3pt", "arc", "arc_3pt", "arc_tangent"), ("ellipse", "ellipse_partial", "polygon"),
    ("spline", "equation_curve"), ("fillet_sketch", "chamfer_sketch"),
    (STACK, "point", "text"), None,
    ("trim", "extend", "split_entity"), ("convert_entities", "intersection_curve", "offset", "mirror_sketch"),
    ("move_entities", "copy_entities", "rotate_entities", "scale_entities", "pattern_linear_sketch", "pattern_circular_sketch"),
    ("make_block", "insert_block", "edit_block", "explode_block", "sketch_picture"), None,
)
#: Key of the smart dimension (打 D in a sketch).
DIMENSION_SHORTCUT = "D"
TOOL_ICON_TEXT = {name: info[0] for name, info in TOOL_INFO.items()}


def ask_plane(parent) -> str | None:  # type: ignore[no-untyped-def]
    """Small dialog listing the three datum planes."""
    names = list(PLANE_LABELS)
    choice, ok = QInputDialog.getItem(
        parent, "選擇草圖平面", "要在哪個基準面上畫草圖？", [PLANE_LABELS[n] for n in names], 0, False
    )
    if not ok:
        return None
    for name, label in PLANE_LABELS.items():
        if label == choice:
            return name
    return None


class SketchEditor(QObject):
    """Controller of the interactive sketch mode."""

    #: True when a sketch session starts, False when it ends (accepted or not).
    mode_changed = Signal(bool)

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.controller = window.controller  # type: ignore[attr-defined]
        self.viewport = window.viewport  # type: ignore[attr-defined]
        self.ws: SketchWorkspace | None = None
        self.tool: Tool | None = None
        self.feature_id: str | None = None
        #: Reference of the face or reference plane the sketch lives on (None: a datum plane).
        self.face_ref: dict | None = None
        self.renderer: SketchRenderer | None = None
        self.projector: PlaneProjector | None = None
        self.last_pos: tuple[float, float] | None = None
        # Replaceable hooks (tests substitute them for the modal dialogs).
        self.ask_plane = lambda: ask_plane(self.window)
        self.ask_value = self._ask_value_inline
        self.ask_reference = self._ask_reference_dialog
        self.confirm_discard = self._confirm_discard_dialog
        self._saved_camera: dict | None = None
        self._saved_planes_visible = True
        self._saved_reference_visible = True
        self._left_down = False
        self._ignore_release = False
        self._camera_key: tuple | None = None
        self._camera_observer: int | None = None
        self._refreshing = False
        self._panel_key: tuple | None = None
        #: Option values per tool, kept while the window lives (settings of the last use).
        self._option_memory: dict[str, dict[str, object]] = {}
        self.exec_menu = lambda menu, pos: menu.exec(pos)
        self._build_ui()
        self._set_ui_active(False)

    # -- UI ---------------------------------------------------------------------------------

    def _build_ui(self) -> None:
        window = self.window
        self.tool_actions: dict[str, QAction] = {}
        for name, (text, description) in TOOL_INFO.items():
            icon_name = "dimension" if name == "dimension" else name
            shortcuts = [DIMENSION_SHORTCUT] if name == "dimension" else None
            action = make_action(
                window, text, icon_name, description,
                lambda checked=False, n=name: self._tool_clicked(n), shortcuts, checkable=True,
            )
            if name == "dimension":
                # The shortcut only works inside a sketch (SolidWorks has none; it is ours); the tooltip names it always.
                action.setShortcuts([])
            self.tool_actions[name] = action
        self.construction_action = make_action(
            window, "建構線", "construction", "把選取的圖元切換成建構線（虛線，不參與輪廓）", self.toggle_construction
        )
        self.grid_action = make_action(
            window, "顯示格線", "grid", "顯示或隱藏草圖格線", self.toggle_grid, checkable=True
        )
        self.grid_snap_action = make_action(
            window, "格線鎖點", "grid", "游標自動吸附到格線交點", self.toggle_grid_snap, checkable=True
        )
        self.relations_action = make_action(
            window, "顯示/刪除限制條件", "show_relations",
            "顯示或隱藏圖面上的限制條件圖示（尺寸仍會顯示）；選取圖元後可在左側屬性管理員查看與刪除限制條件",
            self.toggle_relations, checkable=True,
        )
        self.relations_action.setChecked(True)
        self.add_constraint_action = make_action(
            window, "加入限制條件", "add_constraint", "選取圖元後，在左側屬性管理員的清單點選要加入的限制條件",
            self.focus_constraints,
        )
        self.delete_action = make_action(window, "刪除", "delete", "刪除選取的圖元、尺寸或限制條件", self.delete_selected, ["Delete"])
        self.undo_action = make_action(window, "復原", "undo", "復原草圖內的上一個動作", self.undo, ["Ctrl+Z"])
        self.redo_action = make_action(window, "重做", "redo", "重做草圖內被復原的動作", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.confirm_action = make_action(
            window, "確認", "sketch_exit", "結束草圖並儲存", self.confirm, ["Ctrl+Return", "Ctrl+Enter"]
        )
        self.cancel_action = make_action(window, "取消", "cancel", "放棄這次草圖的變更", self.cancel_clicked)
        self.escape_action = make_action(window, "取消工具", "cancel", "取消目前的操作", self.on_escape, ["Esc"])
        # What the command manager's 草圖 tab shows after the 草圖 button, in order
        # (None: separator, CommandGroup: drop-down).
        self.command_items: list[QAction | CommandGroup | None] = []
        for entry in TOOL_LAYOUT:
            if entry is None:
                self.command_items.append(None)
            elif len(entry) == 1:
                self.command_items.append(self.tool_actions[entry[0]])
            elif entry[0] == STACK:
                self.command_items.append(CommandStack(*(self.tool_actions[n] for n in entry[1:])))
            else:
                self.command_items.append(CommandGroup(*(self.tool_actions[n] for n in entry)))
        self.command_items += [
            CommandGroup(self.grid_action, self.grid_snap_action, self.relations_action, self.add_constraint_action),
        ]
        window.addAction(self.escape_action)
        for action in (self.delete_action, self.undo_action, self.redo_action, self.confirm_action):
            window.addAction(action)
        window.addAction(self.tool_actions["dimension"])

        self.panel = SketchPanel()
        self.panel.constraint_chosen.connect(self._add_constraint)
        self.panel.property_entered.connect(self._on_property_entered)
        self.panel.spline_edited.connect(self._on_spline_edited)
        self.panel.text_edited.connect(self._on_text_edited)
        self.panel.instance_edited.connect(self._on_instance_edited)
        self.panel.instance_action.connect(self._on_instance_action)
        self.panel.spline_closed_toggled.connect(self._on_spline_closed)
        self.panel.sketch_provider = lambda: self.ws.sketch if self.ws is not None else None
        self.panel.set_evaluator(self._evaluate_number)
        self.panel.option_changed.connect(self._on_tool_option)
        self.panel.action_invoked.connect(self._on_tool_action)
        self.panel.confirm_requested.connect(self.confirm)
        self.panel.cancel_requested.connect(self.cancel_clicked)

        status = window.statusBar()
        self.coord_label = QLabel("")
        self.dof_label = QLabel("")
        status.addPermanentWidget(self.coord_label)
        status.addPermanentWidget(self.dof_label)

    def _set_ui_active(self, active: bool) -> None:
        self.panel.setVisible(active)
        self.coord_label.setVisible(active)
        self.dof_label.setVisible(active)
        dimension = self.tool_actions["dimension"]
        for action in (
            self.escape_action, self.delete_action, self.undo_action, self.redo_action,
            self.confirm_action, self.cancel_action, self.construction_action, *self.tool_actions.values(),
            self.grid_action, self.grid_snap_action, self.relations_action, self.add_constraint_action,
        ):
            action.setEnabled(active)
        # 智慧型尺寸 also works outside a sketch: it opens the selected sketch or plane first.
        dimension.setEnabled(True)
        dimension.setShortcuts([QKeySequence(DIMENSION_SHORTCUT)] if active else [])
        if not active:
            for action in self.tool_actions.values():
                action.setChecked(False)

    # -- state -------------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return self.ws is not None

    @property
    def plane_name(self) -> str | None:
        if self.ws is None:
            return None
        return self.ws.sketch.plane.to_dict().get("name")

    # -- entering and leaving ----------------------------------------------------------------

    def insert_sketch(self, ask: bool = True) -> bool:
        """插入 → 草圖: on the selected planar face, reference plane or datum plane (3D view or tree).

        With nothing usable selected and ``ask`` the plane is chosen by clicking (the plane-choosing
        state of :class:`PlanePicker`, no dialog); without ``ask`` nothing happens.
        """
        if self.active:
            return False
        if self.controller.part is None:
            self._message("文件中沒有零件，無法建立草圖")
            return False
        selection = self.window.selection  # type: ignore[attr-defined]
        face = selection.first("face")
        if face is not None:
            if self.begin_on_pick(face):
                return True
            return self._choose_plane(ask, keep_message=True)  # a curved face: the message says so, then pick again
        ref_plane = selection.first("ref_plane")
        if ref_plane is not None:
            return self.begin_on_pick(ref_plane)
        datum = selection.first("datum_plane")
        plane = datum.key if datum is not None else self.window.feature_tree.selected_plane()  # type: ignore[attr-defined]
        if plane is not None:
            return self.begin_new(plane)
        return self._choose_plane(ask)

    def _choose_plane(self, ask: bool, keep_message: bool = False) -> bool:
        if not ask:
            return False
        picker = getattr(self.window, "plane_picker", None)
        if picker is not None:
            return picker.begin(quiet=keep_message)
        plane = self.ask_plane()  # a window without the plane-choosing state
        return plane is not None and self.begin_new(plane)

    def begin_on_pick(self, pick) -> bool:  # type: ignore[no-untyped-def]
        """Start a sketch on what a 3D pick or a tree item stands for: a planar face or a plane."""
        if pick.kind == "face":
            return self.begin_on_face(pick.index)
        if pick.kind == "datum_plane":
            return self.begin_new(pick.key)
        if pick.kind == "ref_plane":
            return self.begin_on_reference_plane(pick.key)
        self._message("請選擇基準面或模型的平面來建立草圖")
        return False

    def start_smart_dimension(self) -> bool:
        """智慧型尺寸 from anywhere: in a sketch it selects the tool; outside one it opens the selected
        sketch, or starts a sketch on the selected plane or face, with the tool already active."""
        if self.active:
            self.set_tool("dimension")
            return True
        window = self.window
        selection = window.selection  # type: ignore[attr-defined]
        tree = window.feature_tree  # type: ignore[attr-defined]
        opened = False
        selected = tree.selected_feature()
        sketch_pick = selection.first("sketch")
        if selected is not None and selected.type == "sketch":
            opened = self.begin_edit(selected.id)
        elif sketch_pick is not None:
            opened = self.begin_edit(sketch_pick.key)
        elif (
            selection.first("face", "ref_plane", "datum_plane") is not None
            or tree.selected_plane() is not None
            or (selected is not None and selected.type == "ref_plane")
        ):
            opened = self.insert_sketch(ask=False)
        if not opened:
            self.tool_actions["dimension"].setChecked(False)
            self._message("請選擇一個草圖或平面")
            return False
        self.set_tool("dimension")
        return True

    def _tool_clicked(self, name: str) -> None:
        if name == "dimension":
            self.start_smart_dimension()
        else:
            self.set_tool(name)

    def editing_name(self) -> str:
        """Name of the sketch being edited (a new one gets the name it will be stored under)."""
        part = self.controller.part
        if self.ws is None or part is None:
            return ""
        if self.feature_id is not None:
            try:
                return part.find(self.feature_id).name
            except KeyError:
                return ""
        return default_feature_name(part, get_feature_type("sketch").display_label({}))

    def begin_new(self, plane_name: str) -> bool:
        if self.active:
            return False
        if self.controller.part is None:
            self._message("文件中沒有零件，無法建立草圖")
            return False
        try:
            sketch = Sketch(SketchPlane.named(plane_name))
        except SketchError as exc:
            self._message(str(exc))
            return False
        self.face_ref = None
        return self._begin(sketch, None)

    def begin_on_face(self, face_index: int) -> bool:
        """Sketch on planar face ``face_index`` of the displayed shape (plane follows the face)."""
        part = self.controller.part
        if self.active or part is None or part.shape is None:
            return False
        try:
            frame = refs.face_plane_frame(part.shape, face_index)
            face_ref = {"kind": "face", "selector": refs.face_reference(part.shape, face_index)}
        except refs.StaleReferenceError as exc:
            self._message(f"{exc}，無法在其上建立草圖")
            return False
        return self._begin_on_frame(frame, face_ref)

    def begin_on_reference_plane(self, feature_id: str) -> bool:
        """Sketch on the reference plane feature ``feature_id``."""
        part = self.controller.part
        data = part.resolved.get(feature_id) if part is not None else None
        if self.active or data is None or data.get("kind") != "plane":
            self._message("這個基準面目前無法使用（建構失敗或已被抑制）")
            return False
        frame = refs.PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))  # type: ignore[arg-type]
        return self._begin_on_frame(frame, {"kind": "plane_feature", "feature": feature_id})

    def _begin_on_frame(self, frame: "refs.PlaneFrame", face_ref: dict) -> bool:
        try:
            sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir))
        except SketchError as exc:
            self._message(str(exc))
            return False
        self.face_ref = face_ref
        return self._begin(sketch, None)

    def begin_edit(self, feature_id: str) -> bool:
        part = self.controller.part
        if self.active or part is None:
            return False
        try:
            feature = part.find(feature_id)
        except KeyError:
            return False
        if feature.type != "sketch":
            return False
        try:
            data = effective_sketch_data(feature.params, part.resolved.get(feature_id))
            sketch = Sketch.from_dict(data)
        except Exception as exc:  # noqa: BLE001  (corrupt stored data must not crash the UI)
            self._message(f"無法開啟草圖：{exc}")
            return False
        self.face_ref = feature.params.get("face_ref")
        return self._begin(sketch, feature_id)

    def _begin(self, sketch: Sketch, feature_id: str | None) -> bool:
        scene = self.viewport.scene
        self.feature_id = feature_id
        self._panel_key = None
        self.ws = SketchWorkspace(sketch)
        self.ws.external_items = self._external_items_provider(feature_id)
        self.ws.model_shape = self._model_shape_provider(feature_id)
        self.ws.model_faces = self._selected_face_specs
        self.ws.ask_image = self.ask_image
        self.ws.show_relations = self.relations_action.isChecked()
        self._apply_document_properties()
        self.ws.grid_visible = self.grid_action.isChecked()
        self.ws.grid_snap = self.grid_snap_action.isChecked()
        plane = sketch.plane
        self.projector = PlaneProjector(scene.renderer, plane)
        self.renderer = SketchRenderer(scene.renderer, plane)
        self.viewport.finish_view_animation()
        self._saved_camera = self._read_camera()
        self._saved_planes_visible = self.viewport.is_datum_visible("planes")
        self._saved_reference_visible = self.viewport.is_datum_visible("reference")
        self.viewport.set_datum_visible("planes", False)
        self.viewport.set_datum_visible("reference", False)
        scene.set_dimmed(True)
        self.window.viewport_sync.set_hidden_sketch(feature_id)  # type: ignore[attr-defined]
        self._enter_plane_view(sketch)
        self.tool = None
        self.set_tool("select")
        self._left_down = False
        self._ignore_release = False
        self.viewport.input_widget.installEventFilter(self)
        self.viewport.input_widget.setMouseTracking(True)
        self._camera_key = None
        self._camera_observer = scene.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_modified)
        self._set_ui_active(True)
        self.mode_changed.emit(True)
        self.window.statusBar().showMessage(  # type: ignore[attr-defined]
            f"草圖：{'模型面／基準面' if self.face_ref else PLANE_LABELS.get(self.plane_name or '', '自訂平面')}",
            5000,
        )
        self.refresh()
        return True

    def _end(self, frame_sketch: Sketch | None = None) -> None:
        """Leave the mode; ``frame_sketch`` is framed in 3D when there is no solid to frame."""
        scene = self.viewport.scene
        self.viewport.input_widget.removeEventFilter(self)
        if self._camera_observer is not None:
            scene.renderer.GetActiveCamera().RemoveObserver(self._camera_observer)
            self._camera_observer = None
        if self.renderer is not None:
            self.renderer.remove()
        self.renderer = None
        self.projector = None
        self.ws = None
        self.tool = None
        self.feature_id = None
        self.face_ref = None
        self._left_down = False
        scene.set_dimmed(False)
        self.viewport.set_datum_visible("planes", self._saved_planes_visible)
        self.viewport.set_datum_visible("reference", self._saved_reference_visible)
        self._restore_camera()
        if frame_sketch is not None and scene.model_bounds() is None:
            self._frame_sketch_in_3d(frame_sketch)
        self.window.viewport_sync.set_hidden_sketch(None)  # type: ignore[attr-defined]
        self._set_ui_active(False)
        self.coord_label.setText("")
        self.dof_label.setText("")
        self.mode_changed.emit(False)
        self.viewport.render()

    # -- camera --------------------------------------------------------------------------------

    def _read_camera(self) -> dict:
        camera = self.viewport.scene.renderer.GetActiveCamera()
        return {
            "position": camera.GetPosition(),
            "focal": camera.GetFocalPoint(),
            "up": camera.GetViewUp(),
            "parallel": bool(camera.GetParallelProjection()),
            "scale": camera.GetParallelScale(),
            "manipulated": self.viewport.camera_held,
        }

    def _restore_camera(self) -> None:
        saved = self._saved_camera
        if saved is None:
            return
        self._saved_camera = None

        def apply() -> None:
            camera = self.viewport.scene.renderer.GetActiveCamera()
            camera.SetPosition(*saved["position"])
            camera.SetFocalPoint(*saved["focal"])
            camera.SetViewUp(*saved["up"])
            camera.SetParallelProjection(saved["parallel"])
            camera.SetParallelScale(saved["scale"])
            self.viewport.camera_held = saved["manipulated"]
            self.viewport.scene.refresh_clipping_range()

        self.viewport.change_view(apply)  # animated, like SolidWorks leaving the sketch view

    def _frame_sketch_in_3d(self, sketch: Sketch) -> None:
        box = sketch.bounding_box()
        if box is None:
            return
        xmin, ymin, xmax, ymax = box
        corners = [sketch.plane.to_3d(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
        bounds = (
            min(c[0] for c in corners), max(c[0] for c in corners),
            min(c[1] for c in corners), max(c[1] for c in corners),
            min(c[2] for c in corners), max(c[2] for c in corners),
        )
        self.viewport.frame_bounds(bounds)

    def fit_view(self) -> None:
        """適合視窗 while sketching: fit the sketch in the plane view."""
        if self.ws is not None:
            self._enter_plane_view(self.ws.sketch)
            self.refresh()

    def _enter_plane_view(self, sketch: Sketch) -> None:
        """Camera normal to the plane, parallel projection, fitted to the sketch (animated)."""
        self.viewport.change_view(lambda: self._set_plane_view(sketch))

    def _set_plane_view(self, sketch: Sketch) -> None:
        plane = sketch.plane
        box = sketch.bounding_box()
        camera = self.viewport.scene.renderer.GetActiveCamera()
        window = self.viewport.scene.renderer.GetRenderWindow()
        width, height = window.GetSize() if window is not None else (0, 0)
        aspect = width / height if width > 0 and height > 0 else 4.0 / 3.0
        scale = DEFAULT_VIEW_HALF_HEIGHT
        center = (0.0, 0.0)
        if box is not None:
            xmin, ymin, xmax, ymax = box
            center = ((xmin + xmax) / 2.0, (ymin + ymax) / 2.0)
            needed = max((ymax - ymin) / 2.0, (xmax - xmin) / 2.0 / aspect) / FIT_FILL
            scale = max(needed, 5.0)
        focal = plane.to_3d(*center)
        normal = plane.normal
        camera.ParallelProjectionOn()
        camera.SetFocalPoint(*focal)
        camera.SetPosition(*(focal[i] + normal[i] * CAMERA_DISTANCE for i in range(3)))
        camera.SetViewUp(*plane.y_dir)
        camera.SetParallelScale(scale)
        self.viewport.camera_held = True
        self.viewport.scene.refresh_clipping_range()

    # -- tools ---------------------------------------------------------------------------------

    def set_tool(self, name: str) -> None:
        if self.ws is None:
            return
        if self.tool is not None:
            # Leaving the select tool must keep the selection: the next tool may act on it.
            kept = list(self.ws.selection) if isinstance(self.tool, SelectTool) else None
            self.tool.cancel()
            if kept:
                self.ws.selection = kept
        self.ws.hover = None
        context = self._convert_context() if name == "convert_entities" else None
        self.tool = make_tool(
            name, self.ws, lambda spec, existing: self.ask_value(spec, existing), lambda: self.ask_reference(), context
        )
        for key, value in self._option_memory.get(name, {}).items():
            try:
                self.tool.set_option(key, value)
            except (KeyError, ValueError):
                pass
        self.tool.begin()
        for tool_name, action in self.tool_actions.items():
            action.setChecked(tool_name == name)
        self.panel.set_tool(self.tool)
        if getattr(self.tool, "finished", False):
            self._after_tool_event()
            return
        self.refresh()

    def _on_tool_option(self, key: str, value: object) -> None:
        tool = self.tool
        if tool is None:
            return
        try:
            tool.set_option(key, value)
        except (KeyError, ValueError):
            return
        self._option_memory.setdefault(tool.name, {})[key] = tool.options[key]
        self.refresh()

    def _on_tool_action(self, key: str) -> None:
        if self.tool is None:
            return
        self.tool.invoke(key)
        for option_key, value in self.tool.options.items():  # a tool may have changed its own settings
            self.panel.set_option_value(option_key, value)
        self._after_tool_event()

    def set_tool_option(self, key: str, value: object) -> None:
        """Change a setting of the active tool (what the panel does when a field is edited)."""
        if self.tool is None:
            return
        self._on_tool_option(key, value)
        self.panel.set_option_value(key, self.tool.options.get(key))

    @property
    def tool_name(self) -> str | None:
        return self.tool.name if self.tool is not None else None

    def on_escape(self) -> None:
        if self.ws is None or self.tool is None:
            return
        if self.tool.cancel():
            self.refresh()
        elif self.tool.name != "select":
            self.set_tool("select")
        else:
            self.cancel()

    # -- mouse -----------------------------------------------------------------------------------

    def eventFilter(self, obj, event):  # type: ignore[no-untyped-def]
        if self.ws is None or self.tool is None or obj is not self.viewport.input_widget:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            pointer = self._pointer(event)
            if pointer is not None:
                self.last_pos = pointer.pos
                if self._left_down:
                    self.tool.drag(pointer)
                else:
                    self.tool.move(pointer)
                self.refresh()
            return False
        if hasattr(event, "button") and event.button() == Qt.MouseButton.RightButton:
            if kind == QEvent.Type.MouseButtonRelease:
                self._right_click(event)
            return kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick)
        if not hasattr(event, "button") or event.button() != Qt.MouseButton.LeftButton:
            return False
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            pointer = self._pointer(event)
            if pointer is None:
                return True
            if pointer.ctrl and self.tool.ctrl_selects and not getattr(self.tool, "busy", False):
                # Ctrl+click is multi-select, also while a drawing tool waits for its first click
                self.set_tool("select")
            as_click = kind != QEvent.Type.MouseButtonDblClick
            if not as_click:
                as_click = self.tool.double_click(pointer) is False
                if not as_click:
                    self._ignore_release = True
                    self._left_down = False
            if as_click:
                self._left_down = True
                self.tool.press(pointer)
            self._after_tool_event()
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            self._left_down = False
            if self._ignore_release:
                self._ignore_release = False
                return True
            pointer = self._pointer(event)
            if pointer is not None:
                self.tool.release(pointer)
                self._after_tool_event()
            return True
        return False

    def _pointer(self, event) -> Pointer | None:  # type: ignore[no-untyped-def]
        widget = self.viewport.input_widget
        if self.projector is None:
            return None
        ratio = widget.devicePixelRatioF()
        position = event.position()
        x = position.x() * ratio
        y = (widget.height() - position.y() - 1) * ratio
        plane_pos = self.projector.to_plane(x, y)
        if plane_pos is None:
            return None
        mm = self.projector.mm_per_pixel()
        modifiers = event.modifiers()
        return Pointer(
            plane_pos,
            PICK_TOLERANCE_PX * mm,
            mm,
            ctrl=bool(modifiers & Qt.KeyboardModifier.ControlModifier),
            shift=bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
        )

    def _after_tool_event(self) -> None:
        if self.tool is not None and self.tool.message:
            self._message(self.tool.message)
            self.tool.message = ""
        if self.tool is not None and getattr(self.tool, "finished", False):
            self.set_tool("select")  # the tool did its job (e.g. mirror with a preselected axis)
            return
        self.refresh()

    def display_position(self, u: float, v: float) -> tuple[float, float] | None:
        """Widget-pixel position (top-left origin) of a sketch point; for synthetic input."""
        if self.projector is None:
            return None
        x, y = self.projector.to_display(u, v)
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        return (x / ratio, widget.height() - 1 - y / ratio)

    # -- camera changes ----------------------------------------------------------------------------

    def _camera_modified(self, *_args) -> None:  # type: ignore[no-untyped-def]
        camera = self.viewport.scene.renderer.GetActiveCamera()
        key = (camera.GetParallelScale(), camera.GetPosition(), camera.GetFocalPoint())
        if key == self._camera_key or self._refreshing:
            return
        self._camera_key = key
        # Labels are offset by a pixel distance, so zooming needs a redraw.
        QTimer.singleShot(0, self._redraw_after_camera)

    def _redraw_after_camera(self) -> None:
        if self.ws is not None:
            self.refresh()

    # -- display -----------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Redraw the sketch and update the status widgets."""
        ws = self.ws
        if ws is None or self.renderer is None or self.projector is None or self._refreshing:
            return
        self._refreshing = True
        try:
            mm = self.projector.mm_per_pixel()
            ws.grid_spacing = nice_grid_spacing(mm)
            self.renderer.update(ws, self.tool, mm, self._view_box())
            if self.tool is not None:
                self.panel.refresh_tool(self.tool)
            self.dof_label.setText(ws.definition_text())
            self.dof_label.setToolTip(ws.status_text())
            self.dof_label.setStyleSheet("" if ws.solve_ok else "color: #c0392b;")
            self.panel.set_status(ws.status_text(), problem=not ws.solve_ok)
            if self.last_pos is not None:
                units = ws.units
                if units.is_default:
                    self.coord_label.setText(f"X {self.last_pos[0]:.2f}  Y {self.last_pos[1]:.2f} mm")
                else:
                    x, y = (format_length(v, units, trim=False) for v in self.last_pos)
                    self.coord_label.setText(f"X {x}  Y {y} {units.length}")
            entities = [i for i in ws.selection if i in ws.sketch.entities]
            # Computing the applicable constraints probes the engine; redo it only when
            # the selection or the set of entities/constraints changed.
            key = (tuple(entities), tuple(ws.sketch.entities), tuple(c.id for c in ws.sketch.constraints))
            if key != self._panel_key:
                self._panel_key = key
                self.panel.set_constraints(ws.applicable_constraints(entities), len(entities))
            self._refresh_properties(entities)
            self._refresh_title(entities)
            self.undo_action.setEnabled(ws.can_undo)
            self.redo_action.setEnabled(ws.can_redo)
            self.viewport.render()
        finally:
            self._refreshing = False

    def _message(self, text: str) -> None:
        self.window.statusBar().showMessage(text, 6000)  # type: ignore[attr-defined]

    def _view_box(self) -> tuple[float, float, float, float] | None:
        """The part of the sketch plane that is visible: (xmin, ymin, xmax, ymax) in mm."""
        if self.projector is None:
            return None
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        w, h = widget.width() * ratio, widget.height() * ratio
        corners = [self.projector.to_plane(x, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]
        if any(c is None for c in corners):
            return None
        xs = [c[0] for c in corners]  # type: ignore[index]
        ys = [c[1] for c in corners]  # type: ignore[index]
        return (min(xs), min(ys), max(xs), max(ys))

    # -- grid, relations, context menu ------------------------------------------------------------

    def toggle_grid(self) -> None:
        if self.ws is not None:
            self.ws.grid_visible = self.grid_action.isChecked()
            self.refresh()

    def toggle_grid_snap(self) -> None:
        if self.ws is not None:
            self.ws.grid_snap = self.grid_snap_action.isChecked()

    def toggle_relations(self) -> None:
        if self.ws is not None:
            self.ws.show_relations = self.relations_action.isChecked()
            self.refresh()

    def build_context_menu(self) -> QMenu | None:
        """The right-click menu of the sketch mode (None outside a session)."""
        ws = self.ws
        if ws is None:
            return None
        menu = QMenu(self.window)
        if self.tool_name != "select":
            menu.addAction(self.tool_actions["select"])
        for name in ("line", "rectangle", "circle", "arc", "dimension", "trim", "offset"):
            menu.addAction(self.tool_actions[name])
        more = menu.addMenu("所有草圖工具")
        for action in self.tool_actions.values():
            more.addAction(action)
        entities = ws.selected_entities()
        if entities:
            menu.addSeparator()
            constraints = menu.addMenu("加入限制條件")
            found = ws.applicable_constraints(entities)
            for name, refs in found:
                constraints.addAction(
                    icon(name), relation_label_for(ws.sketch, name, refs), lambda n=name, r=refs: self._add_constraint(n, r)
                )
            constraints.setEnabled(bool(found))
            menu.addAction(self.construction_action)
            self._add_spline_and_link_items(menu, entities)
            menu.addAction(self.delete_action)
        elif ws.selection:
            menu.addSeparator()
            menu.addAction(self.delete_action)
        menu.addSeparator()
        menu.addAction(self.relations_action)
        menu.addAction(self.grid_action)
        menu.addAction(self.grid_snap_action)
        menu.addSeparator()
        menu.addAction(self.confirm_action)
        menu.addAction(self.cancel_action)
        return menu

    def _spline_points_in(self, ids: list[str]) -> list[tuple[str, int]]:
        """(spline id, index) of the through-points among the selection (a spline stands for all its points)."""
        sketch = self.ws.sketch if self.ws is not None else None
        if sketch is None:
            return []
        found: list[tuple[str, int]] = []
        for spline in sketch.splines:
            for index, point_id in enumerate(spline.points):
                if (spline.id in ids or point_id in ids) and (spline.id, index) not in found:
                    found.append((spline.id, index))
        return found

    def _add_spline_and_link_items(self, menu: QMenu, entities: list[str]) -> None:
        """Right-click items of splines (切線控制) and of linked converted entities (中斷連結)."""
        ws = self.ws
        assert ws is not None
        through = self._spline_points_in(entities)
        if through:
            without = [(s, i) for s, i in through if not ws.sketch.get(s).handle_of(i)]  # type: ignore[union-attr]
            with_handle = [(s, i) for s, i in through if ws.sketch.get(s).handle_of(i)]  # type: ignore[union-attr]
            if without:
                menu.addAction("加入切線控制點", lambda: self._spline_handles(without, True))
            if with_handle:
                menu.addAction("移除切線控制點", lambda: self._spline_handles(with_handle, False))
        linked = ws.converted_in(entities)
        if linked:
            menu.addAction(icon("on_edge"), "中斷連結", self.break_links)

    def _spline_handles(self, targets: list[tuple[str, int]], add: bool) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            for spline_id, index in targets:
                if add:
                    ws.add_tangent_handle(spline_id, index)
                else:
                    ws.remove_tangent_handle(spline_id, index)
        except SketchError as exc:
            self._message(str(exc))
        self.refresh()

    def break_links(self) -> None:
        """中斷連結: the selected converted entities become ordinary ones (all of them when nothing linked is selected)."""
        ws = self.ws
        if ws is None:
            return
        selected = ws.selected_entities()
        ids = [i for i in ws.converted_in(selected)]
        owners = [c for c in ws.sketch.converted if c in ids or any(p in ids for p in ws.sketch.point_ids_of(c))]
        try:
            freed = ws.break_links(owners or None)
            self._message(f"已中斷 {len(freed)} 個轉換圖元的連結，它們現在是一般圖元")
        except SketchError as exc:
            self._message(str(exc))
        self.refresh()

    def _right_click(self, event) -> None:  # type: ignore[no-untyped-def]
        """Right click: the item under the pointer is selected, then the menu opens."""
        ws = self.ws
        if ws is None:
            return
        pointer = self._pointer(event)
        if pointer is not None and self.tool_name == "select":
            hit = pick(ws.sketch, pointer.pos, pointer.tol)
            if hit is not None and hit not in ws.selection:
                ws.selection = [hit]
                self.refresh()
        menu = self.build_context_menu()
        if menu is not None:
            self.exec_menu(menu, event.globalPosition().toPoint())
            menu.deleteLater()

    # -- convert entities: what the model offers -----------------------------------------------------

    def _convert_context(self) -> ConvertContext:
        """Model edges and other sketches projected onto this sketch's plane, built on demand."""
        cache: dict[str, list[ConvertItem]] = {}

        def items() -> list[ConvertItem]:
            if "items" in cache or self.ws is None:
                return cache.get("items", [])
            plane = self.ws.sketch.plane
            found: list[ConvertItem] = []
            shape = self.controller.display_shape
            for edge in projection.project_shape_edges(shape, plane):
                curves, sources = edge.curves, ()
                if shape is not None:
                    pairs = external.convert_sources_for_edge(shape, plane, edge.index, edge.curves)
                    curves, sources = tuple(c for c, _s in pairs), tuple(s for _c, s in pairs)
                found.append(ConvertItem(f"e{edge.index}", f"邊線 {edge.index}", curves, edge.polyline, sources))
            part = self.controller.part
            if part is not None:
                for feature in part.features:
                    if feature.type != "sketch" or feature.id == self.feature_id:
                        continue
                    try:
                        data = effective_sketch_data(feature.params, part.resolved.get(feature.id))
                        other = Sketch.from_dict(data)
                    except Exception:  # noqa: BLE001  (a broken sketch is just not offered)
                        continue
                    for k, (entity_id, curve) in enumerate(ops.project_sketch_items(other, plane)):
                        source = (
                            {"type": "sketch_entity", "feature": feature.id, "entity": entity_id} if entity_id else None
                        )
                        found.append(
                            ConvertItem(
                                f"s:{feature.id}:{k}", f"{feature.name} 的圖元", (curve,), projection.polyline_of([curve]), (source,)
                            )
                        )
            cache["items"] = found
            return found

        def selected() -> list[str]:
            keys: list[str] = []
            known = items()
            for pick_ in self.window.selection.items():  # type: ignore[attr-defined]
                if pick_.kind == "edge":
                    keys.append(f"e{pick_.index}")
                elif pick_.kind == "face":
                    keys.extend(f"e{e.index}" for e in self._edges_of_face(pick_.index))
                elif pick_.kind == "sketch":
                    keys.extend(i.key for i in known if i.key.startswith(f"s:{pick_.key}:"))
            return [k for k in dict.fromkeys(keys) if any(i.key == k for i in known)]

        def face_edges() -> list[str]:
            shape = self.controller.display_shape
            face_ref = self.face_ref
            if shape is None or not face_ref or face_ref.get("kind") != "face":
                return []
            try:
                index = refs.resolve_face_reference(shape, face_ref["selector"])
            except refs.StaleReferenceError:
                return []
            return [f"e{e.index}" for e in self._edges_of_face(index)]

        return ConvertContext(items=items, selected_keys=selected, face_keys=face_edges)

    def _selected_face_specs(self) -> list[dict]:
        """Face selectors of the faces selected in the 3D view (for an 交叉曲線 limited to faces)."""
        shape = self.controller.display_shape
        if shape is None:
            return []
        specs: list[dict] = []
        for pick_ in self.window.selection.items():  # type: ignore[attr-defined]
            if pick_.kind != "face":
                continue
            try:
                specs.append(refs.face_reference(shape, pick_.index))
            except refs.StaleReferenceError:
                continue
        return specs

    def _model_shape_provider(self, feature_id: str | None):  # type: ignore[no-untyped-def]
        """The solid built before this sketch (what an 交叉曲線 cuts), looked up when asked."""

        def shape():  # type: ignore[no-untyped-def]
            part = self.controller.part
            if part is None:
                return None
            try:
                env, _listing = external_env_for_part(part, feature_id)
            except Exception:  # noqa: BLE001  (the model must not stop the sketch from working)
                return None
            return env.shape

        return shape

    def ask_image(self) -> tuple[bytes, str] | None:
        """Let the user pick a PNG or JPEG file for 草圖圖片; (bytes, file name) or None."""
        path, _filter = QFileDialog.getOpenFileName(
            self.window, "選擇圖片", "", "圖片 (*.png *.jpg *.jpeg);;所有檔案 (*)"
        )
        if not path:
            return None
        try:
            return Path(path).read_bytes(), Path(path).stem
        except OSError as exc:
            self._message(f"無法讀取圖片：{exc}")
            return None

    def _external_items_provider(self, feature_id: str | None):  # type: ignore[no-untyped-def]
        """What the dimension tool may pick besides the sketch itself: the model as it is before
        this sketch (edges, vertices, origin, planes, axes) and the earlier sketches; built once."""
        cache: list[list[external.ExternalItem]] = []

        def items() -> list[external.ExternalItem]:
            if cache or self.ws is None:
                return cache[0] if cache else []
            part = self.controller.part
            found: list[external.ExternalItem] = []
            if part is not None:
                try:
                    env, listing = external_env_for_part(part, feature_id)
                    found = external.collect_items(self.ws.sketch.plane, env, listing)
                except Exception:  # noqa: BLE001  (the model must not stop the sketch from working)
                    found = []
            cache.append(found)
            return found

        return items

    def _edges_of_face(self, face_index: int):  # type: ignore[no-untyped-def]
        plane = self.ws.sketch.plane if self.ws is not None else None
        if plane is None:
            return []
        return [e for e in projection.project_shape_edges(self.controller.display_shape, plane) if face_index in e.faces]

    # -- editing commands --------------------------------------------------------------------------

    def undo(self) -> None:
        if self.ws is not None and self.ws.undo():
            if self.tool is not None:
                self.tool.cancel()
            self.refresh()

    def redo(self) -> None:
        if self.ws is not None and self.ws.redo():
            if self.tool is not None:
                self.tool.cancel()
            self.refresh()

    def delete_selected(self) -> None:
        if self.ws is None:
            return
        try:
            self.ws.delete_selected()
        except SketchError as exc:
            self._message(str(exc))
        self.refresh()

    def toggle_construction(self) -> None:
        if self.ws is None:
            return
        ids = [i for i in self.ws.selection if i in self.ws.sketch.entities]
        if not ids:
            self._message("請先選取要切換建構線的圖元")
            return
        flag = not all(getattr(self.ws.sketch.get(i), "construction", False) for i in ids)
        self.ws.set_construction(flag)
        self.refresh()

    def _add_constraint(self, name: str, refs) -> None:  # type: ignore[no-untyped-def]
        if self.ws is None:
            return
        try:
            self.ws.add_constraint(name, tuple(refs))
        except SketchError as exc:
            self._message(str(exc))
        self.refresh()

    def edit_dimension(self, constraint_id: str) -> bool:
        if self.ws is None:
            return False
        changed = edit_dimension(self.ws, constraint_id, self.ask_value)
        if self.ws.message:
            self._message(self.ws.message)
        self.refresh()
        return changed

    # -- dialogs -----------------------------------------------------------------------------------

    def _units(self):  # type: ignore[no-untyped-def]
        """The units of the document being edited (文件屬性)."""
        return units_ui.units_of_controller(self.controller)

    def _apply_document_properties(self) -> None:
        """A sketch starts with the document's units and, when the document asks for it, the grid on."""
        assert self.ws is not None
        units = self._units()
        self.ws.units = units
        self.panel.set_units(units)
        grid = doc_props.get_properties(self.controller.document).grid
        if grid.visible and not self.grid_action.isChecked():
            self.grid_action.setChecked(True)
        if grid.snap and not self.grid_snap_action.isChecked():
            self.grid_snap_action.setChecked(True)
        self.ws.grid_spacing = grid.spacing

    def _evaluate_number(self, text: str) -> float:
        """Number or global-parameter expression; raises ``ValueError`` with a user-facing message."""
        text = text.strip()
        if not text:
            raise ValueError("請輸入數值")
        try:
            return float(text)
        except ValueError:
            pass
        part = self.controller.part
        if part is None:
            raise ValueError("文件中沒有零件")
        try:
            return float(part.params.evaluate(text))
        except (ParameterError, ArithmeticError, TypeError) as exc:
            raise ValueError(f"無法計算：{exc}") from exc

    def _dimension_anchor(self, spec: dimensioning.DimensionSpec) -> QPoint:
        """Global screen position just right of where the dimension is drawn."""
        widget = self.viewport.input_widget
        placement = spec.placement
        if placement is None and self.projector is not None:
            placement = dimensioning.default_placement(
                self.ws.sketch, spec.type, spec.refs, self.projector.mm_per_pixel(), spec.conditions  # type: ignore[union-attr]
            )
        position = self.display_position(*placement) if placement is not None else None
        if position is None:
            return widget.mapToGlobal(QPoint(widget.width() // 2, widget.height() // 2))
        return widget.mapToGlobal(QPoint(int(position[0]) + 18, int(position[1]) - 12))

    def _ask_value_inline(self, spec: dimensioning.DimensionSpec, existing: bool):  # type: ignore[no-untyped-def]
        """The small 「修改」 box at the dimension; value, ``(value, type)`` or None."""
        box = InlineValueBox(spec, existing, self._evaluate_number, self.window, units=self._units())
        answer = box.exec_at(self._dimension_anchor(spec))
        box.deleteLater()
        return answer

    def _ask_reference_dialog(self) -> bool:
        answer = QMessageBox.question(
            self.window, "過度定義", "此尺寸會使草圖過度定義，要改為從動尺寸嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        return answer == QMessageBox.StandardButton.Yes

    # -- property fields (PropertyManager) -----------------------------------------------------

    def _refresh_properties(self, entities: list[str]) -> None:
        """Fill the panel's property form for the line being drawn or the single selected entity."""
        ws = self.ws
        assert ws is not None
        tool = self.tool
        if isinstance(tool, LineTool) and tool.busy:
            live = tool.live()
            if live is not None:
                self.panel.set_spline(None, [])
                self.panel.set_text(None)
                self.panel.set_instance(None)
                self.panel.set_properties("drawing_line", "drawing", {"length": live[0], "angle": live[1]})
                return
        selected_constraints = [i for i in ws.selection if i not in ws.sketch.entities]
        inst = ws.instance_of(entities[0]) if len(entities) == 1 and not selected_constraints else None
        if inst is not None and ws.instances[inst]["anchor"] == entities[0]:
            # the anchor point of a block instance: its rotation and scale are editable
            self.panel.set_spline(None, [])
            self.panel.set_text(None)
            self.panel.set_properties(None, None, {})
            self.panel.set_instance(inst, ws.instance_values(inst))
            return
        self.panel.set_instance(None)
        if len(entities) != 1 or selected_constraints:
            self.panel.set_spline(None, [])
            self.panel.set_text(None)
            self.panel.set_properties(None, None, {})
            return
        entity = ws.sketch.get(entities[0])
        sketch = ws.sketch
        if isinstance(entity, Spline):
            self.panel.set_properties(None, None, {})
            self.panel.set_text(None)
            self.panel.set_spline(entity.id, ws.spline_rows(entity.id), entity.closed)
            return
        self.panel.set_spline(None, [])
        if isinstance(entity, Text):
            self.panel.set_properties(None, None, {})
            self.panel.set_text(entity.id, ws.text_values(entity.id))
            return
        self.panel.set_text(None)
        if isinstance(entity, Ellipse):
            try:
                self.panel.set_properties("ellipse", entity.id, ws.ellipse_values(entity.id))
            except SketchError:
                self.panel.set_properties(None, None, {})
            return
        if isinstance(entity, Line):
            a, b = sketch.get(entity.p1), sketch.get(entity.p2)
            values = {
                "length": math.hypot(b.x - a.x, b.y - a.y),
                "angle": math.degrees(math.atan2(b.y - a.y, b.x - a.x)) % 360.0,
            }
            self.panel.set_properties("line", entity.id, values)
        elif isinstance(entity, (Circle, Arc)):
            radius = ws.circle_or_arc_radius(entity.id) or 0.0
            self.panel.set_properties("circle" if isinstance(entity, Circle) else "arc", entity.id, {"radius": radius})
        elif isinstance(entity, Point):
            self.panel.set_properties("point", entity.id, {"x": entity.x, "y": entity.y})
        else:
            self.panel.set_properties(None, None, {})

    def _refresh_title(self, entities: list[str]) -> None:
        """PropertyManager title: the tool being used, else the selected entity, else 草圖."""
        tool = self.tool
        if tool is not None and tool.name != "select":
            self.panel.set_title(
                TOOL_INFO[tool.name][0] if tool.name in TOOL_INFO else tool.label, tool.name if tool.name in self.tool_actions else "sketch"
            )
        elif self.panel.form_mode in ("line", "circle", "arc", "point", "ellipse"):
            mode = self.panel.form_mode
            self.panel.set_title(
                FORM_TITLES[mode], {"line": "line", "circle": "circle", "arc": "arc", "point": "point", "ellipse": "ellipse"}[mode]
            )
        elif self.panel.spline_box.isVisible():
            self.panel.set_title("雲形線", "spline")
        elif self.panel.text_box.isVisible():
            self.panel.set_title("文字", "text")
        elif len(entities) >= 2:
            self.panel.set_title("加入限制條件", "add_constraint")
        else:
            self.panel.set_title("草圖", "sketch")

    def focus_constraints(self) -> None:
        """加入限制條件: bring the constraint list of the property manager into focus."""
        if self.ws is None:
            return
        self.panel.focus_constraints()
        if not [i for i in self.ws.selection if i in self.ws.sketch.entities]:
            self._message("請先選取要加入限制條件的圖元")

    def _on_property_entered(self, mode: str, values: dict, key: str) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            if mode == "drawing_line":
                tool = self.tool
                if isinstance(tool, LineTool) and tool.commit_polar(values["length"], values["angle"]):
                    self._after_tool_event()
                else:
                    self._message("請先在圖面上點選線的起點")
                return
            entities = [i for i in ws.selection if i in ws.sketch.entities]
            if len(entities) != 1:
                return
            target = entities[0]
            if mode == "line":
                if key == "length":
                    if ws.set_line_length(target, values["length"], lambda: self.ask_reference()) is None:
                        self._message("已取消：此尺寸會使草圖過度定義")
                else:
                    ws.set_line_angle(target, values["angle"])
                    if ws.message:
                        self._message(ws.message)
            elif mode in ("circle", "arc"):
                if ws.place_dimension("radius", (target,), values["radius"], None, lambda: self.ask_reference()) is None:
                    self._message("已取消：此尺寸會使草圖過度定義")
            elif mode == "point":
                ws.move_point(target, values["x"], values["y"])
            elif mode == "ellipse":
                ws.set_ellipse_value(target, key, values[key], lambda: self.ask_reference())
                if ws.message:
                    self._message(ws.message)
        except SketchError as exc:
            self._message(str(exc))
        self._panel_key = None
        self.refresh()

    def _on_instance_edited(self, inst_id: str, key: str, value: float) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            ws.set_instance(inst_id, **{key: value})
        except SketchError as exc:
            self._message(str(exc))
        self._panel_key = None
        self.refresh()

    def _on_instance_action(self, inst_id: str, key: str) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            if key == "edit":
                ws.begin_block_edit(ws.instances[inst_id]["block"])
            else:
                ws.explode_block(inst_id)
        except SketchError as exc:
            self._message(str(exc))
        self._panel_key = None
        self.refresh()

    def _on_text_edited(self, text_id: str, key: str, value: object) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            ws.set_text_value(text_id, key, value)
        except SketchError as exc:
            self._message(str(exc))
        self._panel_key = None
        self.refresh()

    def _on_spline_edited(self, spline_id: str, index: int, key: str, value: float) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            ws.set_spline_value(spline_id, index, key, value)
        except SketchError as exc:
            self._message(str(exc))
        self._panel_key = None
        self.refresh()

    def _on_spline_closed(self, spline_id: str, closed: bool) -> None:
        ws = self.ws
        if ws is None:
            return
        try:
            ws.set_spline_closed(spline_id, closed)
        except SketchError as exc:
            self._message(str(exc))
        self._panel_key = None
        self.refresh()

    def _confirm_discard_dialog(self) -> bool:
        answer = QMessageBox.question(
            self.window, "取消草圖", "草圖已修改，確定要放棄變更嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # -- leaving ------------------------------------------------------------------------------------

    def confirm(self) -> bool:
        """確認: store the sketch with one command and select it in the tree."""
        ws = self.ws
        part_id = self.controller.part_id
        if ws is None or part_id is None:
            return False
        self.panel.flush_text()
        if ws.block_editing:  # 確認 closes the block first; the sketch itself is confirmed next time
            try:
                ws.finish_block_edit()
            except SketchError as exc:
                self._message(str(exc))
                return False
            self._message("已更新區塊與所有實例")
            self.refresh()
            return True
        ws.prune_externals()
        data = ws.sketch.to_dict()
        if self.feature_id is None:
            if not ws.sketch.entities:
                self._end()
                self._message("草圖是空的，已取消")
                return True
            params: dict = {"sketch": data}
            if self.face_ref is not None:
                params["face_ref"] = self.face_ref
            result = self.controller.execute_checked(
                "feature_add", {"part_id": part_id, "type": "sketch", "params": params}
            )
        else:
            part = self.controller.part
            feature = part.find(self.feature_id)  # type: ignore[union-attr]
            stored = effective_sketch_data(feature.params, part.resolved.get(self.feature_id))  # type: ignore[union-attr]
            if stored == data:
                self._end()
                self._message("草圖沒有變更")
                return True
            result = self.controller.execute_checked(
                "feature_edit", {"part_id": part_id, "feature_id": self.feature_id, "params": {"sketch": data}}
            )
        if not result.ok:
            self._message(f"無法儲存草圖：{result.message}")
            return False
        feature_id = result.data.get("feature_id", self.feature_id)
        solve_note = "" if ws.solve_ok else "（注意：限制條件有衝突）"
        self._end(frame_sketch=ws.sketch)
        self.window.feature_tree.select_feature(feature_id)  # type: ignore[attr-defined]
        self._message(f"草圖已儲存{solve_note}")
        return True

    def cancel_clicked(self) -> None:
        self.cancel()

    def cancel(self, ask: bool = True) -> bool:
        """取消: discard the session (asks first when something changed)."""
        if self.ws is None:
            return False
        if self.ws.block_editing:  # leave the block, keep the sketch
            if ask and self.ws.modified and not self.confirm_discard():
                return False
            self.ws.cancel_block_edit()
            self._message("已放棄區塊的變更")
            self.refresh()
            return True
        if ask and self.ws.modified and not self.confirm_discard():
            return False
        self._end()
        self._message("已取消草圖")
        return True

    def request_close(self) -> bool:
        """Called when the window is closing; False keeps it open."""
        if self.ws is None:
            return True
        if self.ws.modified and not self.confirm_discard():
            return False
        self._end()
        return True

    def shutdown(self) -> None:
        """Drop the session without any prompt (window teardown)."""
        if self.ws is not None:
            self._end()


__all__ = ["SketchEditor", "ask_plane", "PLANE_LABELS"]
