"""系統選項: settings of the application (not of a document), kept as JSON in the user's data folder.

Colours, view animation, grid defaults, autosave, default folders, the keyboard shortcuts the user assigned, the S-key
toolbar and the mouse-gesture bindings. No Qt: the dialogs and the windows read ``app_options()`` and call ``save()``.

The data folder is ``%APPDATA%\\shincad`` (``SHINCAD_DATA_DIR`` overrides it; tests point it at a temporary folder).
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_GESTURES",
    "DEFAULT_S_TOOLBAR",
    "CONTEXTS",
    "OptionsError",
    "OptionsStore",
    "SystemOptions",
    "app_data_dir",
    "app_options",
    "default_dir",
    "start_path",
    "reset_app_options",
]

_logger = logging.getLogger("shincad.core")

OPTIONS_FILE = "options.json"
FORMAT_VERSION = 1
DATA_DIR_ENV = "SHINCAD_DATA_DIR"

#: The places a command set depends on: key -> label.
CONTEXTS = {"sketch": "草圖", "part": "零件", "assembly": "組合件", "drawing": "工程圖"}

#: S-key toolbar defaults: context -> action ids (the ids the windows give their actions, see ``gui/shortcuts.py``).
DEFAULT_S_TOOLBAR: dict[str, list[str]] = {
    "sketch": [
        "sketch.select", "sketch.line", "sketch.rectangle", "sketch.circle", "sketch.arc", "sketch.trim",
        "sketch.dimension", "sketch.construction", "sketch.confirm",
    ],
    "part": [
        "sketch", "extrude_boss", "extrude_cut", "revolve_boss", "fillet", "chamfer", "hole", "shell", "mirror",
        "view_actions.fit", "rebuild",
    ],
    "assembly": [
        "insert", "mate", "explode", "interference", "collision", "mass", "bom", "fit", "rebuild",
    ],
    "drawing": ["fit", "save", "rebuild"],
}

#: Mouse-gesture defaults: context -> {"mode": 4|8, "bindings": {direction: action id}} (see ``core/gestures.py``).
DEFAULT_GESTURES: dict[str, dict[str, Any]] = {
    "sketch": {
        "mode": 4,
        "bindings": {
            "up": "sketch.line", "right": "sketch.rectangle", "down": "sketch.circle", "left": "sketch.dimension",
            "up_right": "sketch.trim", "down_right": "sketch.arc", "down_left": "sketch.slot", "up_left": "sketch.offset",
        },
    },
    "part": {
        "mode": 4,
        "bindings": {
            "up": "extrude_boss", "right": "fillet", "down": "extrude_cut", "left": "sketch",
            "up_right": "hole", "down_right": "shell", "down_left": "linear_pattern", "up_left": "mirror",
        },
    },
    "assembly": {
        "mode": 4,
        "bindings": {
            "up": "insert", "right": "mate", "down": "fit", "left": "mass",
            "up_right": "explode", "down_right": "interference", "down_left": "bom", "up_left": "collision",
        },
    },
    "drawing": {
        "mode": 4,
        "bindings": {"up": "fit", "right": "save", "down": "rebuild", "left": "undo"},
    },
}


#: assembly right-button drag modes -> label shown in the options dialog
ASSEMBLY_RIGHT_DRAG: dict[str, str] = {
    "rotate_component": "旋轉零組件（空白處旋轉視角）",
    "rotate_view": "旋轉視角",
    "gesture": "滑鼠手勢",
}


class OptionsError(ValueError):
    """An option has a value that is not allowed; the message is zh-TW."""


_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _check_color(name: str, value: Any) -> str:
    if not isinstance(value, str) or not _COLOR_RE.match(value):
        raise OptionsError(f"{name} 必須是 #RRGGBB 色碼，收到 {value!r}")
    return value.upper()


def _check_int(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or not low <= value <= high:
        raise OptionsError(f"{name} 必須是 {low}～{high} 的整數，收到 {value!r}")
    return int(value)


def _check_float(name: str, value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= float(value) <= high:
        raise OptionsError(f"{name} 必須在 {low:g}～{high:g} 之間，收到 {value!r}")
    return float(value)


def _check_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise OptionsError(f"{name} 必須是 true 或 false，收到 {value!r}")
    return value


def _check_folder(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise OptionsError(f"{name} 必須是資料夾路徑（字串），收到 {value!r}")
    return value.strip()


@dataclass
class SystemOptions:
    """All system options. ``validate`` / ``update`` keep them inside their ranges."""

    #: graphics-area background: bottom and top colour of the gradient (one colour when ``background_gradient`` is off)
    background_bottom: str = "#42454D"
    background_top: str = "#9EA3AD"
    background_gradient: bool = True
    hover_color: str = "#FF9E1A"
    select_color: str = "#2673FF"
    view_animation: bool = True
    #: duration of an animated view change in ms (慢 800 … 快 100)
    view_animation_ms: int = 350
    #: assembly 3D view, right-button drag: "rotate_component" (on a component it turns that component, on empty
    #: space it orbits the view), "rotate_view" (always orbits the view) or "gesture" (滑鼠手勢)
    assembly_right_drag: str = "rotate_component"
    grid_visible: bool = False
    grid_snap: bool = False
    grid_spacing: float = 10.0
    autosave_enabled: bool = True
    autosave_minutes: int = 10
    recent_max: int = 10
    #: 大型組合件模式: an assembly with at least this many components opens lightweight (0 = never)
    large_assembly_threshold: int = 100
    default_open_folder: str = ""
    default_save_folder: str = ""
    language: str = "zh-TW"
    #: action id -> key sequences the user assigned (an empty list = cleared); ids without an entry keep their default
    shortcuts: dict[str, list[str]] = field(default_factory=dict)
    #: context -> action ids of the S-key toolbar (missing contexts use ``DEFAULT_S_TOOLBAR``)
    s_toolbar: dict[str, list[str]] = field(default_factory=dict)
    #: context -> {"mode": 4|8, "bindings": {direction: action id}} (missing contexts use ``DEFAULT_GESTURES``)
    gestures: dict[str, dict[str, Any]] = field(default_factory=dict)

    # -- derived -------------------------------------------------------------------------------

    def s_toolbar_for(self, context: str) -> list[str]:
        return list(self.s_toolbar.get(context, DEFAULT_S_TOOLBAR.get(context, [])))

    def gestures_for(self, context: str) -> dict[str, Any]:
        """``{"mode": n, "bindings": {...}}`` of a context; the bindings of directions the user did not set are the defaults."""
        default = DEFAULT_GESTURES.get(context, {"mode": 4, "bindings": {}})
        mine = self.gestures.get(context, {})
        return {
            "mode": mine.get("mode", default["mode"]),
            "bindings": {**default["bindings"], **mine.get("bindings", {})},
        }

    # -- validation ----------------------------------------------------------------------------

    def validate(self) -> None:
        """Raise ``OptionsError`` for a value out of range; normalises colours to upper case."""
        for name in ("background_bottom", "background_top", "hover_color", "select_color"):
            setattr(self, name, _check_color(name, getattr(self, name)))
        for name in ("background_gradient", "view_animation", "grid_visible", "grid_snap", "autosave_enabled"):
            _check_bool(name, getattr(self, name))
        if self.assembly_right_drag not in ASSEMBLY_RIGHT_DRAG:
            raise OptionsError(f"assembly_right_drag 只能是 {'、'.join(ASSEMBLY_RIGHT_DRAG)}")
        self.view_animation_ms = _check_int("view_animation_ms", self.view_animation_ms, 50, 2000)
        self.grid_spacing = _check_float("grid_spacing", self.grid_spacing, 0.001, 100000)
        self.autosave_minutes = _check_int("autosave_minutes", self.autosave_minutes, 1, 240)
        self.recent_max = _check_int("recent_max", self.recent_max, 0, 50)
        self.large_assembly_threshold = _check_int("large_assembly_threshold", self.large_assembly_threshold, 0, 100000)
        self.default_open_folder = _check_folder("default_open_folder", self.default_open_folder)
        self.default_save_folder = _check_folder("default_save_folder", self.default_save_folder)
        if self.language != "zh-TW":
            raise OptionsError("介面語言固定為繁體中文（zh-TW）")
        self._validate_tables()

    def _validate_tables(self) -> None:
        if not isinstance(self.shortcuts, dict) or not all(
            isinstance(k, str) and isinstance(v, list) and all(isinstance(s, str) for s in v) for k, v in self.shortcuts.items()
        ):
            raise OptionsError("shortcuts 必須是 {動作代號: [按鍵, ...]}")
        if not isinstance(self.s_toolbar, dict) or not all(
            k in CONTEXTS and isinstance(v, list) and all(isinstance(s, str) for s in v) for k, v in self.s_toolbar.items()
        ):
            raise OptionsError(f"s_toolbar 必須是 {{情境: [動作代號, ...]}}，情境只有 {'、'.join(CONTEXTS)}")
        if not isinstance(self.gestures, dict):
            raise OptionsError("gestures 必須是物件")
        for context, entry in self.gestures.items():
            if context not in CONTEXTS or not isinstance(entry, dict):
                raise OptionsError(f"gestures 的情境只有 {'、'.join(CONTEXTS)}")
            if "mode" in entry and entry["mode"] not in (4, 8):
                raise OptionsError("滑鼠手勢的方向數必須是 4 或 8")
            bindings = entry.get("bindings", {})
            if not isinstance(bindings, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in bindings.items()):
                raise OptionsError("滑鼠手勢的 bindings 必須是 {方向: 動作代號}")

    def update(self, changes: dict[str, Any]) -> None:
        """Apply ``changes`` (a subset of the fields); on an invalid value nothing changes and ``OptionsError`` is raised."""
        known = {f.name for f in fields(self)}
        unknown = set(changes) - known
        if unknown:
            raise OptionsError(f"沒有這些選項：{sorted(unknown)}（可用：{sorted(known)}）")
        backup = copy.deepcopy(self.to_dict())
        try:
            for key, value in changes.items():
                setattr(self, key, copy.deepcopy(value))
            self.validate()
        except OptionsError:
            self._restore(backup)
            raise

    def _restore(self, data: dict[str, Any]) -> None:
        for key, value in data.items():
            setattr(self, key, value)

    # -- persistence ---------------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {f.name: copy.deepcopy(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: Any) -> "SystemOptions":
        """Lenient load: unknown keys are ignored, an invalid value falls back to its default (one bad entry never loses the rest)."""
        options = cls()
        if not isinstance(data, dict):
            return options
        for f in fields(cls):
            if f.name not in data:
                continue
            try:
                options.update({f.name: data[f.name]})
            except OptionsError as exc:
                _logger.warning("option %s ignored: %s", f.name, exc)
        return options


def app_data_dir() -> Path:
    """The folder of ShinCAD's per-user files (created on demand by the writers)."""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override)
    return Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")) / "shincad"


