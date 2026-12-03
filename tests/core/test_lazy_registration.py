"""Lazy registration of optional feature packages (``shincad._plugins``).

A fresh interpreter that only imports lightweight entry points
(``shincad.core.fileio`` / ``shincad.core.session`` / ``shincad.llm``) must
still handle a ``.shcad`` containing sketch+extrude features, without pulling
cadquery into ``import shincad.llm.client``.
"""

from __future__ import annotations

import ast
import importlib
import logging
import os
import re
import subprocess
import sys
import textwrap
import threading
import uuid
import zipfile
from pathlib import Path

import pytest

import shincad.core  # noqa: F401  (registers built-ins and the sketch provider)
from shincad import _plugins
from shincad.core import features
from shincad.core.document import Document, Part
from shincad.core.features import Feature, get_feature_type, list_feature_types
from shincad.core.fileio import save_document
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

ASSET_NAME = "lazy_sample.shcad"
#: Sheet-metal types (Wave U): lazily loaded providers; checked on their own so the lists below stay about the rest.
WAVE_U_TYPES = [
    "sheet_metal", "edge_flange", "base_flange", "sketched_bend", "miter_flange", "hem", "closed_corner",
]  # + Wave AA
#: Wave AB (imported bodies, multibody, direct editing): lazily loaded providers, checked like the sheet-metal ones.
WAVE_AB_TYPES = [
    "imported_body", "combine", "move_body", "delete_body", "move_face", "offset_face", "delete_face", "split_body",
]
#: Wave AD (surfaces): lazily loaded providers, in registration order (core ones first, then the sketch-based ones).
WAVE_AD_TYPES = [
    "offset_surface", "fill_surface", "extend_surface", "knit_surface", "thicken", "surface_cut",
    "delete_surface_faces", "delete_surface", "extruded_surface", "revolved_surface", "swept_surface",
    "lofted_surface", "planar_surface", "trim_surface",
]
#: Wave AC (3D sketch, weldments): lazily loaded; the weldment module registers its own types before the 3D sketch package.
WAVE_AC_TYPES = ["weld_trim", "end_cap", "gusset", "sketch3d", "structural_member"]
WAVE_AE_TYPES = ["cosmetic_thread", "thread", "replace_face"]
WAVE_AJ_TYPES = [
    "forming_tool", "convert_to_sheet_metal", "unfold", "fold", "edge_flange_profile", "shrink", "parting_line", "shut_off",
    "parting_surface", "tooling_split",
]
WAVE_AI_TYPES = ["wrap", "split_line", "scale", "flex"]
WAVE_AM_TYPES = ["mate_reference"]
LAZY_TYPES = WAVE_U_TYPES + WAVE_AB_TYPES + WAVE_AD_TYPES + WAVE_AC_TYPES + WAVE_AE_TYPES + WAVE_AJ_TYPES + WAVE_AI_TYPES + WAVE_AM_TYPES
SRC = Path(__file__).resolve().parents[2] / "src"


def _make_asset(path) -> None:
    """Create a .shcad with a sketch and an extrude off of it."""
    doc = Document(name="延遲註冊樣本")
    part = doc.add_part("零件A")
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 10, 10)
    part.features.append(
        Feature(
            id=doc.new_id("f"),
            type="sketch",
            name="草圖1",
            params={"sketch": sketch.to_dict()},
        )
    )
    part.features.append(
        Feature(
            id=doc.new_id("f"),
            type="extrude",
            name="伸長1",
            params={
                "sketch": part.features[0].id,
                "mode": "add",
                "end": "blind",
                "depth": 5,
            },
        )
    )
    doc.rebuild_all()
    assert part.shape is not None
    save_document(doc, path)


@pytest.fixture(scope="module")
def sketch_asset(tmp_path_factory) -> str:
    path = tmp_path_factory.mktemp("lazy") / ASSET_NAME
    _make_asset(path)
    return str(path)


def _run_fresh(code: str) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _line(stdout: str, key: str) -> str:
    for line in stdout.splitlines():
        if line.startswith(key):
            return line[len(key) :].strip()
    raise AssertionError(f"output missing line starting with {key!r}: {stdout!r}")


def _load_and_report(asset: str) -> str:
    """Code for a fresh interpreter: load the asset and print states and volume."""
    return textwrap.dedent(
        f"""
        from shincad.core import fileio
        doc = fileio.load_document(r'{asset}')
        part = doc.parts[0]
        print('STATES', [part.statuses[f.id].state for f in part.features])
        print('VOLUME', None if part.shape is None else round(part.shape.Volume(), 6))
        """
    )


