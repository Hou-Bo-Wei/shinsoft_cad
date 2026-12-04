"""Render the in-app tutorials as text lessons in ``docs/教學`` (and, with ``--screenshots``, their pictures).

    .venv\\Scripts\\python.exe build\\make_tutorial_docs.py                 # docs/教學/<nn>-<slug>.md and README.md
    .venv\\Scripts\\python.exe build\\make_tutorial_docs.py --screenshots   # also run every demo in a real window, one picture per step
    .venv\\Scripts\\python.exe build\\make_tutorial_docs.py --lesson first-part --screenshots
    .venv\\Scripts\\python.exe build\\make_tutorial_docs.py --targets       # print the targets a lesson author can use (action ids ...)

The screenshots are taken on the secondary monitor without taking the keyboard focus (``tests/gui/screen_placement.py``); with
only one monitor none are taken. A step's picture shows the state before the step with the highlight on its target ("before":
steps that say what to click) or the result after the demo ("after"), see ``Step.shot``. Pictures are PNG, at most 1280 px wide.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "gui"))

DOCS = ROOT / "docs" / "教學"
IMAGES = DOCS / "images"
MAX_WIDTH = 1280


def write_docs(lessons, only: str | None) -> list[Path]:
    from shincad.tutorials.docs import lesson_filename, render_index, render_lesson

    DOCS.mkdir(parents=True, exist_ok=True)
    existing = {p.name for p in IMAGES.glob("*.png")} if IMAGES.is_dir() else set()
    written = []
    for lesson in lessons:
        text = render_lesson(lesson, existing)
        path = DOCS / lesson_filename(lesson)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    if only is None:
        index = DOCS / "README.md"
        index.write_text(render_index(lessons), encoding="utf-8", newline="\n")
        written.append(index)
    return written


def print_targets() -> None:
    """The action ids and tabs of the part, assembly and drawing windows (for lesson authors)."""
    from PySide6.QtWidgets import QApplication

    os.environ.setdefault("SHINCAD_DATA_DIR", tempfile.mkdtemp(prefix="shincad_tut_"))
    app = QApplication.instance() or QApplication([])
    from screen_placement import install

    install(app)
    from shincad.gui.assembly.window import AssemblyWindow
    from shincad.gui.drawing.window import DrawingWindow
    from shincad.gui.main_window import MainWindow

    for title, cls in (("零件視窗", MainWindow), ("組合件視窗", AssemblyWindow), ("工程圖視窗", DrawingWindow)):
        win = cls()
        win.show()
        app.processEvents()
        registry = win.productivity.registry
        print(f"## {title}\n")
        print("CommandManager 分頁：", "、".join(win.command_manager.tab_names()))
        print("\naction id（action:<id>）：")
        for action_id in registry.ids():
            print(f"  {action_id}\t{registry.label(action_id)}")
        print()
        win.close()


def take_screenshots(lessons) -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    os.environ["SHINCAD_VIEW_ANIMATION"] = "0"
    os.environ["SHINCAD_DATA_DIR"] = tempfile.mkdtemp(prefix="shincad_tut_")
    app = QApplication.instance() or QApplication([])
    from screen_placement import install, secondary_area

    install(app)
    if secondary_area() is None:
        print("沒有副螢幕：不拍截圖（只產生文字）。")
        return 0
    from shincad.gui import chat_panel, file_ui

    chat_panel._default_key_check = lambda: False  # never read the developer's real AI key
    chat_panel._default_model_name = lambda: ""
    file_ui._ask_save = lambda parent, name: file_ui.DISCARD
    from shincad.gui.assembly.window import AssemblyWindow
    from shincad.gui.drawing.window import DrawingWindow
    from shincad.gui.main_window import MainWindow
    from shincad.gui.tutorial_highlight import Highlighter
    from shincad.gui.tutorial_host import GuiHost
    from shincad.gui.tutorial_targets import resolve_all
    from shincad.gui.tutorial_ui import lesson_workdir
    from shincad.tutorials.docs import image_name
    from shincad.tutorials.host import DemoError
    from shincad.tutorials.runner import LessonRunner
    from shincad.tutorials.targets import parse_target

    IMAGES.mkdir(parents=True, exist_ok=True)
    classes = {"part": MainWindow, "assembly": AssemblyWindow, "drawing": DrawingWindow}
    area = secondary_area()
    count = 0

    def pump(times: int = 8) -> None:
        for _ in range(times):
            app.processEvents()

    for lesson in lessons:
        workdir = lesson_workdir(lesson)
        workdir.mkdir(parents=True, exist_ok=True)
        if lesson.start is not None:
            from shincad.gui import windows

            path = lesson.start.build(workdir)
            win = windows.open_any_path(None, str(path))
        else:
            win = classes[lesson.kind]()
            win.show()
        win.resize(min(1280, area.width() - 60), min(800, area.height() - 60))
        pump(10)
        if lesson.kind == "drawing":  # the sheet was fitted before the resize: show the whole page
            win.fit()
            pump(6)
        if hasattr(win, "sketch_editor"):
            win.sketch_editor.confirm_discard = lambda: True
        host = GuiHost(win, lesson.kind, workdir)
        runner = LessonRunner(lesson, host, workdir)
        highlighter = Highlighter(win)
        for index, step in enumerate(lesson.steps):
            runner.goto(index)
            first = parse_target(step.targets[0]) if step.targets else None
            mode = step.shot
            if mode == "auto":
                mode = "before" if first is not None and first.kind in ("action", "tab", "menu", "tree") else "after"
            if mode == "before":
                resolved = resolve_all(win, [parse_target(t) for t in step.targets])
                highlighter.set_targets(resolved)
                highlighter._timer.stop()
                for ring in highlighter._rings:
                    ring.pulse(0.3)
                _grab(win, IMAGES / image_name(lesson, index), pump)
                highlighter.clear()
                count += 1
            try:
                runner.run_demo()
            except DemoError as exc:
                print(f"  ! {lesson.id} step {index + 1} ({step.id}): demo failed: {exc}")
                break
            runner.mark_done()
            pump(10)
            if mode == "after":
                highlighter.clear()
                _grab(win, IMAGES / image_name(lesson, index), pump)
                count += 1
            print(f"  {lesson.id} step {index + 1:2d} {step.id}: {mode}")
        highlighter.shutdown()
        if hasattr(win, "sketch_editor"):
            win.sketch_editor.shutdown()
        if getattr(win, "evaluate", None) is not None and win.evaluate._mass_dialog is not None:
            win.evaluate._mass_dialog.close()
        win.close()
        pump(4)
    return count


def _grab(win, path: Path, pump) -> None:  # type: ignore[no-untyped-def]
    """Save the window as PNG (at most MAX_WIDTH wide). With Pillow around the colours are reduced to 256 (about 110 KB each)."""
    import time

    from PySide6.QtCore import QBuffer, QIODevice, Qt

    end = time.monotonic() + 0.7  # background previews and view animations need a moment
    while time.monotonic() < end:
        pump(2)
        time.sleep(0.03)
    image = win.screen().grabWindow(int(win.winId())).toImage()
    if image.width() > MAX_WIDTH:
        image = image.scaledToWidth(MAX_WIDTH, Qt.TransformationMode.SmoothTransformation)
    try:
        from PIL import Image
    except ImportError:
        image.save(str(path), "PNG", 9)
        return
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    import io

    picture = Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGB")
    picture.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(path, optimize=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--screenshots", action="store_true", help="run the demos in a real window and save one picture per step")
    parser.add_argument("--lesson", help="only this lesson (its id, e.g. first-part)")
    parser.add_argument("--targets", action="store_true", help="print the action ids and tabs a lesson can point at, then exit")
    args = parser.parse_args()
    if args.targets:
        print_targets()
        return 0
    from shincad.tutorials import all_lessons

    lessons = all_lessons()
    if args.lesson:
        lessons = [lesson for lesson in lessons if lesson.id == args.lesson]
        if not lessons:
            print(f"no lesson {args.lesson!r}")
            return 1
    if args.screenshots:
        print(f"{take_screenshots(lessons)} screenshots in {IMAGES}")
    for path in write_docs(lessons if args.lesson else all_lessons(), args.lesson):
        print("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
