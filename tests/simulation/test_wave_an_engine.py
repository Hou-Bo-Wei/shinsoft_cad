"""Wave AN: the static stress engine (voxel mesh, hexahedral elements, PCG) against closed-form results."""

from __future__ import annotations

import cadquery as cq
import numpy as np
import pytest

from shincad.core.materials import Material
from shincad.kernel import references as refs
from shincad.kernel.mesh import tessellate_faces
from shincad.simulation import fem
from shincad.simulation.fem import SolveInfo, build_mesh, element_matrices, pcg_solve
from shincad.simulation.setup import Fixture, Load, StudyConfig, face_samples, map_fixture, map_load, resolve_faces
from shincad.simulation.study import FOS_CAP, run_study, resolve_direction
from shincad.simulation.voxel import VoxelGrid, build_grid

STEEL = Material("試驗鋼", 7850, 200.0, 0.3, yield_strength=250.0)


def box(x, y, z):
    return cq.Workplane("XY").box(x, y, z, centered=False).val()


def face_ref(shape, predicate):
    for index, face in enumerate(shape.Faces()):
        if predicate(face):
            return {"kind": "face", "selector": refs.face_reference(shape, index)}
    raise AssertionError("no such face")


def at_x(value):
    return lambda f: f.geomType() == "PLANE" and abs(f.Center().x - value) < 1e-6


def study(shape, fixture_faces, load, *, mesh="coarse", cell=None, material=STEEL, yield_strength=None):
    config = StudyConfig("p", mesh, cell, yield_strength, [Fixture("fixture1", "夾具1", fixture_faces)], [load])
    return config, run_study(shape, config, material)


# -- the element -------------------------------------------------------------------------------------------------


def test_element_stiffness_is_symmetric_with_exactly_six_rigid_body_modes():
    em = element_matrices(2.0, 200000.0, 0.3)
    k = em.stiffness
    assert np.allclose(k, k.T)
    eig = np.linalg.eigvalsh(k)
    assert np.sum(np.abs(eig) < 1e-6 * eig.max()) == 6
    assert eig.min() > -1e-6 * eig.max()


def test_patch_test_uniform_stretch_gives_uniform_stress():
    h, e, nu = 2.0, 1000.0, 0.25
    grid = VoxelGrid(np.zeros(3), h, np.ones((3, 2, 2), dtype=bool))
    mesh = build_mesh(grid)
    em = element_matrices(h, e, nu)
    xyz = mesh.node_xyz
    eps = 0.001
    u = np.zeros((mesh.n_nodes, 3))
    u[:, 0] = eps * xyz[:, 0]
    u[:, 1] = -nu * eps * xyz[:, 1]
    u[:, 2] = -nu * eps * xyz[:, 2]
    stress = fem.nodal_stress(mesh, em, u)
    assert np.allclose(stress[:, 0], e * eps, rtol=1e-9)
    assert np.allclose(stress[:, 1:], 0.0, atol=1e-9)
    assert np.allclose(fem.von_mises(stress), e * eps)


def test_pcg_matches_a_dense_solve_and_converges_monotonically_enough():
    h = 1.5
    grid = VoxelGrid(np.zeros(3), h, np.ones((4, 2, 2), dtype=bool))
    mesh = build_mesh(grid)
    em = element_matrices(h, 70000.0, 0.33)
    n = mesh.n_nodes
    k = np.zeros((3 * n, 3 * n))
    for conn in mesh.connectivity:
        dofs = (3 * conn[:, None] + np.arange(3)).reshape(-1)
        k[np.ix_(dofs, dofs)] += em.stiffness
    fixed = np.flatnonzero(mesh.node_xyz[:, 0] < 1e-9)
    force = np.zeros((n, 3))
    tip = np.flatnonzero(mesh.node_xyz[:, 0] > 6.0 - 1e-9)
    force[tip, 1] = 3.0
    force[tip, 2] = -1.0
    free = np.ones(3 * n, dtype=bool)
    for c in range(3):
        free[3 * fixed + c] = False
    expected = np.zeros(3 * n)
    expected[free] = np.linalg.solve(k[np.ix_(free, free)], force.reshape(-1)[free])
    info = SolveInfo()
    u = pcg_solve(mesh, em, force, fixed, tolerance=1e-10, info=info)
    assert info.converged and info.relative_residual < 1e-10
    assert np.allclose(u.reshape(-1), expected, rtol=1e-6, atol=1e-10)
    assert info.iterations < 4 * 3 * n  # far below the worst case of n iterations per dof


