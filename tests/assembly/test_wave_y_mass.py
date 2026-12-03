"""Wave Y: assembly mass properties from each part's material."""

from __future__ import annotations

import numpy as np
import pytest

from assembly_helpers import make_part_file
from shincad.assembly.massprops import DEFAULT_DENSITY, assembly_mass_properties, mass_report
from shincad.assembly.model import get_assembly
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from wave_v_helpers import insert, new_session

STEEL, ALUMINIUM = 7870.0, 2700.0


@pytest.fixture(autouse=True)
def isolated_materials(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))


def block(tmp_path, name, material=None, size=(20, 10, 5)):
    """A box x 0..size[0], y 0..size[1], z 0..size[2] with an optional material."""
    path = make_part_file(tmp_path / f"{name}.shcad", box=(0, 0, size[0], size[1]), thickness=size[2], name=name)
    if material:
        document = load_document(path)
        session = Session(document)
        result = session.execute("part_material_set", {"part_id": document.parts[0].id, "name": material})
        assert result.ok, result.message
        save_document(document, path)
    return path


def box_inertia(mass, size):
    a, b, c = size
    return mass / 12.0 * np.diag([b * b + c * c, a * a + c * c, a * a + b * b])


def test_one_part_matches_the_closed_form(tmp_path):
    path = block(tmp_path, "steel", "鋼 AISI 1020")
    document, session = new_session()
    insert(session, path, fixed=True)
    result = assembly_mass_properties(get_assembly(document))
    mass = 20 * 10 * 5 * STEEL * 1e-6  # g
    assert result.mass == pytest.approx(mass, rel=1e-9)
    assert result.center == pytest.approx([10, 5, 2.5], abs=1e-9)
    assert result.inertia_center == pytest.approx(box_inertia(mass, (20, 10, 5)), rel=1e-6)
    assert result.unassigned == [] and result.parts[0].material == "鋼 AISI 1020"


def test_two_materials_weight_the_centre_and_use_the_parallel_axis_theorem(tmp_path):
    steel = block(tmp_path, "steel", "鋼 AISI 1020")
    alu = block(tmp_path, "alu", "鋁合金 6061")
    document, session = new_session()
    insert(session, steel, fixed=True)
    insert(session, alu, [100, 0, 0], fixed=True)
    result = assembly_mass_properties(get_assembly(document))
    m1, m2 = 1000 * STEEL * 1e-6, 1000 * ALUMINIUM * 1e-6
    assert result.mass == pytest.approx(m1 + m2, rel=1e-9)
    center_x = (m1 * 10 + m2 * 110) / (m1 + m2)
    assert result.center == pytest.approx([center_x, 5, 2.5], abs=1e-9)
    # Ixx / Iyy about the common centre: own inertia + m (d_perp)^2
    d1, d2 = 10 - center_x, 110 - center_x
    expected_yy = box_inertia(m1, (20, 10, 5))[1, 1] + box_inertia(m2, (20, 10, 5))[1, 1] + (m1 * d1**2 + m2 * d2**2)
    assert result.inertia_center[1, 1] == pytest.approx(expected_yy, rel=1e-9)
    assert result.inertia_center[0, 0] == pytest.approx(box_inertia(m1, (20, 10, 5))[0, 0] + box_inertia(m2, (20, 10, 5))[0, 0], rel=1e-9)
    # about the world origin: the same plus the parallel-axis terms of the total mass
    shifted = result.inertia_center + (m1 + m2) * ((result.center @ result.center) * np.eye(3) - np.outer(result.center, result.center))
    assert result.inertia_origin == pytest.approx(shifted, rel=1e-9)
    assert result.principal_moments[0] <= result.principal_moments[1] <= result.principal_moments[2]


def test_rotated_component_rotates_its_inertia(tmp_path):
    path = block(tmp_path, "steel", "鋼 AISI 1020", size=(40, 10, 5))
    document, session = new_session()
    insert(session, path, fixed=True, rotation=[0, 0, 90])
    result = assembly_mass_properties(get_assembly(document))
    mass = 40 * 10 * 5 * STEEL * 1e-6
    # turned 90 degrees about Z: the long side lies along world Y
    assert result.inertia_center[0, 0] == pytest.approx(mass / 12 * (40**2 + 5**2), rel=1e-6)
    assert result.inertia_center[1, 1] == pytest.approx(mass / 12 * (10**2 + 5**2), rel=1e-6)
    assert result.center == pytest.approx([-5, 20, 2.5], abs=1e-9)


def test_parts_without_material_use_the_default_density_and_are_listed(tmp_path):
    plain = block(tmp_path, "plain")
    steel = block(tmp_path, "steel", "鋼 AISI 1020")
    document, session = new_session()
    insert(session, plain, fixed=True)
    insert(session, steel, [50, 0, 0], fixed=True)
    result = assembly_mass_properties(get_assembly(document))
    assert result.unassigned == ["plain-1"]
    assert result.mass == pytest.approx(1000 * (DEFAULT_DENSITY + STEEL) * 1e-6, rel=1e-9)
    assert "沒有指定材質" in mass_report(result)


def test_suppressed_components_do_not_count(tmp_path):
    path = block(tmp_path, "steel", "鋼 AISI 1020")
    document, session = new_session()
    insert(session, path, fixed=True)
    second = insert(session, path, [50, 0, 0], fixed=True)
    session.execute("component_suppress", {"component_id": second, "suppressed": True})
    assert assembly_mass_properties(get_assembly(document)).mass == pytest.approx(1000 * STEEL * 1e-6)


def test_subassembly_parts_count_with_their_own_materials_rigid_and_flexible(tmp_path):
    from shincad.assembly.fileio import save_assembly

    steel = block(tmp_path, "steel", "鋼 AISI 1020")
    alu = block(tmp_path, "alu", "鋁合金 6061")
    document, session = new_session()
    insert(session, steel, fixed=True, name="鋼塊")
    insert(session, alu, [50, 0, 0], name="鋁塊")
    sub = tmp_path / "duo.shasm"
    save_assembly(document, sub)
    parent, parent_session = new_session()
    sub_id = insert(parent_session, sub, [0, 100, 0], fixed=True)
    expected = 1000 * (STEEL + ALUMINIUM) * 1e-6
    result = assembly_mass_properties(get_assembly(parent))
    assert result.mass == pytest.approx(expected, rel=1e-9)
    assert sorted(p.name for p in result.parts) == ["duo-1/鋁塊", "duo-1/鋼塊"]
    assert result.center[1] == pytest.approx(105.0, abs=1e-9)  # the subassembly sits at y = 100
    assert parent_session.execute("component_flexible", {"component_id": sub_id, "flexible": True}).ok
    flexible = assembly_mass_properties(get_assembly(parent))
    assert flexible.mass == pytest.approx(expected, rel=1e-9)
    assert flexible.center == pytest.approx(result.center, abs=1e-6)


def test_assembly_mass_properties_command(tmp_path):
    path = block(tmp_path, "steel", "鋼 AISI 1020")
    document, session = new_session()
    assert not session.execute("assembly_mass_properties", {}).ok  # nothing to weigh yet
    insert(session, path, fixed=True)
    result = session.execute("assembly_mass_properties", {})
    assert result.ok, result.message
    assert result.data["mass_g"] == pytest.approx(1000 * STEEL * 1e-6)
    assert result.data["center_of_mass_mm"] == pytest.approx([10, 5, 2.5], abs=1e-6)
    assert result.data["parts"][0]["material"] == "鋼 AISI 1020"
    assert "質量" in result.data["report"]
