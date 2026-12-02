"""The sketch tool schema is precise enough to write sketches from it alone.

``shincad.core.schema`` ignores ``anyOf``, so a small strict checker (it refuses
keywords it does not know) stands in for the model reading the schema, and
instances are generated from the schema's own branches.
"""

from __future__ import annotations

import copy
import itertools

import pytest

from shincad.core.document import Document
from shincad.core.features import Feature, get_feature_type
from shincad.sketch import Sketch
from shincad.sketch.model import CONSTRAINT_SPECS

_ANNOTATIONS = {"description", "default"}
_KEYWORDS = {
    "type", "enum", "anyOf", "properties", "required", "additionalProperties", "items",
    "minItems", "maxItems", "minLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
}
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def conforms(value, schema: dict) -> bool:
    unknown = set(schema) - _KEYWORDS - _ANNOTATIONS
    assert not unknown, f"keywords this checker would silently ignore: {unknown}"
    expected = schema.get("type")
    if expected is not None:
        names = expected if isinstance(expected, list) else [expected]
        if not any(_TYPES[name](value) for name in names):
            return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if "anyOf" in schema and not any(conforms(value, branch) for branch in schema["anyOf"]):
        return False
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            return False
        if "maximum" in schema and value > schema["maximum"]:
            return False
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return False
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            return False
    if isinstance(value, str) and len(value) < schema.get("minLength", 0):
        return False
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            return False
        if "items" in schema and not all(conforms(item, schema["items"]) for item in value):
            return False
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        if any(name not in value for name in schema.get("required", [])):
            return False
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            return False
        if not all(conforms(item, properties[name]) for name, item in value.items() if name in properties):
            return False
    return True


def _data_schema() -> dict:
    return get_feature_type("sketch").documented_schema()["properties"]["sketch"]


def _accepted(data: dict) -> bool:
    try:
        Sketch.from_dict(data)
    except Exception:  # noqa: BLE001
        return False
    return True


def _sketch(entities=(), constraints=(), plane=None) -> dict:
    return {
        "version": 1,
        "name": "草圖",
        "plane": plane if plane is not None else {"name": "top"},
        "entities": list(entities),
        "constraints": list(constraints),
        "counters": {},
    }


# Points far enough apart for every entity kind; o/s/e make a valid arc.
_POINTS = [
    {"kind": "point", "id": "o", "x": 0, "y": 0},
    {"kind": "point", "id": "s", "x": 5, "y": 0},
    {"kind": "point", "id": "e", "x": 0, "y": 5},
    {"kind": "point", "id": "q", "x": 9, "y": 9},
]
_REFERENCE = {"p1": "s", "p2": "e", "center": "o", "start": "s", "end": "e", "major": "s", "minor": "e", "anchor": "o"}
_SAMPLES = {"points": ["o", "s", "e"], "tangents": [], "major_axis": "", "minor_axis": "", "curve": "", "font": ""}


def _value_for(name: str, schema: dict):
    """A sample value for property ``name`` taken from what its schema allows."""
    if "enum" in schema:
        return copy.deepcopy(schema["enum"][0])
    if name in _SAMPLES:
        return copy.deepcopy(_SAMPLES[name])
    if name in _REFERENCE:
        return _REFERENCE[name]
    kind = schema.get("type")
    if kind == "boolean":
        return False
    if kind == "number":
        return 2.5
    if kind == "string":
        return "new1"
    raise AssertionError(f"no sample for {name}: {schema}")


def _entity_branches() -> list[dict]:
    return _data_schema()["properties"]["entities"]["items"]["anyOf"]


def _kind_of(branch: dict) -> str:
    (kind,) = branch["properties"]["kind"]["enum"]
    return kind


def test_there_is_one_entity_branch_per_kind() -> None:
    assert [_kind_of(b) for b in _entity_branches()] == ["point", "line", "circle", "arc", "spline", "ellipse", "text"]


