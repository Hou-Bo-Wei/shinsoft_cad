"""匯出動畫: frame schedule, a PNG writer and an animated GIF writer (numpy + zlib only, no imaging library).

The GUI renders the frames; this module turns arrays of pixels (height, width, 3 or 4, uint8) into files.
"""

from __future__ import annotations

import math
import struct
import zlib
from collections.abc import Sequence
from pathlib import Path

import numpy as np

__all__ = ["frame_count", "frame_times", "gif_palette", "png_bytes", "write_gif", "write_png", "write_png_sequence"]


def frame_count(duration: float, fps: float) -> int:
    """Frames of a clip: one per 1/fps, and the last instant is always included."""
    if duration < 0 or fps <= 0:
        raise ValueError("長度必須不小於 0，每秒張數必須大於 0")
    return max(int(math.ceil(duration * fps - 1e-9)), 1) + 1 if duration > 0 else 1


def frame_times(duration: float, fps: float) -> list[float]:
    n = frame_count(duration, fps)
    if n == 1:
        return [0.0]
    return [duration * i / (n - 1) for i in range(n)]


# -- PNG -----------------------------------------------------------------------------------------------------------


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png_bytes(pixels: np.ndarray) -> bytes:
    """PNG file content of (height, width, 3|4) uint8 pixels, top row first."""
    array = np.ascontiguousarray(pixels, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] not in (3, 4):
        raise ValueError("影像必須是 (高, 寬, 3 或 4) 的 uint8 陣列")
    height, width, channels = array.shape
    raw = np.concatenate([np.zeros((height, 1), dtype=np.uint8), array.reshape(height, width * channels)], axis=1)
    header = struct.pack(">IIBBBBB", width, height, 8, 6 if channels == 4 else 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + _chunk(b"IEND", b"")


def write_png(path: str | Path, pixels: np.ndarray) -> None:
    """Save (height, width, 3|4) uint8 pixels, top row first."""
    Path(path).write_bytes(png_bytes(pixels))


def write_png_sequence(folder: str | Path, frames: Sequence[np.ndarray], stem: str = "frame") -> list[Path]:
    """``stem_0001.png`` ... in ``folder`` (created when missing)."""
    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, frame in enumerate(frames, start=1):
        path = target / f"{stem}_{i:04d}.png"
        write_png(path, frame)
        paths.append(path)
    return paths


# -- GIF -----------------------------------------------------------------------------------------------------------


def _quantize15(pixels: np.ndarray) -> np.ndarray:
    rgb = pixels[..., :3].astype(np.uint16) >> 3
    return ((rgb[..., 0] << 10) | (rgb[..., 1] << 5) | rgb[..., 2]).astype(np.int32)


def _median_cut(histogram: np.ndarray, colors: int = 256) -> tuple[np.ndarray, np.ndarray]:
    """(palette (256, 3) uint8, the (n, 3) cell-centre colours of the palette entries actually used) of a 5-bit histogram."""
    present = np.flatnonzero(histogram)
    if len(present) == 0:
        return np.zeros((256, 3), dtype=np.uint8), np.zeros((1, 3), dtype=np.int32)
    r, g, b = (present >> 10) & 31, (present >> 5) & 31, present & 31
    coords = np.stack([r, g, b], axis=1).astype(float)
    weights = histogram[present].astype(float)
    boxes = [np.arange(len(present))]
    while len(boxes) < min(colors, len(present)):
        # split the box with the largest weighted spread
        best, best_score, best_axis = -1, -1.0, 0
        for i, box in enumerate(boxes):
            if len(box) < 2:
                continue
            ranges = coords[box].max(axis=0) - coords[box].min(axis=0)
            axis = int(ranges.argmax())
            score = ranges[axis] * weights[box].sum()
            if score > best_score:
                best, best_score, best_axis = i, score, axis
        if best < 0:
            break
        box = boxes.pop(best)
        order = box[np.argsort(coords[box, best_axis], kind="stable")]
        cumulative = np.cumsum(weights[order])
        cut = int(np.searchsorted(cumulative, cumulative[-1] / 2.0))
        cut = min(max(cut, 0), len(order) - 2) + 1
        boxes += [order[:cut], order[cut:]]
    palette = np.zeros((256, 3), dtype=np.uint8)
    for i, box in enumerate(boxes):
        mean = (coords[box] * weights[box, None]).sum(axis=0) / weights[box].sum()
        palette[i] = np.clip(np.rint(mean * 8 + 4), 0, 255)
    return palette, palette[: len(boxes)].astype(np.int32)


def _nearest(cells: np.ndarray, used: np.ndarray, lookup: np.ndarray | None = None) -> np.ndarray:
    """Palette index of every 15-bit colour in ``cells`` (filled into ``lookup``, a (32768,) uint8 table)."""
    if lookup is None:
        lookup = np.zeros(32768, dtype=np.uint8)
    colors = np.stack([(cells >> 10) & 31, (cells >> 5) & 31, cells & 31], axis=1) * 8 + 4
    for s in range(0, len(cells), 4096):
        d = ((colors[s : s + 4096, None, :] - used[None, :, :]) ** 2).sum(axis=2)
        lookup[cells[s : s + 4096]] = d.argmin(axis=1)
    return lookup


def gif_palette(frames: Sequence[np.ndarray], colors: int = 256) -> tuple[np.ndarray, np.ndarray]:
    """(palette (colors, 3) uint8, lookup (32768,) uint8 from a 5-bit-per-channel colour to its palette index).

    Median cut on the 5-bit colour histogram of all frames, so one palette serves the whole clip."""
    histogram = np.zeros(32768, dtype=np.int64)
    for frame in frames:
        histogram += np.bincount(_quantize15(frame).ravel(), minlength=32768)
    palette, used = _median_cut(histogram, colors)
    return palette, _nearest(np.arange(32768), used)


_BAYER4 = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], dtype=float)


