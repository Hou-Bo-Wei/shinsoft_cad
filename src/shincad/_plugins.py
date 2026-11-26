"""Deferred loading of optional feature packages.

``shincad.core`` must not import ``shincad.sketch`` (the dependency direction
is sketch -> core), and importing it from ``shincad/__init__`` would drag
cadquery into light entry points such as ``shincad.llm.client``. Optional
packages are therefore only recorded here and imported when the feature type
registry is first consulted.
"""

from __future__ import annotations

import importlib
import logging
import sys
import threading

__all__ = ["ensure_loaded", "load_failure_summary", "register_provider"]

_logger = logging.getLogger("shincad.plugins")

_lock = threading.Lock()
_providers: list[str] = []
# module name -> why its most recent import attempt failed
_failures: dict[str, str] = {}


def register_provider(module_name: str) -> None:
    """Record an optional plugin module to import on first feature-type lookup."""
    if not isinstance(module_name, str) or not module_name.strip():
        raise TypeError(f"plugin 模組名必須是非空字串，收到 {module_name!r}")
    with _lock:
        if module_name not in _providers:
            _providers.append(module_name)


def ensure_loaded(*, retry_failed: bool = True) -> None:
    """Return once every registered provider has finished importing.

    Safe to call at any time, including while a provider is loading. A provider
    that fails to import is logged and skipped so the other feature types keep
    working. Later calls try it again unless ``retry_failed`` is False.
    """
    # No "already loaded" bookkeeping and no lock around the import: importlib
    # makes other threads wait for a half-imported module and hands the
    # importing thread itself the partial one. A flag of our own would let a
    # caller skip a provider that has not registered yet, and a lock of our own
    # could deadlock against the import locks.
    for name in tuple(_providers):
        if not retry_failed and name in _failures:
            continue
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001  (one plugin must not break the rest)
            _record_failure(name, exc)
        else:
            if _failures.pop(name, None) is not None:
                _bind_submodules(name)


def load_failure_summary() -> str:
    """User-facing (zh-TW) list of providers that failed to import, or ""."""
    return "；".join(
        f"外掛模組 '{name}' 載入失敗：{reason}"
        for name, reason in tuple(_failures.items())
    )


def _record_failure(name: str, exc: Exception) -> None:
    reason = f"{type(exc).__name__}: {exc}"
    # lookups retry often; log each distinct failure only once
    if _failures.get(name) != reason:
        _logger.error("plugin %r failed to import", name, exc_info=exc)
    _failures[name] = reason


def _bind_submodules(package: str) -> None:
    """Attach submodules left over from a failed attempt to the retried package.

    They stay in ``sys.modules``, so the successful import does not set them as
    attributes again and ``package.submodule`` access would fail.
    """
    prefix = f"{package}."
    for full_name, module in tuple(sys.modules.items()):
        if not full_name.startswith(prefix):
            continue
        parent_name, _, child = full_name.rpartition(".")
        parent = sys.modules.get(parent_name)
        if parent is not None and not hasattr(parent, child):
            setattr(parent, child, module)
