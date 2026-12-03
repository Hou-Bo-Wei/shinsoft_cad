"""The tutorial pane docked at the right of a window: step n/N, the text, the buttons 上一步 / 下一步 / 示範這一步 / 結束."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from shincad.tutorials import markup
from shincad.tutorials.model import Lesson, Step
from shincad.tutorials.validate import IMAGE_DIR

__all__ = ["PANE_WIDTH", "TutorialDock", "TutorialPane", "step_html"]

#: Default width of the docked pane (px); it can be resized.
PANE_WIDTH = 360
_CSS = (
    "body { font-size: 10.5pt; } h3 { margin: 0 0 6px 0; } p { margin: 4px 0; } ul, ol { margin: 4px 0 4px 14px; }"
    " code { background: #eef; } .label { color: #555; margin-top: 8px; } .tip { color: #7a5200; margin-top: 8px; }"
)


def step_html(step: Step) -> str:
    """The step as the pane shows it (title, text, the exact clicks, the tip)."""
    parts = [f"<h3>{markup.escape(step.title)}</h3>", markup.to_html(step.text)]
    if step.clicks:
        parts.append("<p class='label'><b>操作</b></p><ol>" + "".join(f"<li>{markup.inline(c)}</li>" for c in step.clicks) + "</ol>")
    if step.tip:
        parts.append(f"<p class='tip'><b>小提醒：</b>{markup.inline(step.tip)}</p>")
    return f"<style>{_CSS}</style>" + "".join(parts)


class TutorialPane(QWidget):
    """The content of the dock."""

    previous_requested = Signal()
    next_requested = Signal()
    demo_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tutorialPane")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.lesson_label = QLabel()
        self.lesson_label.setStyleSheet("font-weight: bold; color: #1f4e79;")
        self.lesson_label.setWordWrap(True)
        layout.addWidget(self.lesson_label)
        row = QHBoxLayout()
        self.step_label = QLabel()
        row.addWidget(self.step_label)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        row.addWidget(self.progress, 1)
        layout.addLayout(row)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.hide()
        layout.addWidget(self.picture)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setFrameShape(QTextBrowser.Shape.NoFrame)
        layout.addWidget(self.browser, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.previous_button = QPushButton("上一步")
        self.next_button = QPushButton("下一步")
        self.demo_button = QPushButton("示範這一步")
        self.quit_button = QPushButton("結束")
        for button in (self.previous_button, self.next_button, self.demo_button, self.quit_button):
            button.setAutoDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the keyboard stays with the graphics area and its Esc
        buttons.addWidget(self.previous_button)
        buttons.addWidget(self.next_button)
        layout.addLayout(buttons)
        second = QHBoxLayout()
        second.addWidget(self.demo_button)
        second.addWidget(self.quit_button)
        layout.addLayout(second)
        self.previous_button.clicked.connect(self.previous_requested)
        self.next_button.clicked.connect(self.next_requested)
        self.demo_button.clicked.connect(self.demo_requested)
        self.quit_button.clicked.connect(self.quit_requested)

    def show_step(self, lesson: Lesson, index: int, step: Step, *, done: bool, can_demo: bool) -> None:
        total = len(lesson.steps)
        self.lesson_label.setText(lesson.title)
        self.step_label.setText(f"步驟 {index + 1} / {total}")
        self.progress.setRange(0, total)
        self.progress.setValue(index + 1)
        self.browser.setHtml(step_html(step))
        self._show_picture(step.image)
        self.previous_button.setEnabled(index > 0)
        self.next_button.setText("完成" if index == total - 1 else "下一步")
        self.next_button.setEnabled(True)
        self.demo_button.setEnabled(can_demo)
        self.set_status(done, step)

    def set_status(self, done: bool, step: Step) -> None:
        if done:
            self.status.setText("<b style='color:#1e8449'>✓ 完成！</b>")
        elif step.check.is_manual:
            self.status.setText("<span style='color:#555'>讀完後按「下一步」。</span>")
        else:
            self.status.setText("<span style='color:#555'>照上面的說明操作，完成會自動前進。</span>")

    def show_message(self, text: str, error: bool = False) -> None:
        color = "#c0392b" if error else "#555"
        self.status.setText(f"<span style='color:{color}'>{markup.escape(text)}</span>")

    def show_finished(self, lesson: Lesson) -> None:
        self.lesson_label.setText(lesson.title)
        self.step_label.setText("完成")
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.picture.hide()
        self.browser.setHtml(
            f"<style>{_CSS}</style><h3>恭喜，你完成了「{markup.escape(lesson.title)}」！</h3>"
            f"<p>{markup.escape(lesson.goal)}</p><p>按 <b>結束</b> 回到一般畫面；想繼續學，打開 <b>說明 → 新手教學…</b> 選下一課。</p>"
        )
        self.status.setText("<b style='color:#1e8449'>✓ 課程完成</b>")
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.demo_button.setEnabled(False)

    def _show_picture(self, name: str) -> None:
        path = Path(IMAGE_DIR) / name if name else None
        if path is not None and path.is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self.picture.setPixmap(pixmap.scaledToWidth(PANE_WIDTH - 40, Qt.TransformationMode.SmoothTransformation))
                self.picture.show()
                return
        self.picture.hide()


class TutorialDock(QDockWidget):
    """Right dock area holder; closing it with ✕ ends the lesson."""

    closed = Signal()

    def __init__(self, pane: TutorialPane, parent: QWidget) -> None:
        super().__init__("新手教學", parent)
        self.setObjectName("tutorialDock")
        self.setWidget(pane)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setMinimumWidth(280)

    def sizeHint(self) -> QSize:
        return QSize(PANE_WIDTH, 600)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().closeEvent(event)
        self.closed.emit()
