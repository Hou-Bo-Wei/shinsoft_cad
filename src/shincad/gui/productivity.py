"""Wave AH glue: what the part, assembly and drawing windows share for 選項, 快速鍵, S 鍵快捷列, 滑鼠手勢 and 檔案.

One ``ProductivityHost`` per window. It owns the 選項 / 自訂 / 打包 actions and the 最近開啟 menu, applies the system options (背景、
高亮顏色、動畫、快速鍵) to its window, shows the S-key bar and the gesture wheel, saves the autosave copies, records recent files with
their thumbnails and offers 文件復原 after a crash. The windows only create it and call ``on_close``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QFileDialog, QLabel, QMenu, QMessageBox, QWidget

from shincad.core import doc_props
from shincad.core.autosave import recovery_store
from shincad.core.options import SystemOptions, app_options, default_dir
from shincad.core.recent import recent_files
from shincad.core.shortcuts import gesture_directions
from shincad.core.thumbnail import attach_thumbnail
from shincad.core.units import SYSTEMS, DocUnits
from shincad.gui import highlight
from shincad.gui.actions import make_action
from shincad.gui.customize_dialog import CustomizeDialog
from shincad.gui.file_panes import RecentFilesPane, RecoveryPane, thumbnail_icon
from shincad.gui.mouse_gesture import GestureController
from shincad.gui.options_dialog import OptionsDialog
from shincad.gui.s_toolbar import SToolbar
from shincad.gui.shortcuts import ActionRegistry
from shincad.gui.unit_spin import refresh_unit_widgets

_logger = logging.getLogger("shincad.gui")

__all__ = ["ProductivityHost", "ask_pack_target", "default_dir"]

#: The default (program) background, so that untouched options leave the viewport exactly as it was.
_DEFAULT = SystemOptions()


def run_dialog(dialog) -> bool:  # type: ignore[no-untyped-def]
    """Execute a modal dialog (module level so tests can answer it); True when accepted."""
    return bool(dialog.exec())


def ask_pack_target(parent: QWidget | None, suggested: str) -> tuple[str, bool] | None:
    """Where to pack to: ``(path, as_zip)`` or None (module level so tests can replace it)."""
    box = QMessageBox(parent)
    box.setWindowTitle("打包")
    box.setText("要把檔案打包到資料夾，還是壓縮成 ZIP？")
    folder = box.addButton("資料夾…", QMessageBox.ButtonRole.AcceptRole)
    archive = box.addButton("ZIP 檔…", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is folder:
        path = QFileDialog.getExistingDirectory(parent, "選擇（或建立）打包的目的資料夾", str(Path(suggested).parent))
        return (path, False) if path else None
    if box.clickedButton() is archive:
        path, _ = QFileDialog.getSaveFileName(parent, "打包成 ZIP", str(Path(suggested).with_suffix(".zip")), "ZIP 壓縮檔 (*.zip)")
        return (path, True) if path else None
    return None


def show_message(parent: QWidget | None, title: str, text: str) -> None:
    """Information box (module level so tests can replace it)."""
    QMessageBox.information(parent, title, text)


class _UnitsLabelFilter(QObject):
    """A click on the status bar's unit label opens the quick unit menu."""

    def __init__(self, label: QLabel, host: "ProductivityHost") -> None:
        super().__init__(label)
        self.host = host
        label.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[no-untyped-def]
        if event.type() == QEvent.Type.MouseButtonRelease:
            self.host.show_units_menu(obj.mapToGlobal(QPoint(0, 0)))
            return True
        return False