def test_fileio_load_rebuilds_sketch_and_extrude(sketch_asset):
    rc, out, err = _run_fresh(_load_and_report(sketch_asset))
    assert rc == 0, err
    assert _line(out, "STATES") == "['ok', 'ok']"
    assert _line(out, "VOLUME") == "500.0"


def test_session_feature_add_sketch_and_extrude():
    code = """
        from shincad.core.session import Session
        s = Session()
        pid = s.execute('part_create', {'name': '零件A'}).data['part_id']
        sk = {'plane': 'top', 'entities': [], 'next': 1}
        r1 = s.execute('feature_add', {'part_id': pid, 'type': 'sketch', 'params': {'sketch': sk}})
        r2 = s.execute('feature_add', {'part_id': pid, 'type': 'extrude', 'params': {'sketch': r1.data['feature_id'], 'depth': 5}})
        print('R1', r1.ok)
        print('R2', r2.ok, r2.message)
        """
    rc, out, err = _run_fresh(code)
    assert rc == 0, err
    assert _line(out, "R1") == "True"
    assert _line(out, "R2").startswith("True")


def test_list_feature_types_in_fresh_interpreter():
    code = """
        from shincad.core.features import list_feature_types
        print('NAMES', [ft.name for ft in list_feature_types()])
        """
    rc, out, err = _run_fresh(code)
    assert rc == 0, err
    names = ast.literal_eval(_line(out, "NAMES"))
    assert [n for n in names if n in WAVE_U_TYPES] == WAVE_U_TYPES
    assert [n for n in names if n in WAVE_AB_TYPES] == WAVE_AB_TYPES
    assert [n for n in names if n in WAVE_AD_TYPES] == WAVE_AD_TYPES
    assert [n for n in names if n in WAVE_AC_TYPES] == WAVE_AC_TYPES
    assert [n for n in names if n in WAVE_AE_TYPES] == WAVE_AE_TYPES
    assert [n for n in names if n in WAVE_AJ_TYPES] == WAVE_AJ_TYPES
    assert [n for n in names if n in WAVE_AI_TYPES] == WAVE_AI_TYPES
    assert str([n for n in names if n not in LAZY_TYPES]) == (
        "['box', 'cylinder', 'ref_plane', 'ref_axis', 'fillet', 'chamfer', 'hole', 'shell', 'draft', "
        "'linear_pattern', 'circular_pattern', 'mirror', 'cpoint', 'rpoint', 'dome', 'sketch', 'extrude', 'revolve', 'sweep', 'loft', 'curve_pattern', 'sketch_pattern', 'rib']"
    )


def test_llm_path_stays_light_and_still_loads_a_document(sketch_asset):
    code = """
        import sys
        import shincad.llm
        import shincad.llm.client
        print('CADQUERY', 'cadquery' in sys.modules)
        print('SKETCH', 'shincad.sketch' in sys.modules)
        """
    rc, out, err = _run_fresh(textwrap.dedent(code) + _load_and_report(sketch_asset))
    assert rc == 0, err
    assert _line(out, "CADQUERY") == "False"
    assert _line(out, "SKETCH") == "False"
    assert _line(out, "STATES") == "['ok', 'ok']"
    assert _line(out, "VOLUME") == "500.0"


def test_app_path_registers_sketch_features_and_loads_a_document(sketch_asset):
    code = """
        import sys
        import shincad.app
        # the application registers the feature packages up front, not lazily
        print('EAGER', 'shincad.sketch' in sys.modules)
        from shincad.core import features
        print('REGISTERED', sorted(features._REGISTRY))
        """
    rc, out, err = _run_fresh(textwrap.dedent(code) + _load_and_report(sketch_asset))
    assert rc == 0, err
    assert _line(out, "EAGER") == "True"
    registered = ast.literal_eval(_line(out, "REGISTERED"))
    # the sheet-metal providers load with the first feature lookup, so they may not be there yet
    assert str([n for n in registered if n not in LAZY_TYPES]) == (
        "['box', 'chamfer', 'circular_pattern', 'cpoint', 'curve_pattern', 'cylinder', 'dome', 'draft', 'extrude', 'fillet', 'hole', "
        "'linear_pattern', 'loft', 'mirror', 'ref_axis', 'ref_plane', 'revolve', 'rib', 'rpoint', 'shell', 'sketch', 'sketch_pattern', 'sweep']"
    )
    assert _line(out, "STATES") == "['ok', 'ok']"
    assert _line(out, "VOLUME") == "500.0"


