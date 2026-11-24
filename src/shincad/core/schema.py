"""Minimal JSON-schema-like validation for command argument checking.

Pure Python, no JSON library: the schema is a plain ``dict`` following the
layout used by the command system's tool schemas.
"""

from __future__ import annotations

import copy
import math

__all__ = ["SchemaError", "validate", "apply_defaults"]


class SchemaError(ValueError):
    """Raised when a value does not match its schema, message includes the path."""


def _type_ok(value: object, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        # Ints are exact-valued; floats must be finite. Comparisons against huge
        # ints stay exact below because ints are never coerced to float here.
        if isinstance(value, int):
            return True
        return math.isfinite(value)
    if expected == "integer":
        # bool is a subclass of int; reject floats even when integral (3.0).
        return not isinstance(value, bool) and isinstance(value, int)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "null":
        return value is None
    raise SchemaError(f"{expected!r} is not a known type keyword")


def _type_name(value: object) -> str:
    return type(value).__name__


def _enum_equal(value: object, item: object) -> bool:
    if isinstance(value, bool) or isinstance(item, bool):
        return isinstance(value, bool) and isinstance(item, bool) and value is item
    if isinstance(value, (int, float)) and isinstance(item, (int, float)):
        return value == item
    if isinstance(value, list) and isinstance(item, list):
        return len(value) == len(item) and all(
            _enum_equal(a, b) for a, b in zip(value, item)
        )
    if isinstance(value, dict) and isinstance(item, dict):
        return set(value) == set(item) and all(
            _enum_equal(value[k], item[k]) for k in value
        )
    return type(value) is type(item) and value == item


_KNOWN_TYPE_KEYWORDS = frozenset(
    {"object", "string", "number", "integer", "boolean", "array", "null"}
)


def _find_bad_type_keyword(expected: list) -> str | None:
    for item in expected:
        if item not in _KNOWN_TYPE_KEYWORDS:
            return str(item)
    return None


def _is_plain_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_numeric_bounds(value: object, schema: dict, path: str) -> None:
    if not _is_plain_number(value):
        return
    if "minimum" in schema:
        minimum = schema["minimum"]
        if isinstance(minimum, bool) or not isinstance(minimum, (int, float)):
            raise SchemaError(f"{path}: 'minimum' must be a number")
        if value < minimum:
            raise SchemaError(f"{path}: value {value} below minimum {minimum}")
    if "maximum" in schema:
        maximum = schema["maximum"]
        if isinstance(maximum, bool) or not isinstance(maximum, (int, float)):
            raise SchemaError(f"{path}: 'maximum' must be a number")
        if value > maximum:
            raise SchemaError(f"{path}: value {value} above maximum {maximum}")
    if "exclusiveMinimum" in schema:
        exclusive = schema["exclusiveMinimum"]
        if isinstance(exclusive, bool) or not isinstance(exclusive, (int, float)):
            raise SchemaError(f"{path}: 'exclusiveMinimum' must be a number")
        if value <= exclusive:
            raise SchemaError(
                f"{path}: value {value} not above exclusive minimum {exclusive}"
            )


def validate(value: object, schema: dict, path: str = "$") -> None:
    """Validate ``value`` against ``schema``; raise SchemaError on mismatch."""
    if not isinstance(schema, dict):
        raise SchemaError(f"{path}: schema must be an object, got {type(schema).__name__}")

    expected = schema.get("type")
    if expected is not None:
        if isinstance(expected, list):
            bad_keyword = _find_bad_type_keyword(expected)
            if bad_keyword is not None:
                raise SchemaError(f"{path}: {bad_keyword!r} is not a known type keyword")
            if not any(_type_ok(value, t) for t in expected):
                expected_str = " or ".join(str(t) for t in expected)
                raise SchemaError(
                    f"{path}: expected {expected_str}, got {_type_name(value)}"
                )
        elif isinstance(expected, str):
            if expected not in _KNOWN_TYPE_KEYWORDS:
                raise SchemaError(f"{path}: {expected!r} is not a known type keyword")
            if not _type_ok(value, expected):
                raise SchemaError(
                    f"{path}: expected {expected}, got {_type_name(value)}"
                )
        else:
            raise SchemaError(f"{path}: invalid 'type' keyword: {expected!r}")

    if "enum" in schema:
        allowed = schema["enum"]
        if not any(_enum_equal(value, item) for item in allowed):
            raise SchemaError(f"{path}: value {value!r} not in enum")

    if "minimum" in schema or "maximum" in schema or "exclusiveMinimum" in schema:
        _check_numeric_bounds(value, schema, path)

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise SchemaError(
                f"{path}: string length {len(value)} below minLength {schema['minLength']}"
            )

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise SchemaError(f"{path}: {len(value)} items below minItems {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise SchemaError(f"{path}: {len(value)} items above maxItems {schema['maxItems']}")
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(value):
                validate(item, item_schema, f"{path}[{index}]")

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", ()):
            if name not in value:
                raise SchemaError(f"{path}: missing required property {name!r}")
        for name, item in value.items():
            if name in properties:
                validate(item, properties[name], f"{path}.{name}")
            elif schema.get("additionalProperties", True) is False:
                raise SchemaError(f"{path}: unexpected property {name!r}")


def apply_defaults(value: dict, schema: dict) -> dict:
    """Return a new dict with defaults filled in for missing top-level keys only."""
    if not isinstance(value, dict):
        raise SchemaError(
            f"$: apply_defaults expects an object value, got {type(value).__name__}"
        )
    if not isinstance(schema, dict):
        raise SchemaError(
            f"$: apply_defaults schema must be an object, got {type(schema).__name__}"
        )
    result = dict(value)
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise SchemaError(f"$: 'properties' must be an object, got {type(properties).__name__}")
    for name, item_schema in properties.items():
        if isinstance(item_schema, dict) and "default" in item_schema and name not in result:
            result[name] = copy.deepcopy(item_schema["default"])
    return result
