"""設計表格 (design table): configurations as a table, rows = configurations, columns = what varies.

Column names (SolidWorks style, the header cells of the table):

- ``w``                    a parameter of the part's parameter table;
- ``depth@伸長填料1``       a parameter of a feature (feature name or id after the ``@``);
- ``c3@草圖1``              a driving dimension of a sketch (constraint id; angle dimensions are not offered);
- ``$壓縮@伸長除料1``        suppression of a feature (cell 壓縮 / 恢復壓縮);
- ``$材質``                 the material (a name of the material library; empty = none);
- ``$說明``                 the description of the configuration (used by the BOM).

An empty cell means "inherit the default configuration's value". The whole table is applied in one command, so it is
one undo step and either all of it is applied or none.
"""

from __future__ import annotations

import copy
import csv
import importlib
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from shincad.core.configurations import ConfigError, check_config_name

if TYPE_CHECKING:
    from shincad.core.document import Part

__all__ = [
    "Column",
    "apply_table",
    "available_columns",
    "export_table",
    "parse_column",
    "parse_csv",
    "table_csv",
]

SUPPRESS_PREFIX = "$壓縮@"
SUPPRESS_PREFIX_EN = "$SUPPRESS@"
MATERIAL_COLUMN = "$材質"
DESCRIPTION_COLUMN = "$說明"
SUPPRESSED_TEXT, ACTIVE_TEXT = "壓縮", "恢復壓縮"

_TRUE = {"壓縮", "s", "suppressed", "suppress", "1", "true", "yes", "y", "是"}
_FALSE = {"恢復壓縮", "恢復", "u", "unsuppressed", "unsuppress", "0", "false", "no", "n", "否", "取消壓縮", "解除壓縮"}


@dataclass(frozen=True)
class Column:
    text: str
    #: "param" | "feature" | "sketch" | "suppressed" | "material" | "description"
    kind: str
    name: str = ""  # parameter name, feature param key, or constraint id
    feature_id: str = ""

    def label(self) -> str:
        return self.text


def _sketch_provider():  # type: ignore[no-untyped-def]
    # core must not import the sketch package statically; the dependency points the other way
    return importlib.import_module("shincad.sketch.config_dims")


def _find_feature(part: "Part", ref: str) -> Any:
    for feature in part.features:
        if feature.id == ref:
            return feature
    matches = [f for f in part.features if f.name == ref]
    if not matches:
        raise ConfigError(f"找不到特徵 {ref!r}")
    if len(matches) > 1:
        raise ConfigError(f"特徵名稱 {ref!r} 有多個，請改用特徵 id")
    return matches[0]


def parse_column(part: "Part", text: str) -> Column:
    """Resolve a header cell against ``part``; ``ConfigError`` when it names nothing."""
    text = text.strip()
    if not text:
        raise ConfigError("欄位名稱不可空白")
    if text == MATERIAL_COLUMN:
        return Column(text, "material")
    if text == DESCRIPTION_COLUMN:
        return Column(text, "description")
    for prefix in (SUPPRESS_PREFIX, SUPPRESS_PREFIX_EN):
        if text.startswith(prefix):
            return Column(text, "suppressed", feature_id=_find_feature(part, text[len(prefix):]).id)
    if "@" in text:
        key, _, ref = text.partition("@")
        feature = _find_feature(part, ref.strip())
        key = key.strip()
        if feature.type == "sketch":
            return Column(text, "sketch", key, feature.id)
        return Column(text, "feature", key, feature.id)
    if text not in part.params:
        raise ConfigError(f"找不到參數 {text!r}（特徵尺寸請寫成 欄位@特徵名稱，例如 depth@伸長填料1）")
    return Column(text, "param", text)


def _unique_ref(part: "Part", feature: Any) -> str:
    names = [f.name for f in part.features]
    return feature.name if names.count(feature.name) == 1 else feature.id


