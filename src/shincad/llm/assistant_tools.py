"""LLM tools for the modeling assistant, generated from the command registry.

Tool definitions use the OpenAI function format that both clients accept. They
are derived from ``CommandRegistry`` (no second command list): every command
except file commands becomes a tool, and a command flagged
``feature_type_variants`` (``feature_add``) becomes one tool per registered
feature type (``feature_add__box``, ``feature_add__sketch`` ...) whose ``params``
schema is that feature type's own schema. One extra read-only tool,
``model_state``, reports the feature tree and geometry.

Everything here that touches the document (``run_tool``, ``summarize_document``)
must run on the thread that owns the document.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandRegistry, CommandSpec
from shincad.core.features import list_feature_types

from .tool_docs import describe_parameters
from .tool_groups import MORE_TOOLS_TOOL, OTHER_GROUP, ToolGroup, classify, group_definitions

if TYPE_CHECKING:
    from shincad.core.document import Document, Part
    from shincad.core.session import Session

__all__ = [
    "MODEL_STATE_TOOL",
    "MORE_TOOLS_TOOL",
    "ToolBinding",
    "ToolOutcome",
    "ToolSet",
    "bounded_state_text",
    "build_toolset",
    "run_tool",
    "summarize_document",
    "to_json_text",
]

_logger = logging.getLogger("shincad.llm")

MODEL_STATE_TOOL = "model_state"
VARIANT_SEPARATOR = "__"
TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

# A parameter value whose JSON is longer than this is shortened in the summary;
# the model asks model_state for one feature to see it in full.
_MAX_VALUE_CHARS = 160
_DECIMALS = 3
# Limits of what ``to_json_text`` writes out for odd values.
_MAX_JSON_DEPTH = 64
_MAX_INT_BITS = 4096
# Every tool result and the per-turn state are paid for as input tokens on each
# later model call; a bigger one is replaced by a short excerpt that says so.
MAX_RESULT_CHARS = 12000
MAX_STATE_CHARS = 8000
_EXCERPT_CHARS = 2000

_MODEL_STATE_DESCRIPTION = (
    "讀取目前的模型狀態（唯讀，不會修改模型）：各零件的參數、特徵樹（id、型別、名稱、重建狀態與錯誤訊息、參數）、"
    "實體數、體積（mm³）與包圍盒（mm）。摘要裡的數值四捨五入到小數 3 位、過長的參數會換成佔位文字，"
    "不要把摘要的參數寫回模型；給 part_id 與 feature_id 時回傳該特徵未經四捨五入的完整參數，"
    "修改後可用 feature_edit 寫回。"
)


def _json_safe(value: Any, path: frozenset[int] = frozenset()) -> Any:
    """``value`` as strict, UTF-8 encodable JSON data; never raises.

    A command may return anything: one result that cannot be sent would make
    every later request of the conversation fail.
    """
    try:
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.encode("utf-8", "replace").decode("utf-8")
        if isinstance(value, int):
            return int(value) if value.bit_length() <= _MAX_INT_BITS else "<過大的整數>"
        if isinstance(value, float):
            return float(value) if math.isfinite(value) else str(float(value))
        if isinstance(value, (Mapping, list, tuple, set, frozenset)):
            if id(value) in path or len(path) >= _MAX_JSON_DEPTH:
                return "<巢狀過深或循環參照>"
            inner = path | {id(value)}
            if isinstance(value, Mapping):
                return {_json_safe(str(key)): _json_safe(item, inner) for key, item in value.items()}
            return [_json_safe(item, inner) for item in value]
        return _json_safe(repr(value)[:200])
    except Exception:  # noqa: BLE001 - a broken __repr__ or __str__
        return f"<無法序列化的 {type(value).__name__}>"


def to_json_text(value: Any) -> str:
    """Compact JSON of ``value`` that can always be put into a request."""
    return json.dumps(_json_safe(value), ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class ToolBinding:
    """How one tool maps back to a command.

    ``command`` is None for the read-only ``model_state`` tool. ``fixed`` holds
    arguments the tool adds to every call (e.g. ``{"type": "box"}``).
    """

    name: str
    command: str | None
    fixed: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolOutcome:
    """Result of one tool call; ``payload`` is what the model receives (JSON)."""

    ok: bool
    payload: dict[str, Any]

    def to_json(self) -> str:
        """The payload as JSON, or a short notice with an excerpt when it is too long."""
        text = to_json_text(self.payload)
        if len(text) <= MAX_RESULT_CHARS:
            return text
        return to_json_text(
            {
                "ok": self.ok,
                "truncated": True,
                "original_chars": len(text),
                "note": (
                    "結果過長，只附開頭片段；指令若成功則已經執行。"
                    "請用 model_state（可指定 part_id 與 feature_id）查看需要的部分。"
                ),
                "excerpt": text[:_EXCERPT_CHARS],
            }
        )


class ToolSet:
    """Tool list plus the tool-name → command mapping.

    A lazy tool set (``build_toolset(lazy=True)``) offers its core tools and the groups enabled so
    far with ``enable``; the other tools are bound (so a call can be answered helpfully) but not
    part of ``tools``. Without groups every tool is always offered.
    """

    def __init__(
        self,
        tools: list[dict[str, Any]],
        bindings: dict[str, ToolBinding],
        groups: dict[str, tuple[ToolGroup, list[str]]] | None = None,
    ) -> None:
        self._tools = copy.deepcopy(tools)
        self._bindings = dict(bindings)
        # key -> (group, names of the tools that are really in this tool set)
        self._groups = dict(groups or {})
        self._group_of = {name: key for key, (_, names) in self._groups.items() for name in names}
        self._enabled: set[str] = set()

    def _active(self, name: str) -> bool:
        key = self._group_of.get(name)
        return key is None or key in self._enabled

    @property
    def tools(self) -> list[dict[str, Any]]:
        """OpenAI-format definitions of the tools offered now (a fresh copy)."""
        return copy.deepcopy([t for t in self._tools if self._active(t["function"]["name"])])

    @property
    def lazy(self) -> bool:
        return bool(self._groups)

    def names(self) -> list[str]:
        """Names of the tools offered now."""
        return [tool["function"]["name"] for tool in self._tools if self._active(tool["function"]["name"])]

    def all_names(self) -> list[str]:
        """Names of every tool, offered or not."""
        return [tool["function"]["name"] for tool in self._tools]

    def binding(self, name: str) -> ToolBinding | None:
        return self._bindings.get(name) if isinstance(name, str) else None

    def is_active(self, name: str) -> bool:
        return name in self._bindings and self._active(name)

    def group_of(self, name: str) -> str | None:
        """Key of the on-demand group a tool belongs to (None: always offered)."""
        return self._group_of.get(name)

    def groups(self) -> dict[str, tuple[ToolGroup, list[str]]]:
        """Group key → (definition, names of its tools in this tool set)."""
        return {key: (group, list(names)) for key, (group, names) in self._groups.items()}

    def enabled_groups(self) -> list[str]:
        return [key for key in self._groups if key in self._enabled]

    def enable(self, key: str) -> list[str]:
        """Offer a group's tools from the next model call on; returns their names. KeyError for an unknown key."""
        if key not in self._groups:
            raise KeyError(key)
        self._enabled.add(key)
        return list(self._groups[key][1])

    def reset(self) -> None:
        """Back to the core tools only (a new conversation)."""
        self._enabled.clear()