def test_asset_is_zip_with_document_json(sketch_asset):
    with zipfile.ZipFile(sketch_asset) as zf:
        assert "document.json" in zf.namelist()


def test_ensure_loaded_is_idempotent():
    _plugins.ensure_loaded()
    module = sys.modules["shincad.sketch"]
    _plugins.ensure_loaded()
    names = [ft.name for ft in list_feature_types()]
    assert [n for n in names if n in WAVE_U_TYPES] == WAVE_U_TYPES
    assert [n for n in names if n in WAVE_AB_TYPES] == WAVE_AB_TYPES
    assert [n for n in names if n not in LAZY_TYPES] == [
        "box", "cylinder", "ref_plane", "ref_axis", "fillet", "chamfer", "hole", "shell", "draft",
        "linear_pattern", "circular_pattern", "mirror", "cpoint", "rpoint", "dome", "sketch", "extrude", "revolve", "sweep", "loft",
        "curve_pattern", "sketch_pattern", "rib",
    ]
    assert sys.modules["shincad.sketch"] is module


def test_register_provider_rejects_blank():
    with pytest.raises(TypeError):
        _plugins.register_provider("   ")
    with pytest.raises(TypeError):
        _plugins.register_provider(None)


# ---------------------------------------------------------------------------
# concurrent / re-entrant loading
# ---------------------------------------------------------------------------


def test_concurrent_first_lookup_in_fresh_interpreter():
    code = """
        import collections, threading
        from shincad.core.features import get_feature_type
        results = collections.Counter()
        barrier = threading.Barrier(8)
        def worker():
            barrier.wait()
            try:
                get_feature_type('extrude')
                results['ok'] += 1
            except KeyError:
                results['missing'] += 1
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join(60)
        print('RESULTS', dict(results))
        """
    rc, out, err = _run_fresh(code)
    assert rc == 0, err
    assert _line(out, "RESULTS") == "{'ok': 8}"


def test_rebuild_during_another_threads_loading(sketch_asset):
    code = f"""
        import sys, threading, time
        from shincad.core import fileio
        from shincad.core.features import list_feature_types
        loader = threading.Thread(target=list_feature_types)
        loader.start()
        deadline = time.monotonic() + 60
        while 'shincad.sketch' not in sys.modules and time.monotonic() < deadline:
            time.sleep(0.0005)
        doc = fileio.load_document(r'{sketch_asset}')
        part = doc.parts[0]
        print('STATES', [part.statuses[f.id].state for f in part.features])
        loader.join(60)
        """
    rc, out, err = _run_fresh(code)
    assert rc == 0, err
    assert _line(out, "STATES") == "['ok', 'ok']"


@pytest.fixture
def fake_provider(tmp_path, monkeypatch):
    """Create an importable throw-away provider and make it the only one."""
    created: list[str] = []
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(_plugins, "_providers", [])
    monkeypatch.setattr(_plugins, "_failures", {}, raising=False)

    def _create(body: str) -> str:
        name = f"fake_provider_{uuid.uuid4().hex}"
        header = (
            "from shincad.core.features import FeatureType, register_feature_type\n"
            "def provide():\n"
            "    register_feature_type(FeatureType(name=__name__, label='x',\n"
            "        schema={'type': 'object'}, build=lambda ctx: None), replace=True)\n"
        )
        (tmp_path / f"{name}.py").write_text(
            header + textwrap.dedent(body), encoding="utf-8"
        )
        importlib.invalidate_caches()
        _plugins.register_provider(name)
        created.append(name)
        return name

    yield _create
    for name in created:
        sys.modules.pop(name, None)
        features._REGISTRY.pop(name, None)


def test_lookup_waits_for_a_provider_another_thread_is_importing(fake_provider):
    name = fake_provider(
        """
        import time
        time.sleep(0.3)
        provide()
        """
    )
    results: list[str] = []
    barrier = threading.Barrier(6)

    def worker() -> None:
        barrier.wait()
        try:
            get_feature_type(name)
            results.append("ok")
        except KeyError:
            results.append("missing")

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert results == ["ok"] * 6


