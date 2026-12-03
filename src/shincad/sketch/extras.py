"""Sketch pictures (草圖圖片) and sketch blocks (草圖區塊): data kept next to the sketch geometry.

A *picture* is an image placed on the sketch plane for tracing; it is data only (never part of a profile)::

    {"id": "pic1", "name": "...", "format": "png"|"jpg", "data": <base64>, "x": mm, "y": mm,   # centre
     "width": mm, "height": mm, "angle": degrees, "opacity": 0..1, "visible": true}

A *block* is a reusable group of entities (points, lines, circles, arcs, splines, ellipses and text). Its definition
has its own little coordinate system and keeps the constraints and dimensions among its entities::

    {"id": "blk1", "name": "...", "entities": [<entity records as in the sketch dict, in block coordinates>],
     "constraints": [<constraint records as in the sketch dict>]}

The constraints are active while the block is edited (the geometry is solved against them and stored solved); an
instance is a rigid copy, so they hold in every instance without being solved again.

and an *instance* places it::

    {"id": "ins1", "block": "blk1", "anchor": <id of a point of the sketch>, "angle": degrees, "scale": factor}

The anchor is an ordinary sketch point, so an instance can be dimensioned and constrained like one; the instance
geometry itself is computed from the definition each time (:func:`expand`), so editing the block definition
changes every instance. Instances take part in profiles (the extrude uses them) but cannot be dimensioned
themselves, only moved by their anchor.
"""

from __future__ import annotations

import base64
import binascii
import copy
import math
import struct
from typing import TYPE_CHECKING, Any

from shincad.sketch.errors import SketchError

if TYPE_CHECKING:  # pragma: no cover
    from shincad.sketch.model import Sketch

__all__ = [
    "MAX_PICTURE_BYTES",
    "add_instance",
    "add_picture",
    "check_instances",
    "check_pictures",
    "edit_block",
    "expand",
    "explode_instance",
    "image_size",
    "make_block",
    "remove_block",
    "remove_instance",
    "remove_picture",
    "set_instance",
    "set_picture",
]

MAX_PICTURE_BYTES = 8 * 1024 * 1024
_PICTURE_KEYS = {"id", "name", "format", "data", "x", "y", "width", "height", "angle", "opacity", "visible"}
_EDITABLE_PICTURE_KEYS = {"name", "x", "y", "width", "height", "angle", "opacity", "visible"}
_BLOCK_KINDS = ("point", "line", "circle", "arc", "spline", "ellipse", "text")
# entity record keys that hold ids of other entities (renamed when an instance is expanded)
_REF_KEYS = {
    "line": ("p1", "p2"),
    "circle": ("center",),
    "arc": ("center", "start", "end"),
    "spline": ("points", "tangents"),
    "ellipse": ("center", "major", "minor", "major_axis", "minor_axis", "start", "end"),
    "text": ("anchor", "curve"),
}
_ID_PREFIX = {"line": "ln", "circle": "ci", "arc": "ar", "spline": "sp", "ellipse": "el", "text": "tx"}


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SketchError(f"{what}必須是有限數值，收到：{value!r}")
    return float(value)


def _next_id(existing: dict[str, Any], prefix: str) -> str:
    n = 1
    while f"{prefix}{n}" in existing:
        n += 1
    return f"{prefix}{n}"


# -- pictures ------------------------------------------------------------------------------------------------------


