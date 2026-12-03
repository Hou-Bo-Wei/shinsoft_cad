"""Top-down design: 在組合件中編輯零件 (edit in context) and 插入新零件 (a new part made inside the assembly).

``AssemblyContext`` is what a part window needs while it edits one component of an assembly in place: the other
components in the coordinates of the part being edited (drawn translucent, and their edges / vertices offered to the
sketch as 外部參考) and the means to follow them when they move (``update_sources``). ``component_new_part`` creates
a new part file, places it on a picked plane or face and mates its top plane there.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cadquery
import numpy as np

from shincad.assembly import ext_refs, nested
from shincad.assembly import poses as P
from shincad.assembly.commands import _assembly, _cmd_mate_add, _commit, _component, _solved
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, Component
from shincad.assembly.problem import world_shape
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.kernel import references as refs
from shincad.kernel.references import PlaneFrame, StaleReferenceError
from shincad.kernel.topology import list_faces

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["AssemblyContext", "register_commands"]

#: A context offers at most this many edges of the other components (a sketch only needs the nearby ones).
MAX_CONTEXT_EDGES = 3000


class AssemblyContext:
    """Component ``owner_id`` of the assembly ``document`` (an assembly Document), seen from inside its part."""

    def __init__(self, document: Any, owner_id: str) -> None:
        self.document = document
        self.owner_id = owner_id
        self._cache: dict[str, Any] = {}

    @property
    def assembly(self) -> Assembly:
        return Assembly.from_dict(self.document.assembly_data)

    def owner_name(self) -> str:
        return self.assembly.component(self.owner_id).name

    def invalidate(self) -> None:
        self._cache.clear()

    def others(self) -> list[tuple[str, str, cadquery.Shape, np.ndarray]]:
        """``(id, name, shape, pose in the owner part's coordinates)`` of the other drawn components."""
        assembly = self.assembly
        owner = nested.world_pose(assembly, self.owner_id)
        if owner is None:
            return []
        out = []
        for component in assembly.components:
            if component.id == self.owner_id or component.suppressed or nested.is_subassembly(component.part_path):
                continue
            shape, _ = library.load(component.part_path, component.config)
            pose = nested.world_pose(assembly, component.id)
            if shape is not None and pose is not None:
                out.append((component.id, component.name, shape, P.inverse(owner) @ pose))
        return out

    def items(self, plane: Any) -> list:
        """Pickable 外部參考 items for a sketch on ``plane`` (the owner part's coordinates): edges, their ends and circle centres."""
        from shincad.sketch.external import ExternalItem, ExternalReferenceError, _edge_geometry

        assembly = self.assembly
        found: list = []
        budget = MAX_CONTEXT_EDGES
        for cid, name, shape, rel in self.others():
            for index, edge in enumerate(shape.Edges()):
                if budget <= 0:
                    return found
                budget -= 1
                kind = edge.geomType()
                if kind not in ("LINE", "CIRCLE"):
                    continue
                moved = world_shape(edge, rel)
                try:
                    geometry = _edge_geometry(plane, moved)
                except ExternalReferenceError:
                    continue
                label = f"零組件「{name}」的邊線"
                if geometry[0] != "point":
                    found.append(ExternalItem(
                        f"ctx_{cid}_e{index}", label, geometry,
                        lambda c=cid, i=index: ext_refs.make_source(assembly, self.owner_id, c, "edge", i),
                    ))
                ends = (("start", edge.startPoint()), ("end", edge.endPoint()))
                for end, point in ends:
                    q = (rel[:3, :3] @ np.array([point.x, point.y, point.z])) + rel[:3, 3]
                    found.append(ExternalItem(
                        f"ctx_{cid}_v{index}{end[0]}", f"零組件「{name}」的頂點", ("point", plane.to_2d(tuple(float(c) for c in q))),
                        lambda c=cid, i=index, e=end: ext_refs.make_vertex_source(assembly, self.owner_id, c, i, e),
                    ))
                if kind == "CIRCLE":
                    centre = edge.arcCenter()
                    q = (rel[:3, :3] @ np.array([centre.x, centre.y, centre.z])) + rel[:3, 3]
                    found.append(ExternalItem(
                        f"ctx_{cid}_c{index}", f"零組件「{name}」的圓心", ("point", plane.to_2d(tuple(float(c) for c in q))),
                        lambda c=cid, i=index: ext_refs.make_source(assembly, self.owner_id, c, "edge_center", i),
                    ))
        return found

    def add_face_reference(
        self, session: Any, part: Any, source_id: str, face: int, kind: str = "sketch", offset: float = 0.0, flip: bool = False,
    ) -> dict:
        """A sketch on face ``face`` of another component (``kind="sketch"``) or a plane offset from it, added to the part
        that is open in its own window (undoable there; the file is not touched)."""
        from shincad.assembly import ext_faces

        try:
            ref = ext_faces.make_face_source(self.assembly, self.owner_id, source_id, face)
            return ext_faces.add_face_feature(session, part, ref, kind, offset, flip)
        except ext_faces.FaceRefError as exc:
            raise CommandError(str(exc)) from None

    def update_sources(self, session: Any, part_id: str) -> list[ext_refs.RefChange]:
        """Follow the components the part's sketches reference (undoable ``feature_edit`` steps; locked ones stay)."""
        self.invalidate()
        return ext_refs.update_part(session, part_id, self.assembly, self.owner_id)


# -- 插入新零件 ----------------------------------------------------------------------------------------------


def _frame_of_pick(assembly: Assembly, pick: dict) -> tuple[np.ndarray, dict]:
    """World pose (x, y, z = normal, origin) of the picked plane or planar face, and the mate reference for it."""
    kind = pick.get("kind", "plane")
    component_id = pick.get("component")
    pose = np.eye(4)
    if component_id:
        record = _component(assembly, component_id)
        world = nested.world_pose(assembly, component_id)
        if world is None:
            raise CommandError(f"找不到零組件「{record.name}」的位置")
        pose = world
    if kind == "plane":
        name = pick.get("name")
        if name not in ("top", "front", "right"):
            raise CommandError("plane 需要 name：top／front／right")
        frame = refs.standard_plane_frame(name)
        spec = {"kind": "plane", "name": name, **({"component": component_id} if component_id else {})}
    elif kind == "face":
        if not component_id or "index" not in pick:
            raise CommandError("face 需要 component 與 index")
        record = _component(assembly, component_id)
        shape, error = library.load(record.part_path, record.config)
        if shape is None:
            raise CommandError(error)
        try:
            base = refs.face_plane_frame(shape, int(pick["index"]))
        except StaleReferenceError as exc:
            raise CommandError(str(exc)) from None
        center = list_faces(shape)[int(pick["index"])].center
        frame = PlaneFrame(tuple(float(c) for c in center), base.x_dir, base.y_dir)  # type: ignore[arg-type]
        spec = {"kind": "face", "component": component_id, "index": int(pick["index"])}
    else:
        raise CommandError("plane 的 kind 必須是 plane（基準面）或 face（平面）")
    local = np.eye(4)
    local[:3, 0], local[:3, 1], local[:3, 2] = frame.x_dir, frame.y_dir, frame.normal
    local[:3, 3] = frame.origin
    return pose @ local, spec


def _cmd_component_new_part(document: "Document", params: dict) -> dict:
    from shincad.core.document import Document as PartDocument
    from shincad.core.fileio import save_document
    from shincad.core.session import Session
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    assembly = _assembly(document)
    name = params["name"].strip()
    if not name:
        raise CommandError("零件名稱不可只有空白")
    if params.get("path"):
        path = Path(params["path"])
    else:
        base = document.runtime.get("asm_path")
        if not base:
            raise CommandError("請指定 path（新零件檔的完整路徑），或先儲存組合件")
        path = Path(base).parent / f"{name}.shcad"
    if path.suffix.lower() != ".shcad":
        raise CommandError("新零件檔必須是 .shcad")
    if path.exists():
        raise CommandError(f"檔案已存在：'{path}'")
    pose, spec = _frame_of_pick(assembly, params["plane"])
    pose = pose.copy()
    pose[:3, 3] += pose[:3, 2] * float(params.get("offset", 0.0))

    part_document = PartDocument(name=name)
    session = Session(part_document)
    created = session.execute("part_create", {"name": name})
    if not created.ok:
        raise CommandError(created.message)
    if params.get("sketch", True):
        added = session.execute("feature_add", {
            "part_id": created.data["part_id"], "type": "sketch", "name": "草圖1",
            "params": {"sketch": Sketch(SketchPlane.named("top")).to_dict()},
        })
        if not added.ok:
            raise CommandError(added.message)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_document(part_document, path)

    # a new part has no solid yet, so it is added directly (``component_insert`` insists on a shape)
    component = Component(
        id=document.new_id("comp"), name=name, part_path=str(path.resolve()), transform=P.to_list(pose), fixed=not assembly.components,
    )
    assembly.components.append(component)
    _commit(document, assembly)
    _solved(document)
    data = {"component_id": component.id, "name": component.name}
    out = {"component_id": data["component_id"], "path": str(path), "name": data["name"]}
    if params.get("mate", True) and not float(params.get("offset", 0.0)):
        try:
            mate = _cmd_mate_add(document, {"type": "coincident", "refs": [{"kind": "plane", "component": data["component_id"], "name": "top"}, spec]})
            out["mate_id"] = mate["mate_id"]
        except CommandError:
            pass  # the part sits where it was asked to; the mate is a convenience
    return out


def register_commands(registry: CommandRegistry) -> None:
    spec = CommandSpec(
        name="component_new_part",
        description=(
            "插入新零件（由上而下設計）：在組合件裡建立一個新的零件檔（.shcad），放在選取的基準面或平面上（新零件的上視基準面與它重合，並加重合結合），"
            "並預設附一張空白草圖。plane：{kind: plane, name: top／front／right, component?} 或 {kind: face, component, index}；"
            "offset：沿法向偏移 mm；path：新零件檔路徑（省略＝與組合件同資料夾、檔名＝name）。"
            "之後用「編輯零件」在組合件中畫草圖，草圖可參考其他零組件的幾何（外部參考）。"
        ),
        label="插入新零件",
        schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "description": "零件名稱"},
                "plane": {"type": "object", "description": "放置的基準面或平面：{kind: plane, name, component?} 或 {kind: face, component, index}"},
                "path": {"type": "string", "description": "新零件檔（.shcad）完整路徑"},
                "offset": {"type": "number", "default": 0, "description": "沿平面法向偏移 (mm)"},
                "sketch": {"type": "boolean", "default": True, "description": "附一張空白草圖"},
                "mate": {"type": "boolean", "default": True, "description": "加重合結合（有偏移時不加）"},
            },
            "required": ["name", "plane"],
        },
        handler=_cmd_component_new_part, assembly_only=True,
    )
    try:
        registry.register(spec)
    except DuplicateCommandError:
        pass
