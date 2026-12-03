"""外部參考 between components (top-down design): a sketch of one part references geometry of another component.

The reference is stored in the sketch of the *part file* (``{"type": "asm_ref", ...}``, see ``sketch.asm_ref``): the
persistent selector of the edge in the source part, which component it is, and the geometry as it is in the owner
part's coordinates. When the source component moves or its part changes, :func:`update_part` recomputes the geometry
(the sketch follows on the next rebuild); a reference can be 鎖定 (frozen) or 中斷 (broken: the sketch entity stays as
plain geometry, nothing drives it any more).

Commands here work on the part files of the assembly's components (``ext_ref_*``); the part window that edits a
component in place does the same through its own session (``AssemblyContext``, see ``in_context``).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cadquery
import numpy as np

from shincad.assembly import ext_faces, filesnap, nested
from shincad.assembly import poses as P
from shincad.assembly.commands import _assembly, _commit, _component
from shincad.assembly.library import library
from shincad.assembly.model import Assembly
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.kernel import references as refs
from shincad.kernel.references import StaleReferenceError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = [
    "ExtRefError", "RefChange", "list_part_refs", "local_geometry", "make_source", "refresh_source", "register_commands",
    "transform_geom", "update_part",
]

LOCAL_KINDS = ("edge", "vertex", "edge_center")
_TOL = 1e-6


class ExtRefError(ValueError):
    """An external reference that cannot be made or followed (zh-TW message)."""


def _p(p: Any) -> list[float]:
    return [float(p.x), float(p.y), float(p.z)] if hasattr(p, "x") else [float(c) for c in p]


def local_geometry(shape: cadquery.Shape, source: dict) -> dict:
    """The referenced geometry in the coordinates of the part it belongs to; ``ExtRefError`` when it cannot be found."""
    local = source.get("local")
    try:
        index = refs.resolve_edge_reference(shape, source["selector"])
    except StaleReferenceError as exc:
        raise ExtRefError(f"找不到來源零件上的邊線：{exc}") from None
    edge = shape.Edges()[index]
    kind = edge.geomType()
    if local == "vertex":
        near = source.get("near", [0, 0, 0])
        ends = [_p(edge.startPoint()), _p(edge.endPoint())]
        return {"t": "point", "p": min(ends, key=lambda q: math.dist(q, near))}
    if local == "edge_center":
        if kind != "CIRCLE":
            raise ExtRefError("來源邊線已不是圓形，沒有圓心")
        return {"t": "point", "p": _p(edge.arcCenter())}
    if kind == "LINE":
        return {"t": "line", "a": _p(edge.startPoint()), "b": _p(edge.endPoint())}
    if kind == "CIRCLE":
        normal = edge.normal()
        start, end = _p(edge.startPoint()), _p(edge.endPoint())
        if math.dist(start, end) < _TOL:
            return {"t": "circle", "c": _p(edge.arcCenter()), "n": _p(normal), "r": float(edge.radius())}
        return {"t": "arc", "s": start, "m": _p(edge.positionAt(0.5)), "e": end}
    raise ExtRefError("只能參考直線、圓與圓弧邊線（可改選它的端點或圓心）")


def transform_geom(geom: dict, matrix: np.ndarray) -> dict:
    """``geom`` with every point moved by the 4x4 ``matrix`` (directions only rotate)."""
    rot, move = matrix[:3, :3], matrix[:3, 3]

    def point(q: Any) -> list[float]:
        return [float(c) for c in rot @ np.asarray(q, dtype=float) + move]

    out: dict[str, Any] = {"t": geom["t"]}
    for key, value in geom.items():
        if key == "t":
            continue
        if key == "n":
            out[key] = [float(c) for c in rot @ np.asarray(value, dtype=float)]
        elif key in ("p", "a", "b", "c", "s", "m", "e"):
            out[key] = point(value)
        else:
            out[key] = value
    return out


def _relative_pose(assembly: Assembly, owner_id: str, source_id: str) -> np.ndarray:
    owner = nested.world_pose(assembly, owner_id)
    other = nested.world_pose(assembly, source_id)
    if owner is None or other is None:
        raise ExtRefError("找不到零組件的位置")
    return P.inverse(owner) @ other


def make_source(assembly: Assembly, owner_id: str, source_id: str, local: str, index: int) -> dict:
    """The ``asm_ref`` source record for edge ``index`` of component ``source_id``'s part, seen from component ``owner_id``."""
    if local not in LOCAL_KINDS:
        raise ExtRefError(f"local 必須是 {'、'.join(LOCAL_KINDS)}")
    if owner_id == source_id:
        raise ExtRefError("外部參考必須指向另一個零組件")
    record = nested.component_record(assembly, source_id)
    shape, error = library.load(record.part_path, record.config)
    if shape is None:
        raise ExtRefError(error or "來源零組件沒有實體")
    edges = shape.Edges()
    if not 0 <= index < len(edges):
        raise ExtRefError(f"邊編號 {index} 超出範圍 [0, {len(edges) - 1}]")
    source: dict[str, Any] = {
        "type": "asm_ref", "local": local, "component": source_id, "component_name": record.name,
        "part": record.part_path, "config": record.config, "selector": refs.edge_reference(shape, index),
    }
    if local == "vertex":
        # a vertex is described as the end of an edge, like the part's own vertex references
        source["near"] = _p(edges[index].startPoint())
    source["geom"] = transform_geom(local_geometry(shape, source), _relative_pose(assembly, owner_id, source_id))
    return source