def _tool(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


def _closed(schema: dict[str, Any]) -> dict[str, Any]:
    # Session rejects unknown top-level keys; saying so up front saves a round trip.
    schema = copy.deepcopy(schema)
    if isinstance(schema.get("properties"), dict):
        schema.setdefault("additionalProperties", False)
    return schema


def _variant_tools(spec: CommandSpec) -> list[tuple[dict[str, Any], ToolBinding]]:
    base = spec.get_schema()
    properties = base.get("properties", {})
    out: list[tuple[dict[str, Any], ToolBinding]] = []
    for feature_type in list_feature_types():
        name = f"{spec.name}{VARIANT_SEPARATOR}{feature_type.name}"
        if not TOOL_NAME_RE.fullmatch(name):
            _logger.warning("feature type %r cannot form a valid tool name; skipped", feature_type.name)
            continue
        params_schema = copy.deepcopy(feature_type.documented_schema())
        params_schema["description"] = f"「{feature_type.label}」特徵的參數"
        props = {key: copy.deepcopy(value) for key, value in properties.items() if key != "type"}
        props["params"] = params_schema
        required = [key for key in base.get("required", []) if key != "type"]
        if feature_type.schema.get("required") and "params" not in required:
            required.append("params")
        schema = {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        }
        # Not spec.description: it explains the argument that a variant fixes.
        description = (
            f"新增「{feature_type.label}」特徵。{feature_type.description}\n"
            "index 省略時加到尾端。回傳 data.feature_id 與 state；之後用該 feature_id 引用此特徵。"
        )
        out.append((_tool(name, description, schema), ToolBinding(name, spec.name, {"type": feature_type.name})))
    return out


def _model_state_tool() -> dict[str, Any]:
    return _tool(
        MODEL_STATE_TOOL,
        _MODEL_STATE_DESCRIPTION,
        {
            "type": "object",
            "properties": {
                "part_id": {"type": "string", "description": "只看這個零件（可省略）"},
                "feature_id": {"type": "string", "description": "回傳此特徵的完整參數（需同時給 part_id）"},
            },
            "additionalProperties": False,
        },
    )


def _group_table(mode: str, members: dict[str, list[str]]) -> dict[str, tuple[ToolGroup, list[str]]]:
    table: dict[str, tuple[ToolGroup, list[str]]] = {}
    for group in group_definitions(mode):
        if group.key in members:
            table[group.key] = (group, members[group.key])
    if OTHER_GROUP in members:
        other = ToolGroup(OTHER_GROUP, "其他", "尚未歸類的其他工具", frozenset(members[OTHER_GROUP]))
        table[OTHER_GROUP] = (other, members[OTHER_GROUP])
    return table


def _more_tools_tool(mode: str, members: dict[str, list[str]]) -> dict[str, Any]:
    table = _group_table(mode, members)
    lines = []
    for key, (group, names) in table.items():
        shown = "、".join(name.removeprefix(f"feature_add{VARIANT_SEPARATOR}") for name in names)
        lines.append(f"- {key}（{group.label}）：{group.description}。工具：{shown}")
    description = (
        "啟用較少用的工具類別（唯讀、不會修改模型）。為了節省成本，目前只提供常用工具；需要下列功能時，"
        "先用這個工具啟用該類別，從下一次工具呼叫起就能使用。已啟用的類別在這段對話中持續有效。"
        "名稱含 feature_add__ 的特徵工具在下表只列型別名，例如 base_flange 對應工具 feature_add__base_flange。\n"
        + "\n".join(lines)
    )
    return _tool(
        MORE_TOOLS_TOOL,
        description,
        {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": list(table), "description": "要啟用的工具類別代號（見工具說明）"}
            },
            "required": ["category"],
            "additionalProperties": False,
        },
    )


