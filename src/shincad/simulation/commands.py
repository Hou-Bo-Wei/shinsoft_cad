"""Commands of 靜態應力分析: the study set-up (fixtures, loads, mesh) and running / reporting it.

The set-up lives in ``Document.props["simulation"][part_id]`` (saved with the file, outside the undo history), so these are
display-state commands; the last result is kept in ``Document.runtime`` (never saved).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.core.doc_props import units_of
from shincad.core.materials import Material, MaterialError
from shincad.simulation import report as report_module
from shincad.simulation.fem import Cancelled, SolverError
from shincad.simulation.setup import (
    DIRECTION_MODES,
    LOAD_TYPES,
    Fixture,
    Load,
    StudyConfig,
    check_direction,
    get_study,
    resolve_faces,
    save_study,
)
from shincad.simulation.modal import MAX_MODES, ModalResult, run_modal
from shincad.simulation.persist import PROP_KEY, pack_result, result_signature, unpack_result
from shincad.simulation.study import StudyResult, effective_yield, run_study
from shincad.simulation.units import result_units
from shincad.simulation.voxel import MESH_TARGETS

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands", "material_of_part", "cached_result", "store_result"]

_FACES_TEXT = (
    "面參照清單，每筆 {\"kind\": \"face\", \"selector\": <面選取器>}（目前零件實體上的面；選取器可由 3D 點選產生，"
    "例如頂面 {\"filters\": [{\"type\": \"plane\"}, {\"side\": \"top\"}]}）"
)
_FACE_ARRAY = {
    "type": "array", "minItems": 1,
    "items": {
        "type": "object",
        "properties": {"kind": {"const": "face"}, "selector": {"type": "object", "description": "面選取器"}},
        "required": ["kind", "selector"],
    },
    "description": _FACES_TEXT,
}


def _part(document: "Document", part_id: str):  # type: ignore[no-untyped-def]
    try:
        return document.get_part(part_id)
    except KeyError:
        raise CommandError(f"找不到零件 {part_id!r}") from None


def material_of_part(part: Any) -> Material | None:
    if part.material is None:
        return None
    try:
        return Material.from_dict(part.material)
    except MaterialError:
        return None


def _current_signature(document: "Document", part_id: str) -> str | None:
    part = document.get_part(part_id)
    if part.shape is None:
        return None
    try:
        config = get_study(document, part_id)
    except ValueError:
        return None
    return result_signature(part.shape, config, material_of_part(part))


def _same_material(a: Material, b: Material | None) -> bool:
    return b is not None and (a.elastic_modulus, a.poisson_ratio, a.yield_strength) == (b.elastic_modulus, b.poisson_ratio, b.yield_strength)


def _forget_saved(document: "Document", part_id: str) -> None:
    saved = document.props.get(PROP_KEY)
    if isinstance(saved, dict) and part_id in saved:
        remaining = {k: v for k, v in saved.items() if k != part_id}
        if remaining:
            document.props[PROP_KEY] = remaining
        else:
            document.props.pop(PROP_KEY, None)


def cached_result(document: "Document", part_id: str) -> StudyResult | None:
    """The result of the part's study that still matches the model, or None.

    It is kept in ``document.runtime`` and also saved with the file: after opening the file (or a rebuild that gave the same
    geometry) the saved numbers are used again, so nothing is solved twice."""
    part = document.get_part(part_id)
    result = document.runtime.get("simulation", {}).get(part_id)
    if result is not None and result.source_shape is part.shape and _same_material(result.material, material_of_part(part)):
        return result
    if part.shape is None:
        return None
    signature = _current_signature(document, part_id)
    if result is not None:
        if signature is not None and result.signature == signature:
            result.source_shape = part.shape  # the model was rebuilt into the same geometry
            return result
        store_result(document, part_id, None)
        return None
    saved = document.props.get(PROP_KEY)
    record = saved.get(part_id) if isinstance(saved, dict) else None
    if record is None:
        return None
    material = material_of_part(part)
    if signature is None or material is None or record.get("signature") != signature:
        _forget_saved(document, part_id)
        return None
    config = get_study(document, part_id)
    restored = unpack_result(record, part.shape, config, material, effective_yield(material, config.yield_strength))
    if restored is None:
        _forget_saved(document, part_id)
        return None
    document.runtime.setdefault("simulation", {})[part_id] = restored
    return restored


def store_result(document: "Document", part_id: str, result: StudyResult | None) -> None:
    """Keep ``result`` (None = forget) in ``runtime`` and in ``props`` so it is saved with the part."""
    store = document.runtime.setdefault("simulation", {})
    if result is None:
        store.pop(part_id, None)
        _forget_saved(document, part_id)
        store_modal(document, part_id, None)
        return
    store[part_id] = result
    if not result.signature:
        result.signature = _current_signature(document, part_id) or ""
    record = pack_result(result) if result.signature else None
    if record is None:
        _forget_saved(document, part_id)
        return
    saved = dict(document.props.get(PROP_KEY) or {})
    saved[part_id] = record
    document.props[PROP_KEY] = saved


def _config(document: "Document", part_id: str) -> StudyConfig:
    _part(document, part_id)
    try:
        return get_study(document, part_id)
    except ValueError as exc:
        raise CommandError(f"分析設定已損壞：{exc}") from None


def _check_faces(document: "Document", part_id: str, faces: list[dict]) -> None:
    """Fail now (not at run time) when the references do not resolve on the part's current solid."""
    part = _part(document, part_id)
    if part.shape is None:
        raise CommandError("零件還沒有實體，無法選面")
    try:
        resolve_faces(part.shape, faces)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _setup_data(document: "Document", config: StudyConfig) -> dict:
    part = document.get_part(config.part_id)
    material = material_of_part(part)
    data = config.to_dict()
    data["part_id"] = config.part_id
    data["material"] = material.name if material else None
    data["yield_strength_used"] = effective_yield(material, config.yield_strength) if material else None
    data["missing"] = config.missing() + ([] if material else ["零件尚未指定材質"])
    data["has_result"] = cached_result(document, config.part_id) is not None
    return data