def available_columns(part: "Part") -> list[str]:
    """Columns worth offering for ``part`` (the table dialog's picker): parameters, numeric feature values, sketch
    dimensions, suppression of each feature, material and description."""
    columns = list(part.params.names())
    sketch_dims = None
    for feature in part.features:
        ref = _unique_ref(part, feature)
        if feature.type == "sketch":
            try:
                sketch_dims = sketch_dims or _sketch_provider()
                dims = sketch_dims.dimensions_of(feature.params["sketch"])
            except Exception:  # noqa: BLE001  (an unreadable sketch just offers no dimensions)
                dims = []
            columns.extend(f"{cid}@{ref}" for cid, _type, _value in dims)
            continue
        for key, value in feature.params.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                columns.append(f"{key}@{ref}")
    columns.extend(f"{SUPPRESS_PREFIX}{_unique_ref(part, f)}" for f in part.features)
    columns.extend([MATERIAL_COLUMN, DESCRIPTION_COLUMN])
    return columns


# -- reading --------------------------------------------------------------------------------------------------------


def _material_name(material: dict | None) -> str:
    return str(material.get("name", "")) if isinstance(material, dict) else ""


def _cell_of(part: "Part", data: Any, config_description: str, column: Column) -> Any:
    kind = column.kind
    if kind == "param":
        return data.params.get(column.name, "")
    if kind == "feature":
        return data.features[column.feature_id][0].get(column.name, "")
    if kind == "sketch":
        sketch = data.features[column.feature_id][0].get("sketch")
        value = _sketch_provider().dimension_value(sketch, column.name) if isinstance(sketch, dict) else None
        return "" if value is None else value
    if kind == "suppressed":
        return SUPPRESSED_TEXT if data.features[column.feature_id][1] else ACTIVE_TEXT
    if kind == "material":
        return _material_name(data.material)
    return config_description


def export_table(part: "Part", columns: list[str] | None = None) -> tuple[list[str], list[dict[str, Any]]]:
    """``(columns, rows)``: the effective value of every column in every configuration (a table that applies back as is)."""
    parsed_texts = list(columns) if columns is not None else available_columns(part)
    parsed = [parse_column(part, text) for text in parsed_texts]
    rows: list[dict[str, Any]] = []
    for config in part.configs.items:
        data = part.configs.data_of(config.name)
        rows.append({"config": config.name, "values": [_cell_of(part, data, config.description, c) for c in parsed]})
    return [c.text for c in parsed], rows


# -- CSV ---------------------------------------------------------------------------------------------------------------


def table_csv(columns: list[str], rows: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["設計表格", *columns])
    for row in rows:
        writer.writerow([row["config"], *("" if v is None else v for v in row["values"])])
    return buffer.getvalue()


def parse_csv(text: str) -> tuple[list[str], list[dict[str, Any]]]:
    """The inverse of :func:`table_csv`: a header row (first cell is a label) and one row per configuration."""
    reader = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    reader = [r for r in reader if any(cell.strip() for cell in r)]
    if not reader:
        raise ConfigError("CSV 是空的")
    header = [cell.strip() for cell in reader[0]]
    columns = header[1:]
    if not columns:
        raise ConfigError("CSV 的標題列沒有任何欄位")
    rows: list[dict[str, Any]] = []
    for line in reader[1:]:
        name = line[0].strip()
        cells = [cell.strip() for cell in line[1:]]
        cells += [""] * (len(columns) - len(cells))
        rows.append({"config": name, "values": cells[: len(columns)]})
    return columns, rows


# -- applying ----------------------------------------------------------------------------------------------------------


def _is_empty(cell: Any) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())


def _convert(cell: Any, existing: Any) -> Any:
    """A table cell as the value to store (numbers stay numbers, other text is an expression/enum string)."""
    if isinstance(cell, bool):
        return cell
    if isinstance(cell, (int, float)):
        return cell
    text = str(cell).strip()
    if isinstance(existing, bool):
        return text.lower() in _TRUE | {"是", "on"}
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _parse_suppressed(cell: Any) -> bool:
    if isinstance(cell, bool):
        return cell
    text = str(cell).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ConfigError(f"壓縮欄位的值要是「壓縮」或「恢復壓縮」，收到 {cell!r}")


