"""Wave AE: 外觀 (appearance) model and commands, per-face looks in the scene, and 輸出影像 (offscreen PNG export)."""

from __future__ import annotations

import struct

import numpy as np
import pytest

from shincad.core.appearance import PRESETS, AppearanceError, default_preset_for_material, normalize_appearance, resolve_looks
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.gui.image_export import ImageOptions, render_image, render_image_array
from shincad.gui.scene import Scene
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _part(width=40.0, depth=30.0, height=20.0):
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, width, depth)
    sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}).data["feature_id"]
    session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": height}})
    return session, session.document.parts[0], part_id


def _face_ref(part, pick):
    face = next(f for f in list_faces(part.shape) if pick(f))
    return {"kind": "face", "selector": face_reference(part.shape, face.index)}, face.index


def _top(f):
    return f.normal and f.normal[2] > 0.9


# -- model -------------------------------------------------------------------------------------


def test_normalize_appearance_accepts_and_rejects():
    assert normalize_appearance({"preset": "metal", "color": "#AABBCC", "opacity": 1}) == {
        "preset": "metal", "color": "#aabbcc", "opacity": 1.0}
    for bad in ({"preset": "gold"}, {"color": "red"}, {"opacity": 2}, {"specular_power": 0}, {"shine": 1}, "metal"):
        with pytest.raises(AppearanceError):
            normalize_appearance(bad)
    assert {"matte", "metal", "plastic", "rubber", "glass"} <= set(PRESETS)


def test_materials_map_to_default_finishes():
    assert default_preset_for_material({"name": "鋁合金 6061", "category": "金屬"}) == "metal"
    assert default_preset_for_material({"name": "ABS", "category": "塑膠"}) == "plastic"
    assert default_preset_for_material({"name": "橡膠", "category": "其他"}) == "rubber"
    assert default_preset_for_material({"name": "玻璃", "category": "其他"}) == "glass"
    assert default_preset_for_material({"name": "木材（橡木）", "category": "其他"}) == "matte"
    assert default_preset_for_material(None) is None


def test_part_without_appearance_keeps_the_old_look():
    _, part, _ = _part()
    looks = resolve_looks(part, part.shape)
    assert looks.faces == {} and looks.base.color is None and looks.base.specular == 0.4 and looks.base.opacity == 1.0


def test_material_gives_color_and_finish():
    session, part, pid = _part()
    assert session.execute("part_material_set", {"part_id": pid, "name": "鋁合金 6061"}).ok
    base = resolve_looks(part, part.shape).base
    assert base.color == pytest.approx((0xC9 / 255, 0xCE / 255, 0xD6 / 255))
    assert base.specular == pytest.approx(PRESETS["metal"].specular) and base.specular_power == PRESETS["metal"].power
    assert base.specular_color != (1.0, 1.0, 1.0)  # metals have tinted highlights
    assert session.execute("part_material_set", {"part_id": pid, "name": "玻璃"}).ok
    assert resolve_looks(part, part.shape).base.opacity == pytest.approx(PRESETS["glass"].opacity)


def test_layers_face_over_body_over_part():
    session, part, pid = _part()
    ref, index = _face_ref(part, _top)
    assert session.execute("part_appearance_set", {"part_id": pid, "scope": "part", "appearance": {"preset": "plastic", "color": "#2060c0"}}).ok
    assert session.execute("part_appearance_set", {
        "part_id": pid, "scope": "face", "targets": [ref], "appearance": {"preset": "glass"}}).ok
    looks = resolve_looks(part, part.shape)
    assert looks.base.color == pytest.approx((0x20 / 255, 0x60 / 255, 0xC0 / 255))
    assert looks.base.specular == pytest.approx(PRESETS["plastic"].specular)
    assert set(looks.faces) == {index}
    face = looks.faces[index]
    assert face.opacity == pytest.approx(PRESETS["glass"].opacity)
    assert face.color == looks.base.color  # the face inherits the part's colour


def test_body_appearance_covers_all_faces_of_that_body():
    session, part, pid = _part()
    from shincad.kernel.bodies import body_reference

    assert session.execute("part_appearance_set", {
        "part_id": pid, "scope": "body", "targets": [body_reference(part.shape, 0)], "appearance": {"color": "#ff0000"}}).ok
    looks = resolve_looks(part, part.shape)
    assert len(looks.faces) == len(part.shape.Faces()) and all(look.color == (1.0, 0.0, 0.0) for look in looks.faces.values())


def test_commands_replace_clear_and_validate():
    session, part, pid = _part()
    ref, _ = _face_ref(part, _top)
    args = {"part_id": pid, "scope": "face", "targets": [ref]}
    assert session.execute("part_appearance_set", {**args, "appearance": {"color": "#ff0000"}}).ok
    assert session.execute("part_appearance_set", {**args, "appearance": {"color": "#00ff00"}}).ok
    assert len(part.appearances) == 1 and part.appearances[0]["appearance"]["color"] == "#00ff00"
    assert session.execute("part_appearance_set", {**args, "appearance": None}).ok
    assert part.appearances == []
    assert not session.execute("part_appearance_set", {**args, "appearance": {"preset": "gold"}}).ok
    assert not session.execute("part_appearance_set", {"part_id": pid, "scope": "face", "appearance": {"color": "#ff0000"}}).ok
    assert not session.execute("part_appearance_set", {**args, "appearance": {}}).ok
    assert session.execute("part_appearance_set", {"part_id": pid, "scope": "part", "appearance": {"preset": "rubber"}}).ok
    assert session.execute("part_appearance_set", {"part_id": pid, "clear_all": True}).ok
    assert part.appearances == []