def test_pcg_reports_progress_and_can_be_cancelled():
    grid = VoxelGrid(np.zeros(3), 1.0, np.ones((12, 3, 3), dtype=bool))
    mesh = build_mesh(grid)
    em = element_matrices(1.0, 1000.0, 0.3)
    fixed = np.flatnonzero(mesh.node_xyz[:, 0] < 1e-9)
    force = np.zeros((mesh.n_nodes, 3))
    force[mesh.node_xyz[:, 0] > 11.5, 2] = -1.0
    seen = []
    fem.pcg_solve(mesh, em, force, fixed, progress=lambda f, t: seen.append(f))
    assert seen and all(0.0 <= f <= 1.0 for f in seen) and seen == sorted(seen)
    with pytest.raises(fem.Cancelled):
        fem.pcg_solve(mesh, em, force, fixed, cancelled=lambda: True)


# -- the voxel mesh ----------------------------------------------------------------------------------------------


def _grid_of(shape, h):
    meshes = tessellate_faces(shape, tolerance=0.05 * h, angular_tolerance=0.2)
    offset, tris = 0, []
    for m in meshes:
        tris.append(m.triangles + offset)
        offset += len(m.vertices)
    return build_grid(np.concatenate([m.vertices for m in meshes]), np.concatenate(tris), shape.Volume(), target_elements=1000, cell_size=h)


def test_voxelization_of_a_box_is_exact_when_the_cells_fit():
    grid = _grid_of(box(40, 10, 10), 2.5)
    assert grid.shape == (16, 4, 4) and grid.active.all()


def test_voxelization_volume_of_a_sphere_and_a_plate_with_a_hole():
    sphere = cq.Workplane("XY").sphere(10).val()
    grid = _grid_of(sphere, 1.0)
    assert grid.active.sum() * 1.0 == pytest.approx(sphere.Volume(), rel=0.03)
    plate = cq.Workplane("XY").box(40, 30, 6, centered=False).faces(">Z").workplane(centerOption="CenterOfBoundBox").hole(10).val()
    grid = _grid_of(plate, 1.0)
    assert grid.active.sum() == pytest.approx(plate.Volume(), rel=0.02)
    assert not grid.active[20, 15, 3] and grid.active[5, 5, 3]  # the hole is empty


def test_a_loose_piece_without_a_fixture_is_dropped_with_a_warning():
    shape = box(20, 10, 10).fuse(cq.Workplane("XY").box(10, 10, 10, centered=False).translate((30, 0, 0)).val())
    assert len(shape.Solids()) == 2
    fix = face_ref(shape, at_x(0))
    load = Load("load1", "l", "force", [face_ref(shape, at_x(20))], 50.0, {"mode": "vector", "vector": [0, 0, -1]})
    _, result = study(shape, [fix], load, cell=2.5)
    assert any("沒有和夾具相連" in w for w in result.warnings)
    assert result.mesh.n_elements == 8 * 4 * 4 and result.info.converged


# -- validation against closed form ------------------------------------------------------------------------------


def _cantilever(cell, length=100.0, width=10.0, depth=10.0, force=100.0):
    shape = box(length, width, depth)
    load = Load("load1", "l", "force", [face_ref(shape, at_x(length))], force, {"mode": "vector", "vector": [0, 0, -1]})
    config, result = study(shape, [face_ref(shape, at_x(0))], load, cell=cell)
    inertia = width * depth**3 / 12
    return result, force * length**3 / (3 * 200000.0 * inertia), 6 * force * length / (width * depth**2)


def test_cantilever_tip_deflection_and_bending_stress_coarse():
    result, delta, sigma = _cantilever(2.5)
    assert result.stats["max_displacement"] == pytest.approx(delta, rel=0.05)
    # the stress half way along the beam is exactly M c / I; the maximum is at the clamp (stress concentration)
    xyz = result.mesh.node_xyz
    mid = np.abs(xyz[:, 0] - 50.0) < 1e-6
    assert np.abs(result.stress[mid, 0]).max() == pytest.approx(sigma / 2, rel=0.05)
    assert result.stats["max_von_mises"] == pytest.approx(sigma, rel=0.15)
    assert result.info.converged and result.info.iterations > 10


@pytest.mark.slow
def test_cantilever_tip_deflection_and_bending_stress_fine():
    result, delta, sigma = _cantilever(1.0)
    assert result.stats["max_displacement"] == pytest.approx(delta, rel=0.03)
    mid = np.abs(result.mesh.node_xyz[:, 0] - 50.0) < 1e-6
    assert np.abs(result.stress[mid, 0]).max() == pytest.approx(sigma / 2, rel=0.03)
    # the clamped edge is a singularity: its peak keeps growing with refinement, so only a lower bound and a sane cap
    assert sigma * 0.95 < result.stats["max_von_mises"] < sigma * 1.4


