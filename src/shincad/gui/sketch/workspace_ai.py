"""Wave AI operations of the sketch workspace: slot variants, split, equation / intersection curves, pictures, blocks.

A mixin of :class:`~shincad.gui.sketch.workspace.SketchWorkspace` (pure Python, no Qt/VTK); every method is one
undo step and leaves the sketch untouched when the engine refuses.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from shincad.gui.sketch.geometry2d import Snap, Vec2
from shincad.sketch import extras, ops_more
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Sketch

__all__ = ["AiOperations"]


def _xy(where: Snap | Vec2) -> Vec2:
    return where.xy if isinstance(where, Snap) else where


class AiOperations:
    """Methods added to ``SketchWorkspace``; they use its ``sketch``, ``transaction`` and ``selection``."""

    sketch: Sketch
    selection: list[str]
    #: Set by the editor: the model before this sketch (for 交叉曲線) and a file picker (for 草圖圖片).
    model_shape: Callable[[], Any] | None = None
    ask_image: Callable[[], tuple[bytes, str] | None] | None = None
    #: Set by the editor: face selectors of the faces selected in the 3D view (the faces an 交叉曲線 is limited to).
    model_faces: Callable[[], list[dict]] | None = None

    # -- slot variants ---------------------------------------------------------------------------

    def _slot_point(self, where: Snap | Vec2) -> str | None:
        return self._point(where) if isinstance(where, Snap) and where.kind in ("point", "origin") else None  # type: ignore[attr-defined]

    def add_center_slot(self, center: Snap | Vec2, end: Snap | Vec2, width: float) -> dict:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            return ops_more.add_center_slot(self.sketch, _xy(center), _xy(end), width, center_id=self._slot_point(center))

    def add_center_arc_slot(self, center: Snap | Vec2, start: Vec2, end: Vec2, width: float) -> dict:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            return ops_more.add_center_arc_slot(
                self.sketch, _xy(center), start, end, width, center_id=self._slot_point(center)
            )

    def add_arc_slot(self, start: Vec2, end: Vec2, via: Vec2, width: float) -> dict:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            return ops_more.add_arc_slot(self.sketch, start, end, via, width)

    # -- split ---------------------------------------------------------------------------------------

    def split_entity(self, entity_id: str, pos: Vec2) -> list[str]:
        self._reject_external([entity_id])  # type: ignore[attr-defined]
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            pieces = ops_more.split_entity(self.sketch, entity_id, pos)
        self._forget_missing()  # type: ignore[attr-defined]
        self.selection = [p for p in pieces if p in self.sketch.entities]
        return pieces

    # -- equation and intersection curves -------------------------------------------------------------

    def add_equation_curve(self, spec: dict[str, Any]) -> str:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            curve = ops_more.add_equation_curve(self.sketch, spec)
        self.selection = [curve]
        return curve

    def replace_equation_curve(self, entity_id: str, spec: dict[str, Any]) -> str:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            curve = ops_more.replace_equation_curve(self.sketch, entity_id, spec)
        self.selection = [curve]
        return curve

    def equation_source(self, entity_id: str) -> dict | None:
        """The equation record of ``entity_id`` when it is an equation curve."""
        source = self.sketch.external_source(entity_id)
        return source if source is not None and source.get("type") == "equation" else None

    def selected_model_faces(self) -> list[dict]:
        """Selectors of the model faces selected in the 3D view (empty when there are none)."""
        return self.model_faces() if self.model_faces is not None else []

    def add_intersection_curves(self, face_spec: object | None = None) -> list[str]:
        shape = self.model_shape() if self.model_shape is not None else None
        if shape is None:
            raise SketchError("模型還沒有實體，沒有可求交的幾何")
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            created = ops_more.add_intersection_curves(self.sketch, shape, face_spec)
        self.selection = list(created)
        return created

    # -- pictures ------------------------------------------------------------------------------------

    @property
    def pictures(self) -> dict[str, dict[str, Any]]:
        return self.sketch._pictures

    def add_picture(self, data: bytes, name: str = "", **kw: Any) -> str:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            return extras.add_picture(self.sketch, data, name=name, **kw)

    def set_picture(self, picture_id: str, **changes: Any) -> None:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            extras.set_picture(self.sketch, picture_id, **changes)

    def remove_picture(self, picture_id: str) -> None:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            extras.remove_picture(self.sketch, picture_id)

    # -- blocks ----------------------------------------------------------------------------------------

    @property
    def blocks(self) -> dict[str, dict[str, Any]]:
        return self.sketch._blocks

    @property
    def instances(self) -> dict[str, dict[str, Any]]:
        return self.sketch._instances

    def make_block(self, entity_ids: list[str], name: str = "") -> tuple[str, str]:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            made = extras.make_block(self.sketch, entity_ids, name)
        self._forget_missing()  # type: ignore[attr-defined]
        return made

    def insert_block(self, block_id: str, x: float, y: float, angle: float = 0.0, scale: float = 1.0) -> str:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            return extras.add_instance(self.sketch, block_id, x, y, angle, scale)

    def set_instance(self, inst_id: str, *, angle: float | None = None, scale: float | None = None) -> None:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            extras.set_instance(self.sketch, inst_id, angle=angle, scale=scale)

    def instance_values(self, inst_id: str) -> dict[str, Any]:
        """Name, rotation (degrees) and scale of an instance, for the form."""
        record = self.sketch._instances[inst_id]
        return {
            "name": self.sketch._blocks[record["block"]]["name"], "angle": record["angle"], "scale": record["scale"],
        }

    def explode_block(self, inst_id: str) -> list[str]:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            made = extras.explode_instance(self.sketch, inst_id)
        self._forget_missing()  # type: ignore[attr-defined]
        self.selection = list(made)
        return made

    def remove_block(self, block_id: str) -> None:
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            extras.remove_block(self.sketch, block_id)

    def instance_of(self, entity_id: str) -> str | None:
        """The block instance an id belongs to: an instance id, its anchor point or one of its expanded entities."""
        if entity_id in self.sketch._instances:
            return entity_id
        if "~" in entity_id and entity_id.split("~", 1)[0] in self.sketch._instances:
            return entity_id.split("~", 1)[0]
        for inst in self.sketch._instances.values():
            if inst["anchor"] == entity_id:
                return inst["id"]
        return None

    # block editing swaps the sketch for the block's own geometry until it is finished or abandoned

    @property
    def block_editing(self) -> str | None:
        session = getattr(self, "_block_session", None)
        return session["block"] if session else None

    def begin_block_edit(self, block_id: str) -> None:
        if self.block_editing:
            raise SketchError("已經在編輯一個區塊，請先完成或放棄")
        block = self.sketch._blocks.get(block_id)
        if block is None:
            raise SketchError(f"找不到區塊「{block_id}」")
        data = {
            "version": 1, "name": f"區塊 {block['name']}", "plane": self.sketch.plane.to_dict(),
            "entities": copy.deepcopy(block["entities"]), "constraints": copy.deepcopy(block.get("constraints", [])),
            "counters": dict(self.sketch._counters),
        }
        inner = Sketch.from_dict(data)
        self._block_session = {  # type: ignore[attr-defined]
            "block": block_id, "outer": self.sketch, "undo": self._undo, "redo": self._redo,  # type: ignore[attr-defined]
            "selection": list(self.selection), "initial": self._initial,  # type: ignore[attr-defined]
        }
        self.sketch = inner
        self._undo, self._redo = [], []  # type: ignore[attr-defined]
        self._initial = inner.to_dict()  # type: ignore[attr-defined]
        self.selection = []
        self.solve(apply=False)  # type: ignore[attr-defined]

    def _leave_block_edit(self) -> dict:
        session = self._block_session  # type: ignore[attr-defined]
        self._block_session = None  # type: ignore[attr-defined]
        self.sketch = session["outer"]
        self._undo, self._redo = session["undo"], session["redo"]  # type: ignore[attr-defined]
        self._initial = session["initial"]  # type: ignore[attr-defined]
        self.selection = session["selection"]
        self.solve(apply=False)  # type: ignore[attr-defined]
        return session

    def finish_block_edit(self) -> None:
        """Store the edited geometry as the block's definition; every instance follows."""
        if not self.block_editing:
            return
        inner = self.sketch
        data = inner.to_dict()
        records, constraints = list(data["entities"]), list(data["constraints"])
        block_id = self._block_session["block"]  # type: ignore[attr-defined]
        outer = self._block_session["outer"]  # type: ignore[attr-defined]
        trial = copy.deepcopy(outer)
        extras.edit_block(trial, block_id, records, constraints)  # raises SketchError and stays in the block when invalid
        self._leave_block_edit()
        with self.transaction(apply=False):  # type: ignore[attr-defined]
            extras.edit_block(self.sketch, block_id, records, constraints)

    def cancel_block_edit(self) -> None:
        if self.block_editing:
            self._leave_block_edit()