def test_appearance_is_undoable_and_saved(tmp_path):
    session, part, pid = _part()
    ref, index = _face_ref(part, _top)
    assert session.execute("part_appearance_set", {"part_id": pid, "scope": "face", "targets": [ref], "appearance": {"preset": "chrome"}}).ok
    path = tmp_path / "a.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    again = loaded.parts[0]
    assert again.appearances == part.appearances
    again.rebuild() if hasattr(again, "rebuild") else None
    assert session.undo()
    assert session.document.parts[0].appearances == []
    assert session.redo()
    assert len(session.document.parts[0].appearances) == 1


def test_stale_face_reference_is_skipped():
    session, part, pid = _part()
    part.appearances.append({"scope": "face", "ref": {"kind": "face", "selector": {"filters": [{"type": "sphere"}], "pick": "first"}},
                             "appearance": {"color": "#ff0000"}})
    assert resolve_looks(part, part.shape).faces == {}


# -- scene -------------------------------------------------------------------------------------


def test_scene_draws_one_actor_per_distinct_look():
    session, part, pid = _part()
    top_ref, _ = _face_ref(part, _top)
    session.execute("part_appearance_set", {"part_id": pid, "scope": "part", "appearance": {"preset": "metal"}})
    session.execute("part_appearance_set", {"part_id": pid, "scope": "face", "targets": [top_ref], "appearance": {"preset": "glass"}})
    looks = resolve_looks(part, part.shape)
    scene = Scene()
    surface, edge = scene.show_shape(part.shape, looks=looks)
    assert len(scene.export_actors()) == 3  # metal sides, glass top, one edge actor
    assert surface is not None and edge is not None
    opacities = sorted(round(a.GetProperty().GetOpacity(), 2) for a in scene._surface_actors)
    assert opacities == [PRESETS["glass"].opacity, 1.0]
    scene.set_display_style("shaded")
    assert sorted(round(a.GetProperty().GetOpacity(), 2) for a in scene._surface_actors)[0] == PRESETS["glass"].opacity
    scene.clear()
    assert scene.actor_count() == 0


def test_scene_without_looks_is_unchanged():
    _, part, _ = _part()
    scene = Scene()
    scene.show_shape(part.shape)
    assert scene.actor_count() == 2
    props = scene._surface_actors[0].GetProperty()
    assert props.GetSpecular() == pytest.approx(0.4) and props.GetOpacity() == 1.0


# -- image export ------------------------------------------------------------------------------


def _scene_with(part):
    scene = Scene()
    scene.show_shape(part.shape)
    scene.set_view("iso")
    return scene


def _png_size(path) -> tuple[int, int]:
    data = open(path, "rb").read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_export_writes_a_png_of_the_requested_size(tmp_path):
    _, part, _ = _part()
    scene = _scene_with(part)
    path = tmp_path / "out.png"
    assert render_image(scene, str(path), ImageOptions(640, 360, "white", 2)) == (640, 360)
    assert _png_size(path) == (640, 360)
    assert render_image(scene, str(tmp_path / "sq.png"), ImageOptions(300, 300, "white", 1)) == (300, 300)
    assert _png_size(tmp_path / "sq.png") == (300, 300)


def test_export_background_choices():
    _, part, _ = _part()
    scene = _scene_with(part)
    white = render_image_array(scene, ImageOptions(320, 240, "white", 1))
    assert white.shape == (240, 320, 4) and tuple(white[2, 2]) == (255, 255, 255, 255)
    assert (white[:, :, :3] < 250).any()  # the model is in there
    gradient = render_image_array(scene, ImageOptions(320, 240, "gradient", 1))
    assert gradient[2, 160, 2] < gradient[237, 160, 2] or gradient[2, 160, 0] != gradient[237, 160, 0]
    assert not np.array_equal(gradient[2, 2], gradient[237, 2])  # top and bottom differ
    clear = render_image_array(scene, ImageOptions(320, 240, "transparent", 1))
    assert clear[2, 2, 3] == 0 and clear[:, :, 3].max() == 255


def test_export_antialiasing_smooths_edges():
    _, part, _ = _part()
    scene = _scene_with(part)
    plain = render_image_array(scene, ImageOptions(320, 240, "white", 1))
    smooth = render_image_array(scene, ImageOptions(320, 240, "white", 4))
    def grey_levels(img):
        return len(np.unique(img[:, :, 0]))
    assert grey_levels(smooth) > grey_levels(plain)


def test_export_leaves_the_live_scene_alone(tmp_path):
    _, part, _ = _part()
    scene = _scene_with(part)
    before = (scene.renderer.GetActiveCamera().GetPosition(), scene.actor_count())
    render_image(scene, str(tmp_path / "x.png"), ImageOptions(200, 200, "white", 2))
    assert (scene.renderer.GetActiveCamera().GetPosition(), scene.actor_count()) == before


def test_export_rejects_silly_sizes():
    _, part, _ = _part()
    scene = _scene_with(part)
    with pytest.raises(ValueError):
        render_image_array(scene, ImageOptions(4, 4))
    with pytest.raises(ValueError):
        render_image_array(scene, ImageOptions(100, 100, "purple"))