def image_size(data: bytes) -> tuple[int, int]:
    """Pixel size ``(width, height)`` of a PNG or JPEG image given as bytes (``SketchError`` otherwise)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2 : i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", data[i + 5 : i + 9])
                return int(width), int(height)
            i += 2 + length
    raise SketchError("圖片格式不支援（只支援 PNG 與 JPEG）")


def _format_of(data: bytes) -> str:
    return "png" if data[:4] == b"\x89PNG" else "jpg"


def _clean_picture(record: dict[str, Any]) -> dict[str, Any]:
    unknown = set(record) - _PICTURE_KEYS
    if unknown:
        raise SketchError(f"草圖圖片有未知的鍵：{sorted(unknown)}")
    out = dict(record)
    out["name"] = str(out.get("name") or "圖片")
    if out.get("format") not in ("png", "jpg"):
        raise SketchError("草圖圖片的 format 必須是 png 或 jpg")
    data = out.get("data")
    if not isinstance(data, str) or not data:
        raise SketchError("草圖圖片缺少 data（base64 影像）")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise SketchError("草圖圖片的 data 不是有效的 base64") from None
    if len(raw) > MAX_PICTURE_BYTES:
        raise SketchError(f"圖片太大（{len(raw) / 1048576:.1f} MB，上限 {MAX_PICTURE_BYTES // 1048576} MB）")
    for key in ("x", "y", "angle"):
        out[key] = _number(out.get(key, 0.0), f"圖片的 {key}")
    for key in ("width", "height"):
        out[key] = _number(out.get(key), f"圖片的 {key}")
        if out[key] <= 0.0:
            raise SketchError(f"圖片的 {key} 必須大於 0")
    out["opacity"] = _number(out.get("opacity", 0.5), "圖片的 opacity")
    if not 0.0 <= out["opacity"] <= 1.0:
        raise SketchError("圖片的 opacity 必須在 0 到 1 之間（0 全透明、1 不透明）")
    out["visible"] = bool(out.get("visible", True))
    return out


def check_pictures(records: Any) -> dict[str, dict[str, Any]]:
    """Validate the ``pictures`` list of a sketch dict; returns id -> record."""
    if not isinstance(records, list):
        raise SketchError(f"pictures 必須是 list，收到：{type(records).__name__}")
    out: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(records):
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]:
            raise SketchError(f"pictures[{index}] 必須是含 id 的物件")
        if record["id"] in out:
            raise SketchError(f"pictures[{index}] 的 id「{record['id']}」重複")
        out[record["id"]] = _clean_picture(record)
    return out


def add_picture(
    sketch: "Sketch", data: bytes, *, x: float = 0.0, y: float = 0.0, width: float | None = None,
    height: float | None = None, angle: float = 0.0, opacity: float = 0.5, name: str = "",
) -> str:
    """Put an image (PNG or JPEG bytes) on the sketch plane, centred at ``(x, y)``.

    With neither ``width`` nor ``height`` the picture is 100 mm wide; with one of them the other follows the image's
    aspect ratio. Returns the picture id.
    """
    if not data:
        raise SketchError("圖片檔是空的")
    px, py = image_size(data)
    if px <= 0 or py <= 0:
        raise SketchError("圖片尺寸無效")
    if width is None and height is None:
        width = 100.0
    if width is None:
        width = _number(height, "圖片高度") * px / py
    if height is None:
        height = width * py / px
    pictures = sketch._pictures
    pid = _next_id(pictures, "pic")
    record = _clean_picture({
        "id": pid, "name": name or f"圖片{len(pictures) + 1}", "format": _format_of(data),
        "data": base64.b64encode(data).decode("ascii"), "x": x, "y": y, "width": width, "height": height,
        "angle": angle, "opacity": opacity,
    })
    pictures[pid] = record
    return pid


def set_picture(sketch: "Sketch", picture_id: str, **changes: Any) -> None:
    """Change a picture's position, size, angle, opacity, name or visibility."""
    record = sketch._pictures.get(picture_id)
    if record is None:
        raise SketchError(f"找不到草圖圖片「{picture_id}」")
    unknown = set(changes) - _EDITABLE_PICTURE_KEYS
    if unknown:
        raise SketchError(f"草圖圖片不能改這些欄位：{sorted(unknown)}")
    sketch._pictures[picture_id] = _clean_picture({**record, **changes})


def remove_picture(sketch: "Sketch", picture_id: str) -> None:
    if picture_id not in sketch._pictures:
        raise SketchError(f"找不到草圖圖片「{picture_id}」")
    del sketch._pictures[picture_id]