def test_bar_in_tension_has_stress_force_over_area_and_elongation_f_l_over_a_e():
    shape = box(60, 10, 8)
    load = Load("load1", "l", "force", [face_ref(shape, at_x(60))], 4000.0, {"mode": "normal"}, reverse=True)  # pull
    _, result = study(shape, [face_ref(shape, at_x(0))], load, cell=2.0)
    area = 10 * 8
    xyz = result.mesh.node_xyz
    mid = np.abs(xyz[:, 0] - 30.0) < 1e-6
    assert result.von_mises[mid].mean() == pytest.approx(4000.0 / area, rel=0.02)
    assert result.stress[mid, 0].mean() == pytest.approx(4000.0 / area, rel=0.02)
    tip = np.abs(xyz[:, 0] - 60.0) < 1e-6
    assert result.displacement[tip, 0].mean() == pytest.approx(4000.0 * 60 / (area * 200000.0), rel=0.03)
    assert result.reaction[0] == pytest.approx(-4000.0, rel=1e-4) and result.applied[0] == pytest.approx(4000.0, rel=1e-6)


def test_compression_by_pressure_and_the_factor_of_safety():
    shape = box(60, 10, 8)
    load = Load("load1", "l", "pressure", [face_ref(shape, at_x(60))], 25.0)  # 25 MPa into the part: -x
    _, result = study(shape, [face_ref(shape, at_x(0))], load, cell=2.0)
    xyz = result.mesh.node_xyz
    mid = np.abs(xyz[:, 0] - 30.0) < 1e-6
    assert result.stress[mid, 0].mean() == pytest.approx(-25.0, rel=0.02)
    assert result.applied[0] == pytest.approx(-25.0 * 80, rel=1e-6)
    assert 7.0 < result.stats["min_factor_of_safety"] <= 10.1  # the clamp's restraint raises the stress a little
    assert result.sample("fos", np.array([[30.0, 5.0, 4.0]]))[0] == pytest.approx(10.0, rel=0.05)


def test_the_yield_strength_comes_from_the_override_the_material_or_the_builtin_of_that_name():
    from shincad.simulation.study import effective_yield

    assert effective_yield(STEEL) == 250.0 and effective_yield(STEEL, 300.0) == 300.0
    named = Material("鋁合金 6061", 2700, 68.9, 0.33)  # an old library entry without a yield strength
    assert effective_yield(named) == 276.0
    assert effective_yield(Material("自訂", 1000, 1.0, 0.3)) == 0.0
    assert effective_yield(None) == 0.0


# -- loads and fixtures ------------------------------------------------------------------------------------------


def _mesh_of(shape, h):
    grid = _grid_of(shape, h)
    return build_mesh(grid), tessellate_faces(shape, tolerance=0.05 * h, angular_tolerance=0.2)


def test_a_fixture_holds_the_nodes_of_its_face_only():
    shape = box(40, 10, 10)
    mesh, meshes = _mesh_of(shape, 2.5)
    faces = resolve_faces(shape, [face_ref(shape, at_x(0))])
    held = map_fixture(mesh, face_samples(meshes, faces, 1.25))
    assert len(held) == 5 * 5
    assert np.allclose(mesh.node_xyz[held][:, 0], 0.0)


def test_loads_conserve_the_total_force_and_follow_the_requested_direction():
    shape = box(40, 10, 10)
    mesh, meshes = _mesh_of(shape, 2.5)
    ref = face_ref(shape, at_x(40))
    samples = face_samples(meshes, resolve_faces(shape, [ref]), 1.25)
    assert samples.total_area == pytest.approx(100.0)
    cases = [
        (("force", 30.0, {"mode": "normal"}, False), (-30.0, 0, 0)),  # into the part
        (("force", 30.0, {"mode": "normal"}, True), (30.0, 0, 0)),
        (("force", 30.0, {"mode": "vector", "vector": [0, 3, 4]}, False), (0, 18.0, 24.0)),
        (("pressure", 2.0, {"mode": "normal"}, False), (-200.0, 0, 0)),
    ]
    for (kind, value, direction, reverse), expected in cases:
        load = Load("l", "l", kind, [ref], value, direction, reverse)
        vec = resolve_direction(shape, direction)
        force, total = map_load(mesh, samples, load, vec)
        assert force.sum(axis=0) == pytest.approx(expected, abs=1e-9), (kind, direction, reverse)
        assert total == pytest.approx(np.linalg.norm(expected))
    # the nodes that carry the force lie on the loaded face
    load = Load("l", "l", "force", [ref], 30.0)
    force, _ = map_load(mesh, samples, load, None)
    carrying = np.flatnonzero(np.linalg.norm(force, axis=1) > 1e-9)
    assert np.allclose(mesh.node_xyz[carrying][:, 0], 40.0)


