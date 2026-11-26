"""Exceptions for the sketch data model and profile extraction."""


class SketchError(ValueError):
    """Invalid sketch model, parameter, or serialized data."""


class SketchProfileError(SketchError):
    """Profile extraction failed (open chains are not errors; ambiguity is)."""
