"""Allow running the package with ``python -m shincad`` (and the frozen ``ShinCAD.exe``)."""

import ctypes
import os
import sys
from pathlib import Path

_MAX_LOG_BYTES = 1_000_000


def _log_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "ShinCAD" / "shincad.log"


def _redirect_to_log(*, force: bool = False) -> None:
    """Send stdout / stderr to a log file when there is no usable console (or ``force``)."""
    if not force and sys.stdout is not None and sys.stderr is not None:
        return
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = "w" if path.is_file() and path.stat().st_size > _MAX_LOG_BYTES else "a"
        stream = open(path, mode, encoding="utf-8", buffering=1)  # noqa: SIM115 - lives as long as the process
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if force:
        sys.stdout = sys.stderr = stream
    else:
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


def _release_own_console() -> None:
    """``ShinCAD.exe`` is a console program so that ``--selftest`` can print, but a double click should
    not leave an empty console window: when this process is alone on its console and no options were
    given, detach from it and log to a file instead.  Started from a terminal, nothing changes."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False) or len(sys.argv) > 1:
        return
    kernel32 = ctypes.WinDLL("kernel32")
    processes = (ctypes.c_uint * 2)()
    if kernel32.GetConsoleProcessList(processes, 2) == 1:
        kernel32.FreeConsole()
        _redirect_to_log(force=True)


if __name__ == "__main__":
    _release_own_console()
    _redirect_to_log()
    from shincad.launcher import main

    sys.exit(main())
