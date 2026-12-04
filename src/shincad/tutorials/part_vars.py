"""Demo variables for part lessons: ``${sketch_1}``, ``${extrude_2}``... are the ids of the part's features of that type, in order."""

from __future__ import annotations

from typing import Any

from shincad.core.document import Document

__all__ = ["part_variables"]


def part_variables(document: Document) -> dict[str, Any]:
    """``{"<type>_<n>": feature id}`` (n counts from 1) for the first part's features, so a demo can refer to
    a sketch it drew earlier (``form_set`` of a sweep's profile) without having stored its id."""
    if not document.parts:
        return {}
    counts: dict[str, int] = {}
    found: dict[str, Any] = {}
    for feature in document.parts[0].features:
        counts[feature.type] = counts.get(feature.type, 0) + 1
        found[f"{feature.type}_{counts[feature.type]}"] = feature.id
    return found