def test_provider_may_look_up_types_while_it_is_loading(fake_provider):
    name = fake_provider(
        """
        from shincad.core.features import get_feature_type, list_feature_types
        get_feature_type('box')
        list_feature_types()
        try:
            get_feature_type(__name__)
        except KeyError:
            pass
        provide()
        """
    )
    assert get_feature_type(name).name == name


# ---------------------------------------------------------------------------
# provider failures
# ---------------------------------------------------------------------------


def test_failing_provider_does_not_disable_other_types(fake_provider, caplog):
    broken = fake_provider("raise ImportError('missing native library')\n")
    healthy = fake_provider("provide()\n")
    with caplog.at_level(logging.ERROR, logger="shincad.plugins"):
        assert get_feature_type("box").name == "box"
        assert get_feature_type(healthy).name == healthy
        list_feature_types()
        list_feature_types()
    logged = [r for r in caplog.records if broken in r.getMessage()]
    assert len(logged) == 1  # logged once, not on every retry
    assert logged[0].exc_info is not None


def test_failed_provider_is_retried_on_a_later_call(fake_provider):
    name = fake_provider(
        """
        import pathlib
        marker = pathlib.Path(__file__).with_suffix('.attempted')
        if not marker.exists():
            marker.write_text('x')
            raise ImportError('first attempt fails')
        provide()
        """
    )
    with pytest.raises(KeyError):
        get_feature_type(name)
    assert get_feature_type(name).name == name


def test_unknown_type_reports_why_its_provider_failed(fake_provider):
    broken = fake_provider("raise ImportError('missing native library')\n")
    part = Part(id="p1", name="p")
    part.features.append(Feature(id="f1", type=broken, name="x", params={}))
    part.features.append(
        Feature(id="f2", type="box", name="b", params={"dx": 1, "dy": 1, "dz": 1})
    )
    result = part.rebuild()
    message = result.statuses["f1"].message
    assert message.startswith(f"未知的特徵型別 '{broken}'")
    assert broken in message and "missing native library" in message
    assert result.statuses["f2"].state == "ok"


def test_missing_solver_library_keeps_built_ins_and_recovers(sketch_asset):
    code = f"""
        import sys
        sys.modules['python_solvespace'] = None
        from shincad.core import fileio
        from shincad.core.session import Session
        s = Session()
        pid = s.execute('part_create', {{}}).data['part_id']
        added = s.execute('feature_add', {{'part_id': pid, 'type': 'box',
                                          'params': {{'dx': 1, 'dy': 1, 'dz': 1}}}})
        print('BOX', added.ok, added.data.get('state'))
        doc = fileio.load_document(r'{sketch_asset}')
        part = doc.parts[0]
        sketch, extrude = part.features
        print('BROKEN', [part.statuses[f.id].state for f in part.features])
        print('SKETCH_WHY', part.statuses[sketch.id].message)
        print('EXTRUDE_WHY', part.statuses[extrude.id].message)
        edit = Session(doc).execute('feature_edit', {{'part_id': part.id,
            'feature_id': extrude.id, 'params': {{'depth': 6}}}})
        print('EDIT', edit.ok, edit.message)

        del sys.modules['python_solvespace']
        doc.rebuild_all()
        part = doc.parts[0]  # the failed command restored the document
        print('STATES', [part.statuses[f.id].state for f in part.features])
        # the retried package must be as complete as a first-time import
        import shincad.sketch.model
        print('ATTR', shincad.sketch.model.Sketch.__name__)
        """
    rc, out, err = _run_fresh(code)
    assert rc == 0, err
    assert _line(out, "BOX") == "True ok"
    assert _line(out, "BROKEN") == "['error', 'error']"
    for key in ("SKETCH_WHY", "EXTRUDE_WHY"):
        assert "shincad.sketch" in _line(out, key)
        assert "python_solvespace" in _line(out, key)
    assert _line(out, "EDIT").startswith("False")
    assert "python_solvespace" in _line(out, "EDIT")
    assert _line(out, "STATES") == "['ok', 'ok']"
    assert _line(out, "ATTR") == "Sketch"


def test_plugin_loader_docstrings_are_english():
    tree = ast.parse(Path(_plugins.__file__).read_text(encoding="utf-8"))
    documented = [tree] + [
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
    ]
    assert ast.get_docstring(tree)
    for node in documented:
        docstring = ast.get_docstring(node) or ""
        assert not re.search(r"[　-鿿＀-￯]", docstring), docstring