def make_vertex_source(assembly: Assembly, owner_id: str, source_id: str, edge_index: int, end: str) -> dict:
    """A vertex of the source part: the ``"start"`` or ``"end"`` of edge ``edge_index``."""
    record = nested.component_record(assembly, source_id)
    shape, error = library.load(record.part_path, record.config)
    if shape is None:
        raise ExtRefError(error or "來源零組件沒有實體")
    edge = shape.Edges()[edge_index]
    source = make_source(assembly, owner_id, source_id, "vertex", edge_index)
    source["near"] = _p(edge.startPoint() if end == "start" else edge.endPoint())
    source["geom"] = transform_geom(local_geometry(shape, source), _relative_pose(assembly, owner_id, source_id))
    return source


def _same(a: dict, b: dict) -> bool:
    if a.get("t") != b.get("t"):
        return False
    for key in a:
        if key == "t":
            continue
        va, vb = a[key], b.get(key)
        if isinstance(va, list):
            if vb is None or any(abs(x - y) > _TOL for x, y in zip(va, vb)):
                return False
        elif va != vb and (not isinstance(va, float) or abs(va - (vb or 0.0)) > _TOL):
            return False
    return True


def refresh_source(assembly: Assembly, owner_id: str, source: dict) -> dict | None:
    """``source`` with ``geom`` recomputed from where the source component is now; ``None`` when it cannot be found."""
    try:
        record = nested.component_record(assembly, source["component"])
    except KeyError:
        return None
    if record.suppressed:
        return None
    shape, _ = library.load(record.part_path, record.config)
    if shape is None:
        return None
    try:
        geom = transform_geom(local_geometry(shape, source), _relative_pose(assembly, owner_id, source["component"]))
    except ExtRefError:
        return None
    return {**source, "geom": geom}


# -- the references of a part ------------------------------------------------------------------------------


@dataclass
class RefChange:
    feature_id: str
    feature_name: str
    entity_id: str
    #: "moved" | "broken" | "unchanged" | "locked" | "kept_broken"
    state: str
    source: dict


def list_part_refs(part: Any) -> list[tuple[Any, dict]]:
    """``(sketch feature, externals item)`` of every ``asm_ref`` in the sketches of ``part``."""
    found: list[tuple[Any, dict]] = []
    for feature in part.features:
        sketch = feature.params.get("sketch") if feature.type == "sketch" else None
        if not isinstance(sketch, dict):
            continue
        for item in sketch.get("externals", []):
            if isinstance(item, dict) and item.get("source", {}).get("type") == "asm_ref":
                found.append((feature, item))
    return found


