"""Keeps the feature tree's current item and the ``SelectionModel`` in step.

A datum plane, the origin, a reference plane/axis or a sketch selected in the
3D view becomes the tree's current item, and the other way round. A solid
feature (extrude, hole, ...) selected in the tree is a ``feature`` pick, which
the pattern forms take as their source. Faces, edges and vertices have no tree
item: picking one clears the tree's current item.
"""

from __future__ import annotations

from PySide6.QtCore import QObject

from shincad.gui.document_controller import DocumentController
from shincad.gui.feature_tree import (
    KIND_BODY, KIND_FEATURE, KIND_ORIGIN, KIND_PLANE, KIND_SURFACE, FeatureTree, Key,
)
from shincad.gui.selection import Pick, SelectionModel

_FEATURE_PICK_KINDS = {"ref_plane": "ref_plane", "ref_axis": "ref_axis", "sketch": "sketch", "sketch3d": "sketch"}


def pick_for_key(key: Key | None, controller: DocumentController) -> Pick | None:
    """The pick that a tree item stands for (None for items with no 3D counterpart)."""
    if key is None:
        return None
    kind, value = key
    if kind == KIND_PLANE:
        return Pick("datum_plane", key=value)
    if kind == KIND_ORIGIN:
        return Pick("origin")
    if kind == KIND_BODY:
        return Pick("body", index=int(value))
    if kind == KIND_SURFACE:
        return Pick("surface", index=int(value))
    if kind == KIND_FEATURE and controller.part is not None:
        try:
            feature = controller.part.find(value)
        except KeyError:
            return None
        return Pick(_FEATURE_PICK_KINDS.get(feature.type, "feature"), key=value)
    return None


def key_for_pick(pick: Pick) -> Key | None:
    """The tree item of a pick (None for faces, edges and vertices)."""
    if pick.kind == "datum_plane":
        return (KIND_PLANE, pick.key)
    if pick.kind == "origin":
        return (KIND_ORIGIN, "")
    if pick.kind == "body":
        return (KIND_BODY, str(pick.index))
    if pick.kind == "surface":
        return (KIND_SURFACE, str(pick.index))
    if pick.feature_id is not None:
        return (KIND_FEATURE, pick.feature_id)
    return None


class SelectionTreeSync(QObject):
    """Two-way link between ``FeatureTree`` and ``SelectionModel``."""

    def __init__(self, selection: SelectionModel, tree: FeatureTree, controller: DocumentController) -> None:
        super().__init__(tree)
        self.selection = selection
        self.tree = tree
        self.controller = controller
        self._syncing = False
        tree.selection_changed.connect(self._tree_changed)
        selection.changed.connect(self._selection_changed)

    def _tree_changed(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            pick = pick_for_key(self.tree.selected_key(), self.controller)
            self.selection.set([pick] if pick is not None else [])
        finally:
            self._syncing = False

    def _selection_changed(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            items = self.selection.items()
            key = key_for_pick(items[-1]) if items else None
            item = self.tree.item_for_key(key) if key is not None else None
            if item is not self.tree.currentItem():
                self.tree.setCurrentItem(item)
        finally:
            self._syncing = False
