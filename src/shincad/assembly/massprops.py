"""質量屬性 of a whole assembly: mass, centre of mass and inertia from each part's own material.

Every part below the assembly (also the ones inside subassemblies) contributes its volume times the density of its
material (``Part.material``, 材質 of Wave X) at its pose in the assembly. A part without a material counts with
``DEFAULT_DENSITY`` and is listed in ``unassigned``. Suppressed components are left out. Units: mm, g, g*mm^2.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.library import SPEEDPAK, library
from shincad.assembly.model import Assembly
from shincad.kernel.measure import mass_properties

__all__ = ["AssemblyMass", "DEFAULT_DENSITY", "PartMass", "assembly_mass_properties", "mass_report"]

#: kg/m3 used for a part without a material (the same default SolidWorks uses for "no material").
DEFAULT_DENSITY = 1000.0


@dataclass
class PartMass:
    id: str
    name: str
    material: str
    density: float
    #: True when the part has no material and ``DEFAULT_DENSITY`` was used
    assumed: bool
    volume: float
    mass: float
    center: np.ndarray


@dataclass
class AssemblyMass:
    mass: float = 0.0
    volume: float = 0.0
    center: np.ndarray = field(default_factory=lambda: np.zeros(3))
    #: about the centre of mass, world axes parallel
    inertia_center: np.ndarray = field(default_factory=lambda: np.zeros((3, 3)))
    #: about the world origin
    inertia_origin: np.ndarray = field(default_factory=lambda: np.zeros((3, 3)))
    principal_moments: tuple[float, float, float] = (0.0, 0.0, 0.0)
    principal_axes: np.ndarray = field(default_factory=lambda: np.eye(3))
    parts: list[PartMass] = field(default_factory=list)
    unassigned: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _leaves(assembly: Assembly) -> list[tuple[str, str, str, str, np.ndarray]]:
    """(id, name, part path, configuration, world pose) of every part that has geometry of its own."""
    out: list[tuple[str, str, str, str, np.ndarray]] = []
    for component in assembly.components:
        if component.suppressed:
            continue
        pose = P.from_list(component.transform)
        if not nested.is_subassembly(component.part_path):
            out.append((component.id, component.name, component.part_path, component.config, pose))
            continue
        if component.flexible:
            plan = nested.plan_for(component)
            if plan is None:
                continue
            for node in plan.bodies:
                if not node.is_sub:
                    out.append((node.id, f"{component.name}/{node.name}", node.part_path, node.config, pose @ plan.rel[node.id]))
                elif not node.flexible:
                    out.extend(_rigid_leaves(component.name, node.id, node.part_path, pose @ plan.rel[node.id]))
            continue
        out.extend(_rigid_leaves(component.name, component.id, component.part_path, pose))
    return out


def _rigid_leaves(label: str, frame_id: str, path: str, pose: np.ndarray) -> list[tuple[str, str, str, str, np.ndarray]]:
    found = []
    for node in nested.walk(frame_id, path):
        if not node.is_sub:
            found.append((node.id, f"{label}/{node.name}", node.part_path, node.config, pose @ node.rel))
    return found


def _cut_shapes(assembly: Assembly) -> dict[str, object]:
    """Part shapes with the assembly features (組合件除料／孔) cut out, for the parts those features touch."""
    touched = {cid for f in assembly.features if not f.suppressed for cid in f.components if cid not in f.propagated}
    if not touched:
        return {}
    from shincad.assembly import asm_features
    from shincad.assembly.problem import component_shapes

    shapes, _ = component_shapes(assembly)
    cut = asm_features.effective_shapes(assembly, shapes)
    return {cid: cut[cid] for cid in touched if cut.get(cid) is not None and cut[cid] is not shapes.get(cid)}


def assembly_mass_properties(assembly: Assembly) -> AssemblyMass:
    """Mass, centre of mass and inertia of ``assembly`` (see the module docstring)."""
    result = AssemblyMass()
    cache: dict[tuple[str, str], tuple | None] = {}
    total_mass = 0.0
    weighted = np.zeros(3)
    entries: list[tuple[float, np.ndarray, np.ndarray]] = []  # mass, centre, inertia about the centre (world axes)
    cut = _cut_shapes(assembly)
    for cid, name, path, config, pose in _leaves(assembly):
        config = "" if config == SPEEDPAK else config  # a SpeedPak is only a shell: the mass is that of the real parts
        key = (path, config) if cid not in cut else (path, config, cid)  # a part cut by an assembly feature: its own entry
        if key not in cache:
            shape, _error = library.load(path, config)
            if cid in cut:
                shape = cut[cid]
            if shape is None:
                cache[key] = None
            else:
                material = library.material(path, config)
                density = float(material["density"]) if material else DEFAULT_DENSITY
                props = mass_properties(shape, density)
                cache[key] = (
                    float(props.mass or 0.0), float(props.volume), np.array(props.center, dtype=float),
                    np.array(props.inertia_center, dtype=float),
                    str(material.get("name", "")) if material else "", material is None, density,
                )
        entry = cache[key]
        if entry is None:
            result.skipped.append(name)
            continue
        mass, volume, center, inertia, material_name, assumed, density = entry
        rot = pose[:3, :3]
        world_center = rot @ center + pose[:3, 3]
        world_inertia = rot @ inertia @ rot.T
        result.parts.append(PartMass(cid, name, material_name, density, assumed, volume, mass, world_center))
        if assumed:
            result.unassigned.append(name)
        total_mass += mass
        weighted += mass * world_center
        result.volume += volume
        entries.append((mass, world_center, world_inertia))
    result.mass = total_mass
    if total_mass <= 0.0:
        return result
    center = weighted / total_mass
    about_center = np.zeros((3, 3))
    about_origin = np.zeros((3, 3))
    for mass, c, inertia in entries:
        d = c - center
        about_center += inertia + mass * ((d @ d) * np.eye(3) - np.outer(d, d))
        about_origin += inertia + mass * ((c @ c) * np.eye(3) - np.outer(c, c))
    values, vectors = np.linalg.eigh(about_center)
    order = np.argsort(values)
    values, vectors = values[order], vectors[:, order]
    if np.linalg.det(vectors) < 0.0:
        vectors[:, 2] = -vectors[:, 2]
    result.center = center
    result.inertia_center = about_center
    result.inertia_origin = about_origin
    result.principal_moments = (float(values[0]), float(values[1]), float(values[2]))
    result.principal_axes = vectors.T
    return result


def _tensor_lines(matrix: np.ndarray) -> list[str]:
    return [f"  [{row[0]:>16.3f} {row[1]:>16.3f} {row[2]:>16.3f}]" for row in matrix]


def mass_report(result: AssemblyMass, name: str = "") -> str:
    """The text of the 質量屬性 dialog."""
    lines = [f"組合件：{name}" if name else "組合件質量屬性"]
    if not result.parts:
        return "\n".join([*lines, "沒有可計算的零件"])
    lines += [
        f"質量：{result.mass:.3f} g（{result.mass / 1000.0:.6f} kg）",
        f"體積：{result.volume:.3f} mm³",
        f"質心：X {result.center[0]:.3f}  Y {result.center[1]:.3f}  Z {result.center[2]:.3f} mm",
        "",
        "主軸與主慣性矩（取自質心，單位 g·mm²）：",
    ]
    for label, value, axis in zip("123", result.principal_moments, result.principal_axes):
        lines.append(f"  P{label} = {value:>16.3f}   軸向 ({axis[0]:+.4f}, {axis[1]:+.4f}, {axis[2]:+.4f})")
    lines += ["", "慣性矩（取自質心，座標軸與世界座標平行，單位 g·mm²）：", *_tensor_lines(result.inertia_center)]
    lines += ["", "慣性矩（取自世界座標原點，單位 g·mm²）：", *_tensor_lines(result.inertia_origin)]
    lines += ["", "各零件："]
    for part in result.parts:
        material = part.material or f"<未指定>（以 {part.density:g} kg/m³ 計）"
        lines.append(f"  {part.name}：{part.mass:.3f} g，材質 {material}")
    if result.unassigned:
        lines.append(f"\n注意：{len(result.unassigned)} 個零件沒有指定材質，以預設密度 {DEFAULT_DENSITY:g} kg/m³ 計算。")
    if result.skipped:
        lines.append("無法計算（沒有實體）：" + "、".join(result.skipped))
    return "\n".join(lines)
