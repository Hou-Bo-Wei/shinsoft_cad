"""Hooks of ``GuiHost`` for the part-lesson demo operations (``tutorials.part_ops``): they work on the sketch editor's workspace."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from shincad.sketch.errors import SketchError
from shincad.tutorials.host import DemoError
from shincad.tutorials.part_ops import PartDemoOps


class GuiPartOps(PartDemoOps):
    """Mixin of ``GuiHost``: the three hooks the shared sketch operations need, done through the window."""

    @contextmanager
    def _demo_edit(self) -> Iterator[Any]:
        ws = self._workspace()  # type: ignore[attr-defined]
        editor = self.editor  # type: ignore[attr-defined]
        try:
            yield ws
        except SketchError as exc:
            raise DemoError(f"草圖操作失敗：{exc}") from exc
        finally:
            editor.set_tool("select")
            editor.refresh()

    def _demo_convert_pairs(self, ws):  # type: ignore[no-untyped-def]
        from shincad.kernel import projection
        from shincad.kernel import references as refs
        from shincad.sketch import external

        editor = self.editor  # type: ignore[attr-defined]
        shape = self.controller.display_shape  # type: ignore[attr-defined]
        face_ref = editor.face_ref
        if shape is None or not face_ref or face_ref.get("kind") != "face":
            return []
        index = refs.resolve_face_reference(shape, face_ref["selector"])
        plane = ws.sketch.plane
        pairs: list = []
        for edge in projection.project_shape_edges(shape, plane):
            if index in edge.faces:
                pairs += external.convert_sources_for_edge(shape, plane, edge.index, edge.curves)
        return pairs

    def _demo_begin_on_plane(self, feature_id: str) -> None:
        editor = self.editor  # type: ignore[attr-defined]
        if editor is None or editor.active:
            raise DemoError("請先結束目前的草圖")
        if not editor.begin_on_reference_plane(feature_id):
            raise DemoError("基準面無法開始草圖（建構失敗或被抑制）")

    def _demo_view(self, name: str) -> None:
        self.action(f"view_actions.{name}").trigger()  # type: ignore[attr-defined]