def default_dir(kind: str) -> str:
    """The folder the file dialogs start in (系統選項 → 預設資料夾; ``kind`` is ``open`` or ``save``), "" for the system's choice."""
    options = app_options().options
    folder = options.default_open_folder if kind == "open" else options.default_save_folder
    return folder if folder and Path(folder).is_dir() else ""


def start_path(kind: str, suggested: str = "") -> str:
    """``suggested`` for a file dialog: a bare file name is put into the default folder of ``kind``."""
    folder = default_dir(kind)
    if folder and suggested and not Path(suggested).parent.name and not Path(suggested).is_absolute():
        return str(Path(folder) / suggested)
    return suggested or folder


def write_json_atomic(path: Path, data: Any) -> None:
    """Write ``data`` as JSON to ``path`` without ever leaving a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=1)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class OptionsStore:
    """The options file: load on creation, ``save`` after changes, listeners for the windows."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else app_data_dir() / OPTIONS_FILE
        self.options = SystemOptions()
        self._listeners: list[Callable[[SystemOptions], None]] = []
        self.load()

    def load(self) -> None:
        self.options = SystemOptions()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            _logger.warning("options file %s unreadable: %s", self.path, exc)
            return
        if isinstance(data, dict):
            self.options = SystemOptions.from_dict(data.get("options"))

    def save(self) -> bool:
        """Write the file; False (and a log line) when the disk refuses."""
        try:
            write_json_atomic(self.path, {"version": FORMAT_VERSION, "options": self.options.to_dict()})
        except OSError as exc:
            _logger.warning("options file %s not written: %s", self.path, exc)
            return False
        return True

    def add_listener(self, callback: Callable[[SystemOptions], None]) -> None:
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[SystemOptions], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def apply(self, changes: dict[str, Any], *, save: bool = True) -> None:
        """Change options (``OptionsError`` leaves them as they were), save and tell the listeners."""
        self.options.update(changes)
        if save:
            self.save()
        self.notify()

    def notify(self) -> None:
        for callback in list(self._listeners):
            try:
                callback(self.options)
            except Exception:  # noqa: BLE001  (a window that is closing must not stop the others)
                _logger.exception("options listener raised")


_STORE: OptionsStore | None = None
_STORE_DIR: Path | None = None


def app_options() -> OptionsStore:
    """The process-wide options store (re-created when the data folder changed, as tests do)."""
    global _STORE, _STORE_DIR
    folder = app_data_dir()
    if _STORE is None or _STORE_DIR != folder:
        _STORE = OptionsStore(folder / OPTIONS_FILE)
        _STORE_DIR = folder
    return _STORE


def reset_app_options() -> None:
    """Forget the cached store (the next ``app_options()`` reads the file again)."""
    global _STORE, _STORE_DIR
    _STORE = None
    _STORE_DIR = None