def _set_material(part: "Part", name: str) -> None:
    from shincad.core.materials import MaterialError, MaterialLibrary

    if not name:
        part.material = None
        return
    try:
        found = MaterialLibrary.load().get(name)
    except MaterialError as exc:
        raise ConfigError(str(exc)) from None
    if found is None:
        raise ConfigError(f"材質庫沒有「{name}」")
    part.material = found.to_dict()


def _item_of(column: Column) -> tuple:
    if column.kind == "param":
        return ("param", column.name)
    if column.kind in ("feature", "sketch"):
        return ("feature", column.feature_id, "sketch" if column.kind == "sketch" else column.name)
    if column.kind == "suppressed":
        return ("suppressed", column.feature_id)
    return ("material",)


def _apply_cell(part: "Part", column: Column, cell: Any, is_base: bool) -> None:
    """Write one cell into the active configuration (``part.configs.active`` is the row's configuration)."""
    from shincad.core.builtin_commands import _validated_params
    from shincad.core.commands import CommandError

    if column.kind == "description":
        part.configs.active_config().description = "" if cell is None else str(cell)
        return
    if _is_empty(cell):
        if not is_base:
            part.configs.reset_to_base([_item_of(column)])
        return
    if column.kind == "param":
        part.params.set(column.name, _convert(cell, part.params.raw(column.name) if column.name in part.params else None))
    elif column.kind == "feature":
        feature = part.find(column.feature_id)
        merged = dict(feature.params)
        merged[column.name] = _convert(cell, feature.params.get(column.name))
        try:
            _validated_params(feature.name, merged, feature.type)
        except CommandError as exc:
            raise ConfigError(str(exc)) from None
        feature.params = copy.deepcopy(merged)
    elif column.kind == "sketch":
        feature = part.find(column.feature_id)
        try:
            number = float(_convert(cell, 0.0))
        except (TypeError, ValueError):
            raise ConfigError(f"草圖尺寸 {column.text} 需要數值，收到 {cell!r}") from None
        try:
            solved = _sketch_provider().set_dimension_value(feature.params["sketch"], column.name, number)
        except Exception as exc:  # noqa: BLE001
            raise ConfigError(f"{column.text}：{exc}") from None
        feature.params = {**feature.params, "sketch": solved}
    elif column.kind == "suppressed":
        part.find(column.feature_id).suppressed = _parse_suppressed(cell)
    elif column.kind == "material":
        _set_material(part, str(cell).strip())


def apply_table(part: "Part", columns: list[str], rows: list[dict[str, Any]], *, delete_missing: bool = False) -> dict[str, Any]:
    """Apply the table: missing configurations are created, every cell is written into its configuration.

    Raises ``ConfigError`` on the first bad cell (the command layer then restores the document, so it is all or nothing).
    """
    if not columns:
        raise ConfigError("設計表格至少要有一個欄位")
    if len(set(columns)) != len(columns):
        raise ConfigError("設計表格的欄位不可重複")
    parsed = [parse_column(part, text) for text in columns]
    names = [check_config_name(str(row.get("config", ""))) for row in rows]
    if len(set(names)) != len(names):
        raise ConfigError("設計表格的組態名稱不可重複")
    for row in rows:
        if len(row.get("values", [])) != len(parsed):
            raise ConfigError(f"組態 {row.get('config')!r} 的欄位數（{len(row.get('values', []))}）與標題列（{len(parsed)}）不同")
    configs = part.configs
    created: list[str] = []
    changed: list[str] = []
    for row in rows:
        name = str(row["config"])
        if not configs.has(name):
            configs.add(name, copy_from=configs.base.name)
            created.append(name)
        with configs.editing(name):
            is_base = configs.active == configs.base.name
            for column, cell in zip(parsed, row["values"]):
                _apply_cell(part, column, cell, is_base)
        changed.append(name)
    deleted: list[str] = []
    if delete_missing:
        keep = set(names) | {configs.base.name}
        for config in list(configs.items):
            if config.name not in keep:
                if configs.active == config.name:
                    configs.activate(configs.base.name)
                configs.delete(config.name)
                deleted.append(config.name)
    return {"created": created, "applied": changed, "deleted": deleted}
