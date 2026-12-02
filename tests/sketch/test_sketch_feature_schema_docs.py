"""The documented sketch/extrude schemas match what the sketch model really stores."""

from __future__ import annotations

import pytest

from shincad.core.features import get_feature_type
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.sketch import Sketch, SketchPlane


def _doc_schema() -> dict:
    return get_feature_type("sketch").documented_schema()


@pytest.mark.parametrize("plane", ["top", "front", "right"])
def test_real_sketches_match_the_documented_schema(plane: str) -> None:
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_rectangle(0, 0, 10, 5)
    center = sketch.add_point(20, 20)
    sketch.add_circle(center, 3)
    validate({"sketch": sketch.to_dict()}, _doc_schema())


def test_custom_plane_trio_matches_the_documented_schema() -> None:
    sketch = Sketch(SketchPlane(origin=(0, 0, 5), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    validate({"sketch": sketch.to_dict()}, _doc_schema())


def test_documented_schema_flags_what_from_dict_rejects() -> None:
    data = Sketch(SketchPlane.named("top")).to_dict()
    del data["counters"]
    with pytest.raises(SchemaError):
        validate({"sketch": data}, _doc_schema())
    data = Sketch(SketchPlane.named("top")).to_dict()
    data["entities"] = [{"kind": "hyperbola", "id": "s1"}]
    with pytest.raises(SchemaError):
        validate({"sketch": data}, _doc_schema())


def test_runtime_validation_is_unchanged() -> None:
    # Bad sketch data must still reach Sketch.from_dict and its messages.
    feature_type = get_feature_type("sketch")
    assert feature_type.schema["properties"]["sketch"] == {"type": "object"}
    validate({"sketch": {"version": 99}}, feature_type.schema)


def test_extrude_depth_stays_unconstrained_but_documented() -> None:
    schema = get_feature_type("extrude").schema
    assert set(schema["properties"]["depth"]) == {"description"}
    validate(apply_defaults({"sketch": "f1", "depth": {"stale": True}}, schema), schema)
    assert get_feature_type("extrude").description and get_feature_type("sketch").description
