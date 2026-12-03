"""Command registry: named, schema-validated, undoable user actions.

Every user action (GUI buttons, LLM tool calls) goes through a
``CommandRegistry`` entry: a name (usable as an LLM tool name), a parameter
JSON Schema, a zh-TW description and a handler that mutates the ``Document``.
The LLM tool list is generated from the registry via ``tool_schemas()``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

__all__ = [
    "CommandError",
    "CommandRegistry",
    "CommandResult",
    "CommandSpec",
    "DuplicateCommandError",
    "default_registry",
]

if TYPE_CHECKING:
    from shincad.core.document import Document

_COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


class CommandError(Exception):
    """Command execution failure; the message is user-facing (zh-TW)."""


class DuplicateCommandError(ValueError):
    """Raised when registering a command name that is already registered."""


@dataclass
class CommandResult:
    """Outcome of executing one command."""

    ok: bool
    message: str = ""
    data: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        """JSON-safe dict."""
        return {
            "ok": bool(self.ok),
            "message": self.message,
            "data": dict(self.data),
            "warnings": list(self.warnings),
        }


@dataclass
class CommandSpec:
    """One command: name, description, schema and handler.

    ``touches_files``: the command reads or writes the file system; such
    commands are never offered to the LLM (``tool_schemas`` skips them).

    ``view_only``: the command only changes display state (``Document.view``):
    no rebuild, no undo entry, ``Document.notify_view`` instead of ``notify``.

    ``assembly_only``: the command works on assembly documents; the part window's assistant does
    not get it as a tool (``build_toolset(include_assembly=True)`` does).

    ``drawing_only``: the command works on drawing documents (never offered to the part or assembly assistant).

    ``feature_type_variants``: the schema has a ``type`` property naming a
    feature type and a ``params`` object holding that type's parameters. Tool
    generators may then publish one variant per feature type, with ``type``
    fixed and ``params`` described by the feature type's own schema.
    """

    name: str
    description: str
    label: str
    schema: dict | Callable[[], dict]
    handler: Callable[["Document", dict], dict | None]
    touches_files: bool = False
    feature_type_variants: bool = False
    view_only: bool = False
    assembly_only: bool = False
    drawing_only: bool = False

    def get_schema(self) -> dict:
        """Resolve the schema; callables are invoked lazily."""
        if callable(self.schema):
            return self.schema()
        return self.schema


class CommandRegistry:
    """Ordered registry of ``CommandSpec`` objects."""

    def __init__(self) -> None:
        self._specs: dict[str, CommandSpec] = {}

    def register(self, spec: CommandSpec, *, replace: bool = False) -> None:
        """Add ``spec``; duplicate names raise ValueError unless replace=True."""
        if not isinstance(spec, CommandSpec):
            raise TypeError(f"register expects a CommandSpec, got {type(spec).__name__}")
        if not isinstance(spec.name, str) or not _COMMAND_NAME_RE.fullmatch(spec.name):
            raise ValueError(f"invalid command name: {spec.name!r}")
        if spec.name in self._specs and not replace:
            raise DuplicateCommandError(f"command {spec.name!r} is already registered")
        self._specs[spec.name] = spec

    def get(self, name: str) -> CommandSpec:
        """Look up a command; KeyError when missing."""
        if not isinstance(name, str) or name not in self._specs:
            raise KeyError(f"unknown command: {name!r}")
        return self._specs[name]

    def names(self) -> list[str]:
        """All command names in registration order."""
        return list(self._specs)

    def specs(self) -> list[CommandSpec]:
        """All commands in registration order."""
        return list(self._specs.values())

    def tool_schemas(self) -> list[dict]:
        """OpenAI-compatible tool schemas, one per command (file commands excluded)."""
        tools: list[dict] = []
        for spec in self._specs.values():
            if spec.touches_files:
                continue
            schema = spec.get_schema()
            if not isinstance(schema, dict):
                raise TypeError(f"command {spec.name!r}: schema must be a dict")
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": copy.deepcopy(schema),
                    },
                }
            )
        return tools


registry: CommandRegistry | None = None


def default_registry() -> CommandRegistry:
    """Module-level registry with built-in commands registered (idempotent)."""
    global registry
    if registry is None:
        registry = CommandRegistry()
        from shincad.core import builtin_commands

        builtin_commands.register_builtin_commands(registry)
        _register_optional_commands(registry)
    return registry


#: Packages above ``core`` in the dependency direction that add commands (imported by name, not statically).
_COMMAND_PROVIDERS = (
    "shincad.assembly.commands", "shincad.drawing.commands", "shincad.core.material_commands",
    "shincad.core.sheetmetal_commands", "shincad.core.body_commands", "shincad.core.config_commands",
    "shincad.assembly.config_commands", "shincad.drawing.config_commands",
    "shincad.core.weldment_commands", "shincad.core.appearance_commands", "shincad.core.productivity_commands",
    "shincad.simulation.commands", "shincad.assembly.motion_commands", "shincad.core.forming_tool_commands",
)


def _register_optional_commands(target: CommandRegistry) -> None:
    import importlib
    import logging

    for module_name in _COMMAND_PROVIDERS:
        try:
            importlib.import_module(module_name).register_commands(target)
        except Exception:  # noqa: BLE001  (a broken optional package must not take the core commands down)
            logging.getLogger("shincad.core").exception("command provider %r failed to load", module_name)
