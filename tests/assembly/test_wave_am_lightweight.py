"""Wave AM: large assemblies -- lightweight opening from a mesh sidecar, shapes loaded on demand, faster DOF analysis."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import numpy as np
import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly import lightweight, poses as P
from shincad.assembly.fileio import load_assembly, new_assembly_document, save_assembly
from shincad.assembly.library import library
from shincad.assembly.model import Component, get_assembly, set_assembly
from shincad.assembly.solver import Body, Constraint, Entity, analyze
from shincad.core.session import Session
from wave_v_helpers import face, insert, new_session, position_of

COUNT = 200


def build_big(folder: Path, count: int = COUNT) -> tuple[Path, list[str]]:
    """``count`` components, each its own copy of a part file (so nothing is shared by the part cache), 20 per row."""
    source = make_part_file(folder / "src.shcad", box=(0, 0, 20, 10), thickness=5, holes=[(5, 5, 2)], name="src")
    document = new_assembly_document()
    assembly = get_assembly(document)
    paths = []
    for n in range(count):
        target = folder / f"p{n:03d}.shcad"
        shutil.copy(source, target)
        paths.append(str(target))
        pose = P.identity()
        pose[0, 3], pose[1, 3] = (n % 20) * 40.0, (n // 20) * 30.0
        assembly.components.append(Component(id=f"comp{n + 1}", name=f"零件{n}", part_path=str(target), transform=P.to_list(pose), fixed=n == 0))
    set_assembly(document, assembly)
    path = folder / "big.shasm"
    save_assembly(document, path)
    return path, paths


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    folder = tmp_path_factory.mktemp("big")
    path, parts = build_big(folder)
    return path, parts


def test_saving_a_large_assembly_writes_the_mesh_sidecar(big):
    path, _ = big
    sidecar = lightweight.sidecar_path(path)
    assert sidecar.is_file() and sidecar.suffix == ".shlite"
    cache = lightweight.MeshCache(path)
    # one mesh per distinct part file, read back without touching the part files
    assert len(cache._entries) == COUNT


def test_lightweight_open_of_200_components_is_fast_and_loads_no_parts(big):
    path, _ = big
    library.invalidate()
    start = time.perf_counter()
    document = load_assembly(path)
    elapsed = time.perf_counter() - start
    assert lightweight.is_lightweight(document)  # 200 >= the default threshold of 100
    assert elapsed < 3.0, f"opening took {elapsed:.1f}s"
    assert len(get_assembly(document).components) == COUNT
    assert library._entries == {}  # no part file was loaded: nothing mates anything


def test_display_meshes_come_from_the_sidecar(big):
    path, _ = big
    library.invalidate()
    document = load_assembly(path)
    start = time.perf_counter()
    meshes = lightweight.display_meshes(document)
    elapsed = time.perf_counter() - start
    assert len(meshes) == COUNT and all(m is not None and len(m[1]) > 0 for m in meshes.values())
    cache = document.runtime["mesh_cache"]
    assert cache.hits == COUNT and cache.built == 0
    assert library._entries == {}
    assert elapsed < 3.0


def test_stale_sidecar_entries_are_rebuilt(tmp_path):
    path, parts = build_big(tmp_path, 4)
    assert lightweight.write_sidecar(load_assembly(path, lightweight=True), path, force=True)
    make_part_file(Path(parts[2]), box=(0, 0, 50, 50), thickness=9, name="changed")  # a part changed behind the cache
    library.invalidate()
    document = load_assembly(path, lightweight=True)
    cache = lightweight.mesh_cache_of(document)
    meshes = lightweight.display_meshes(document)
    assert cache.built == 1 and cache.hits == 3
    assert meshes["comp3"][0][:, 0].max() == pytest.approx(50.0)
    assert cache.save()  # the refreshed entry is written back
    assert not lightweight.MeshCache(path).dirty


def test_a_damaged_sidecar_is_ignored(tmp_path):
    path, parts = build_big(tmp_path, 3)
    lightweight.sidecar_path(path).write_bytes(b"not a zip")
    library.invalidate()
    document = load_assembly(path, lightweight=True)
    meshes = lightweight.display_meshes(document)
    assert len(meshes) == 3 and all(m is not None for m in meshes.values())


def test_small_assemblies_open_in_full_and_the_threshold_decides(tmp_path):
    path, _ = build_big(tmp_path, 5)
    assert not lightweight.is_lightweight(load_assembly(path))
    assert lightweight.is_lightweight(load_assembly(path, lightweight=True))
    assert not lightweight.sidecar_path(path).exists()  # below the threshold: no sidecar


def test_a_mate_resolves_only_the_components_it_touches(big):
    path, _ = big
    library.invalidate()
    document = load_assembly(path)
    session = Session(document)
    top = find_face(shape_of(Path(get_assembly(document).component("comp1").part_path)), "plane", normal=(0, 0, 1))
    library.invalidate()
    result = session.execute("mate_add", {"type": "distance", "value": 3, "refs": [face("comp1", top), face("comp2", find_face(shape_of(Path(get_assembly(document).component("comp2").part_path)), "plane", normal=(0, 0, -1)))]})
    assert result.ok, result.message
    loaded = {Path(k.split("::")[0]).name for k in library._entries}
    assert loaded <= {"p000.shcad", "p001.shcad"}  # the other 198 parts were never loaded
    assert lightweight.is_lightweight(document)


def test_component_resolve_and_leaving_lightweight(tmp_path):
    path, _ = build_big(tmp_path, 6)
    library.invalidate()
    document = load_assembly(path, lightweight=True)
    session = Session(document)
    info = session.execute("assembly_lightweight_info", {}).data
    assert info["lightweight"] and info["resolved"] == []
    resolved = session.execute("component_resolve", {"component_ids": ["comp2", "comp3"]})
    assert resolved.ok and resolved.data["resolved"] == ["comp2", "comp3"]
    assert session.execute("assembly_lightweight_info", {}).data["resolved"] == ["comp2", "comp3"]
    assert not session.execute("component_resolve", {"component_ids": ["comp99"]}).ok
    assert session.execute("assembly_lightweight", {"enabled": False}).ok
    assert not lightweight.is_lightweight(document)
    assert session.execute("assembly_lightweight", {"enabled": True}).ok and lightweight.is_lightweight(document)


def test_lightweight_solve_agrees_with_the_full_solve(tmp_path):
    folder = tmp_path
    plate = make_part_file(folder / "plate.shcad", box=(0, 0, 40, 30), thickness=10, name="plate")
    block = make_part_file(folder / "block.shcad", box=(0, 0, 20, 20), thickness=5, name="block")
    document, session = new_session()
    cp, cb = insert(session, plate), insert(session, block, position=[100, 0, 0])
    others = [insert(session, block, position=[200 + 40 * i, 0, 0]) for i in range(4)]
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    assert session.execute("mate_add", {"type": "distance", "value": 5, "refs": [face(cp, top), face(cb, under)]}).ok
    expected = position_of(document, cb).copy()
    save_assembly(document, folder / "a.shasm")
    for flag in (True, False):
        library.invalidate()
        opened = load_assembly(folder / "a.shasm", lightweight=flag)
        assert np.allclose(position_of(opened, cb), expected)
        status = opened.runtime["assembly"]
        assert status.solved
        assert status.components[cb].state == "fully_defined" or status.components[cb].dof <= 3


# -- the DOF analysis is block diagonal ----------------------------------------------------------------------


def _plane_pair(a: int, b: int, cid: str) -> Constraint:
    return Constraint(cid, "coincident", a, b, Entity("plane", (0, 0, 0), (0, 0, 1)), Entity("plane", (0, 0, 0), (0, 0, -1)))


def test_clustered_dof_analysis_matches_the_dense_one():
    import shincad.assembly.solver as solver

    bodies = [Body(f"b{i}", np.eye(4), i == 0) for i in range(30)]
    for i, body in enumerate(bodies):
        body.pose[0, 3] = 40.0 * i
    constraints = [_plane_pair(0, 1, "m1"), _plane_pair(1, 2, "m2"), _plane_pair(10, 11, "m3")]
    dense_limit = solver._CLUSTER_MIN
    try:
        solver._CLUSTER_MIN = 10**6
        dense = analyze(bodies, constraints)
        solver._CLUSTER_MIN = 0
        clustered = analyze(bodies, constraints)
    finally:
        solver._CLUSTER_MIN = dense_limit
    assert clustered.total == dense.total and clustered.rank == dense.rank
    for key, value in dense.bodies.items():
        other = clustered.bodies[key]
        assert (other.dof, other.rotational, other.translational, other.status) == (value.dof, value.rotational, value.translational, value.status)
    assert clustered.null_space.shape == dense.null_space.shape
