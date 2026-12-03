"""Data model of an in-app tutorial lesson (no Qt; see ``docs/教學/撰寫教學.md``).

A ``Lesson`` is a list of ``Step`` objects. Every step has text for the learner, optional UI ``targets`` to point at,
a completion ``Check`` and a ``demo`` (the actions that do the step). Lessons are plain Python data, written with the
small factory functions at the bottom of this module (``step``, ``check``, ``command``, ``ui``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "Action",
    "CATEGORIES",
    "Check",
    "KINDS",
    "KIND_LABELS",
    "Lesson",
    "StartFile",
    "Step",
    "check",
    "command",
    "compare_count",
    "manual",
    "step",
    "ui",
]

#: Lesson categories in the order the lesson browser shows them.
CATEGORIES: tuple[str, ...] = ("入門", "零件", "組合件", "工程圖", "進階")
#: Document kinds a lesson runs in.
KINDS: tuple[str, ...] = ("part", "assembly", "drawing")
KIND_LABELS = {"part": "零件", "assembly": "組合件", "drawing": "工程圖"}
#: Lesson numbers by category (the number is also the file prefix of the generated text lesson).
NUMBER_RANGES = {"入門": (1, 9), "零件": (10, 29), "組合件": (30, 39), "工程圖": (40, 49), "進階": (50, 99)}

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,40}$")
_COUNT_RE = re.compile(r"^\s*(>=|<=|==|!=|>|<)?\s*(\d+)\s*$")


def compare_count(value: int, spec: Any) -> bool:
    """``value`` against a count spec: an int (exactly that many) or a string such as ``">=2"``, ``"<1"``, ``"!=0"``."""
    if isinstance(spec, bool):
        raise ValueError(f"not a count: {spec!r}")
    if isinstance(spec, int):
        return value == spec
    match = _COUNT_RE.match(spec) if isinstance(spec, str) else None
    if match is None:
        raise ValueError(f"not a count: {spec!r} (use an integer or a string like '>=2')")
    operator, number = match.group(1) or "==", int(match.group(2))
    return {
        ">=": value >= number, "<=": value <= number, "==": value == number, "!=": value != number,
        ">": value > number, "<": value < number,
    }[operator]


@dataclass(frozen=True)
class Check:
    """A completion check: the name of a registered check (see ``tutorials.checks``) and its parameters."""

    name: str
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def is_manual(self) -> bool:
        return self.name == "manual"


@dataclass(frozen=True)
class Action:
    """One thing a demo does.

    ``kind="command"``: run the Session command ``name`` with ``params`` (the same commands the AI assistant uses).
    ``kind="ui"``: run the UI operation ``name`` (see ``tutorials.ui_ops``): what the user would do in the window
    (open a sketch, draw, open a form...).

    String values of the form ``"${var}"`` in ``params`` are replaced by a variable (``part_id``, ``workdir`` or a name
    given with ``save_as`` earlier in the lesson); ``"{workdir}"`` inside a longer string is replaced by the folder
    of the lesson's working files.
    """

    kind: str
    name: str
    params: dict[str, Any] = field(default_factory=dict)
    #: Keep a value of the command result under this variable name (command actions only).
    save_as: str = ""
    #: Which key of ``result.data`` to keep (default: the id of what the command created).
    key: str = ""


@dataclass(frozen=True)
class StartFile:
    """A document the lesson starts from, built by code (never a committed binary).

    ``build(workdir)`` creates the file inside ``workdir`` and returns its path; the extension decides how it is opened
    (``.shcad`` part, ``.shasm`` assembly, ``.shdrw`` drawing). Use ``tutorials.startfiles`` for the common cases.
    """

    build: Callable[[Path], Path]
    #: One line for the lesson browser and the text lesson, e.g. 「從一個已做好的底座零件開始」.
    description: str = ""


@dataclass(frozen=True)
class Step:
    """One page of a lesson. See ``docs/教學/撰寫教學.md`` for how to write one."""

    #: Short unique name inside the lesson (lowercase letters, digits, ``_``); progress and screenshot names use it.
    id: str
    title: str
    #: Explanation shown to the learner (繁體中文, 2–5 sentences; ``**bold**`` UI names, ``- `` lists, blank line = paragraph).
    text: str
    #: The exact clicks, one short line each, e.g. 「按 **特徵** 分頁的 **伸長填料**」.
    clicks: tuple[str, ...] = ()
    #: A small hint or common mistake, shown below the clicks.
    tip: str = ""
    #: UI elements to point at (see ``tutorials.targets``); the first one that can be found is highlighted.
    targets: tuple[str, ...] = ()
    check: Check = field(default_factory=lambda: Check("manual"))
    demo: tuple[Action, ...] = ()
    #: Picture shown in the pane: a file name inside ``src/shincad/tutorials/images/`` (optional).
    image: str = ""
    #: Screenshot of the text lesson: ``"before"`` (highlight visible, state before the step), ``"after"`` or ``"auto"``.
    shot: str = "auto"


@dataclass(frozen=True)
class Lesson:
    """A lesson: metadata for the browser and the text lesson plus its steps."""

    #: Short unique name (``first-part``); also the slug of the generated ``docs/教學/<nn>-<slug>.md``.
    id: str
    #: Position in the catalogue and prefix of the text lesson; unique, inside the category's range (see ``NUMBER_RANGES``).
    number: int
    category: str
    title: str
    #: One or two sentences for the lesson card.
    summary: str
    minutes: int
    #: The document kind the lesson runs in: ``part``, ``assembly`` or ``drawing``.
    kind: str
    #: What the learner can do afterwards (one sentence; the text lesson's 「學習目標」).
    goal: str
    steps: tuple[Step, ...]
    start: StartFile | None = None

    def step_ids(self) -> list[str]:
        return [s.id for s in self.steps]

    @property
    def slug(self) -> str:
        return f"{self.number:02d}-{self.id}"


# -- factories used by the lesson modules ------------------------------------------------------------------------------


def check(name: str, /, **params: Any) -> Check:
    """``check("feature_exists", type="extrude")``: a completion check with parameters."""
    return Check(name, dict(params))


def manual() -> Check:
    """The learner presses 下一步 when ready."""
    return Check("manual")


def command(name: str, params: dict[str, Any] | None = None, *, save_as: str = "", key: str = "") -> Action:
    """A demo action that runs a Session command."""
    return Action("command", name, dict(params or {}), save_as, key)


def ui(name: str, /, **params: Any) -> Action:
    """A demo action that does something in the window (a UI operation)."""
    return Action("ui", name, dict(params))


def step(
    id: str, title: str, text: str, *, clicks: tuple[str, ...] | list[str] = (), tip: str = "",
    targets: tuple[str, ...] | list[str] = (), check: Check | None = None, demo: tuple[Action, ...] | list[Action] = (),
    image: str = "", shot: str = "auto",
) -> Step:
    """A lesson step (the arguments are the ``Step`` fields; lists are accepted)."""
    return Step(
        id=id, title=title, text=text.strip("\n"), clicks=tuple(clicks), tip=tip, targets=tuple(targets),
        check=check or Check("manual"), demo=tuple(demo), image=image, shot=shot,
    )
