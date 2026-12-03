"""The small preview picture stored inside a ShinCAD file (``thumbnail.png`` next to ``document.json`` in the zip).

The window renders the model offscreen after a save and hands the PNG bytes to ``attach_thumbnail``; the recent-files
lists read them back with ``read_thumbnail``. Every failure is quiet: a file without a thumbnail is simply shown without one.
"""

from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path

__all__ = ["THUMBNAIL_MEMBER", "THUMBNAIL_SIZE", "attach_thumbnail", "read_thumbnail"]

THUMBNAIL_MEMBER = "thumbnail.png"
#: Width and height (px) the windows render the preview at.
THUMBNAIL_SIZE = (192, 144)
_MAX_BYTES = 512 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def read_thumbnail(path: str | os.PathLike) -> bytes | None:
    """The PNG bytes stored in the file, or None (no thumbnail, not a zip, unreadable)."""
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(THUMBNAIL_MEMBER)
            if info.file_size > _MAX_BYTES:
                return None
            data = archive.read(info)
    except (KeyError, OSError, zipfile.BadZipFile, ValueError, RuntimeError):
        return None
    return data if data.startswith(_PNG_SIGNATURE) else None


def attach_thumbnail(path: str | os.PathLike, png: bytes) -> bool:
    """Store ``png`` in the existing file ``path`` (replacing an older thumbnail); False when it could not be done."""
    if not png.startswith(_PNG_SIGNATURE) or len(png) > _MAX_BYTES:
        return False
    target = Path(path)
    tmp_name: str | None = None
    try:
        handle, tmp_name = tempfile.mkstemp(suffix=".tmp", dir=target.parent)
        with os.fdopen(handle, "wb") as out, zipfile.ZipFile(target) as source:
            with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as copy:
                for info in source.infolist():
                    if info.filename != THUMBNAIL_MEMBER:
                        copy.writestr(info.filename, source.read(info))
                copy.writestr(THUMBNAIL_MEMBER, png)
        os.replace(tmp_name, target)
        return True
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return False