def _cmd_get(document: "Document", params: dict) -> dict:
    return _setup_data(document, _config(document, params["part_id"]))


def _cmd_set(document: "Document", params: dict) -> dict:
    config = _config(document, params["part_id"])
    if "mesh" in params:
        if params["mesh"] not in MESH_TARGETS:
            raise CommandError(f"網格密度必須是 {'、'.join(MESH_TARGETS)} 之一")
        config.mesh = params["mesh"]
    if "cell_size" in params:
        value = params["cell_size"]
        config.cell_size = None if value is None else float(value)
    if "yield_strength" in params:
        value = params["yield_strength"]
        config.yield_strength = None if value is None else float(value)
    try:
        config = StudyConfig.from_dict(config.part_id, config.to_dict())
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    save_study(document, config)
    store_result(document, config.part_id, None)
    return _setup_data(document, config)


def _cmd_fixture_add(document: "Document", params: dict) -> dict:
    config = _config(document, params["part_id"])
    try:
        fixture = Fixture.from_dict({
            "id": config.next_id("fixture"), "name": params.get("name") or f"夾具{len(config.fixtures) + 1}", "faces": params["faces"],
        })
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    _check_faces(document, config.part_id, fixture.faces)
    config.fixtures.append(fixture)
    save_study(document, config)
    store_result(document, config.part_id, None)
    return {"fixture_id": fixture.id, "name": fixture.name}


def _cmd_load_add(document: "Document", params: dict) -> dict:
    config = _config(document, params["part_id"])
    try:
        load = Load.from_dict({
            "id": config.next_id("load"), "name": params.get("name") or f"負載{len(config.loads) + 1}",
            "type": params["type"], "faces": params["faces"], "magnitude": params["magnitude"],
            "direction": params.get("direction") or {"mode": "normal"}, "reverse": bool(params.get("reverse", False)),
        })
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    _check_faces(document, config.part_id, load.faces)
    config.loads.append(load)
    save_study(document, config)
    store_result(document, config.part_id, None)
    return {"load_id": load.id, "name": load.name}


def _cmd_remove(document: "Document", params: dict) -> dict:
    config = _config(document, params["part_id"])
    target = params["id"]
    before = len(config.fixtures) + len(config.loads)
    config.fixtures = [f for f in config.fixtures if f.id != target]
    config.loads = [load for load in config.loads if load.id != target]
    if len(config.fixtures) + len(config.loads) == before:
        raise CommandError(f"找不到夾具或負載 {target!r}")
    save_study(document, config)
    store_result(document, config.part_id, None)
    return {"removed": target}


