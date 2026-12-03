"""Helpers to build a lesson's start file by code (no Qt). Used as ``StartFile(build=...)``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from shincad.core.document import Document
from shincad.core.session import Session
from shincad.tutorials.headless import blank_document, save_document_of
from shincad.tutorials.model import StartFile

__all__ = ["part_start", "save_part"]


def save_part(document: Document, folder: Path, name: str) -> Path:
    """Write a part document to ``folder/name.shcad`` and return the path."""
    return save_document_of("part", document, folder / name)


def part_start(build: Callable[[Session], None], name: str, description: str = "") -> StartFile:
    """A start file that is a part: ``build(session)`` fills a fresh part (``session.execute("feature_add", ...)``)."""

    def make(folder: Path) -> Path:
        document = blank_document("part")
        build(Session(document))
        return save_part(document, folder, name)

    return StartFile(make, description)
