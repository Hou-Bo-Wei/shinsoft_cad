"""Session: executes commands against a Document with snapshot undo/redo.

Failures never raise: ``Session.execute`` returns ``ok=False`` and always
restores the document when a handler fails. Undo/redo are whole-document
snapshots (``to_dict`` / ``load_state``), not inverse operations. Commands can
be grouped (``begin_group`` / ``end_group`` / ``group``) so that several
executions collapse into a single undo entry.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from shincad.core.commands import (
    CommandError,
    CommandRegistry,
    CommandResult,
    CommandSpec,
    default_registry,
)
from shincad.core.schema import SchemaError, apply_defaults, validate

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["Session"]

_logger = logging.getLogger("shincad.core")


@dataclass
class _Entry:
    """One undo/redo slot: two document snapshots plus a menu label."""

    label: str
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)


@dataclass
class _GroupState:
    """Open group bookkeeping; only the outermost group records."""

    label: str
    depth: int = 0
    before: dict | None = None
    after: dict | None = None
    changed: bool = False


def _plain_message(exc: BaseException) -> str:
    text = str(exc)
    if not text:
        text = type(exc).__name__
    # KeyError message is the repr of the key; strip the surrounding quotes form.
    if isinstance(exc, KeyError) and text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    return text


def _unknown_key_message(name: str, schema: dict, params: dict) -> CommandResult | None:
    """Command result for top-level keys the schema does not know about."""
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return None
    additional = schema.get("additionalProperties", False)
    if additional is not False:
        return None
    for key in params:
        if key not in properties:
            if properties:
                message = f"指令 {name!r} 不接受參數 {key!r}；可用參數：{', '.join(properties)}"
            else:
                message = f"指令 {name!r} 不接受參數 {key!r}"
            if "params" in properties:
                message += "。若是特徵的尺寸，請放在 'params' 內"
            return CommandResult(ok=False, message=message)
    return None


def _enum_hint(schema: dict, detail: str) -> str | None:
    """Available enum values for a top-level property validation error."""
    path = detail.split(": ", 1)[0]
    if not path.startswith("$."):
        return None
    parts = path.split(".")
    if len(parts) != 2:
        return None
    prop_schema = schema.get("properties", {}).get(parts[1]) if isinstance(schema.get("properties"), dict) else None
    if not isinstance(prop_schema, dict):
        return None
    enum = prop_schema.get("enum")
    if not isinstance(enum, list) or not enum:
        return None
    return "；可用值：" + "，".join(str(value) for value in enum)


class Session:
    """Command execution context bound to one Document."""

    def __init__(
        self,
        document: "Document | None" = None,
        registry: CommandRegistry | None = None,
        max_undo: int = 100,
    ) -> None:
        if document is None:
            from shincad.core.document import Document

            document = Document()
        if registry is None:
            registry = default_registry()
        if isinstance(max_undo, bool) or not isinstance(max_undo, int) or max_undo < 1:
            raise ValueError(f"max_undo 必須是不小於 1 的整數，收到 {max_undo!r}")
        self.document: Document = document
        self.registry = registry
        self.max_undo = max_undo
        self._undo: list[_Entry] = []
        self._redo: list[_Entry] = []
        self._group: _GroupState | None = None
        self._group_generation = 0

    # -- execution -----------------------------------------------------------

    def execute(self, name: str, params: dict | None = None) -> CommandResult:
        """Run command ``name``; never raises, failures come back ok=False."""
        try:
            spec = self.registry.get(name)
        except KeyError:
            return CommandResult(ok=False, message=f"找不到指令 {name!r}")

        try:
            schema = spec.get_schema()
            if not isinstance(schema, dict):
                raise SchemaError(f"指令 {name} 的 schema 必須是物件（object）")
        except SchemaError as exc:
            return CommandResult(ok=False, message=str(exc))
        except Exception as exc:  # noqa: BLE001
            _logger.exception("command %r schema resolution failed", name)
            return CommandResult(ok=False, message=f"internal error: {exc}")

        if params is None:
            params = {}
        if not isinstance(params, dict):
            return CommandResult(
                ok=False,
                message=(
                    f"指令 {name!r} 的 params 必須是物件（object），"
                    f"收到 {type(params).__name__}"
                ),
            )

        unknown = _unknown_key_message(name, schema, params)
        if unknown is not None:
            return unknown

        provided = dict(params)
        try:
            filled = apply_defaults(provided, schema)
            validate(filled, schema)
        except SchemaError as exc:
            detail = str(exc)
            hint = _enum_hint(schema, detail)
            if hint is not None:
                detail += hint
            return CommandResult(ok=False, message=f"指令 {name!r} 的參數不正確：{detail}")

        before = self.document.to_dict()
        return self._run(spec, filled, before)

    def _run(self, spec: CommandSpec, params: dict, before: dict) -> CommandResult:
        """Invoke the handler, then rebuild/record; failures restore ``before``."""
        try:
            data = spec.handler(self.document, params)
        except CommandError as exc:
            return self._fail_restoring(before, str(exc))
        except (KeyError, ValueError, IndexError) as exc:
            return self._fail_restoring(
                before,
                f"指令 {spec.name!r} 執行失敗：{_plain_message(exc)}",
            )
        except Exception as exc:  # noqa: BLE001
            _logger.exception("command %r failed with an internal error", spec.name)
            return self._fail_restoring(before, f"internal error: {exc}")
        except BaseException:
            self._safe_restore(before)
            raise
        if data is None:
            data = {}
        if not isinstance(data, dict):
            self._safe_restore(before)
            return CommandResult(
                ok=False,
                message=f"指令 {spec.name!r} 的 handler 回傳 {type(data).__name__}，必須是物件（object）",
            )
        if spec.view_only:
            self.document.notify_view()
            return CommandResult(ok=True, data=data)
        try:
            self.document.rebuild_all()
            warnings = self._collect_warnings()
            after = self.document.to_dict()
        except Exception as exc:  # noqa: BLE001
            _logger.exception("command %r post-processing failed", spec.name)
            self._safe_restore(before)
            return CommandResult(ok=False, message=f"指令執行後重建失敗：{exc}")
        changed = after != before
        group = self._group
        if group is not None:
            if group.before is None:
                group.before = before
            if changed:
                group.after = after
                group.changed = True
                self.document.notify()
        else:
            if changed:
                self._push_undo(spec.label, before, after)
            self.document.notify()
        return CommandResult(ok=True, data=data, warnings=warnings)

    def _restore(self, snapshot: dict) -> None:
        self.document.load_state(snapshot)
        self.document.rebuild_all()
        self.document.notify()

    def _fail_restoring(self, snapshot: dict, message: str) -> CommandResult:
        """Restore ``snapshot`` after a failed command; report restore failures."""
        try:
            self._restore(snapshot)
        except Exception as exc:
            _logger.exception("failed to restore document snapshot")
            return CommandResult(ok=False, message=f"還原失敗（{message}）：{exc}")
        return CommandResult(ok=False, message=message)

    def _safe_restore(self, snapshot: dict) -> None:
        try:
            self._restore(snapshot)
        except Exception:
            _logger.exception("failed to restore document snapshot")

    def _collect_warnings(self) -> list[str]:
        warnings: list[str] = []
        for part in self.document.parts:
            for feature_id, status in part.statuses.items():
                if status.state == "error":
                    warnings.append(f"{part.id}/{feature_id}: {status.message}")
        warnings.extend(self.document.runtime.get("warnings", []))
        return warnings

    # -- undo / redo -----------------------------------------------------------

    def _push_undo(self, label: str, before: dict, after: dict) -> None:
        self._undo.append(_Entry(label=label, before=before, after=after))
        self._redo.clear()
        while len(self._undo) > self.max_undo:
            self._undo.pop(0)

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @property
    def undo_label(self) -> str | None:
        return self._undo[-1].label if self._undo else None

    @property
    def redo_label(self) -> str | None:
        return self._redo[-1].label if self._redo else None

    def history(self) -> list[str]:
        """Undo labels from oldest to newest."""
        return [entry.label for entry in self._undo]

    def undo(self) -> bool:
        if self._group is not None:
            raise RuntimeError("群組進行中不可執行復原/重做")
        if not self._undo:
            return False
        entry = self._undo.pop()
        self._restore(entry.before)
        self._redo.append(entry)
        return True

    def redo(self) -> bool:
        if self._group is not None:
            raise RuntimeError("群組進行中不可執行復原/重做")
        if not self._redo:
            return False
        entry = self._redo.pop()
        self._restore(entry.after)
        self._undo.append(entry)
        return True

    def clear_history(self) -> None:
        self._undo.clear()
        self._redo.clear()

    # -- groups ------------------------------------------------------------------

    def begin_group(self, label: str) -> None:
        if self._group is None:
            self._group = _GroupState(label=label)
        self._group.depth += 1

    def end_group(self) -> None:
        if self._group is None:
            raise RuntimeError("沒有進行中的群組，無法執行 end_group")
        self._group.depth -= 1
        if self._group.depth == 0:
            state = self._group
            self._group = None
            if (
                state.changed
                and state.before is not None
                and state.after is not None
                and state.before != state.after
            ):
                self._push_undo(state.label, state.before, state.after)

    @property
    def in_group(self) -> bool:
        return self._group is not None

    def abort_group(self) -> None:
        """End all open groups and restore the document to the group's start."""
        state = self._group
        if state is None:
            raise RuntimeError("沒有進行中的群組")
        before = state.before
        self._group = None
        self._group_generation += 1
        if before is not None:
            self._restore(before)

    def revert_in_group(self, snapshot: dict) -> None:
        """Restore ``snapshot`` (a ``document.to_dict()`` taken inside the open group).

        Takes back commands that already succeeded within the group without
        closing it; the group's undo entry then ends at the restored state.
        """
        state = self._group
        if state is None:
            raise RuntimeError("沒有進行中的群組，無法在群組內復原")
        self._restore(snapshot)
        if state.before is None:
            return
        restored = self.document.to_dict()
        state.after = restored
        state.changed = restored != state.before

    @contextmanager
    def group(self, label: str) -> Iterator[None]:
        """Context manager; exceptions inside do not undo completed commands."""
        self.begin_group(label)
        generation = self._group_generation
        try:
            yield
        finally:
            if self._group_generation == generation:
                self.end_group()