def update_part(session: Any, part_id: str, assembly: Assembly, owner_id: str, *, apply: bool = True) -> list[RefChange]:
    """Recompute every 外部參考 of the part; with ``apply`` the changed sketches are written through ``session``
    (undoable ``feature_edit``) and the part rebuilds. Locked references are left alone; one whose source is gone
    becomes ``broken`` (it keeps its last geometry)."""
    part = next(p for p in session.document.parts if p.id == part_id)
    changes: list[RefChange] = []
    edits: dict[str, dict] = {}
    for feature, item in list_part_refs(part):
        source = item["source"]
        if source.get("locked"):
            changes.append(RefChange(feature.id, feature.name, item["id"], "locked", source))
            continue
        fresh = refresh_source(assembly, owner_id, source)
        if fresh is None:
            if source.get("broken"):
                changes.append(RefChange(feature.id, feature.name, item["id"], "kept_broken", source))
                continue
            new = {**source, "broken": True}
            state = "broken"
        else:
            fresh.pop("broken", None)
            if _same(fresh["geom"], source["geom"]) and not source.get("broken"):
                changes.append(RefChange(feature.id, feature.name, item["id"], "unchanged", source))
                continue
            new, state = fresh, "moved"
        edit = edits.setdefault(feature.id, copy.deepcopy(feature.params["sketch"]))
        for entry in edit["externals"]:
            if entry["id"] == item["id"]:
                entry["source"] = new
        changes.append(RefChange(feature.id, feature.name, item["id"], state, new))
    face_edits = _follow_faces(part, assembly, owner_id, changes, edits)
    if apply:
        for feature_id in dict.fromkeys([*edits, *face_edits]):
            params: dict[str, Any] = {}
            if feature_id in edits:
                params["sketch"] = edits[feature_id]
            params.update(face_edits.get(feature_id, {}))
            result = session.execute("feature_edit", {"part_id": part_id, "feature_id": feature_id, "params": params})
            if not result.ok:
                raise ExtRefError(result.message)
    return changes


def _follow_faces(part: Any, assembly: Assembly, owner_id: str, changes: list[RefChange], sketches: dict[str, dict]) -> dict[str, dict]:
    """Recompute the face references (sketch on a face of another component, plane offset from one); the new
    parameters per feature. A sketch that follows also gets its stored plane moved (into ``sketches``)."""
    out: dict[str, dict] = {}
    for feature, slot, ref in ext_faces.list_face_refs(part):
        if ref.get("locked") or ref.get("detached"):
            changes.append(RefChange(feature.id, feature.name, slot, "locked" if ref.get("locked") else "kept_broken", ref))
            continue
        fresh = ext_faces.refresh_face_source(assembly, owner_id, ref)
        if fresh is None:
            if ref.get("broken"):
                changes.append(RefChange(feature.id, feature.name, slot, "kept_broken", ref))
                continue
            new, state = {**ref, "broken": True}, "broken"
        else:
            fresh.pop("broken", None)
            if ext_faces.frame_matches(fresh["frame"], ref["frame"]) and not ref.get("broken"):
                changes.append(RefChange(feature.id, feature.name, slot, "unchanged", ref))
                continue
            new, state = fresh, "moved"
        out.setdefault(feature.id, {})[slot] = new
        if feature.type == "sketch" and state == "moved":
            sketch = sketches.setdefault(feature.id, copy.deepcopy(feature.params["sketch"]))
            sketch["plane"] = {k: list(v) for k, v in new["frame"].items()}
        changes.append(RefChange(feature.id, feature.name, slot, state, new))
    return out


# -- commands on the part files -------------------------------------------------------------------------------


def _part_path(assembly: Assembly, component_id: str) -> tuple[Any, Path]:
    record = _component(assembly, component_id)
    if nested.is_subassembly(record.part_path):
        raise CommandError(f"零組件「{record.name}」是子組合件，不能有外部參考")
    return record, Path(record.part_path)


def _with_part_file(document: "Document", assembly: Assembly, path: Path, work):  # type: ignore[no-untyped-def]
    """Load the part file, run ``work(session, part)``, save when it reports a change (``(result, changed)``).

    The file is written through ``filesnap`` so the assembly's undo brings it back; the caller commits ``assembly``.
    """
    from shincad.core.fileio import load_document, save_document
    from shincad.core.session import Session

    part_document = load_document(path)
    session = Session(part_document)
    result, changed = work(session, part_document.parts[0])
    if changed:
        filesnap.write_file(document, assembly, path, lambda target: save_document(part_document, target))
    return result


def _change_dict(c: RefChange, owner: str) -> dict:
    return {
        "owner": owner, "feature_id": c.feature_id, "sketch": c.feature_name, "entity_id": c.entity_id, "state": c.state,
        "source_component": c.source.get("component"), "local": c.source.get("local"),
    }