def build_toolset(
    registry: CommandRegistry | None = None,
    *,
    include_assembly: bool = False,
    include_drawing: bool = False,
    lazy: bool = False,
) -> ToolSet:
    """Generate the assistant's tools from ``registry`` (default: the built-in registry).

    Loads the feature type plugins (sketch/extrude) on first use. Raises
    ValueError when a generated name breaks Claude's tool name rule or collides.

    ``lazy=True`` offers only the core tools of the document kind plus ``more_tools``, which
    enables the other tools by category (see ``tool_groups``); the default offers everything.
    """
    if registry is None:
        from shincad.core.commands import default_registry

        registry = default_registry()
    entries: list[tuple[dict[str, Any], ToolBinding]] = []
    for spec in registry.specs():
        if spec.touches_files:
            continue
        if include_drawing:  # a drawing document only has the drawing commands
            if not spec.drawing_only:
                continue
        elif spec.drawing_only or (spec.assembly_only and not include_assembly):
            continue
        if spec.feature_type_variants:
            entries.extend(_variant_tools(spec))
            continue
        entries.append(
            (
                _tool(spec.name, spec.description, _closed(describe_parameters(spec.name, spec.get_schema()))),
                ToolBinding(spec.name, spec.name),
            )
        )
    entries.append((_model_state_tool(), ToolBinding(MODEL_STATE_TOOL, None)))
    mode = "drawing" if include_drawing else "assembly" if include_assembly else "part"
    members: dict[str, list[str]] = {}
    if lazy:
        for _, binding in entries:
            key = classify(mode, binding.name)
            if key is not None:
                members.setdefault(key, []).append(binding.name)
        if members:
            entries.append((_more_tools_tool(mode, members), ToolBinding(MORE_TOOLS_TOOL, None)))
    tools: list[dict[str, Any]] = []
    bindings: dict[str, ToolBinding] = {}
    for tool, binding in entries:
        if not TOOL_NAME_RE.fullmatch(binding.name):
            raise ValueError(f"tool name {binding.name!r} does not match {TOOL_NAME_RE.pattern}")
        if binding.name in bindings:
            raise ValueError(f"duplicate tool name {binding.name!r}")
        bindings[binding.name] = binding
        tools.append(tool)
    return ToolSet(tools, bindings, _group_table(mode, members))


