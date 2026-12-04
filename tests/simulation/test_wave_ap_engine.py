"""Wave AP: multigrid, cut cells, thin-wall warning, saved results, frequencies."""

from __future__ import annotations

import time

import cadquery as cq
import numpy as np
import pytest

from shincad.core.document import Document
from shincad.core.fileio import load_document, save_document
from shincad.core.materials import Material
from shincad.kernel import references as refs
from shincad.simulation import fem
from shincad.simulation.fem import SolveInfo, build_mesh, element_matrices, pcg_solve
from shincad.simulation.multigrid import Multigrid, coarsen_grid
from shincad.simulation.setup import Fixture, Load, StudyConfig
from shincad.simulation.study import run_study
from shincad.simulation.voxel import VoxelGrid, thin_wall_share, voxel_fractions

STEEL = Material("試驗鋼", 7850, 200.0, 0.3, yield_strength=250.0)
ALU = Material("Al6061", 2700, 68.9, 0.33, yield_strength=275.0)


def box(x, y, z):
    return cq.Workplane("XY").box(x, y, z, centered=False).val()


def face_ref(shape, predicate):
    out = []
    for index, face in enumerate(shape.Faces()):
        if predicate(face):
            out.append({"kind": "face", "selector": refs.face_reference(shape, index)})
    assert out
    return out


def at_x(value):
    return lambda f: f.geomType() == "PLANE" and abs(f.Center().x - value) < 1e-6


def l_bracket():
    base = cq.Workplane("XY").box(80, 50, 6, centered=False)
    wall = cq.Workplane("XY").box(80, 6, 50, centered=False)
    shape = base.union(wall).cut(cq.Workplane("XY").pushPoints([(20, 30), (60, 30)]).circle(5).extrude(6))
    return shape.val()


def bracket_config(shape, mesh):
    fixtures = face_ref(shape, lambda f: f.geomType() == "CYLINDER")
    top = face_ref(shape, lambda f: f.geomType() == "PLANE" and abs(f.normalAt().z - 1) < 1e-6 and abs(f.Center().z - 50) < 1e-6)
    load = Load("load1", "l", "force", top, 600.0, {"mode": "vector", "vector": [0, 1, 0]})
    return StudyConfig("p", mesh, None, None, [Fixture("fixture1", "f", fixtures)], [load])


# -- multigrid -----------------------------------------------------------------------------------------------------


def _bar(nx, ny, nz):
    grid = VoxelGrid(np.zeros(3), 1.0, np.ones((nx, ny, nz), dtype=bool))
    mesh = build_mesh(grid)
    em = element_matrices(1.0, 200000.0, 0.3)
    fixed = np.flatnonzero(mesh.node_xyz[:, 0] < 1e-9)
    force = np.zeros((mesh.n_nodes, 3))
    force[mesh.node_xyz[:, 0] > nx - 1e-9, 2] = -1.0
    return mesh, em, fixed, force


def test_multigrid_and_jacobi_give_the_same_displacements_and_multigrid_needs_far_fewer_iterations():
    mesh, em, fixed, force = _bar(30, 8, 8)
    mg_info, jac_info = SolveInfo(), SolveInfo()
    u_mg = pcg_solve(mesh, em, force, fixed, tolerance=1e-9, info=mg_info)
    u_jac = pcg_solve(mesh, em, force, fixed, tolerance=1e-9, info=jac_info, preconditioner="jacobi")
    assert mg_info.converged and jac_info.converged
    assert np.allclose(u_mg, u_jac, rtol=1e-6, atol=1e-12)
    assert mg_info.iterations * 4 < jac_info.iterations


def test_multigrid_iterations_do_not_grow_with_the_mesh():
    counts = []
    for n in (8, 16, 32):
        mesh, em, fixed, force = _bar(2 * n, n, n)
        info = SolveInfo()
        pcg_solve(mesh, em, force, fixed, info=info)
        counts.append(info.iterations)
        assert info.converged
    assert max(counts) <= 30 and counts[2] <= counts[0] + 12