@pytest.mark.parametrize("kind", ["point", "line", "circle", "arc", "spline", "ellipse", "text"])
def test_an_entity_with_just_the_required_keys_is_accepted(kind: str) -> None:
    branch = next(b for b in _entity_branches() if _kind_of(b) == kind)
    assert branch["additionalProperties"] is False
    for keys in (branch["required"], list(branch["properties"])):
        entity = {key: _value_for(key, branch["properties"][key]) for key in keys}
        data = _sketch(_POINTS + [entity])
        assert conforms(data, _data_schema()), entity
        Sketch.from_dict(data)
    # every required key really is required
    for key in branch["required"]:
        broken = {k: v for k, v in entity.items() if k != key}
        assert not conforms(_sketch(_POINTS + [broken]), _data_schema()), key
        assert not _accepted(_sketch(_POINTS + [broken])), key


@pytest.mark.parametrize(
    "entity",
    [
        {"kind": "line", "id": "n", "p1": "s", "p2": "e"},
        {"kind": "circle", "id": "n", "center": "o", "radius": 1},
        {"kind": "arc", "id": "n", "center": "o", "start": "s", "end": "e"},
        {"kind": "point", "id": "n", "x": 1, "y": 1, "construction": False},
        {"kind": "point", "id": "n", "x": 1},
        {"kind": "circle", "id": "n", "center": "o", "radius": 0, "construction": False},
        {"kind": "line", "id": "n", "p1": "s", "p2": "e", "radius": 1, "construction": False},
        {"kind": "spline", "id": "n"},
    ],
)
def test_the_schema_rejects_entities_the_model_rejects(entity: dict) -> None:
    data = _sketch(_POINTS + [entity])
    assert not _accepted(data)
    assert not conforms(data, _data_schema())


def test_every_plane_branch_is_accepted() -> None:
    branches = _data_schema()["properties"]["plane"]["anyOf"]
    custom = {"origin": [1, 2, 3], "x_dir": [0, 1, 0], "y_dir": [0, 0, 1]}
    for branch in branches:
        plane = {}
        for key in branch["required"]:
            schema = branch["properties"][key]
            plane[key] = copy.deepcopy(schema["enum"][0]) if "enum" in schema else custom[key]
        data = _sketch(plane=plane)
        assert conforms(data, _data_schema()), plane
        Sketch.from_dict(data)


@pytest.mark.parametrize(
    "plane",
    [
        {"origin": [0, 0, 40], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]},  # the documented example
        {"origin": [1, 2, 3], "x_dir": [0.6, 0.8, 0], "y_dir": [0, 0, 1]},
    ],
)
def test_an_offset_or_tilted_plane_given_as_three_vectors_is_accepted(plane: dict) -> None:
    data = _sketch(plane=plane)
    assert conforms(data, _data_schema())
    Sketch.from_dict(data)


@pytest.mark.parametrize("name", ["top", "front", "right"])
def test_a_standard_plane_as_stored_conforms(name: str) -> None:
    stored = Sketch.from_dict(_sketch(plane={"name": name})).to_dict()
    assert conforms(stored, _data_schema()), stored["plane"]


@pytest.mark.parametrize(
    "plane",
    [
        {},
        {"origin": [0, 0, 40]},
        {"name": "top", "origin": [0, 0, 40]},
        {"origin": [0, 0, 40], "x_dir": [1, 0, 0]},
        {"name": "top", "origin": [0, 0, 40], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]},
        {"name": "side"},
    ],
)
def test_the_schema_rejects_incomplete_or_mixed_planes(plane: dict) -> None:
    data = _sketch(plane=plane)
    assert not _accepted(data)
    assert not conforms(data, _data_schema())


# ------------------------------------------------------------------ constraints

# two entities of each kind, so every signature has distinct references
_CONSTRAINT_ENTITIES = _POINTS + [
    {"kind": "line", "id": "line1", "p1": "s", "p2": "e", "construction": False},
    {"kind": "line", "id": "line2", "p1": "o", "p2": "q", "construction": False},
    {"kind": "circle", "id": "circle1", "center": "o", "radius": 1, "construction": False},
    {"kind": "circle", "id": "circle2", "center": "q", "radius": 2, "construction": False},
    {"kind": "arc", "id": "arc1", "center": "o", "start": "s", "end": "e", "construction": False},
    {"kind": "arc", "id": "arc2", "center": "o", "start": "e", "end": "s", "construction": False},
    {"kind": "spline", "id": "spline1", "points": ["o", "s", "e"]},
    {"kind": "spline", "id": "spline2", "points": ["o", "q"]},
    {"kind": "ellipse", "id": "ellipse1", "center": "o", "major": "s", "minor": "e"},
]
_IDS = {
    kind: [e["id"] for e in _CONSTRAINT_ENTITIES if e["kind"] == kind]
    for kind in ("point", "line", "circle", "arc", "spline", "ellipse")
}


