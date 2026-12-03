"""Wave AL glue of the drawing window: actions, tools, menus, command-manager tabs and 編輯圖頁格式 mode.

``DrawingWindow`` creates one :class:`WaveAL` and calls it from its few extension points (menus, tabs, tool switching, state
refresh); everything else of the wave lives in ``al_tools`` / ``al_forms`` and the engine modules of ``shincad.drawing``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog

from shincad.drawing import sheet_format
from shincad.drawing.model import item_by_id
from shincad.gui.actions import make_action
from shincad.gui.drawing import al_forms, al_tools

if TYPE_CHECKING:
    from shincad.gui.drawing.window import DrawingWindow

__all__ = ["WaveAL", "pick_format_path"]


def pick_format_path(parent, save: bool, suggested: str = "") -> str:  # type: ignore[no-untyped-def]
    """Module level so tests can replace it: a ``.shdrt`` path to save to or load from ('' when cancelled)."""
    file_filter = f"圖頁格式 (*{sheet_format.FORMAT_EXTENSION})"
    if save:
        path, _ = QFileDialog.getSaveFileName(parent, "儲存圖頁格式", suggested or f"圖頁格式{sheet_format.FORMAT_EXTENSION}", file_filter)
    else:
        path, _ = QFileDialog.getOpenFileName(parent, "載入圖頁格式", "", file_filter)
    return path


class WaveAL:
    def __init__(self, win: "DrawingWindow") -> None:
        self.win = win
        self.editing_format = False
        self._layer_dialog: Any = None
        self._disabled: list[QAction] = []  # actions switched off while the sheet format is edited

        def action(text: str, icon_name: str, tip: str, slot, checkable: bool = False) -> QAction:  # type: ignore[no-untyped-def]
            return make_action(win, text, icon_name, tip, slot, None, checkable=checkable)

        tool = lambda key: (lambda: win.set_tool(key))  # noqa: E731
        self.sketch_actions = [
            action("草圖直線", "line", "在視圖或圖紙上畫直線（在視圖範圍內畫的圖元跟著視圖移動）", tool("sk_line")),
            action("草圖矩形", "rectangle", "在視圖或圖紙上畫矩形", tool("sk_rect")),
            action("草圖圓", "circle", "在視圖或圖紙上畫圓（圓心＋圓周上的點）", tool("sk_circle")),
            action("草圖圓弧", "arc", "畫圓弧（圓心、起點、終點，逆時針）", tool("sk_arc")),
            action("草圖文字", "text", "在視圖或圖紙上放文字", tool("sk_text")),
            action("填充範圍", "hatch_region", "畫封閉範圍並填上剖面線", tool("sk_hatch")),
        ]
        self.weld_action = action("熔接符號", "weld_symbol", "標註熔接符號（ISO 2553：填角、V 型、全周、現場焊、兩側）", tool("weld"))
        self.cutlist_action = action("除料清單表", "cutlist", "放置熔接件的除料清單表（項次、數量、說明、長度、角度）", tool("cutlist_table"))
        self.auto_balloon_action = action("自動零件號球", "auto_balloon", "為選取的視圖（或第一個視圖）補上所有零件的號球，排在視圖外圍一圈", self.auto_balloons)
        self.auto_stack_action = action("自動零件號球（堆疊）", "auto_balloon", "同上，靠得很近的零組件合併成堆疊號球", lambda: self.auto_balloons(stack=True))
        self.layers_action = action("圖層…", "layers", "管理圖層：名稱、顏色、線型、顯示與列印", self.layers_dialog)
        self.edit_format_action = action("編輯圖頁格式", "sheet_format", "編輯標題欄與圖紙上的線條、文字、標誌圖片（文字可連結 $PRP:\"材質\" 等屬性）", self.toggle_format_edit, checkable=True)
        self.format_line_action = action("格式：線", "line", "在圖頁格式加線", tool("fmt_line"))
        self.format_text_action = action("格式：文字", "text", "在圖頁格式加文字或連結屬性", tool("fmt_text"))
        self.format_logo_action = action("格式：標誌", "format_logo", "在圖頁格式放標誌圖片", tool("fmt_logo"))
        self.format_load_action = action("載入圖頁格式…", "format_load", "載入 .shdrt 圖頁格式檔套用到目前圖頁", self.load_format)
        self.format_save_action = action("儲存圖頁格式…", "format_save", "把目前圖頁的格式存成 .shdrt 範本檔", self.save_format)
        self.format_exit_action = action("離開編輯", "format_exit", "結束編輯圖頁格式，回到工程圖", self.stop_format_edit)
        self.tool_actions = {
            "sk_line": self.sketch_actions[0], "sk_rect": self.sketch_actions[1], "sk_circle": self.sketch_actions[2],
            "sk_arc": self.sketch_actions[3], "sk_text": self.sketch_actions[4], "sk_hatch": self.sketch_actions[5], "weld": self.weld_action,
            "cutlist_table": self.cutlist_action, "fmt_line": self.format_line_action, "fmt_text": self.format_text_action,
            "fmt_logo": self.format_logo_action,
        }
        self.annotation_actions = [self.weld_action, self.cutlist_action, self.auto_balloon_action]
        win.tools["select"] = al_tools.AlSelectTool(win)
        win.tool = win.tools["select"]
        for cls in al_tools.TOOLS:
            win.tools[cls.key] = cls(win)
        win.properties.al = self
        win.properties.current_sheet = lambda: win.sheet_id

    # -- menus, tabs ----------------------------------------------------------------------------------------------------------

    def extend_menus(self, insert_menu, sheet_menu) -> None:  # type: ignore[no-untyped-def]
        insert_menu.addSeparator()
        for act in (self.weld_action, self.cutlist_action, self.auto_balloon_action, self.auto_stack_action):
            insert_menu.addAction(act)
        sketch_menu = insert_menu.addMenu("工程圖草圖")
        for act in self.sketch_actions:
            sketch_menu.addAction(act)
        sheet_menu.addSeparator()
        for act in (self.edit_format_action, self.format_load_action, self.format_save_action, self.layers_action):
            sheet_menu.addAction(act)

    def add_tabs(self, manager) -> None:  # type: ignore[no-untyped-def]
        manager.add_tab("工程圖草圖", list(self.sketch_actions))
        manager.add_tab(
            "圖頁格式",
            [
                self.edit_format_action, None, self.format_line_action, self.format_text_action, self.format_logo_action, None,
                self.format_load_action, self.format_save_action, None, self.layers_action, None, self.format_exit_action,
            ],
        )

    # -- state --------------------------------------------------------------------------------------------------------------------------

    def sync_checked(self, key: str) -> None:
        for name, act in self.tool_actions.items():
            act.setCheckable(True)
            act.setChecked(name == key)

    def refresh_state(self) -> None:
        win = self.win
        source = win.controller.source
        has_views = bool(win.drawing["views"])
        part = source.part
        weldment = part is not None and any(getattr(f, "type", "") == "structural_member" for f in getattr(part, "features", []))
        editing = self.editing_format
        for act in self.sketch_actions:
            act.setEnabled(not editing)
        self.weld_action.setEnabled(has_views and not editing)
        self.cutlist_action.setEnabled(weldment and not editing)
        assembly = bool(source.components) and has_views
        self.auto_balloon_action.setEnabled(assembly and not editing)
        self.auto_stack_action.setEnabled(assembly and not editing)
        self.layers_action.setEnabled(True)
        for act in (self.format_line_action, self.format_text_action, self.format_logo_action, self.format_exit_action):
            act.setEnabled(editing)
        self.edit_format_action.setChecked(editing)
        if editing:  # only the format tools make sense while the views are hidden
            for act in win.command_manager.actions_in("工程圖") + win.command_manager.actions_in("註記") + win.command_manager.actions_in("輸出"):
                if act is not self.edit_format_action and act is not win.select_action and act not in self._disabled:
                    self._disabled.append(act)
                act.setEnabled(act is win.select_action)

    # -- format editing -----------------------------------------------------------------------------------------------------------------

    def toggle_format_edit(self) -> None:
        if self.editing_format:
            self.stop_format_edit()
        else:
            self.start_format_edit()

    def start_format_edit(self) -> None:
        win = self.win
        sheet = item_by_id(win.drawing, "sheets", win.sheet_id)
        if not sheet.get("format") and not win.run("sheet_format_apply", {"sheet_id": sheet["id"], "format": "CNS", "keep_size": True}).ok:
            self.edit_format_action.setChecked(False)
            return
        self.editing_format = True
        win.selected = set()
        win.set_tool("select")
        win.command_manager.set_current_tab("圖頁格式")
        win.refresh()
        win._refresh_state()
        win.status("編輯圖頁格式：選取、拖曳或按兩下文字修改標題欄；用格式工具加線、文字、標誌；完成後按「離開編輯」。")

    def stop_format_edit(self) -> None:
        win = self.win
        if not self.editing_format:
            return
        self.editing_format = False
        for act in self._disabled:
            act.setEnabled(True)
        self._disabled = []
        win.selected = set()
        win.set_tool("select")
        win.command_manager.set_current_tab("工程圖")
        win.refresh()
        win._refresh_state()
        win.status("已離開編輯圖頁格式")

    def load_format(self) -> None:
        path = pick_format_path(self.win, False)
        if path:
            result = self.win.run("sheet_format_apply", {"sheet_id": self.win.sheet_id, "format": path})
            if result.ok:
                self.win.status(f"已套用圖頁格式：{result.data['name'] or path}")

    def save_format(self) -> None:
        path = pick_format_path(self.win, True)
        if path:
            result = self.win.run("sheet_format_save", {"sheet_id": self.win.sheet_id, "path": path})
            if result.ok:
                self.win.status(f"已儲存圖頁格式 {result.data['path']}")

    def edit_text_of(self, owner: str) -> None:
        win = self.win
        kind, item_id = owner.split(":", 1)
        if kind == "ftext":
            sheet = item_by_id(win.drawing, "sheets", win.sheet_id)
            item = next((t for t in (sheet.get("format") or {}).get("texts", []) if t["id"] == item_id), None)
            if item is not None:
                text = win.ask_text("圖頁格式文字", '文字（連結屬性寫成 $PRP:"材質"）：', item["text"], False)
                if text and text.strip():
                    win.run("sheet_format_item_edit", {"sheet_id": sheet["id"], "item_id": item_id, "text": text})
        elif kind == "dsk":
            item = item_by_id(win.drawing, "sketch_items", item_id)
            if item["kind"] == "text":
                text = win.ask_text("草圖文字", "文字：", item["text"], False)
                if text and text.strip():
                    win.run("drawing_sketch_edit", {"item_id": item_id, "text": text})

    # -- other commands ---------------------------------------------------------------------------------------------------------------------

    def layers_dialog(self):  # type: ignore[no-untyped-def]
        dialog = al_forms.LayerDialog(self.win.controller, self.win)
        dialog.setModal(False)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.destroyed.connect(lambda *_: setattr(self, "_layer_dialog", None))
        self._layer_dialog = dialog
        dialog.show()
        return dialog

    def auto_balloons(self, stack: bool = False) -> None:
        win = self.win
        view = win.selected_view() or (win.drawing["views"][0] if win.drawing["views"] else None)
        if view is None:
            win.status("請先放一個視圖")
            return
        result = win.run("balloon_auto_add", {"view_id": view["id"], "layout": "around", "stack": stack})
        if result.ok:
            win.status(f"已加入 {len(result.data['balloon_ids'])} 個零件號球")