def test_an_edge_and_a_face_can_give_the_direction_of_a_force():
    shape = box(40, 10, 10)
    edge_index = next(i for i, e in enumerate(shape.Edges()) if e.geomType() == "LINE" and abs(e.tangentAt(0.5).y) > 0.99)
    edge = {"kind": "edge", "selector": refs.edge_reference(shape, edge_index)}
    d = resolve_direction(shape, {"mode": "edge", "edge": edge})
    assert abs(d[1]) == pytest.approx(1.0)
    top = face_ref(shape, lambda f: f.geomType() == "PLANE" and abs(f.Center().z - 10) < 1e-6)
    d = resolve_direction(shape, {"mode": "face", "face": top})
    assert d == pytest.approx([0, 0, 1])


def test_a_pressure_inside_a_hole_pushes_outward_and_loads_balance_in_a_symmetric_part():
    plate = cq.Workplane("XY").box(60, 40, 8, centered=False).faces(">Z").workplane(centerOption="CenterOfBoundBox").hole(12).val()
    mesh, meshes = _mesh_of(plate, 1.5)
    wall = face_ref(plate, lambda f: f.geomType() == "CYLINDER")
    samples = face_samples(meshes, resolve_faces(plate, [wall]), 0.75)
    force, _ = map_load(mesh, samples, Load("l", "l", "pressure", [wall], 5.0), None)
    assert np.linalg.norm(force.sum(axis=0)) < 0.5  # a uniform pressure on a closed hole has no net force
    assert np.abs(force).sum() > 5.0 * np.pi * 12 * 8 * 0.8  # but every patch does push
    radial = mesh.node_xyz[:, :2] - np.array([30.0, 20.0])
    outward = (force[:, :2] * radial).sum()
    assert outward > 0  # a pressure pushes into the material, away from the hole axis


def test_missing_setup_and_material_are_reported_in_words():
    shape = box(20, 10, 10)
    with pytest.raises(ValueError, match="尚未設定夾具"):
        run_study(shape, StudyConfig("p"), STEEL)
    fix = Fixture("fixture1", "f", [face_ref(shape, at_x(0))])
    load = Load("load1", "l", "force", [face_ref(shape, at_x(20))], 10.0)
    config = StudyConfig("p", "coarse", None, None, [fix], [load])
    with pytest.raises(ValueError, match="沒有指定材質"):
        run_study(shape, config, None)
    with pytest.raises(ValueError, match="彈性係數"):
        run_study(shape, config, Material("無E", 1000))


def test_the_result_fields_on_the_surface_and_the_deformed_shape():
    result, delta, _ = _cantilever(2.5)
    fields = result.face_fields("vm")
    assert len(fields) == 6 and all(len(f.values) == len(f.vertices) for f in fields)
    values = np.concatenate([f.values for f in fields])
    assert np.isfinite(values).all() and values.max() > 0
    scale = result.auto_deformation_scale()
    assert scale > 1.0
    moved = result.face_fields("disp", deformation_scale=scale)
    tip_vertices = np.concatenate([f.vertices[f.vertices[:, 0] > 99.0] for f in moved])
    plain = np.concatenate([f.vertices[f.vertices[:, 0] > 99.0] for f in result.face_fields("vm")])
    assert tip_vertices[:, 2].mean() - plain[:, 2].mean() == pytest.approx(-delta * scale, rel=0.1)
    fos = np.concatenate([f.values for f in result.face_fields("fos")])
    assert fos.min() > 0 and fos.max() <= FOS_CAP + 1e-9


def test_the_automatic_cell_size_fits_the_thin_direction_of_a_bar():
    from shincad.simulation.voxel import choose_cell_size

    h = choose_cell_size(60 * 10 * 8, 6000, np.array([60.0, 10.0, 8.0]))
    assert 8.0 / h == pytest.approx(round(8.0 / h), abs=1e-9)
    shape = box(60, 10, 8)
    load = Load("load1", "l", "force", [face_ref(shape, at_x(60))], 200.0, {"mode": "vector", "vector": [0, 0, -1]})
    _, result = study(shape, [face_ref(shape, at_x(0))], load, mesh="coarse")  # no explicit cell size
    delta = 200.0 * 60**3 / (3 * 200000.0 * (10 * 8**3 / 12))
    assert result.stats["max_displacement"] == pytest.approx(delta, rel=0.1)