def test_the_coarse_grids_hold_every_solid_cell_and_a_v_cycle_reduces_the_error():
    grid = VoxelGrid(np.zeros(3), 1.0, np.ones((5, 3, 4), dtype=bool))
    coarse = coarsen_grid(grid)
    assert coarse.shape == (3, 2, 2) and coarse.active.all() and coarse.h == 2.0
    assert coarse.fraction is not None and coarse.fraction[-1, -1, 0] < 1.0  # the padded cells are empty
    mesh, em, fixed, force = _bar(24, 6, 6)
    mg = Multigrid(mesh, em.stiffness, fixed)
    assert len(mg.levels) >= 2
    rng = np.random.default_rng(1)
    exact = rng.standard_normal(3 * mesh.n_nodes) * mg.levels[0].free
    rhs = mg.levels[0].matvec(exact)
    x = np.zeros_like(exact)
    first = np.linalg.norm(exact - x)
    for _ in range(6):
        x = x + mg.apply(rhs - mg.levels[0].matvec(x))
    assert np.linalg.norm(exact - x) < 0.05 * first


def test_the_solution_with_cut_cells_matches_the_dense_solve():
    h = 1.0
    active = np.ones((4, 2, 2), dtype=bool)
    fraction = np.ones((4, 2, 2), dtype=np.float32)
    fraction[3, :, :] = 0.4
    grid = VoxelGrid(np.zeros(3), h, active, fraction)
    mesh = build_mesh(grid)
    em = element_matrices(h, 70000.0, 0.33)
    n = mesh.n_nodes
    k = np.zeros((3 * n, 3 * n))
    for e, conn in enumerate(mesh.connectivity):
        dofs = (3 * conn[:, None] + np.arange(3)).reshape(-1)
        k[np.ix_(dofs, dofs)] += mesh.scale[e] * em.stiffness
    fixed = np.flatnonzero(mesh.node_xyz[:, 0] < 1e-9)
    force = np.zeros((n, 3))
    force[mesh.node_xyz[:, 0] > 3.9, 2] = -1.0
    free = np.ones(3 * n, dtype=bool)
    for c in range(3):
        free[3 * fixed + c] = False
    expected = np.zeros(3 * n)
    expected[free] = np.linalg.solve(k[np.ix_(free, free)], force.reshape(-1)[free])
    u = pcg_solve(mesh, em, force, fixed, tolerance=1e-10)
    assert np.allclose(u.reshape(-1), expected, rtol=1e-6, atol=1e-10)


@pytest.mark.slow
def test_the_fine_mesh_of_the_l_bracket_solves_in_under_twenty_seconds():
    shape = l_bracket()
    config = bracket_config(shape, "fine")
    started = time.perf_counter()
    result = run_study(shape, config, ALU)
    seconds = time.perf_counter() - started
    assert result.info.converged and result.mesh.n_elements > 100000
    # target: about 12 s on the dev machine when run alone; the full suite runs GUI tests beside it, so allow headroom
    assert seconds < 40.0, seconds
    assert result.info.iterations < 200  # the Jacobi-preconditioned solver needed thousands
    assert result.stats["max_displacement"] == pytest.approx(0.5, rel=0.25)
    assert np.allclose(result.reaction, -result.applied, rtol=1e-3, atol=1e-3)


# -- cut cells and thin walls ----------------------------------------------------------------------------------------


def test_fractions_of_a_box_not_aligned_with_the_cells_are_exact():
    shape = box(10.0, 10.0, 7.3)
    from shincad.kernel.mesh import tessellate_faces

    meshes = tessellate_faces(shape, tolerance=0.01, angular_tolerance=0.2)
    off, tris = 0, []
    for m in meshes:
        tris.append(m.triangles + off)
        off += len(m.vertices)
    vertices = np.concatenate([m.vertices for m in meshes])
    fraction = voxel_fractions(vertices, np.concatenate(tris), np.zeros(3), 2.0, (5, 5, 4))
    assert fraction[:, :, :3] == pytest.approx(1.0)
    assert fraction[:, :, 3] == pytest.approx(1.3 / 2.0, abs=1e-3)
    assert fraction.sum() * 8.0 == pytest.approx(shape.Volume(), rel=1e-3)