def _cmd_ext_ref_list(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    out: list[dict] = []
    for component in assembly.components:
        if component.suppressed or nested.is_subassembly(component.part_path) or (params.get("owner") and params["owner"] != component.id):
            continue
        try:
            from shincad.core.fileio import load_document

            part = load_document(component.part_path).parts[0]
        except Exception:  # noqa: BLE001  (an unreadable part has no references to list)
            continue
        for feature, item in list_part_refs(part):
            source = item["source"]
            fresh = None if source.get("locked") or source.get("broken") else refresh_source(assembly, component.id, source)
            state = "locked" if source.get("locked") else "broken" if source.get("broken") or fresh is None else (
                "out_of_date" if not _same(fresh["geom"], source["geom"]) else "ok"
            )
            out.append({
                "owner": component.id, "owner_name": component.name, "feature_id": feature.id, "sketch": feature.name,
                "entity_id": item["id"], "source_component": source.get("component"), "source_name": source.get("component_name"),
                "local": source.get("local"), "state": state,
            })
        for feature, slot, ref in ext_faces.list_face_refs(part):
            fresh = None if ref.get("locked") or ref.get("broken") or ref.get("detached") else ext_faces.refresh_face_source(assembly, component.id, ref)
            state = "locked" if ref.get("locked") else "broken" if ref.get("broken") or ref.get("detached") or fresh is None else (
                "out_of_date" if not ext_faces.frame_matches(fresh["frame"], ref["frame"]) else "ok"
            )
            out.append({
                "owner": component.id, "owner_name": component.name, "feature_id": feature.id, "sketch": feature.name,
                "entity_id": slot, "source_component": ref.get("component"), "source_name": ref.get("component_name"),
                "local": "face", "state": state, "feature_type": feature.type,
            })
    return {"references": out}


def _cmd_ext_ref_update(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    owners = [params["owner"]] if params.get("owner") else [c.id for c in assembly.components if not c.suppressed and not nested.is_subassembly(c.part_path)]
    changes: list[dict] = []
    for owner in owners:
        record, path = _part_path(assembly, owner)
        if not path.is_file():
            continue

        def work(session, part, owner=owner):  # type: ignore[no-untyped-def]
            found = update_part(session, part.id, assembly, owner)
            return found, any(c.state in ("moved", "broken") for c in found)

        changes.extend(_change_dict(c, owner) for c in _with_part_file(document, assembly, path, work))
    if any(c["state"] in ("moved", "broken") for c in changes):
        _commit(document, assembly)
    return {"updated": sum(1 for c in changes if c["state"] in ("moved", "broken")), "changes": changes}


def _edit_ref(document: "Document", params: dict, fn, face_fn=None):  # type: ignore[no-untyped-def]
    """Edit one external reference of an owner's part file: an edge reference of a sketch (``fn(sketch, entry)``) or
    a face reference (``face_fn(feature, slot, ref)`` returns the new parameters of the feature)."""
    assembly = _assembly(document)
    record, path = _part_path(assembly, params["owner"])

    def work(session, part):  # type: ignore[no-untyped-def]
        feature = next((f for f in part.features if f.id == params["feature_id"]), None)
        slot = ext_faces.SLOTS.get(feature.type) if feature is not None else None
        if feature is not None and slot == params["entity_id"] and isinstance(feature.params.get(slot), dict) and feature.params[slot].get("kind") == ext_faces.KIND:
            if face_fn is None:
                raise CommandError("這個動作不適用於面的外部參考")
            result, new_params = face_fn(feature, slot, copy.deepcopy(feature.params[slot]))
            res = session.execute("feature_edit", {"part_id": part.id, "feature_id": feature.id, "params": new_params})
            if not res.ok:
                raise CommandError(res.message)
            return result, True
        if feature is None or feature.type != "sketch":
            raise CommandError(f"零件「{record.name}」沒有草圖特徵 '{params['feature_id']}'")
        sketch = copy.deepcopy(feature.params["sketch"])
        entry = next((e for e in sketch.get("externals", []) if e["id"] == params["entity_id"] and e["source"].get("type") == "asm_ref"), None)
        if entry is None:
            raise CommandError(f"草圖「{feature.name}」裡沒有外部參考圖元 '{params['entity_id']}'")
        result = fn(sketch, entry)
        res = session.execute("feature_edit", {"part_id": part.id, "feature_id": feature.id, "params": {"sketch": sketch}})
        if not res.ok:
            raise CommandError(res.message)
        return result, True

    result = _with_part_file(document, assembly, path, work)
    _commit(document, assembly)
    return result


def _cmd_ext_ref_lock(document: "Document", params: dict) -> dict:
    locked = bool(params["locked"])

    def fn(sketch, entry):  # type: ignore[no-untyped-def]
        if locked:
            entry["source"]["locked"] = True
        else:
            entry["source"].pop("locked", None)
        return {"locked": locked}

    def face_fn(feature, slot, ref):  # type: ignore[no-untyped-def]
        if locked:
            ref["locked"] = True
        else:
            ref.pop("locked", None)
        return {"locked": locked}, {slot: ref}

    return _edit_ref(document, params, fn, face_fn)


def _cmd_ext_ref_break(document: "Document", params: dict) -> dict:
    def fn(sketch, entry):  # type: ignore[no-untyped-def]
        sketch["externals"] = [e for e in sketch["externals"] if e is not entry]
        if not sketch["externals"]:
            del sketch["externals"]
        return {"broken": params["entity_id"]}

    def face_fn(feature, slot, ref):  # type: ignore[no-untyped-def]
        if feature.type == "sketch":  # the sketch keeps its plane as an ordinary plane
            sketch = copy.deepcopy(feature.params["sketch"])
            sketch["plane"] = {k: list(v) for k, v in ref["frame"].items()}
            return {"broken": params["entity_id"]}, {"sketch": sketch, "face_ref": None}
        ref["detached"] = True  # a plane feature needs its base: it stays where it is, nothing drives it any more
        return {"broken": params["entity_id"]}, {slot: ref}

    return _edit_ref(document, params, fn, face_fn)


def _cmd_ext_ref_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    record, path = _part_path(assembly, params["owner"])
    try:
        if params["local"] == "vertex" and params.get("vertex_end"):
            source = make_vertex_source(assembly, params["owner"], params["source_component"], params["index"], params["vertex_end"])
        else:
            source = make_source(assembly, params["owner"], params["source_component"], params["local"], params["index"])
    except (ExtRefError, KeyError) as exc:
        raise CommandError(str(exc.args[0] if isinstance(exc, KeyError) else exc)) from None

    def work(session, part):  # type: ignore[no-untyped-def]
        from shincad.sketch.asm_ref import resolve_asm_ref
        from shincad.sketch.features import effective_sketch_data
        from shincad.sketch.model import Sketch

        feature = next((f for f in part.features if f.id == params["sketch"] or f.name == params["sketch"]), None)
        if feature is None or feature.type != "sketch":
            raise CommandError(f"零件「{record.name}」沒有草圖「{params['sketch']}」")
        model = Sketch.from_dict(effective_sketch_data(feature.params, part.resolved.get(feature.id)))
        geometry = resolve_asm_ref(source, model.plane)
        entity = model.add_external(geometry, source, convert=bool(params.get("convert", False)))
        res = session.execute("feature_edit", {"part_id": part.id, "feature_id": feature.id, "params": {"sketch": model.to_dict()}})
        if not res.ok:
            raise CommandError(res.message)
        return {"sketch": feature.name, "entity_id": entity}, True

    result = _with_part_file(document, assembly, path, work)
    _commit(document, assembly)
    return result


def _cmd_ext_ref_add_face(document: "Document", params: dict) -> dict:
    """A sketch on a face of another component, or a plane offset from it (in the owner's part file)."""
    assembly = _assembly(document)
    record, path = _part_path(assembly, params["owner"])
    try:
        ref = ext_faces.make_face_source(assembly, params["owner"], params["source_component"], params["face"])
    except (ext_faces.FaceRefError, KeyError) as exc:
        raise CommandError(str(exc.args[0] if isinstance(exc, KeyError) else exc)) from None
    as_plane = params["as"] == "offset_plane"
    offset = float(params.get("offset", 0.0))
    if as_plane and offset < 0:
        raise CommandError("偏移距離不可為負數（要朝反側請勾反向 flip）")

    def work(session, part):  # type: ignore[no-untyped-def]
        try:
            return ext_faces.add_face_feature(session, part, ref, params["as"], offset, bool(params.get("flip")), params.get("name", "")), True
        except ext_faces.FaceRefError as exc:
            raise CommandError(str(exc)) from None

    result = _with_part_file(document, assembly, path, work)
    _commit(document, assembly)
    return result


_OWNER = {"type": "string", "description": "擁有草圖的零組件 id（編輯它的零件檔）"}
_REF_ID = {
    "owner": _OWNER, "feature_id": {"type": "string", "description": "草圖特徵 id"},
    "entity_id": {"type": "string", "description": "草圖裡外部參考圖元的 id（ext_ref_list 列出）；面的外部參考填 face_ref（草圖）或 base（基準面）"},
}


def register_commands(registry: CommandRegistry) -> None:
    specs = [
        CommandSpec(
            name="ext_ref_list",
            description=(
                "列出組合件裡的外部參考（零件的草圖參考到另一個零組件的邊線／頂點／圓心）。state：ok、out_of_date（來源動了、還沒更新）、"
                "locked（鎖定）、broken（來源找不到）。owner 省略＝所有零組件。只讀。"
            ),
            label="列出外部參考",
            schema={"type": "object", "properties": {"owner": _OWNER}},
            handler=_cmd_ext_ref_list, assembly_only=True,
        ),
        CommandSpec(
            name="ext_ref_update",
            description=(
                "更新外部參考：來源零組件移動或改變後，重新計算它在擁有零件座標裡的位置並寫回零件檔（草圖跟著更新）。"
                "鎖定的不更新；來源找不到的標為 broken。這會改寫零件檔，不能用組合件的復原還原。owner 省略＝所有零組件。"
            ),
            label="更新外部參考",
            schema={"type": "object", "properties": {"owner": _OWNER}},
            handler=_cmd_ext_ref_update, assembly_only=True,
        ),
        CommandSpec(
            name="ext_ref_lock",
            description="鎖定／解除鎖定外部參考：鎖定後來源移動也不更新。會改寫零件檔。",
            label="鎖定外部參考",
            schema={"type": "object", "properties": {**_REF_ID, "locked": {"type": "boolean", "default": True}}, "required": ["owner", "feature_id", "entity_id"]},
            handler=_cmd_ext_ref_lock, assembly_only=True,
        ),
        CommandSpec(
            name="ext_ref_break",
            description="中斷外部參考：圖元留在草圖裡成為一般圖元，不再跟著來源零組件。會改寫零件檔。",
            label="中斷外部參考",
            schema={"type": "object", "properties": _REF_ID, "required": ["owner", "feature_id", "entity_id"]},
            handler=_cmd_ext_ref_break, assembly_only=True,
        ),
        CommandSpec(
            name="ext_ref_add",
            description=(
                "在零組件 owner 的零件草圖裡加一個外部參考，指向另一個零組件 source_component 的邊線（local=edge，index＝邊編號）、"
                "邊的端點（local=vertex，index＝邊編號，vertex_end＝start／end）或圓形邊的圓心（local=edge_center）。convert=true＝轉換圖元（一般幾何、連動）。"
                "會改寫零件檔。"
            ),
            label="加入外部參考",
            schema={
                "type": "object",
                "properties": {
                    "owner": _OWNER, "sketch": {"type": "string", "description": "草圖特徵 id 或名稱"},
                    "source_component": {"type": "string", "description": "被參考的零組件 id"},
                    "local": {"type": "string", "enum": list(LOCAL_KINDS)}, "index": {"type": "integer", "minimum": 0, "description": "來源零件的邊編號"},
                    "vertex_end": {"type": "string", "enum": ["start", "end"]}, "convert": {"type": "boolean", "default": False},
                },
                "required": ["owner", "sketch", "source_component", "local", "index"],
            },
            handler=_cmd_ext_ref_add, assembly_only=True,
        ),
        CommandSpec(
            name="ext_ref_add_face",
            description=(
                "外部參考到另一個零組件的「面」（上而下設計）：在零組件 owner 的零件檔裡，以 source_component 的平面 face（面編號）建立"
                "一張面上的草圖（as=sketch，草圖的平面跟著那個面）或一個從那個面偏移 offset mm 的基準面（as=offset_plane）。"
                "來源零組件移動或改變後，用 ext_ref_update 更新；也可以 ext_ref_lock 鎖定、ext_ref_break 中斷（entity_id 填 ext_ref_list 回報的 face_ref 或 base）。"
                "會改寫零件檔，但可以用組合件的復原還原。"
            ),
            label="加入面的外部參考",
            schema={
                "type": "object",
                "properties": {
                    "owner": {"type": "string", "description": "擁有新草圖／基準面的零組件 id（編輯它的零件檔）"},
                    "source_component": {"type": "string", "description": "被參考的零組件 id"},
                    "face": {"type": "integer", "minimum": 0, "description": "來源零件的面編號（必須是平面）"},
                    "as": {"type": "string", "enum": ["sketch", "offset_plane"], "default": "sketch", "description": "sketch＝面上的草圖；offset_plane＝從面偏移的基準面"},
                    "offset": {"type": "number", "default": 0, "description": "as=offset_plane 的偏移距離 (mm，沿面的法向)"},
                    "flip": {"type": "boolean", "default": False, "description": "偏移朝法向反側"},
                    "name": {"type": "string", "description": "新特徵的名稱（選填）"},
                },
                "required": ["owner", "source_component", "face"],
            },
            handler=_cmd_ext_ref_add_face, assembly_only=True,
        ),
    ]
    for spec in specs:
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