# -- blocks ----------------------------------------------------------------------------------------------------------


def _transform(point: tuple[float, float], anchor: tuple[float, float], angle: float, scale: float) -> tuple[float, float]:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return (anchor[0] + scale * (c * point[0] - s * point[1]), anchor[1] + scale * (s * point[0] + c * point[1]))


def _check_block(record: Any, index: int) -> dict[str, Any]:
    if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]:
        raise SketchError(f"blocks[{index}] 必須是含 id 的物件")
    if set(record) - {"id", "name", "entities", "constraints"}:
        raise SketchError(f"blocks[{index}] 有未知的鍵")
    entities = record.get("entities")
    if not isinstance(entities, list) or not entities:
        raise SketchError(f"blocks[{index}] 的 entities 必須是非空清單")
    ids: set[str] = set()
    for item in entities:
        if not isinstance(item, dict) or item.get("kind") not in _BLOCK_KINDS or not isinstance(item.get("id"), str):
            raise SketchError(f"區塊「{record['id']}」只能含點、線、圓、圓弧、雲形線、橢圓與文字")
        if item["id"] in ids:
            raise SketchError(f"區塊「{record['id']}」的圖元 id「{item['id']}」重複")
        ids.add(item["id"])
    constraints = record.get("constraints", [])
    if not isinstance(constraints, list):
        raise SketchError(f"區塊「{record['id']}」的 constraints 必須是清單")
    seen: set[str] = set()
    for item in constraints:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("type"), str):
            raise SketchError(f"區塊「{record['id']}」的限制條件必須是含 id 與 type 的物件")
        if item["id"] in seen or item["id"] in ids:
            raise SketchError(f"區塊「{record['id']}」的限制條件 id「{item['id']}」重複")
        seen.add(item["id"])
        if not isinstance(item.get("refs"), list) or any(r not in ids for r in item["refs"]):
            raise SketchError(f"區塊「{record['id']}」的限制條件「{item['id']}」參照到區塊外的圖元")
    return {
        "id": record["id"], "name": str(record.get("name") or record["id"]), "entities": copy.deepcopy(entities),
        "constraints": copy.deepcopy(constraints),
    }