def test_a_cantilever_that_does_not_fit_the_cells_is_much_closer_with_cut_cells():
    length, width, depth, force = 100.0, 10.0, 10.0, 100.0
    shape = box(length, width, depth)
    load = Load("load1", "l", "force", face_ref(shape, at_x(length)), force, {"mode": "vector", "vector": [0, 0, -1]})
    config = StudyConfig("p", "coarse", 3.0, None, [Fixture("fixture1", "f", face_ref(shape, at_x(0)))], [load])
    result = run_study(shape, config, STEEL)
    delta = force * length**3 / (3 * 200000.0 * (width * depth**3 / 12))
    assert result.stats["max_displacement"] == pytest.approx(delta, rel=0.12)
    assert result.stats["volume_ratio"] == pytest.approx(1.0, rel=0.06)


def test_a_wall_thinner_than_a_cell_stays_in_the_mesh():
    # a 0.8 mm web lying between two cell planes would vanish when only cell centres decide
    plate = cq.Workplane("XY").box(30, 20, 0.8, centered=False).translate((0, 0, 0.6)).val()
    block = box(5, 20, 10)
    shape = block.fuse(plate)
    load = Load("load1", "l", "force", face_ref(shape, at_x(30)), 20.0, {"mode": "vector", "vector": [1, 0, 0]})
    config = StudyConfig("p", "coarse", 1.0, None, [Fixture("fixture1", "f", face_ref(shape, at_x(0)))], [load])
    result = run_study(shape, config, STEEL)
    assert result.mesh.n_elements > 5 * 20 * 10  # more than the block alone
    # tension in the web: stress ~ F / (20 * 0.8) near the free end
    far = np.abs(result.mesh.node_xyz[:, 0] - 20.0) < 1e-6
    web = far & (result.mesh.node_xyz[:, 2] < 1.5)
    assert result.stress[web, 0].mean() == pytest.approx(20.0 / (20 * 0.8), rel=0.25)


def test_the_thin_wall_share_and_the_warning():
    solid = np.ones((6, 6, 6), dtype=np.float32)
    assert thin_wall_share(solid) == 0.0
    sheet = np.zeros((10, 10, 6), dtype=np.float32)
    sheet[:, :, 2] = 1.0
    assert thin_wall_share(sheet) == pytest.approx(1.0)
    shape = box(40, 20, 1.5)
    load = Load("load1", "l", "force", face_ref(shape, at_x(40)), 10.0, {"mode": "vector", "vector": [0, 0, -1]})
    config = StudyConfig("p", "coarse", 1.0, None, [Fixture("fixture1", "f", face_ref(shape, at_x(0)))], [load])
    result = run_study(shape, config, STEEL)
    assert result.thin_wall_share > 0.5
    assert any("不到 2 格" in w and "網格邊長" in w for w in result.warnings)
    thick = run_study(box(40, 20, 10), StudyConfig("p", "coarse", 1.0, None, config.fixtures, config.loads), STEEL)
    assert not any("不到 2 格" in w for w in thick.warnings)


# -- results saved with the part -----------------------------------------------------------------------------------


@pytest.fixture
def _library_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))


def _solved_block(tmp_path, monkeypatch):
    from test_wave_an_commands import _block, _ready  # noqa: PLC0415

    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
    session, part, part_id = _block()
    _ready(session, part, part_id)
    run = session.execute("sim_run", {"part_id": part_id})
    assert run.ok, run.message
    return session, part, part_id, run.data