def _dithered(frame: np.ndarray) -> np.ndarray:
    """The frame with a 4x4 ordered-dither pattern of one 5-bit step added, so smooth gradients do not show bands."""
    height, width = frame.shape[:2]
    pattern = np.tile((_BAYER4 + 0.5) / 16.0 - 0.5, (height // 4 + 1, width // 4 + 1))[:height, :width] * 8.0
    return np.clip(frame[..., :3].astype(np.float32) + pattern[..., None], 0, 255).astype(np.uint8)


def _frame_indices(frame: np.ndarray, dither: bool) -> tuple[np.ndarray, np.ndarray]:
    """(palette (256, 3), palette indices (h, w)) of one frame with its own adaptive palette."""
    histogram = np.bincount(_quantize15(frame).ravel(), minlength=32768)
    palette, used = _median_cut(histogram)
    cells = _quantize15(_dithered(frame) if dither else frame)
    present, inverse = np.unique(cells, return_inverse=True)
    mapping = _nearest(present, used)[present]
    return palette, mapping[inverse].reshape(cells.shape).astype(np.uint8)


def _lzw(indices: bytes, min_code_size: int = 8) -> bytes:
    clear, end = 1 << min_code_size, (1 << min_code_size) + 1
    out = bytearray()
    bits = count = 0
    code_size = min_code_size + 1
    next_code = end + 1
    table: dict[tuple[int, int], int] = {}

    def emit(code: int) -> None:
        nonlocal bits, count
        bits |= code << count
        count += code_size
        while count >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            count -= 8

    emit(clear)
    prefix = indices[0]
    for symbol in indices[1:]:
        key = (prefix, symbol)
        found = table.get(key)
        if found is not None:
            prefix = found
            continue
        emit(prefix)
        if next_code < 4096:
            table[key] = next_code
            if next_code == (1 << code_size) and code_size < 12:
                code_size += 1
            next_code += 1
        else:
            emit(clear)
            table.clear()
            code_size = min_code_size + 1
            next_code = end + 1
        prefix = symbol
    emit(prefix)
    emit(end)
    if count:
        out.append(bits & 0xFF)
    return bytes(out)


def _sub_blocks(data: bytes) -> bytes:
    out = bytearray()
    for s in range(0, len(data), 255):
        chunk = data[s : s + 255]
        out.append(len(chunk))
        out += chunk
    out.append(0)
    return bytes(out)


def write_gif(
    path: str | Path, frames: Sequence[np.ndarray], fps: float = 15.0, loop: bool = True, *, palette: str = "adaptive", dither: bool = True
) -> None:
    """An animated GIF of equally sized (height, width, 3|4) frames.

    ``palette="adaptive"`` gives every frame its own 256-colour palette (median cut of that frame, optionally ordered-dithered),
    which keeps the colours of a clip whose look changes (a result plot, shading while parts turn); ``"shared"`` uses one
    palette for the whole clip (smaller file)."""
    if not frames:
        raise ValueError("沒有影格可寫入")
    if palette not in ("adaptive", "shared"):
        raise ValueError("調色盤只能是 adaptive 或 shared")
    height, width = frames[0].shape[:2]
    if any(f.shape[:2] != (height, width) for f in frames):
        raise ValueError("所有影格的大小必須相同")
    if not (1 <= width <= 65535 and 1 <= height <= 65535):
        raise ValueError("影像大小超出 GIF 的限制")
    delay = max(int(round(100.0 / fps)), 2)
    out = bytearray(b"GIF89a")
    shared: tuple[np.ndarray, np.ndarray] | None = None
    if palette == "shared":
        shared = gif_palette(frames)
        out += struct.pack("<HHBBB", width, height, 0xF7, 0, 0) + shared[0].tobytes()
    else:
        out += struct.pack("<HHBBB", width, height, 0x70, 0, 0)  # no global table: every frame brings its own
    if loop:
        out += b"\x21\xff\x0bNETSCAPE2.0\x03\x01" + struct.pack("<H", 0) + b"\x00"
    for frame in frames:
        out += b"\x21\xf9\x04" + bytes([0x04]) + struct.pack("<H", delay) + b"\x00\x00"
        if shared is not None:
            indices = shared[1][_quantize15(frame)].tobytes()
            out += b"\x2c" + struct.pack("<HHHHB", 0, 0, width, height, 0)
        else:
            local, grid = _frame_indices(frame, dither)
            indices = grid.tobytes()
            out += b"\x2c" + struct.pack("<HHHHB", 0, 0, width, height, 0x87) + local.tobytes()
        out += bytes([8]) + _sub_blocks(_lzw(indices))
    out += b"\x3b"
    Path(path).write_bytes(bytes(out))