def check_blocks(records: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(records, list):
        raise SketchError(f"blocks 必須是 list，收到：{type(records).__name__}")
    out: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(records):
        block = _check_block(record, index)
        if block["id"] in out:
            raise SketchError(f"blocks[{index}] 的 id「{block['id']}」重複")
        out[block["id"]] = block
    return out


def check_instances(records: Any, sketch: "Sketch") -> dict[str, dict[str, Any]]:
    """Validate the ``instances`` list (the anchors and blocks must exist)."""
    if not isinstance(records, list):
        raise SketchError(f"instances 必須是 list，收到：{type(records).__name__}")
    out: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(records):
        if not isinstance(record, dict) or set(record) != {"id", "block", "anchor", "angle", "scale"}:
            raise SketchError(f"instances[{index}] 必須是 {{id, block, anchor, angle, scale}}")
        if record["id"] in out:
            raise SketchError(f"instances[{index}] 的 id「{record['id']}」重複")
        if record["block"] not in sketch._blocks:
            raise SketchError(f"instances[{index}] 的區塊「{record['block']}」不存在")
        anchor = sketch._entities.get(record["anchor"])
        if anchor is None or anchor.kind != "point":
            raise SketchError(f"instances[{index}] 的定位點「{record['anchor']}」必須是草圖中的點")
        scale = _number(record["scale"], "區塊的縮放")
        if scale <= 0.0:
            raise SketchError("區塊的縮放必須大於 0")
        out[record["id"]] = {
            "id": record["id"], "block": record["block"], "anchor": record["anchor"],
            "angle": _number(record["angle"], "區塊的角度"), "scale": scale,
        }
    return out


def _entity_xy(sketch: "Sketch", entity_id: str) -> tuple[float, float]:
    point = sketch._entities[entity_id]
    return (point.x, point.y)  # type: ignore[union-attr]


def make_block(sketch: "Sketch", entity_ids: list[str], name: str = "", origin: tuple[float, float] | None = None) -> tuple[str, str]:
    """製作區塊: move the entities (with their points) into a new block and put one instance where they were.

    The entities must not share points with entities outside the selection. Returns ``(block id, instance id)``.
    """
    from shincad.sketch import model as m

    if not entity_ids:
        raise SketchError("沒有選取要做成區塊的圖元")
    chosen = set(entity_ids)
    for entity_id in list(chosen):
        sketch.get(entity_id)
        chosen.update(sketch.point_ids_of(entity_id))
        entity = sketch._entities[entity_id]
        if isinstance(entity, m.Spline):
            chosen.update(h for h in entity.tangents if h)
        if isinstance(entity, m.Ellipse):
            chosen.update(l for l in (entity.major_axis, entity.minor_axis) if l)
        if isinstance(entity, m.Text) and entity.curve:
            if entity.curve not in chosen and entity.curve not in entity_ids:
                raise SketchError(f"文字 {entity.id} 沿著曲線 {entity.curve} 排列，請把那條曲線也一起選進區塊")
            chosen.add(entity.curve)
            chosen.update(sketch.point_ids_of(entity.curve))
    for entity in sketch._entities.values():
        if entity.id in chosen or isinstance(entity, m.Point):
            continue
        shared = set(sketch.point_ids_of(entity.id)) & chosen
        if shared:
            raise SketchError(f"圖元 {entity.id} 與要做成區塊的圖元共用端點，請先選取它或把它們分開")
    if any(e in sketch.externals for e in chosen):
        raise SketchError("連動於模型的圖元（參考、轉換圖元、方程式曲線、交叉曲線）不能做成區塊")
    points = [_entity_xy(sketch, p) for p in chosen if sketch._entities[p].kind == "point"]
    if origin is None:
        origin = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    records = []
    for entity_id in sketch._entities:
        if entity_id in chosen:
            records.append(_block_record(sketch, entity_id, origin))
    kept = _block_constraints(sketch, chosen, origin)
    block_id = _next_id(sketch._blocks, "blk")
    block = _check_block(
        {"id": block_id, "name": name or f"區塊{len(sketch._blocks) + 1}", "entities": records, "constraints": kept}, 0
    )
    # take the entities out of the sketch (constraints among them go; a block carries geometry only)
    for entity_id in [e for e in sketch._entities if e in chosen and sketch._entities[e].kind != "point"]:
        if entity_id in sketch._entities:
            sketch.remove_entity(entity_id, remove_orphan_points=False)
    for pid in [e for e in chosen if e in sketch._entities]:
        sketch.remove_entity(pid, remove_orphan_points=False)
    sketch._blocks[block_id] = block
    anchor = sketch.add_point(*origin)
    inst_id = _add_instance_record(sketch, block_id, anchor, 0.0, 1.0)
    return block_id, inst_id


def _block_constraints(sketch: "Sketch", chosen: set[str], origin: tuple[float, float]) -> list[dict[str, Any]]:
    """Records of the constraints and dimensions whose references all belong to the block (placements in block coordinates)."""
    records = []
    for record in sketch.to_dict()["constraints"]:
        if not all(ref in chosen for ref in record["refs"]):
            continue
        record = copy.deepcopy(record)
        if record.get("placement"):
            record["placement"] = [record["placement"][0] - origin[0], record["placement"][1] - origin[1]]
        records.append(record)
    return records


def _block_record(sketch: "Sketch", entity_id: str, origin: tuple[float, float]) -> dict[str, Any]:
    from shincad.sketch import model as m  # noqa: F401

    full = sketch.to_dict()
    record = next(r for r in full["entities"] if r["id"] == entity_id)
    if record["kind"] == "point":
        record["x"] -= origin[0]
        record["y"] -= origin[1]
    return record


def _add_instance_record(sketch: "Sketch", block_id: str, anchor: str, angle: float, scale: float) -> str:
    inst_id = _next_id(sketch._instances, "ins")
    sketch._instances[inst_id] = {"id": inst_id, "block": block_id, "anchor": anchor, "angle": float(angle), "scale": float(scale)}
    return inst_id


def add_instance(sketch: "Sketch", block_id: str, x: float, y: float, angle: float = 0.0, scale: float = 1.0) -> str:
    """Place another instance of a block (a new anchor point is made at ``(x, y)``)."""
    if block_id not in sketch._blocks:
        raise SketchError(f"找不到區塊「{block_id}」")
    if not _number(scale, "縮放") > 0.0:
        raise SketchError("區塊的縮放必須大於 0")
    return _add_instance_record(sketch, block_id, sketch.add_point(x, y), _number(angle, "角度"), scale)


def set_instance(sketch: "Sketch", inst_id: str, *, angle: float | None = None, scale: float | None = None) -> None:
    record = sketch._instances.get(inst_id)
    if record is None:
        raise SketchError(f"找不到區塊實例「{inst_id}」")
    if angle is not None:
        record["angle"] = _number(angle, "角度")
    if scale is not None:
        if not _number(scale, "縮放") > 0.0:
            raise SketchError("區塊的縮放必須大於 0")
        record["scale"] = float(scale)


def remove_instance(sketch: "Sketch", inst_id: str) -> None:
    record = sketch._instances.pop(inst_id, None)
    if record is None:
        raise SketchError(f"找不到區塊實例「{inst_id}」")
    anchor = record["anchor"]
    others = any(r["anchor"] == anchor for r in sketch._instances.values())
    used = any(anchor in sketch.point_ids_of(e.id) for e in sketch._entities.values() if e.kind != "point")
    if not others and not used and anchor in sketch._entities:
        sketch.remove_entity(anchor)


def remove_block(sketch: "Sketch", block_id: str) -> None:
    """Delete a block and all its instances."""
    if block_id not in sketch._blocks:
        raise SketchError(f"找不到區塊「{block_id}」")
    for inst_id in [i for i, r in sketch._instances.items() if r["block"] == block_id]:
        remove_instance(sketch, inst_id)
    del sketch._blocks[block_id]


def edit_block(
    sketch: "Sketch", block_id: str, records: list[dict[str, Any]], constraints: list[dict[str, Any]] | None = None
) -> None:
    """Replace the definition of a block (entity and constraint records in block coordinates); every instance follows.

    ``constraints=None`` keeps the block's constraints as they are.
    """
    if block_id not in sketch._blocks:
        raise SketchError(f"找不到區塊「{block_id}」")
    keep = sketch._blocks[block_id].get("constraints", []) if constraints is None else constraints
    block = _check_block(
        {"id": block_id, "name": sketch._blocks[block_id]["name"], "entities": records, "constraints": keep}, 0
    )
    trial = copy.deepcopy(sketch)
    trial._blocks[block_id] = block
    expand(trial)  # validates the new definition against every instance
    sketch._blocks[block_id] = block


def _instance_records(sketch: "Sketch", inst: dict[str, Any]) -> list[dict[str, Any]]:
    block = sketch._blocks[inst["block"]]
    anchor = _entity_xy(sketch, inst["anchor"])
    prefix = f"{inst['id']}~"
    out: list[dict[str, Any]] = []
    for source in block["entities"]:
        record = copy.deepcopy(source)
        record["id"] = prefix + record["id"]
        kind = record["kind"]
        if kind == "point":
            record["x"], record["y"] = _transform((record["x"], record["y"]), anchor, inst["angle"], inst["scale"])
        elif kind == "circle":
            record["radius"] = record["radius"] * inst["scale"]
        elif kind == "text":
            record["height"] = record["height"] * inst["scale"]
            record["angle"] = record.get("angle", 0.0) + inst["angle"]
        for key in _REF_KEYS.get(kind, ()):
            value = record.get(key)
            if isinstance(value, list):
                record[key] = [prefix + v if v else v for v in value]
            elif isinstance(value, str) and value:
                record[key] = prefix + value
        out.append(record)
    return out


def expand(sketch: "Sketch") -> "Sketch":
    """A copy of ``sketch`` in which every block instance is real geometry (ids ``<instance>~<block entity>``).

    The copy is for profiles, drawing and measuring; it has no instances of its own. A sketch without instances is
    returned as it is.
    """
    from shincad.sketch import model as m

    if not sketch._instances:
        return sketch
    out = copy.deepcopy(sketch)
    out._instances = {}
    for inst in sketch._instances.values():
        for index, record in enumerate(_instance_records(sketch, inst)):
            entity = m._entity_from_dict(record, f"區塊 {inst['block']}.entities[{index}]")
            if entity.id in out._entities:
                raise SketchError(f"區塊實例的圖元 id「{entity.id}」與草圖衝突")
            out._entities[entity.id] = entity
    return out


def explode_instance(sketch: "Sketch", inst_id: str) -> list[str]:
    """分解區塊: turn an instance into ordinary entities (new ids); the instance and its anchor stay gone."""
    from shincad.sketch import model as m

    inst = sketch._instances.get(inst_id)
    if inst is None:
        raise SketchError(f"找不到區塊實例「{inst_id}」")
    records = _instance_records(sketch, inst)
    rename: dict[str, str] = {}
    snapshot = sketch._snapshot_counters()
    created: list[str] = []
    try:
        for record in records:
            if record["kind"] == "point":
                new_id = sketch.add_point(record["x"], record["y"])
                rename[record["id"]] = new_id
                created.append(new_id)
        for record in records:
            if record["kind"] == "point":
                continue
            fixed = copy.deepcopy(record)
            for key in _REF_KEYS.get(record["kind"], ()):
                value = fixed.get(key)
                if isinstance(value, list):
                    fixed[key] = [rename.get(v, v) for v in value]
                elif isinstance(value, str) and value:
                    fixed[key] = rename.get(value, value)
            prefix = _ID_PREFIX[record["kind"]]
            fixed["id"] = sketch.new_id(prefix)
            rename[record["id"]] = fixed["id"]
            sketch._entities[fixed["id"]] = m._entity_from_dict(fixed, "區塊分解")
            created.append(fixed["id"])
    except SketchError:
        for new_id in created:
            sketch._entities.pop(new_id, None)
        sketch._restore_counters(snapshot)
        raise
    _restore_constraints(sketch, inst, rename)
    remove_instance(sketch, inst_id)
    return created


_LENGTH_DIMENSIONS = ("distance", "edge_distance", "hdistance", "vdistance", "radius", "diameter")
_AXIS_SWAP = {"horizontal": "vertical", "vertical": "horizontal", "hdistance": "vdistance", "vdistance": "hdistance"}


def _restore_constraints(sketch: "Sketch", inst: dict[str, Any], rename: dict[str, str]) -> None:
    """Re-create the block's internal constraints on the exploded entities (what cannot be kept is dropped)."""
    quarter = (inst["angle"] / 90.0) % 4
    for record in sketch._blocks[inst["block"]].get("constraints", []):
        kind = record["type"]
        if kind in _AXIS_SWAP:
            if abs(quarter - round(quarter)) > 1e-9:
                continue  # rotated off the axes: horizontal / vertical no longer hold
            if round(quarter) % 2 == 1:
                kind = _AXIS_SWAP[kind]
        refs = [rename.get(f"{inst['id']}~{r}") for r in record["refs"]]
        if any(r is None for r in refs):
            continue
        value = record.get("value")
        if value is not None and kind in _LENGTH_DIMENSIONS:
            value = value * inst["scale"]
        try:
            sketch.add_constraint(
                kind, refs, value, reference=bool(record.get("reference")), conditions=record.get("conditions")
            )
        except SketchError:
            continue