# --------------------------------------------------------------------- state


def _num(value: float) -> float | int:
    if not math.isfinite(value):
        return value
    rounded = round(value, _DECIMALS)
    if rounded == 0:
        return 0
    return int(rounded) if rounded.is_integer() else rounded


def _round_all(value: Any) -> Any:
    if isinstance(value, float):
        return _num(value)
    if isinstance(value, dict):
        return {key: _round_all(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round_all(item) for item in value]
    return value


def _json_len(value: Any) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError, RecursionError):
        return _MAX_VALUE_CHARS + 1


def _compact(value: Any, depth: int = 0) -> Any:
    """Shorten long values: lists become an item count, long objects keep short keys."""
    if _json_len(value) <= _MAX_VALUE_CHARS:
        return _round_all(value)
    if isinstance(value, list):
        return f"<{len(value)} 項>"
    if isinstance(value, dict) and depth < 1:
        return {key: _compact(item, depth + 1) for key, item in value.items()}
    return f"<已省略 {_json_len(value)} 字元>"


def part_geometry(part: "Part") -> dict[str, Any] | None:
    """Volume, bounding box and size of the part's current shape (None when empty)."""
    try:
        summary = part.summary()
    except Exception:  # noqa: BLE001 - an empty/odd shape just has no geometry
        return None
    if summary is None:
        return None
    lo, hi = summary["bbox"]["min"], summary["bbox"]["max"]
    return {
        "solids": summary["counts"]["solids"],
        "volume": _num(summary["volume"]),
        "bbox_min": [_num(v) for v in lo],
        "bbox_max": [_num(v) for v in hi],
        "size": [_num(b - a) for a, b in zip(lo, hi)],
    }


def _feature_entry(part: "Part", feature: Any, full: bool) -> dict[str, Any]:
    status = part.statuses.get(feature.id)
    entry: dict[str, Any] = {
        "id": feature.id,
        "type": feature.type,
        "name": feature.name,
        "state": status.state if status is not None else "not_built",
    }
    if status is not None and status.state == "error":
        entry["error"] = status.message
    # The full view must be exact: it is edited and written back, and rounded
    # coordinates no longer satisfy arc radii or plane orthogonality.
    entry["params"] = copy.deepcopy(feature.params) if full else {
        key: _compact(value) for key, value in feature.params.items()
    }
    return entry


def summarize_part(part: "Part") -> dict[str, Any]:
    out: dict[str, Any] = {"id": part.id, "name": part.name}
    if len(part.params):
        out["params"] = part.params.to_dict()
    if part.rollback is not None:
        out["rollback"] = part.rollback
    out["features"] = [_feature_entry(part, feature, False) for feature in part.features]
    out["geometry"] = part_geometry(part)
    return out


def summarize_assembly(data: dict[str, Any]) -> dict[str, Any]:
    """Compact state of an assembly document's plain-dict content (components, mates, routes, wires)."""
    def rows(key: str, fields: tuple[str, ...]) -> list[dict[str, Any]]:
        return [{f: item[f] for f in fields if f in item} for item in data.get(key, []) if isinstance(item, dict)]

    out: dict[str, Any] = {
        "components": rows("components", ("id", "name", "fixed", "suppressed")),
        "mates": rows("mates", ("id", "name", "type", "suppressed")),
    }
    if data.get("motors"):
        out["motors"] = rows("motors", ("id", "name"))
    if data.get("routes"):
        out["routes"] = [
            {"id": r["id"], "name": r["name"], "mode": r.get("mode"), "nodes": len(r.get("nodes", []))}
            for r in data["routes"] if isinstance(r, dict)
        ]
    if data.get("wires"):
        out["wires"] = [
            {
                "id": w["id"], "number": w["number"], "spec": w.get("spec"),
                "from": f"{w['start']['component']}.{w['start']['pin']}", "to": f"{w['end']['component']}.{w['end']['pin']}",
            }
            for w in data["wires"] if isinstance(w, dict)
        ]
    return out