def _cmd_clear(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    studies = dict(document.props.get("simulation") or {})
    studies.pop(part.id, None)
    if studies:
        document.props["simulation"] = studies
    else:
        document.props.pop("simulation", None)
    store_result(document, part.id, None)
    return {"part_id": part.id}


def run_for_part(document: "Document", part_id: str, **options: Any) -> StudyResult:
    """Run the part's stored study (CommandError with a zh-TW message on a problem); the result is cached on the document."""
    part = _part(document, part_id)
    config = _config(document, part_id)
    try:
        result = run_study(part.shape, config, material_of_part(part), **options)
    except (ValueError, SolverError) as exc:
        raise CommandError(str(exc)) from None
    except Cancelled:
        raise CommandError("分析已取消") from None
    store_result(document, part_id, result)
    return result


def _cmd_run(document: "Document", params: dict) -> dict:
    result = run_for_part(document, params["part_id"])
    return {**result.stats, "verdict": result.verdict()}


def _cmd_results(document: "Document", params: dict) -> dict:
    _part(document, params["part_id"])
    result = cached_result(document, params["part_id"])
    if result is None:
        raise CommandError("還沒有分析結果（或模型在分析後又改變了），請先執行 sim_run")
    return {**result.stats, "verdict": result.verdict()}


def cached_modal(document: "Document", part_id: str) -> ModalResult | None:
    """The last 頻率分析 of the part while its solid is the one that was analysed."""
    part = document.get_part(part_id)
    result = document.runtime.get("simulation_modal", {}).get(part_id)
    fresh = result is not None and result.source_shape is part.shape and result.material == material_of_part(part)
    return result if fresh else None


def store_modal(document: "Document", part_id: str, result: ModalResult | None) -> None:
    store = document.runtime.setdefault("simulation_modal", {})
    if result is None:
        store.pop(part_id, None)
    else:
        store[part_id] = result


def run_modal_for_part(document: "Document", part_id: str, modes: int = 5, **options: Any) -> ModalResult:
    part = _part(document, part_id)
    config = _config(document, part_id)
    try:
        result = run_modal(part.shape, config, material_of_part(part), modes, **options)
    except (ValueError, SolverError) as exc:
        raise CommandError(str(exc)) from None
    except Cancelled:
        raise CommandError("分析已取消") from None
    store_modal(document, part_id, result)
    return result


def _cmd_frequency(document: "Document", params: dict) -> dict:
    modes = params.get("modes", 5)
    if isinstance(modes, bool) or not isinstance(modes, int) or not 1 <= modes <= MAX_MODES:
        raise CommandError(f"modes 必須是 1～{MAX_MODES} 的整數")
    return run_modal_for_part(document, params["part_id"], modes).summary()


def _cmd_probe(document: "Document", params: dict) -> dict:
    _part(document, params["part_id"])
    result = cached_result(document, params["part_id"])
    if result is None:
        raise CommandError("還沒有分析結果（或模型在分析後又改變了），請先執行 sim_run")
    point = params.get("point")
    if not isinstance(point, (list, tuple)) or len(point) != 3 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point):
        raise CommandError("point 必須是 3 個數字 [x, y, z]（零件座標，mm）")
    values = result.values_at(np.asarray(point, dtype=float))
    units = result_units(units_of(document))
    return {
        "point": [float(v) for v in point], "von_mises_mpa": values["vm"], "displacement_mm": values["disp"],
        "factor_of_safety": None if np.isnan(values["fos"]) else values["fos"],
        "text": {
            "von_mises": units.stress_text(values["vm"]), "displacement": units.length_text(values["disp"]),
            "factor_of_safety": "—" if np.isnan(values["fos"]) else f"{values['fos']:.3g}",
        },
    }


def _cmd_report(document: "Document", params: dict) -> dict:
    part = _part(document, params["part_id"])
    result = cached_result(document, part.id)
    if result is None:
        raise CommandError("還沒有分析結果（或模型在分析後又改變了），請先執行 sim_run")
    fmt = params.get("format", "markdown")
    units = result_units(units_of(document))
    if fmt == "html":
        return {"format": "html", "report": report_module.build_html(result, part.name, units=units)}
    return {"format": "markdown", "report": report_module.build_markdown(result, part.name, units=units)}


def _part_schema(**props: Any) -> dict:
    required = ["part_id"] + [k for k, v in props.items() if v.pop("_required", False)]
    return {"type": "object", "properties": {"part_id": {"type": "string", "description": "零件 id"}, **props}, "required": required}


