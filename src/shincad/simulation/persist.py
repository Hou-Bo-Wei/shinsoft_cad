"""A study result saved with the part and read back without solving again.

What is stored (``Document.props["simulation_results"][part_id]``): the voxel grid (bit-packed active cells, the cut-cell
fractions as bytes), the nodal displacement and von Mises stress (float32, byte-shuffled, deflated) and the scalars of the
run. The tessellation is recomputed from the model on opening. A result is only read back when its ``signature`` (geometry,
set-up and material) matches the model as it is now; otherwise it is dropped.
"""

from __future__ import annotations

import base64
import hashlib
import json
import zlib
from typing import Any

import numpy as np

from shincad.core.materials import Material
from shincad.kernel.mesh import tessellate_faces
from shincad.simulation import fem
from shincad.simulation.fem import SolveInfo
from shincad.simulation.setup import StudyConfig
from shincad.simulation.study import StudyResult
from shincad.simulation.voxel import VoxelGrid

__all__ = ["MAX_STORED_BYTES", "PROP_KEY", "pack_result", "result_signature", "unpack_result"]

PROP_KEY = "simulation_results"
_VERSION = 1
#: Results whose encoded size exceeds this are not saved with the file (they are recomputed on demand).
MAX_STORED_BYTES = 40 * 1024 * 1024


def result_signature(shape: Any, config: StudyConfig, material: Material | None) -> str:
    """Short hash of the model's geometry, the study set-up and the material (what the numbers depend on)."""
    box = shape.BoundingBox()
    center = shape.Center()
    geometry = [
        shape.Volume(), shape.Area(), box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax, center.x, center.y, center.z,
        len(shape.Faces()), len(shape.Edges()),
    ]
    mat = None if material is None else [material.name, material.elastic_modulus, material.poisson_ratio, material.yield_strength]
    payload = json.dumps(
        {"g": [f"{v:.5g}" for v in geometry], "c": config.to_dict(), "m": mat}, sort_keys=True, ensure_ascii=False, default=str
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def _encode(raw: bytes) -> str:
    return base64.b64encode(zlib.compress(raw, 6)).decode("ascii")


def _decode(text: str) -> bytes:
    return zlib.decompress(base64.b64decode(text.encode("ascii")))


def _shuffle(values: np.ndarray) -> bytes:
    """Float32 bytes grouped by byte position (deflate then finds the slowly varying exponent bytes)."""
    raw = np.ascontiguousarray(values, dtype="<f4").view(np.uint8).reshape(-1, 4)
    return raw.T.tobytes()


def _unshuffle(data: bytes, count: int) -> np.ndarray:
    raw = np.frombuffer(data, dtype=np.uint8).reshape(4, count)
    return np.ascontiguousarray(raw.T).view("<f4").reshape(count).astype(float)


def pack_result(result: StudyResult) -> dict[str, Any] | None:
    """JSON-safe record of ``result``; None when it would be too large to keep in the file."""
    grid = result.mesh.grid
    active = grid.active
    record: dict[str, Any] = {
        "version": _VERSION,
        "signature": result.signature,
        "grid": {"origin": [float(v) for v in grid.origin], "h": float(grid.h), "shape": [int(v) for v in grid.shape]},
        "active": _encode(np.packbits(active.ravel()).tobytes()),
        "nodes": int(result.mesh.n_nodes),
        "displacement": _encode(_shuffle(result.displacement.reshape(-1))),
        "von_mises": _encode(_shuffle(result.von_mises)),
        "yield_strength": float(result.yield_strength),
        "volume": float(result.volume),
        "reaction": [float(v) for v in result.reaction],
        "applied": [float(v) for v in result.applied],
        "warnings": list(result.warnings),
        "seconds": float(result.seconds),
        "thin_wall_share": float(result.thin_wall_share),
        "info": {
            "iterations": result.info.iterations, "relative_residual": float(result.info.relative_residual),
            "converged": bool(result.info.converged), "seconds": float(result.info.seconds), "dropped": result.info.dropped_elements,
        },
    }
    if grid.fraction is not None:
        record["fraction"] = _encode(np.round(grid.fraction[active] * 255.0).astype(np.uint8).tobytes())
    size = sum(len(v) for v in record.values() if isinstance(v, str))
    return record if size <= MAX_STORED_BYTES else None


def unpack_result(record: Any, shape: Any, config: StudyConfig, material: Material, effective_yield: float) -> StudyResult | None:
    """The result stored in ``record`` rebuilt for ``shape``; None when the record is unusable."""
    try:
        if not isinstance(record, dict) or record.get("version") != _VERSION:
            return None
        g = record["grid"]
        dims = tuple(int(v) for v in g["shape"])
        count = int(np.prod(dims))
        active = np.unpackbits(np.frombuffer(_decode(record["active"]), dtype=np.uint8))[:count].astype(bool).reshape(dims)
        fraction = None
        if "fraction" in record:
            fraction = np.zeros(dims, dtype=np.float32)
            fraction[active] = np.frombuffer(_decode(record["fraction"]), dtype=np.uint8) / 255.0
        grid = VoxelGrid(np.array(g["origin"], dtype=float), float(g["h"]), active, fraction)
        mesh = fem.build_mesh(grid)
        n = int(record["nodes"])
        if mesh.n_nodes != n:
            return None
        displacement = _unshuffle(_decode(record["displacement"]), 3 * n).reshape(n, 3)
        von_mises = _unshuffle(_decode(record["von_mises"]), n)
        info = SolveInfo()
        stored = record["info"]
        info.iterations, info.relative_residual = int(stored["iterations"]), float(stored["relative_residual"])
        info.converged, info.seconds, info.dropped_elements = bool(stored["converged"]), float(stored["seconds"]), int(stored["dropped"])
        work = shape.copy(mesh=False)
        face_meshes = tessellate_faces(work, tolerance=max(0.1 * grid.h, 0.002), angular_tolerance=0.3)
        return StudyResult(
            config=config, material=material, yield_strength=effective_yield, mesh=mesh, face_meshes=face_meshes,
            displacement=displacement, stress=None, von_mises=von_mises, info=info,
            reaction=np.array(record["reaction"], dtype=float), applied=np.array(record["applied"], dtype=float),
            volume=float(record["volume"]), warnings=list(record.get("warnings", [])), source_shape=shape,
            seconds=float(record.get("seconds", 0.0)), thin_wall_share=float(record.get("thin_wall_share", 0.0)),
            signature=str(record["signature"]),
        )
    except (KeyError, ValueError, TypeError, zlib.error):
        return None
