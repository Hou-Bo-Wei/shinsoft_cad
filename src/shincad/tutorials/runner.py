"""The state of a lesson being worked through: current step, completion, demos (no Qt; the GUI and the tests drive it)."""

from __future__ import annotations

import copy
import logging
import re
from pathlib import Path
from typing import Any

from shincad.tutorials import checks
from shincad.tutorials.host import DemoError, TutorialHost
from shincad.tutorials.model import Action, Lesson, Step

__all__ = ["LessonRunner", "substitute"]

_logger = logging.getLogger("shincad.tutorials")
_VAR = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
#: Keys of a command result that name what the command created (the first present one is kept by ``save_as``).
_ID_KEYS = (
    "feature_id", "component_id", "mate_id", "view_id", "sheet_id", "dimension_id", "part_id", "id", "config",
    "step_id", "pattern_id", "curve_id", "route_id", "wire_id", "balloon_id",
)


def substitute(value: Any, variables: dict[str, Any], workdir: Path | None) -> Any:
    """``params`` with ``"${name}"`` replaced by the variable and ``{workdir}`` replaced inside strings."""
    if isinstance(value, str):
        match = _VAR.match(value)
        if match:
            name = match.group(1)
            if name not in variables:
                raise DemoError(f"示範用到還沒有的變數 ${{{name}}}（先在前面的動作用 save_as 存起來）")
            return variables[name]
        if "{workdir}" in value:
            if workdir is None:
                raise DemoError("這個示範需要工作資料夾，但沒有提供")
            return value.replace("{workdir}", str(workdir))
        return value
    if isinstance(value, dict):
        return {k: substitute(v, variables, workdir) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [substitute(v, variables, workdir) for v in value]
    return value


class LessonRunner:
    """Walks one lesson on one host.

    ``index`` is the current step. ``poll()`` evaluates the current step's check; when it turns true the step is complete
    (``done``) and the caller moves on with ``advance()``. A step that is already true when it is entered by going forward
    completes at once; going back (``back()``) never auto-completes the step again until its check has been false.
    """

    def __init__(self, lesson: Lesson, host: TutorialHost, workdir: Path | None = None) -> None:
        self.lesson = lesson
        self.host = host
        self.workdir = workdir
        self.index = 0
        self.done: set[str] = set()
        self.variables: dict[str, Any] = {}
        self._armed = True

    # -- position --------------------------------------------------------------------------------------------------

    @property
    def step(self) -> Step:
        return self.lesson.steps[self.index]

    @property
    def count(self) -> int:
        return len(self.lesson.steps)

    @property
    def at_last(self) -> bool:
        return self.index >= self.count - 1

    @property
    def finished(self) -> bool:
        return all(s.id in self.done for s in self.lesson.steps)

    def goto(self, index: int, *, forward: bool = True) -> None:
        self.index = max(0, min(self.count - 1, index))
        self._armed = forward

    def advance(self) -> bool:
        """Next step (False at the last one)."""
        if self.at_last:
            return False
        self.goto(self.index + 1, forward=True)
        return True

    def back(self) -> bool:
        if self.index == 0:
            return False
        self.goto(self.index - 1, forward=False)
        return True

    # -- completion ------------------------------------------------------------------------------------------------

    def check_now(self) -> bool:
        """The current step's check (a ``manual`` step is never true by itself)."""
        return checks.evaluate(self.step.check, self.host)

    def poll(self) -> bool:
        """True when the current step just became complete (and is now in ``done``); manual steps never are."""
        if self.step.check.is_manual:
            return False
        ok = self.check_now()
        if not ok:
            self._armed = True
            return False
        if not self._armed or self.step.id in self.done:
            return False  # entered going back, or finished before: the learner presses 下一步
        self.done.add(self.step.id)
        return True

    def mark_done(self) -> None:
        """The learner pressed 下一步 on the current step (a manual step, or skipping)."""
        self.done.add(self.step.id)

    # -- demo ------------------------------------------------------------------------------------------------------

    def run_demo(self, step: Step | None = None) -> None:
        """Do what ``step`` (default: the current one) asks, through the host; ``DemoError`` on a failure."""
        target = step or self.step
        for number, action in enumerate(target.demo, start=1):
            try:
                self._run_action(action)
            except DemoError as exc:
                raise DemoError(f"步驟「{target.title}」的示範第 {number} 個動作（{action.name}）失敗：{exc}") from exc

    def _run_action(self, action: Action) -> None:
        params = substitute(copy.deepcopy(action.params), self._variables(), self.workdir)
        if action.kind == "ui":
            self.host.run_ui(action.name, params)
            return
        result = self.host.execute(action.name, params)
        if not result.ok:
            raise DemoError(result.message or f"指令 {action.name} 失敗")
        if result.data.get("state") == "error":
            raise DemoError(result.data.get("message") or f"指令 {action.name} 建立的特徵重建失敗")
        if action.save_as:
            key = action.key or next((k for k in _ID_KEYS if k in result.data), "")
            if key not in result.data:
                raise DemoError(f"指令 {action.name} 的結果沒有 {key or '任何 id'}，無法存成 ${{{action.save_as}}}")
            self.variables[action.save_as] = result.data[key]

    def _variables(self) -> dict[str, Any]:
        variables = {"workdir": str(self.workdir) if self.workdir is not None else ""}
        parts = self.host.document.parts
        if parts:
            variables["part_id"] = parts[0].id
            from shincad.tutorials.part_vars import part_variables

            variables.update(part_variables(self.host.document))
        drawing = getattr(self.host.document, "drawing_data", None)
        if drawing:  # drawing lessons: ${view_front}, ${view_top}, ${table_bom}... of whatever views exist now
            from shincad.tutorials.drawing_vars import drawing_variables

            variables.update(drawing_variables(drawing))
        variables.update(self.variables)
        return variables

    # -- whole lesson (tests, screenshots) -------------------------------------------------------------------------

    def run_all(self, *, strict: bool = True) -> None:
        """Run every step's demo in order and check it completes. With ``strict`` a step whose check is already true
        before its demo is an error (the learner would be skipped past it)."""
        for number, lesson_step in enumerate(self.lesson.steps, start=1):
            self.goto(number - 1)
            if strict and not lesson_step.check.is_manual and self.check_now():
                raise DemoError(f"步驟 {number}「{lesson_step.title}」的檢查在示範之前就已經成立（學員會被直接跳過）")
            self.run_demo()
            if not lesson_step.check.is_manual and not self.check_now():
                raise DemoError(f"步驟 {number}「{lesson_step.title}」示範完之後，檢查 {lesson_step.check.name} 仍不成立")
            self.mark_done()