def _refs(kinds: tuple[str, ...]) -> list[str]:
    used = {kind: itertools.count() for kind in _IDS}
    return [_IDS[kind][next(used[kind])] for kind in kinds]


def _signatures():
    for name, spec in CONSTRAINT_SPECS.items():
        for signature in spec.signatures:
            for kinds in itertools.product(*(sorted(s) for s in signature)):
                yield name, kinds


def _constraint(name: str, refs: list[str], value) -> dict:
    return {"id": "cn1", "type": name, "refs": refs, "value": value}


def _constraint_schema() -> dict:
    return _data_schema()["properties"]["constraints"]["items"]


def test_the_constraint_types_are_listed_exactly() -> None:
    assert _constraint_schema()["properties"]["type"]["enum"] == list(CONSTRAINT_SPECS)


@pytest.mark.parametrize(("name", "kinds"), list(_signatures()), ids=lambda v: str(v))
def test_every_documented_constraint_form_is_accepted(name: str, kinds: tuple[str, ...]) -> None:
    spec = CONSTRAINT_SPECS[name]
    value = 30 if spec.value_required else None
    data = _sketch(_CONSTRAINT_ENTITIES, [_constraint(name, _refs(kinds), value)])
    assert conforms(data, _data_schema()), data["constraints"]
    Sketch.from_dict(data)
    description = _data_schema()["properties"]["constraints"]["description"]
    line = next(part for part in description.split("\n") if part.startswith(name + "（"))
    for signature in spec.signatures:
        assert "[" + ", ".join("|".join(sorted(s)) for s in signature) + "]" in line, line


@pytest.mark.parametrize("name", list(CONSTRAINT_SPECS))
@pytest.mark.parametrize("value", [None, -1, 0, 0.5, 90, 180, 500])
def test_the_schema_and_the_model_agree_on_values(name: str, value) -> None:
    kinds = next(kinds for n, kinds in _signatures() if n == name)
    data = _sketch(_CONSTRAINT_ENTITIES, [_constraint(name, _refs(kinds), value)])
    assert conforms(data, _data_schema()) == _accepted(data)


@pytest.mark.parametrize("name", list(CONSTRAINT_SPECS))
def test_the_schema_and_the_model_agree_on_the_number_of_refs(name: str) -> None:
    spec = CONSTRAINT_SPECS[name]
    value = 30 if spec.value_required else None
    counts = {len(signature) for signature in spec.signatures}
    for count in range(0, 5):
        refs = (_IDS["point"] + _IDS["line"])[:count]
        data = _sketch(_CONSTRAINT_ENTITIES, [_constraint(name, refs, value)])
        assert conforms(data, _data_schema()) == (count in counts), (count, refs)


def test_an_unknown_constraint_type_is_rejected() -> None:
    data = _sketch(_CONSTRAINT_ENTITIES, [_constraint("length", ["line1"], 10)])
    assert not _accepted(data) and not conforms(data, _data_schema())


def test_units_are_stated() -> None:
    description = _data_schema()["properties"]["constraints"]["description"]
    for needle in ("mm", "度"):
        assert needle in description


# ------------------------------------------------------- the whole description


def test_the_example_in_the_description_conforms_and_builds() -> None:
    import json

    text = _data_schema()["description"]
    start = text.index('{"version"')
    example, _ = json.JSONDecoder().raw_decode(text[start:])
    assert conforms(example, _data_schema())
    document = Document()
    part = document.add_part("A")
    part.features.append(Feature("f1", "sketch", "草圖1", {"sketch": example}))
    part.features.append(Feature("f2", "extrude", "拉伸1", {"sketch": "f1", "depth": 40}))
    part.rebuild()
    assert [s.state for s in part.statuses.values()] == ["ok", "ok"]
    assert part.summary()["volume"] == pytest.approx(240000)