def summarize_drawing(data: dict[str, Any]) -> dict[str, Any]:
    """Compact state of a drawing document's plain-dict content (sheets, views, dimensions and other annotations)."""
    from shincad.drawing.annotate import dim_text

    def rows(key: str, fields: tuple[str, ...]) -> list[dict[str, Any]]:
        return [{f: item[f] for f in fields if f in item} for item in data.get(key, []) if isinstance(item, dict)]

    dims: list[dict[str, Any]] = []
    for dim in data.get("dimensions", []):
        if not isinstance(dim, dict):
            continue
        try:
            text = dim_text(dim)
        except Exception:  # noqa: BLE001 - a damaged dimension must not break the state
            text = ""
        dims.append({"id": dim.get("id"), "view": dim.get("view"), "type": dim.get("type"), "text": text, "attached": bool(dim.get("attach") or dim.get("ref"))})
    return {
        "model": data.get("model"),
        "projection": data.get("projection"),
        "sheets": rows("sheets", ("id", "name", "size", "orientation", "scale")),
        "views": rows("views", ("id", "name", "kind", "sheet", "orientation", "parent", "position", "scale", "label", "display")),
        "dimensions": dims,
        "marks": rows("marks", ("id", "view", "kind")),
        "notes": rows("notes", ("id", "sheet", "text")),
        "balloons": rows("balloons", ("id", "view", "item")),
        "tables": rows("tables", ("id", "sheet", "kind")),
        "title": {k: v for k, v in (data.get("title") or {}).items() if v},
    }


def summarize_document(document: "Document") -> dict[str, Any]:
    """Compact model state: parts, feature tree with rebuild state, geometry (assemblies: components, mates, routing)."""
    out: dict[str, Any] = {"document": document.name, "parts": [summarize_part(part) for part in document.parts]}
    if getattr(document, "assembly_data", None) is not None:
        out["assembly"] = summarize_assembly(document.assembly_data)
    if getattr(document, "drawing_data", None) is not None:
        out["drawing"] = summarize_drawing(document.drawing_data)
    return out


def bounded_state_text(state: dict[str, Any]) -> str:
    """JSON of a document summary for the user turn, kept under ``MAX_STATE_CHARS``.

    A summary that is too long loses the feature parameters first (the model
    can read them with ``model_state``), then the text is cut off.
    """
    text = to_json_text(state)
    if len(text) <= MAX_STATE_CHARS:
        return text
    slim = copy.deepcopy(state)
    for part in slim.get("parts", []):
        for entry in part.get("features", []):
            entry.pop("params", None)
        part["note"] = "特徵參數已省略（模型狀態過長），請用 model_state 查看"
    text = to_json_text(slim)
    if len(text) <= MAX_STATE_CHARS:
        return text
    return text[:MAX_STATE_CHARS] + "…（模型狀態過長，已截斷；請用 model_state 查看）"


def ensure_built(document: "Document") -> None:
    """Rebuild parts whose statuses do not cover every feature (e.g. just loaded)."""
    for part in document.parts:
        if any(feature.id not in part.statuses for feature in part.features):
            part.rebuild()


def _more_tools(toolset: ToolSet, args: dict[str, Any]) -> ToolOutcome:
    category = args.get("category")
    groups = toolset.groups()
    if not isinstance(category, str) or category not in groups:
        return _fail(f"category 必須是下列之一：{', '.join(groups)}")
    names = toolset.enable(category)
    group = groups[category][0]
    data = {"category": category, "label": group.label, "tools": names}
    return ToolOutcome(True, {"ok": True, "data": data, "note": "這些工具從下一次呼叫起可以使用。"})


def _model_state(document: "Document", args: dict[str, Any]) -> ToolOutcome:
    part_id = args.get("part_id")
    feature_id = args.get("feature_id")
    for key, value in (("part_id", part_id), ("feature_id", feature_id)):
        if value is not None and not isinstance(value, str):
            return _fail(f"{key} 必須是字串")
    if feature_id is not None and part_id is None:
        return _fail("查詢 feature_id 時必須同時給 part_id")
    if part_id is None:
        return ToolOutcome(True, summarize_document(document))
    part = next((p for p in document.parts if p.id == part_id), None)
    if part is None:
        return _fail(f"找不到零件 '{part_id}'；現有零件：{', '.join(p.id for p in document.parts) or '（無）'}")
    if feature_id is None:
        return ToolOutcome(True, summarize_part(part))
    feature = next((f for f in part.features if f.id == feature_id), None)
    if feature is None:
        return _fail(f"零件 '{part_id}' 沒有特徵 '{feature_id}'")
    return ToolOutcome(True, _feature_entry(part, feature, True))


# --------------------------------------------------------------- execution


def _fail(message: str) -> ToolOutcome:
    return ToolOutcome(False, {"ok": False, "error": message})