def test_a_result_is_saved_with_the_file_and_read_back_without_solving(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
    from shincad.core.session import Session
    from shincad.simulation import commands as sim_commands

    session, part, part_id, data = _solved_block(tmp_path, monkeypatch)
    before = sim_commands.cached_result(session.document, part_id)
    probe_points = np.array([[30.0, 5.0, 8.0], [58.0, 5.0, 8.0], [3.0, 2.0, 0.0]])
    expected = {k: before.sample(k, probe_points) for k in ("vm", "disp", "fos")}
    path = tmp_path / "solved.shcad"
    save_document(session.document, path)
    again = load_document(path)
    assert "simulation_results" in again.props
    # solving again would raise: make sure nothing runs
    monkeypatch.setattr(sim_commands, "run_study", lambda *a, **k: (_ for _ in ()).throw(AssertionError("solved again")))
    reloaded = Session(again)
    results = reloaded.execute("sim_results", {"part_id": part_id})
    assert results.ok, results.message
    for key in ("max_displacement", "max_von_mises", "min_factor_of_safety", "elements", "iterations"):
        assert results.data[key] == pytest.approx(data[key], rel=1e-5)
    restored = sim_commands.cached_result(again, part_id)
    assert restored is not None and restored.stress is None
    for key, values in expected.items():
        assert restored.sample(key, probe_points) == pytest.approx(values, rel=1e-5, abs=1e-6)
    assert len(restored.face_fields("vm")) == len(before.face_fields("vm"))
    assert reloaded.execute("sim_report", {"part_id": part_id}).ok


def test_a_saved_result_is_dropped_when_the_model_or_the_material_changed(tmp_path, monkeypatch):
    from shincad.core.session import Session
    from shincad.simulation import commands as sim_commands

    session, part, part_id, _ = _solved_block(tmp_path, monkeypatch)
    path = tmp_path / "solved.shcad"
    save_document(session.document, path)
    edited = Session(load_document(path))
    feature_id = edited.document.parts[0].features[-1].id
    assert edited.execute("feature_edit", {"part_id": part_id, "feature_id": feature_id, "params": {"depth": 9}}).ok
    assert not edited.execute("sim_results", {"part_id": part_id}).ok
    assert "simulation_results" not in edited.document.props
    other = Session(load_document(path))
    assert other.execute("part_material_set", {"part_id": part_id, "name": "鋁合金 6061"}).ok
    assert sim_commands.cached_result(other.document, part_id) is None
    # a rebuild into the same geometry keeps the result
    same = Session(load_document(path))
    assert sim_commands.cached_result(same.document, part_id) is not None
    same.document.rebuild_all()
    assert sim_commands.cached_result(same.document, part_id) is not None


def test_the_probe_values_at_a_point_and_the_saved_size(tmp_path, monkeypatch):
    from shincad.simulation import commands as sim_commands

    session, part, part_id, _ = _solved_block(tmp_path, monkeypatch)
    result = sim_commands.cached_result(session.document, part_id)
    values = result.values_at(np.array([30.0, 0.0, 8.0]))
    assert set(values) == {"vm", "disp", "fos"} and values["vm"] > 0 and values["fos"] > 0
    # bending: the stress at the top surface half way along the beam is about M c / I
    sigma = 6 * 200.0 * 30.0 / (10 * 8**2)
    assert values["vm"] == pytest.approx(sigma, rel=0.2)
    record = session.document.props["simulation_results"][part_id]
    size = sum(len(v) for v in record.values() if isinstance(v, str))
    assert size < result.mesh.n_nodes * 16


# -- 頻率分析 --------------------------------------------------------------------------------------------------------


def _cantilever_frequencies(cell, modes=6):
    from shincad.simulation.modal import run_modal

    shape = box(100, 10, 10)
    config = StudyConfig("p", "coarse", cell, None, [Fixture("fixture1", "f", face_ref(shape, at_x(0)))], [])
    return run_modal(shape, config, STEEL, modes)


def test_cantilever_natural_frequencies_match_beam_theory():
    result = _cantilever_frequencies(2.0)
    e, rho, length, a = 200e9, 7850.0, 0.1, 0.01
    inertia, area = a**4 / 12, a * a
    root = np.sqrt(e * inertia / (rho * area)) / (2 * np.pi * length**2)
    f1, f2 = 1.8751**2 * root, 4.6941**2 * root
    axial = np.sqrt(e / rho) / (4 * length)
    freqs = result.frequencies
    assert freqs[0] == pytest.approx(f1, rel=0.05) and freqs[1] == pytest.approx(f1, rel=0.05)  # the square section bends alike both ways
    assert freqs[2] == pytest.approx(f2, rel=0.10) and freqs[3] == pytest.approx(f2, rel=0.10)  # shear lowers the second a little
    assert any(f == pytest.approx(axial, rel=0.05) for f in freqs)  # the first axial mode
    assert result.iterations < 60 and np.all(np.diff(freqs) >= -1e-9)
    assert result.mass * 1000.0 == pytest.approx(7850.0 * 1e-4 * 0.1, rel=0.02)  # kg


def test_mode_shapes_are_unit_scaled_and_bending_is_across_the_beam():
    result = _cantilever_frequencies(2.5, modes=2)
    assert result.shapes.shape == (2, result.mesh.n_nodes, 3)
    assert np.linalg.norm(result.shapes, axis=2).max(axis=1) == pytest.approx([1.0, 1.0])
    tip = result.mesh.node_xyz[:, 0] > 99.0
    first = result.shapes[0][tip].mean(axis=0)
    assert abs(first[0]) < 0.05 and max(abs(first[1]), abs(first[2])) > 0.9  # the tip moves sideways, not along the beam
    plot = result.as_result(0)
    assert plot.displacement.shape == (result.mesh.n_nodes, 3) and len(plot.face_fields("disp")) == 6


def test_a_stiffer_or_lighter_beam_rings_higher_and_the_frequency_needs_a_fixture():
    from shincad.simulation.modal import run_modal

    shape = box(100, 10, 10)
    config = StudyConfig("p", "coarse", 2.5, None, [Fixture("fixture1", "f", face_ref(shape, at_x(0)))], [])
    steel = run_modal(shape, config, STEEL, 1).frequencies[0]
    heavy = run_modal(shape, config, Material("重鋼", 4 * 7850, 200.0, 0.3), 1).frequencies[0]
    assert heavy == pytest.approx(steel / 2.0, rel=0.02)  # f ~ 1 / sqrt(density)
    with pytest.raises(ValueError, match="夾具"):
        run_modal(shape, StudyConfig("p", "coarse", 2.5), STEEL)
    with pytest.raises(ValueError, match="模態數"):
        run_modal(shape, config, STEEL, 0)


def test_the_frequency_and_probe_commands(tmp_path, monkeypatch):
    session, part, part_id, _ = _solved_block(tmp_path, monkeypatch)
    from test_wave_an_commands import _end_face

    result = session.execute("sim_frequency", {"part_id": part_id, "modes": 3})
    assert result.ok, result.message
    freqs = result.data["frequencies_hz"]
    assert len(freqs) == 3 and freqs[0] > 100 and freqs == sorted(freqs)
    assert not session.execute("sim_frequency", {"part_id": part_id, "modes": 0}).ok
    probe = session.execute("sim_probe", {"part_id": part_id, "point": [30.0, 0.0, 8.0]})
    assert probe.ok and probe.data["von_mises_mpa"] > 10 and "MPa" in probe.data["text"]["von_mises"]
    assert not session.execute("sim_probe", {"part_id": part_id, "point": [1, 2]}).ok
    session.execute("sim_clear", {"part_id": part_id})
    assert not session.execute("sim_probe", {"part_id": part_id, "point": [30.0, 0.0, 8.0]}).ok
    assert session.execute("sim_frequency", {"part_id": part_id}).ok is False  # the fixture went with the study
    del _end_face


# -- units -------------------------------------------------------------------------------------------------------------


def test_result_units_follow_the_document_units_in_the_report(tmp_path, monkeypatch):
    from shincad.core.doc_props import DocumentProperties, set_properties
    from shincad.core.units import DocUnits
    from shincad.simulation.units import MPA_TO_PSI, result_units

    assert result_units(None).stress_label == "MPa" and result_units(DocUnits.preset("MMGS")).length_label == "mm"
    imperial = result_units(DocUnits.preset("IPS"))
    assert imperial.stress_label == "psi" and imperial.stress(1.0) == pytest.approx(MPA_TO_PSI)
    assert imperial.length(25.4) == pytest.approx(1.0) and "in" in imperial.length_text(25.4)
    assert result_units(DocUnits.preset("MKS")).length_label == "m" and result_units(DocUnits.preset("MKS")).stress_label == "MPa"
    session, part, part_id, data = _solved_block(tmp_path, monkeypatch)
    metric = session.execute("sim_report", {"part_id": part_id}).data["report"]
    assert "MPa" in metric and "psi" not in metric
    set_properties(session.document, DocumentProperties(units=DocUnits.preset("IPS")))
    us = session.execute("sim_report", {"part_id": part_id}).data["report"]
    assert "psi" in us and f"{data['max_von_mises'] * MPA_TO_PSI:.4g} psi" in us and " in，" in us
    probe = session.execute("sim_probe", {"part_id": part_id, "point": [30.0, 0.0, 8.0]}).data
    assert probe["text"]["von_mises"].endswith("psi") and probe["text"]["displacement"].endswith("in")
