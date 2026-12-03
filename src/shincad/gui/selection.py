"""Selection state shared by the 3D view, the feature tree and the property panel.

``Pick`` names one selectable thing; ``SelectionModel`` holds the current
picks and announces changes. Face, edge and vertex picks carry an index into
the shape that is displayed *now*: they are dropped whenever the document is
rebuilt (persistent references are made from them with
:func:`reference_from_pick` while they are still valid).
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from shincad.kernel import bodies
from shincad.kernel import surfaces
from shincad.kernel import references as refs

TOPOLOGY_KINDS = ("face", "edge", "vertex")

#: Every kind a pick can have.
KINDS = (
    "face",
    "edge",
    "vertex",
    "datum_plane",  # key = "top" | "front" | "right"
    "origin",
    "ref_plane",  # key = feature id
    "ref_axis",  # key = feature id
    "sketch",  # key = feature id
    "feature",  # key = feature id (a solid feature picked in the tree)
    "body",  # index = body of the displayed shape (picked in the 實體 folder of the tree)
    "surface",  # index = surface body of the displayed shape (picked in the 曲面實體 folder of the tree)
)


@dataclass(frozen=True)
class Pick:
    """One selectable item (hashable)."""

    kind: str
    index: int = -1
    key: str = ""

    @property
    def is_topology(self) -> bool:
        return self.kind in TOPOLOGY_KINDS

    @property
    def feature_id(self) -> str | None:
        """Feature owning the pick (reference plane/axis or sketch), else None."""
        return self.key if self.kind in ("ref_plane", "ref_axis", "sketch", "feature") else None


class SelectionModel(QObject):
    """The ordered set of selected picks; ``changed`` fires only on real changes."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._items: list[Pick] = []

    def items(self) -> list[Pick]:
        return list(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, pick: object) -> bool:
        return pick in self._items

    def first(self, *kinds: str) -> Pick | None:
        """First selected pick, optionally restricted to ``kinds``."""
        return next((p for p in self._items if not kinds or p.kind in kinds), None)

    def of_kind(self, *kinds: str) -> list[Pick]:
        return [p for p in self._items if p.kind in kinds]

    def set(self, picks: list[Pick]) -> None:
        unique: list[Pick] = []
        for pick in picks:
            if pick not in unique:
                unique.append(pick)
        if unique != self._items:
            self._items = unique
            self.changed.emit()

    def clear(self) -> None:
        self.set([])

    def add(self, pick: Pick) -> None:
        self.set([*self._items, pick])

    def toggle(self, pick: Pick) -> None:
        if pick in self._items:
            self.set([p for p in self._items if p != pick])
        else:
            self.add(pick)

    def discard_topology(self) -> None:
        """Drop face/edge/vertex picks (their indices are stale after a rebuild)."""
        self.set([p for p in self._items if not p.is_topology])

    def retain(self, keep) -> None:  # type: ignore[no-untyped-def]
        """Keep only the picks for which ``keep(pick)`` is true."""
        self.set([p for p in self._items if keep(p)])


def reference_from_pick(pick: Pick, shape) -> dict | None:  # type: ignore[no-untyped-def]
    """Persistent reference (see ``core.reference_features``) for ``pick``, or None.

    Topology picks need the displayed ``shape``; a pick that cannot be turned
    into a reference (the origin) gives None.
    """
    if pick.kind == "datum_plane":
        return {"kind": "datum", "name": pick.key}
    if pick.kind == "ref_plane":
        return {"kind": "plane_feature", "feature": pick.key}
    if pick.kind == "ref_axis":
        return {"kind": "axis_feature", "feature": pick.key}
    if pick.kind in ("sketch", "feature"):
        return {"kind": pick.kind, "feature": pick.key}
    if pick.kind == "body":
        return bodies.body_reference(shape, pick.index) if shape is not None else None
    if pick.kind == "surface":
        return surfaces.surface_reference(shape, pick.index) if shape is not None else None
    if shape is None or not pick.is_topology:
        return None
    if pick.kind == "face":
        return {"kind": "face", "selector": refs.face_reference(shape, pick.index)}
    if pick.kind == "edge":
        return {"kind": "edge", "selector": refs.edge_reference(shape, pick.index)}
    return {"kind": "vertex", **refs.vertex_reference(shape, pick.index)}