def _error_map(document: "Document") -> dict[tuple[str, str], str]:
    errors: dict[tuple[str, str], str] = {}
    for part in document.parts:
        for feature_id, status in part.statuses.items():
            if status.state == "error":
                errors[(part.id, feature_id)] = status.message
    return errors


def _feature_name(document: "Document", part_id: str, feature_id: str) -> str:
    for part in document.parts:
        if part.id == part_id:
            for feature in part.features:
                if feature.id == feature_id:
                    return feature.name
    return feature_id


def _edited_feature(command: str, params: dict[str, Any]) -> tuple[Any, Any] | None:
    """(part id, feature id) when the call edits one feature's parameters."""
    if command != "feature_edit" or "params" not in params:
        return None
    return params.get("part_id"), params.get("feature_id")


def _take_back(
    session: "Session", snapshot: dict[str, Any], reason: str, errors: dict[tuple[str, str], str]
) -> ToolOutcome:
    """Fail a call that left ``errors``, restoring ``snapshot`` when a group is open."""
    document = session.document
    details = "；".join(
        f"{part_id}/{feature_id}（{_feature_name(document, part_id, feature_id)}）：{message}"
        for (part_id, feature_id), message in errors.items()
    )
    if session.in_group:
        session.revert_in_group(snapshot)
        return _fail(f"{reason}，已自動復原（模型回到這一步之前）：{details}")
    return _fail(f"{reason}（未復原）：{details}")


def run_tool(session: "Session", toolset: ToolSet, name: str, arguments: dict[str, Any]) -> ToolOutcome:
    """Execute one tool call against ``session``; never raises for bad input.

    A command that leaves a feature newly failing to rebuild, or a parameter
    edit after which the edited feature still fails, is taken back
    (``Session.revert_in_group``) when an undo group is open, so the model is
    never left with a change that did not work; the error says so. Warnings of
    a successful call list only rebuild errors that are new or changed.
    """
    binding = toolset.binding(name)
    if binding is None:
        return _fail(f"沒有名為 {name!r} 的工具。可用工具：{', '.join(toolset.names())}")
    if not isinstance(arguments, dict):
        return _fail("工具參數必須是 JSON 物件")
    if binding.command is None:
        if name == MORE_TOOLS_TOOL:
            return _more_tools(toolset, arguments)
        return _model_state(session.document, arguments)
    if not toolset.is_active(name):
        key = toolset.group_of(name)
        if key is not None:
            toolset.enable(key)
        return _fail(
            f"工具 {name} 屬於尚未啟用的類別 {key}，現在已啟用，其完整參數說明會在下一步提供；請重新呼叫一次"
            f"（之後可先用 more_tools 啟用需要的類別）。"
        )
    clash = sorted(set(binding.fixed) & set(arguments))
    if clash:
        return _fail(f"工具 {name} 不接受參數 {', '.join(clash)}（已由工具固定）")
    params = {**arguments, **binding.fixed}
    document = session.document
    ensure_built(document)
    errors_before = _error_map(document)
    snapshot = document.to_dict()
    result = session.execute(binding.command, params)
    if not result.ok:
        return _fail(result.message or f"指令 {binding.command} 執行失敗")
    errors_after = _error_map(document)
    broken = {key: msg for key, msg in errors_after.items() if key not in errors_before}
    if broken:
        return _take_back(session, snapshot, "這一步讓特徵重建失敗", broken)
    edited = _edited_feature(binding.command, params)
    if edited in errors_after:
        return _take_back(session, snapshot, "特徵修改後仍然重建失敗", {edited: errors_after[edited]})
    data = {
        key: value
        for key, value in result.data.items()
        if key != "summary" and not (isinstance(value, str) and not value)
    }
    payload: dict[str, Any] = {"ok": True}
    if data:
        payload["data"] = _round_all(_json_safe(data))
    # The session repeats every rebuild error of the document after each command.
    unchanged = {
        f"{part_id}/{feature_id}: {message}"
        for (part_id, feature_id), message in errors_after.items()
        if errors_before.get((part_id, feature_id)) == message
    }
    warnings = [warning for warning in result.warnings if warning not in unchanged]
    if warnings:
        payload["warnings"] = warnings
    part_id = data.get("part_id", arguments.get("part_id"))
    if isinstance(part_id, str):
        part = next((p for p in document.parts if p.id == part_id), None)
        geometry = part_geometry(part) if part is not None else None
        if geometry is not None:
            payload["part_geometry"] = geometry
    return ToolOutcome(True, payload)