def _specs() -> list[CommandSpec]:
    direction = {
        "type": "object",
        "description": (
            "力的方向（只有 type=force 用）：{\"mode\": \"normal\"} 垂直於面（預設，壓向零件）；{\"mode\": \"vector\", \"vector\": [x, y, z]} 指定向量；"
            "{\"mode\": \"edge\", \"edge\": {\"kind\": \"edge\", \"selector\": ...}} 沿直線邊；{\"mode\": \"face\", \"face\": {\"kind\": \"face\", \"selector\": ...}} 垂直於另一個平面"
        ),
        "properties": {"mode": {"enum": list(DIRECTION_MODES)}},
    }
    return [
        CommandSpec(
            name="sim_study_get",
            description="讀出零件的靜態應力分析設定（網格密度、夾具、負載、材質與降伏強度、還缺什麼、是否已有結果）。只讀。",
            label="讀取應力分析設定", schema=_part_schema(), handler=_cmd_get, view_only=True,
        ),
        CommandSpec(
            name="sim_study_set",
            description=(
                "設定靜態應力分析的網格密度 mesh（coarse 粗／medium 中／fine 細）、網格邊長 cell_size（mm，給了就蓋過密度；null 取消）"
                "與降伏強度 yield_strength（MPa，覆寫材質；null 取消）。分析材質用零件的材質（先用 part_material_set 指定）。"
            ),
            label="設定應力分析",
            schema=_part_schema(
                mesh={"enum": list(MESH_TARGETS), "description": "網格密度：coarse 粗、medium 中、fine 細"},
                cell_size={"type": ["number", "null"], "exclusiveMinimum": 0, "description": "網格邊長 mm；null＝依密度"},
                yield_strength={"type": ["number", "null"], "exclusiveMinimum": 0, "description": "降伏強度 MPa；null＝用材質的值"},
            ),
            handler=_cmd_set, view_only=True,
        ),
        CommandSpec(
            name="sim_fixture_add",
            description="加入夾具：所選的面完全固定（三個方向都不能動）。至少要有一個夾具分析才跑得動。回傳 data.fixture_id。",
            label="加入夾具",
            schema=_part_schema(faces={**_FACE_ARRAY, "_required": True}, name={"type": "string", "description": "夾具名稱"}),
            handler=_cmd_fixture_add, view_only=True,
        ),
        CommandSpec(
            name="sim_load_add",
            description=(
                "加入外部負載。type=force：力 magnitude（N，所有選取面的總和，依面積分攤）；type=pressure：壓力 magnitude（MPa，垂直於面）。"
                "力與壓力預設垂直於面並壓向零件，reverse=true 反過來（拉出）；力可用 direction 改成指定向量、沿直線邊或垂直於另一個平面。回傳 data.load_id。"
            ),
            label="加入負載",
            schema=_part_schema(
                type={"enum": list(LOAD_TYPES), "description": "force 力（N）或 pressure 壓力（MPa）", "_required": True},
                faces={**_FACE_ARRAY, "_required": True},
                magnitude={"type": "number", "exclusiveMinimum": 0, "description": "大小（N 或 MPa）", "_required": True},
                direction=direction,
                reverse={"type": "boolean", "description": "反向"},
                name={"type": "string", "description": "負載名稱"},
            ),
            handler=_cmd_load_add, view_only=True,
        ),
        CommandSpec(
            name="sim_remove",
            description="刪除一個夾具或負載（id 是 sim_fixture_add／sim_load_add 回傳的 fixture_id 或 load_id）。",
            label="刪除夾具／負載",
            schema=_part_schema(id={"type": "string", "description": "夾具或負載的 id", "_required": True}),
            handler=_cmd_remove, view_only=True,
        ),
        CommandSpec(
            name="sim_clear", description="清除零件的整個應力分析設定與結果。", label="清除應力分析",
            schema=_part_schema(), handler=_cmd_clear, view_only=True,
        ),
        CommandSpec(
            name="sim_run",
            description=(
                "執行靜態應力分析（體素六面體網格、線彈性）。需要零件有材質（彈性係數）、至少一個夾具與一個負載。回傳最大 von Mises 應力（MPa）與位置、"
                "最大位移（mm）、最小安全係數、單元數、迭代次數、力平衡與判定。中等網格約 10～30 秒。"
            ),
            label="執行應力分析", schema=_part_schema(), handler=_cmd_run, view_only=True,
        ),
        CommandSpec(
            name="sim_results", description="讀出最近一次應力分析的結果數字（模型改變後即失效）。只讀。", label="讀取應力結果",
            schema=_part_schema(), handler=_cmd_results, view_only=True,
        ),
        CommandSpec(
            name="sim_frequency",
            description=(
                "頻率分析：算零件在夾具固定下最低的幾個自然頻率（Hz）。要有材質（彈性係數與密度）與至少一個夾具（負載不用）；"
                "網格用 sim_study_set 設定。modes 是要算幾個模態（1～10，預設 5）。回傳 data.frequencies_hz。"
            ),
            label="頻率分析",
            schema=_part_schema(modes={"type": "integer", "minimum": 1, "maximum": MAX_MODES, "description": "模態數（預設 5）"}),
            handler=_cmd_frequency, view_only=True,
        ),
        CommandSpec(
            name="sim_probe",
            description="探測：讀出最近一次應力分析在某一點（零件座標 mm，需在模型表面附近）的 von Mises 應力、位移與安全係數。只讀。",
            label="探測應力結果",
            schema=_part_schema(point={"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3, "description": "點的座標 [x, y, z]（零件座標，mm）", "_required": True}),
            handler=_cmd_probe, view_only=True,
        ),
        CommandSpec(
            name="sim_report",
            description="產生最近一次分析的結果報告文字（format = markdown 或 html；不含圖片）。回傳 data.report。",
            label="產生應力報告",
            schema=_part_schema(format={"enum": ["markdown", "html"], "description": "報告格式，預設 markdown"}),
            handler=_cmd_report, view_only=True,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