class ProductivityHost(QObject):
    """The options / shortcuts / files helper of one window (``kind``: ``part``, ``assembly`` or ``drawing``)."""

    #: The document's units changed (a command ran through the dialog or the unit menu).
    units_changed = Signal()

    def __init__(
        self,
        window: QWidget,
        controller: Any,
        kind: str,
        *,
        thumbnail: Callable[[], bytes | None] | None = None,
        file_menu: QMenu | None = None,
        tools_menu: QMenu | None = None,
        viewport: Any = None,
        gesture_widget: QWidget | None = None,
        task_pane: Any = None,
        save_first: Callable[[], bool] | None = None,
        open_path: Callable[[str], Any] | None = None,
        open_ai_settings: Callable[[], None] | None = None,
        sketch_active: Callable[[], bool] | None = None,
        offer_recovery: bool = True,
    ) -> None:
        super().__init__(window)
        self.window = window
        window.productivity = self  # type: ignore[attr-defined]  (the action registry finds this helper's actions through the window)
        self.controller = controller
        self.kind = kind
        self.thumbnail = thumbnail
        self.viewport = viewport
        self._save_first = save_first
        self._open_path = open_path
        self._open_ai_settings = open_ai_settings
        self._sketch_active = sketch_active or (lambda: False)
        self.store = app_options()
        self._closed = False
        self._recovery_id = recovery_store().new_id()
        self.last_autosave: Path | None = None
        #: Entries the 文件復原 pane offers (set by ``offer_recovery``).
        self.recovery_entries: list = []

        self._build_actions(file_menu, tools_menu)
        self.recent_pane = RecentFilesPane()
        self.recent_pane.open_requested.connect(self.open_recent)
        self.recent_pane.clear_button.clicked.connect(self.clear_recent)
        self.recovery_pane: RecoveryPane | None = None
        self.task_pane = task_pane
        if task_pane is not None:
            task_pane.add_tab("最近文件", self.recent_pane)
        self.s_toolbar = SToolbar(window)
        self.registry = ActionRegistry(window)  # rescanned whenever it is used
        self.gestures: GestureController | None = None
        if viewport is not None or gesture_widget is not None:
            self.gestures = GestureController(self._gesture_bindings, viewport=viewport, widget=gesture_widget)
        self.units_label = self._find_units_label()
        if self.units_label is not None:
            _UnitsLabelFilter(self.units_label, self)
            self.units_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave_now)
        controller.saved.connect(self._on_saved)
        controller.replaced.connect(self._on_replaced)
        self.store.add_listener(self._options_changed)
        window.destroyed.connect(lambda *_: self.store.remove_listener(self._options_changed))
        self.refresh_units_label()
        self.refresh_recent()
        self.apply_options(self.store.options, startup=True)
        if offer_recovery:
            QTimer.singleShot(0, self.offer_recovery)

    # -- actions and menus -------------------------------------------------------------------------

    def _build_actions(self, file_menu: QMenu | None, tools_menu: QMenu | None) -> None:
        window = self.window
        existing = getattr(window, "options_action", None)
        self.options_action: QAction = existing if isinstance(existing, QAction) else make_action(
            window, "選項…", "options", "選項：系統選項（背景、顏色、動畫、自動儲存…）與文件屬性（單位、尺寸標準、網格）", lambda: self.open_options()
        )
        self.customize_action = make_action(window, "自訂…", "options", "自訂鍵盤快速鍵、S 鍵快捷列與滑鼠手勢", lambda: self.open_customize())
        self.s_toolbar_action = make_action(window, "S 鍵快捷列", "options", "在游標處開啟快捷列（依目前的情境顯示常用指令）", lambda: self.show_s_toolbar(), ["S"])
        window.addAction(self.s_toolbar_action)
        self.pack_action = make_action(window, "打包…", "export", "把目前文件參照的所有檔案複製到一個資料夾或壓縮成 ZIP，路徑自動改成相對路徑", lambda: self.pack_and_go())
        self.recent_menu = QMenu("最近開啟的檔案", window if isinstance(window, QWidget) else None)
        self.recent_menu.setObjectName("recent_menu")
        self.recent_menu.setStyleSheet("QMenu { icon-size: 36px; }")
        self.recent_menu.aboutToShow.connect(self.refresh_recent_menu)
        if file_menu is not None:
            anchor = next((a for a in file_menu.actions() if a.text().startswith("離開")), None)
            separator_before = None
            if anchor is not None:
                actions = file_menu.actions()
                index = actions.index(anchor)
                separator_before = actions[index - 1] if index > 0 and actions[index - 1].isSeparator() else anchor
            target = separator_before or anchor
            file_menu.insertAction(target, self.pack_action)
            file_menu.insertMenu(target, self.recent_menu)
            file_menu.insertSeparator(target)
        if tools_menu is not None:
            if self.options_action not in tools_menu.actions():
                tools_menu.addAction(self.options_action)
            tools_menu.addAction(self.customize_action)

    def _find_units_label(self) -> QLabel | None:
        label = getattr(self.window, "units_label", None)
        if isinstance(label, QLabel):
            return label
        status = self.window.statusBar() if hasattr(self.window, "statusBar") else None
        if status is None:
            return None
        for candidate in status.findChildren(QLabel):
            if candidate.text() in (*SYSTEMS, "自訂"):
                return candidate
        return None

    # -- units ------------------------------------------------------------------------------------------

    def units(self) -> DocUnits:
        return doc_props.units_of(self.controller.document)

    def refresh_units_label(self) -> None:
        if self.units_label is not None:
            units = self.units()
            self.units_label.setText(units.label)
            self.units_label.setToolTip(f"{units.description}\n按一下可以快速切換單位系統")

    def show_units_menu(self, global_pos: QPoint) -> QMenu:
        """The quick unit menu of the status bar (the presets, then the full 文件屬性 page)."""
        menu = QMenu(self.window)
        menu.setObjectName("units_menu")
        current = self.units().system
        for system in SYSTEMS:
            action = menu.addAction(f"{system}　{DocUnits.preset(system).description.replace('單位系統：', '')}")
            action.setCheckable(True)
            action.setChecked(system == current)
            action.triggered.connect(lambda _checked=False, s=system: self.set_unit_system(s))
        menu.addSeparator()
        menu.addAction("更多單位設定…").triggered.connect(lambda: self.open_options("units"))
        self.units_menu = menu
        menu.popup(global_pos - QPoint(0, menu.sizeHint().height()))
        return menu

    def set_unit_system(self, system: str) -> bool:
        result = self.controller.execute("document_properties_set", {"units": {"system": system}})
        if getattr(result, "ok", False):
            self._after_document_properties()
        return bool(getattr(result, "ok", False))

    def _after_document_properties(self) -> None:
        self.refresh_units_label()
        refresh_unit_widgets(self.window)
        self.units_changed.emit()
        hook = getattr(self.window, "on_document_properties_changed", None)
        if callable(hook):
            hook()

    # -- dialogs ------------------------------------------------------------------------------------------

    def open_options(self, page: str | None = None) -> bool:
        """工具 → 選項. Returns True when the dialog was accepted."""
        props = doc_props.get_properties(self.controller.document)
        dialog = OptionsDialog(self.store.options, props, self.window, page, self._open_ai_settings)
        self.options_dialog = dialog
        accepted = run_dialog(dialog)
        if accepted:
            self.apply_dialog(dialog)
        dialog.deleteLater()
        return accepted

    def apply_dialog(self, dialog: OptionsDialog) -> None:
        """Run the commands for what an accepted options dialog changed."""
        system = dialog.system_changes()
        if system:
            result = self.controller.execute("options_set", system)
            if not getattr(result, "ok", True):
                _logger.warning("options_set failed: %s", result.message)
        document = dialog.document_changes()
        if document:
            result = self.controller.execute("document_properties_set", document)
            if getattr(result, "ok", False):
                self._after_document_properties()

    def open_customize(self) -> bool:
        """工具 → 自訂."""
        self.registry.rescan()
        contexts = ["sketch", "part"] if self.kind == "part" else [self.kind]
        dialog = CustomizeDialog(self.registry, self.store.options, contexts, self.window)
        self.customize_dialog = dialog
        accepted = run_dialog(dialog)
        if accepted:
            changes = {
                "shortcuts": dialog.shortcut_entries(),
                "s_toolbar": {**{c: v for c, v in self.store.options.s_toolbar.items() if c not in contexts}, **dialog.s_toolbar_entries()},
                "gestures": {**{c: v for c, v in self.store.options.gestures.items() if c not in contexts}, **dialog.gesture_entries()},
            }
            self.store.apply(changes)
        dialog.deleteLater()
        return accepted

    # -- S key bar and gestures -------------------------------------------------------------------------------

    def context(self) -> str:
        if self.kind == "part" and self._sketch_active():
            return "sketch"
        return self.kind

    def toolbar_items(self) -> list[tuple[str, QAction]]:
        items = []
        self.registry.rescan()
        for action_id in self.store.options.s_toolbar_for(self.context()):
            action = self.registry.action(action_id)
            if action is not None:
                items.append((action_id, action))
        return items

    def show_s_toolbar(self, global_pos: QPoint | None = None) -> bool:
        """Open the S-key bar at the cursor with the commands of the present context."""
        context = self.context()
        self.s_toolbar.populate(context, self.toolbar_items())
        self.s_toolbar.popup_at(global_pos)
        return True

    def _gesture_bindings(self) -> tuple[int, dict[str, QAction | None]]:
        self.registry.rescan()
        entry = self.store.options.gestures_for(self.context())
        mode = entry["mode"]
        return mode, {d: self.registry.action(entry["bindings"].get(d, "")) for d in gesture_directions(mode)}

    # -- applying options ----------------------------------------------------------------------------------

    def _options_changed(self, options: SystemOptions) -> None:
        if not self._closed:
            self.apply_options(options)

    def apply_options(self, options: SystemOptions, *, startup: bool = False) -> None:
        """Make the window follow the options: shortcuts, colours, animation, autosave, recent list."""
        self.registry.rescan()
        self.registry.apply(options.shortcuts)
        if not startup:
            recent_files().set_limit(options.recent_max)
        self._apply_colors(options, startup)
        if self.viewport is not None:
            self.viewport.view_animator.duration_ms = options.view_animation_ms
            if not startup:
                self.viewport.view_animation_enabled = options.view_animation
        self.autosave_timer.stop()
        if options.autosave_enabled:
            self.autosave_timer.start(options.autosave_minutes * 60_000)
        self.refresh_recent()

    @staticmethod
    def _rgb(color: str) -> tuple[float, float, float]:
        return tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]

    def _apply_colors(self, options: SystemOptions, startup: bool) -> None:
        keys = ("background_bottom", "background_top", "background_gradient", "hover_color", "select_color")
        if startup and all(getattr(options, k) == getattr(_DEFAULT, k) for k in keys):
            return  # nothing chosen: leave the program's own look alone
        if self.viewport is not None:
            renderer = self.viewport.scene.renderer
            renderer.SetBackground(*self._rgb(options.background_bottom))
            renderer.SetBackground2(*self._rgb(options.background_top))
            renderer.SetGradientBackground(bool(options.background_gradient))
            self.viewport.render()
        hover, select = self._rgb(options.hover_color), self._rgb(options.select_color)
        highlight.HOVER_COLOR, highlight.SELECT_COLOR = hover, select  # type: ignore[assignment]
        picker = getattr(self.window, "picker", None)
        for name, color in (("_hover_layer", hover), ("_select_layer", select)):
            layer = getattr(picker, name, None)
            if layer is not None:
                layer.set_color(color)

    # -- autosave ------------------------------------------------------------------------------------------------

    def _writer(self) -> Callable[[Path], None]:
        document = self.controller.document
        if self.kind == "assembly":
            from shincad.assembly.fileio import save_assembly

            return lambda path: save_assembly(document, path)
        if self.kind == "drawing":
            from shincad.drawing.fileio import save_drawing

            return lambda path: save_drawing(document, path)
        from shincad.core.fileio import save_document

        return lambda path: save_document(document, path)

    def autosave_now(self) -> bool:
        """Write the recovery copy when the document has unsaved changes; True when one was written."""
        if self._closed or not self.store.options.autosave_enabled:
            return False
        if getattr(self.controller, "locked", False) or not self.controller.is_dirty:
            return False
        try:
            entry = recovery_store().write(
                self._recovery_id, self.kind, self.controller.display_name,
                str(self.controller.path) if self.controller.path else None, self._writer(),
            )
        except Exception:  # noqa: BLE001  (a failed autosave must never disturb the user's work)
            _logger.exception("autosave failed")
            return False
        self.last_autosave = entry.file
        return True

    def discard_autosave(self) -> None:
        recovery_store().discard(self._recovery_id)
        self.last_autosave = None

    # -- files: recent list, thumbnails, recovery, pack and go ------------------------------------------

    def _on_saved(self, path: str) -> None:
        self.discard_autosave()
        if self.thumbnail is not None:
            try:
                png = self.thumbnail()
                if png:
                    attach_thumbnail(path, png)
            except Exception:  # noqa: BLE001  (no picture is better than a failed save)
                _logger.exception("thumbnail failed")
        recent_files().add(path)
        self.refresh_recent()

    def _on_replaced(self) -> None:
        self.discard_autosave()
        self.refresh_units_label()
        path = getattr(self.controller, "path", None)
        if path:
            recent_files().add(path)
            self.refresh_recent()

    def refresh_recent(self) -> None:
        self.recent_pane.set_entries(recent_files().existing())

    def refresh_recent_menu(self) -> None:
        menu = self.recent_menu
        menu.clear()
        entries = recent_files().existing()
        for index, entry in enumerate(entries, start=1):
            action = menu.addAction(thumbnail_icon(entry.path, entry.kind), f"&{index}  {entry.name}")
            action.setToolTip(entry.path)
            action.setStatusTip(entry.path)
            action.triggered.connect(lambda _checked=False, p=entry.path: self.open_recent(p))
        if not entries:
            menu.addAction("（沒有最近開啟的檔案）").setEnabled(False)
        else:
            menu.addSeparator()
            menu.addAction("清除清單").triggered.connect(lambda: self.clear_recent())

    def open_recent(self, path: str) -> bool:
        if not Path(path).is_file():
            recent_files().remove(path)
            self.refresh_recent()
            return False
        if self._open_path is None:
            return False
        return bool(self._open_path(path))

    def clear_recent(self) -> None:
        recent_files().clear()
        self.refresh_recent()

    def offer_recovery(self) -> None:
        """After a crash: list the autosaved copies in a 文件復原 task-pane tab and open it."""
        if self._closed or self.task_pane is None or self.recovery_pane is not None:
            return
        entries = recovery_store().recoverable()
        self.recovery_entries = entries
        if not entries:
            return
        self.recovery_pane = RecoveryPane()
        self.recovery_pane.set_entries(entries)
        self.recovery_pane.recover_requested.connect(self.recover)
        self.recovery_pane.discard_requested.connect(self.discard_recovery)
        self.task_pane.add_tab("文件復原", self.recovery_pane)
        self.task_pane.expand("文件復原")

    def recover(self, entry_id: str) -> bool:
        """Open a recovered copy in a new window; it stays unsaved (標題有 *) and keeps the original file name."""
        entry = next((e for e in recovery_store().entries() if e.id == entry_id), None)
        if entry is None:
            return False
        from shincad.gui import windows

        window = windows.open_any_path(getattr(self.window, "_settings", None), str(entry.file), self.window)
        if window is None:
            return False
        target = getattr(window, "controller", None)
        if target is not None:
            original = Path(entry.original_path) if entry.original_path else None
            target.path = original
            target._saved_state = {}  # the recovered document counts as changed: it must be saved again
            target.state_changed.emit()
        self.discard_recovery(entry_id)
        return True

    def discard_recovery(self, entry_id: str) -> None:
        recovery_store().discard(entry_id)
        if self.recovery_pane is not None:
            self.recovery_pane.set_entries([e for e in recovery_store().recoverable()])

    def pack_and_go(self) -> bool:
        """檔案 → 打包: copy the document and everything it refers to into a folder or a ZIP."""
        if self.controller.path is None or self.controller.is_dirty:
            if self._save_first is None or not self._save_first() or self.controller.path is None:
                return False
        source = str(self.controller.path)
        target = ask_pack_target(self.window, source)
        if target is None:
            return False
        destination, as_zip = target
        result = self.controller.execute("pack_and_go", {"source": source, "destination": destination, "zip": as_zip})
        if not getattr(result, "ok", False):
            return False
        data = result.data
        names = len(data["files"])
        text = f"已打包 {names} 個檔案到 {data['destination']}"
        status = getattr(self.window, "statusBar", None)
        if status is not None:
            status().showMessage(text, 8000)
        if data["missing"]:
            show_message(self.window, "打包", text + "\n\n找不到下列參照，沒有打包：\n" + "\n".join(data["missing"]))
        return True

    # -- shutdown ---------------------------------------------------------------------------------------------------

    def on_close(self) -> None:
        """The window closes for good (saved or discarded): no recovery copy is left behind."""
        if self._closed:
            return
        self._closed = True
        self.autosave_timer.stop()
        self.discard_autosave()
        self.store.remove_listener(self._options_changed)
        if self.gestures is not None:
            self.gestures.close()
        self.s_toolbar.close()


__all__ += ["run_dialog", "show_message"]
