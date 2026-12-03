"""The task-pane pages 最近文件 (recent files with thumbnails) and 文件復原 (documents left behind by a crash)."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shincad.core.autosave import RecoveryEntry
from shincad.core.recent import KIND_LABELS, RecentEntry
from shincad.core.thumbnail import THUMBNAIL_SIZE, read_thumbnail
from shincad.gui.icons import icon

__all__ = ["RecentFilesPane", "RecoveryPane", "thumbnail_icon"]

ICON_SIZE = QSize(*THUMBNAIL_SIZE)
_KIND_ICONS = {"part": "part", "assembly": "assembly", "drawing": "drawing_view"}


def thumbnail_icon(path: str | Path, kind: str) -> QIcon:
    """The picture stored in the file, or the icon of its kind."""
    data = read_thumbnail(path)
    if data:
        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            return QIcon(pixmap)
    return icon(_KIND_ICONS.get(kind, "part"))


def _when(stamp: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) if stamp > 0 else ""


class RecentFilesPane(QWidget):
    """最近開啟的檔案: a list of thumbnails with the file name under each; a double click opens the file."""

    open_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("recent_files_pane")
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 6, 6, 6)
        self.heading = QLabel("最近開啟的檔案")
        self.heading.setStyleSheet("font-weight: bold;")
        column.addWidget(self.heading)
        self.list = QListWidget()
        self.list.setObjectName("recent_list")
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setIconSize(ICON_SIZE)
        self.list.setGridSize(QSize(ICON_SIZE.width() + 24, ICON_SIZE.height() + 46))
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setWordWrap(True)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.itemActivated.connect(self._activated)
        self.list.itemDoubleClicked.connect(self._activated)
        column.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.clear_button = QPushButton("清除清單")
        row.addStretch(1)
        row.addWidget(self.clear_button)
        column.addLayout(row)
        self.empty = QLabel("還沒有最近開啟的檔案")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty)

    def set_entries(self, entries: list[RecentEntry]) -> None:
        self.list.clear()
        for entry in entries:
            item = QListWidgetItem(thumbnail_icon(entry.path, entry.kind), entry.name)
            item.setData(Qt.ItemDataRole.UserRole, entry.path)
            item.setToolTip(f"{entry.path}\n{KIND_LABELS.get(entry.kind, '')}　{_when(entry.opened)}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.list.addItem(item)
        self.empty.setVisible(not entries)
        self.list.setVisible(bool(entries))
        self.clear_button.setEnabled(bool(entries))

    def _activated(self, item: QListWidgetItem) -> None:
        self.open_requested.emit(str(item.data(Qt.ItemDataRole.UserRole)))


class RecoveryPane(QWidget):
    """文件復原: the documents of a crashed session; 恢復 opens one in a new window, 捨棄 deletes its copy."""

    recover_requested = Signal(str)
    discard_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("recovery_pane")
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 6, 6, 6)
        self.heading = QLabel("ShinCAD 上次沒有正常結束，下列文件的自動儲存副本可以復原：")
        self.heading.setWordWrap(True)
        column.addWidget(self.heading)
        self.list = QListWidget()
        self.list.setObjectName("recovery_list")
        self.list.setIconSize(QSize(64, 48))
        column.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.recover_button = QPushButton("恢復")
        self.discard_button = QPushButton("捨棄")
        self.discard_all_button = QPushButton("全部捨棄")
        for button in (self.recover_button, self.discard_button, self.discard_all_button):
            row.addWidget(button)
        column.addLayout(row)
        self.recover_button.clicked.connect(lambda: self._emit(self.recover_requested))
        self.discard_button.clicked.connect(lambda: self._emit(self.discard_requested))
        self.discard_all_button.clicked.connect(self._discard_all)
        self.list.itemDoubleClicked.connect(lambda _item: self._emit(self.recover_requested))

    def set_entries(self, entries: list[RecoveryEntry]) -> None:
        self.list.clear()
        for entry in entries:
            text = f"{entry.title}\n{KIND_LABELS.get(entry.kind, '')}　自動儲存於 {_when(entry.saved_at)}"
            item = QListWidgetItem(thumbnail_icon(entry.file, entry.kind), text)
            item.setData(Qt.ItemDataRole.UserRole, entry.id)
            item.setToolTip(entry.original_path or "（尚未存檔的新文件）")
            self.list.addItem(item)
        if entries:
            self.list.setCurrentRow(0)
        for button in (self.recover_button, self.discard_button, self.discard_all_button):
            button.setEnabled(bool(entries))

    def _emit(self, signal) -> None:  # type: ignore[no-untyped-def]
        item = self.list.currentItem()
        if item is not None:
            signal.emit(str(item.data(Qt.ItemDataRole.UserRole)))

    def _discard_all(self) -> None:
        for index in range(self.list.count()):
            self.discard_requested.emit(str(self.list.item(index).data(Qt.ItemDataRole.UserRole)))

    def entry_ids(self) -> list[str]:
        return [str(self.list.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.list.count())]
