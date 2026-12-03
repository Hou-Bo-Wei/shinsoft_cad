"""說明 → 新手教學…: the lesson browser (categories, one card per lesson with title, summary, time and progress)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from shincad.tutorials.catalog import all_lessons
from shincad.tutorials.model import CATEGORIES, KIND_LABELS, Lesson
from shincad.tutorials.progress import ProgressStore, progress_store

__all__ = ["TutorialBrowser"]


class _Card(QFrame):
    def __init__(self, lesson: Lesson, store: ProgressStore, start, parent: QWidget | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.lesson = lesson
        self.setObjectName(f"lessonCard_{lesson.id}")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet("QFrame[frameShape='6'] { background: #fbfcfe; }")
        row = QHBoxLayout(self)
        text = QVBoxLayout()
        self.title_label = QLabel(f"第 {lesson.number} 課　{lesson.title}")
        self.title_label.setStyleSheet("font-size: 12pt; font-weight: bold;")
        text.addWidget(self.title_label)
        summary = QLabel(lesson.summary)
        summary.setWordWrap(True)
        text.addWidget(summary)
        done = len([s for s in store.done_steps(lesson.id) if s in lesson.step_ids()])
        if store.is_finished(lesson.id):
            progress = "✓ 已完成"
        elif done:
            progress = f"進行到 {done} / {len(lesson.steps)} 步"
        else:
            progress = "尚未開始"
        self.progress_label = QLabel(f"約 {lesson.minutes} 分鐘｜在{KIND_LABELS[lesson.kind]}視窗｜{progress}")
        self.progress_label.setStyleSheet("color: #1e8449;" if store.is_finished(lesson.id) else "color: #555;")
        text.addWidget(self.progress_label)
        row.addLayout(text, 1)
        self.start_button = QPushButton("再做一次" if store.is_finished(lesson.id) else "開始")
        self.start_button.setObjectName(f"startLesson_{lesson.id}")
        self.start_button.setMinimumWidth(80)
        self.start_button.clicked.connect(lambda: start(lesson))
        row.addWidget(self.start_button, 0, Qt.AlignmentFlag.AlignVCenter)


class TutorialBrowser(QDialog):
    """The list of lessons; choosing one emits ``lesson_chosen`` and closes the dialog."""

    lesson_chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None, store: ProgressStore | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新手教學")
        self.setObjectName("tutorialBrowser")
        self.store = store or progress_store()
        self.cards: dict[str, _Card] = {}
        layout = QVBoxLayout(self)
        intro = QLabel("選一課開始。教學會在畫面右側一步一步說明，並用橘色閃爍框指出要按的位置；做完一步會自動前進，卡住時按「示範這一步」。")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        column = QVBoxLayout(body)
        lessons = all_lessons()
        for category in CATEGORIES:
            group = [lesson for lesson in lessons if lesson.category == category]
            if not group:
                continue
            header = QLabel(category)
            header.setStyleSheet("font-size: 13pt; font-weight: bold; color: #1f4e79; margin-top: 8px;")
            column.addWidget(header)
            for lesson in group:
                card = _Card(lesson, self.store, self.choose, body)
                self.cards[lesson.id] = card
                column.addWidget(card)
        if not self.cards:
            column.addWidget(QLabel("目前沒有課程。"))
        column.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        close = QPushButton("關閉")
        close.clicked.connect(self.reject)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.resize(640, 560)

    def choose(self, lesson: Lesson) -> None:
        self.lesson_chosen.emit(lesson.id)
        self.accept()
