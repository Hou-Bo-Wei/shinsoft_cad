"""Tests for the Document model, ids, listeners and serialization."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

import pytest

import shincad.core  # noqa: F401  (import registers built-in feature types)
from shincad.core.document import Document, Part
from shincad.core.features import Feature
from shincad.core.params import ParameterError


def make_box(fid: str, dx: float = 10) -> Feature:
    return Feature(id=fid, type="box", name=f"box-{fid}", params={"dx": dx, "dy": dx, "dz": dx})


def build_document() -> Document:
    doc = Document(name="測試文件")
    part = doc.add_part("零件A")
    part.features.append(make_box(doc.new_id("f")))
    part.params.set("width", 10)
    doc.add_part("零件B")
    return doc


def test_document_defaults():
    doc = Document()
    assert doc.name == "未命名"
    assert doc.parts == []


def test_new_id_unique_per_prefix_and_not_reused_after_delete():
    doc = Document()
    assert doc.new_id("part") == "part1"
    assert doc.new_id("part") == "part2"
    assert doc.new_id("f") == "f1"
    assert doc.new_id("f") == "f2"
    assert doc.new_id("part") == "part3"


def test_new_id_never_reused_after_remove_part():
    doc = Document()
    part = doc.add_part("A")
    assert part.id == "part1"
    doc.remove_part("part1")
    assert doc.add_part("B").id == "part2"


def test_new_id_prefix_validation():
    doc = Document()
    for bad in (None, "", "f1", "1f", "a-b", "a b", "前綴", 3, "f\n", "f "):
        with pytest.raises(ValueError, match="invalid id prefix"):
            doc.new_id(bad)  # type: ignore[arg-type]
    assert doc._counters.by_prefix == {}  # failures never consume a count
    assert doc.new_id("_x") == "_x1"
    assert doc.new_id("F") == "F1"
    assert doc._counters.by_prefix == {"_x": 1, "F": 1}


def test_add_part_rejects_non_string_id():
    doc = Document()
    for bad in ("part1\n", "part2 ", 3, ["part4"], {"a": 1}):
        with pytest.raises(ValueError, match="part id"):
            doc.add_part("A", id=bad)  # type: ignore[arg-type]
    assert doc.parts == []


def test_new_id_skips_existing_part_and_feature_ids():
    doc = Document()
    part = doc.add_part("A")
    part.features.append(make_box("f1"))
    # Hand-appended feature id must be picked up by the next new_id call.
    assert doc.new_id("f") == "f2"
    assert doc.new_id("part") == "part2"


def test_add_part_default_and_duplicate_ids():
    doc = Document()
    part = doc.add_part("A")
    assert part.id == "part1"
    assert part.name == "A"
    second = doc.add_part("B", id="custom")
    assert second.id == "custom"
    with pytest.raises(ValueError, match="custom"):
        doc.add_part("C", id="custom")


def test_add_part_invalid_name_does_not_consume_counter():
    doc = Document()
    with pytest.raises(ValueError, match="part name"):
        doc.add_part("")
    assert doc.parts == []
    assert doc.add_part("A").id == "part1"


def test_add_part_explicit_numbered_id_advances_counter():
    doc = Document()
    part = doc.add_part("A", id="part1")
    assert part.id == "part1"
    assert doc._counters.by_prefix["part"] == 1
    assert doc.add_part("B").id == "part2"


def test_remove_and_get_part():
    doc = build_document()
    removed = doc.remove_part("part2")
    assert removed.name == "零件B"
    assert [p.id for p in doc.parts] == ["part1"]
    with pytest.raises(KeyError, match="part2"):
        doc.get_part("part2")
    assert doc.get_part("part1").name == "零件A"


def test_rebuild_all_keyed_by_part_id():
    doc = build_document()
    results = doc.rebuild_all()
    assert set(results.keys()) == {"part1", "part2"}
    assert results["part1"].ok
    assert results["part1"].statuses["f1"].state == "ok"
    assert results["part2"].ok
    assert doc.get_part("part1").shape is not None
    assert doc.get_part("part2").shape is None


def test_part_to_dict_from_dict_roundtrip():
    part = Part(id="p1", name="件")
    part.features.append(make_box("f1", dx=10))
    part.params.set("width", 5)
    part.features.append(make_box("f2", dx=3))
    part.set_rollback(1)
    d = part.to_dict()
    json.dumps(d, ensure_ascii=False)
    assert d["rollback"] == 1
    restored = Part.from_dict(d)
    assert restored.to_dict() == d


def test_part_rollback_full_range_serializes_as_none():
    part = Part(id="p1", name="件")
    part.features.append(make_box("f1"))
    part.set_rollback(1)  # == len(features) -> stored as None
    assert part.rollback is None
    assert part.to_dict()["rollback"] is None


def test_part_runtime_fields_not_serialized():
    part = Part(id="p1", name="件")
    part.features.append(make_box("f1"))
    part.rebuild()
    d = part.to_dict()
    assert "shape" not in d
    assert "statuses" not in d
    assert part.shape is not None
    assert part.statuses != {}
    # Mutating the dict must not leak into the part (deep copy).
    d["features"][0]["params"]["dx"] = 999
    assert part.features[0].params["dx"] == 10


def test_feature_runtime_suppression_roundtrip():
    part = Part(id="p1", name="件")
    feature = make_box("f1")
    feature.suppressed = True
    part.features.append(feature)
    restored = Part.from_dict(part.to_dict())
    assert restored.features[0].suppressed is True


def test_part_from_dict_missing_keys():
    with pytest.raises(ValueError, match="id"):
        Part.from_dict({"name": "n"})
    with pytest.raises(ValueError, match="name"):
        Part.from_dict({"id": "p"})
    # features/params/rollback optional with defaults.
    part = Part.from_dict({"id": "p", "name": "n"})
    assert part.features == []
    assert part.rollback is None
    assert len(part.params) == 0
    # Unknown keys ignored.
    part = Part.from_dict({"id": "p", "name": "n", "unknown_key": 1})
    assert part.id == "p"


def test_part_from_dict_rejects_duplicate_feature_ids():
    record: dict[str, Any] = {
        "id": "p",
        "name": "n",
        "features": [
            {"id": "f1", "type": "box", "name": "a", "params": {}},
            {"id": "f1", "type": "box", "name": "b", "params": {}},
        ],
    }
    with pytest.raises(ValueError, match="duplicate feature id"):
        Part.from_dict(record)


def test_part_from_dict_bad_params_and_features():
    with pytest.raises(ParameterError, match="values must be a dict"):
        Part.from_dict({"id": "p", "name": "n", "params": "no"})
    with pytest.raises(ValueError, match="features must be a list"):
        Part.from_dict({"id": "p", "name": "n", "features": 7})


def test_part_from_dict_rollback_type_and_range_errors():
    with pytest.raises(ValueError, match="rollback"):
        Part.from_dict({"id": "p", "name": "n", "rollback": "1"})
    with pytest.raises(ValueError, match="rollback"):
        Part.from_dict({"id": "p", "name": "n", "rollback": True})
    with pytest.raises(ValueError, match="range"):
        Part.from_dict({"id": "p", "name": "n", "rollback": -2})
    with pytest.raises(ValueError, match="range"):
        Part.from_dict({"id": "p", "name": "n", "rollback": 5})


def test_part_from_dict_rollback_normalized_and_kept():
    one_feature = {"id": "f1", "type": "box", "name": "a", "params": {}}
    with pytest.raises(ValueError, match="range"):
        Part.from_dict({"id": "p", "name": "n", "features": [dict(one_feature)], "rollback": 5})
    part = Part.from_dict({"id": "p", "name": "n", "features": [dict(one_feature)], "rollback": 0})
    assert part.rollback == 0  # 0 < len(features): kept as-is
    part = Part.from_dict({"id": "p", "name": "n", "features": [dict(one_feature)], "rollback": 1})
    assert part.rollback is None  # == len(features): normalized
    assert part.to_dict()["rollback"] is None
    part = Part.from_dict({"id": "p", "name": "n", "rollback": 0})
    assert part.to_dict()["rollback"] is None  # 0 features: normalized too


def test_document_to_dict_from_dict_roundtrip_full_equality():
    doc = build_document()
    second = doc.get_part("part2")
    second.features.append(make_box(doc.new_id("f")))
    second.set_rollback(0)
    d = doc.to_dict()
    json.dumps(d, ensure_ascii=False)
    restored = Document.from_dict(d)
    assert restored.to_dict() == d


def test_document_from_dict_missing_optional_keys():
    doc = Document.from_dict({})
    assert doc.name == "未命名"
    assert doc.parts == []
    assert doc.new_id("part") == "part1"


def test_document_from_dict_partial():
    doc = Document.from_dict({"parts": [], "counters": {}})
    assert doc.name == "未命名"
    doc = Document.from_dict({"name": "x"})
    assert doc.name == "x"


def test_document_from_dict_duplicate_part_id():
    record: dict[str, Any] = {"parts": [{"id": "q", "name": "a"}, {"id": "q", "name": "b"}]}
    with pytest.raises(ValueError, match="duplicate part id"):
        Document.from_dict(record)


def test_from_dict_bumps_counters_to_cover_existing_ids():
    record: dict[str, Any] = {
        "parts": [
            {
                "id": "part5",
                "name": "五",
                "features": [{"id": "f7", "type": "box", "name": "b", "params": {}}],
            }
        ],
    }
    doc = Document.from_dict(record)
    assert doc._counters.by_prefix == {"part": 5, "f": 7}
    assert doc.new_id("part") == "part6"
    assert doc.new_id("f") == "f8"
    # Larger counters are kept as-is (only increased, never lowered).
    doc = Document.from_dict({"counters": {"part": 9, "f": 9}, "parts": [{"id": "part5", "name": "五"}]})
    assert doc._counters.by_prefix == {"part": 9, "f": 9}


def test_document_from_dict_validates_counters():
    bad_values: tuple[object, ...] = ("x", -5, 1.5, True, None, [2])
    for value in bad_values:
        with pytest.raises(ValueError, match="counters"):
            Document.from_dict({"counters": {"f": value}})  # type: ignore[dict-item]
    with pytest.raises(ValueError, match="counters"):
        Document.from_dict({"counters": {1: 2}})  # type: ignore[dict-item]
    with pytest.raises(ValueError, match="counters"):
        Document.from_dict({"counters": "no"})  # type: ignore[arg-type]
    doc = Document.from_dict({})
    assert doc._counters.by_prefix == {}  # missing counters means empty


def test_load_state_rejects_bad_data_atomically():
    doc = build_document()
    before = doc.to_dict()
    bad_records: list[tuple[Any, str]] = [
        ("not a dict", "object"),
        ({"counters": {"f": "x"}}, "counters"),
        ({"counters": {"f": -1}}, "counters"),
        ({"counters": {1: 2}}, "counters"),
        ({"parts": [{"id": "q", "name": "a"}, {"id": "q", "name": "b"}]}, "duplicate part id"),
        ({"parts": [{"name": "n"}]}, "missing required keys"),
        (
            {"parts": [{"id": "q", "name": "n", "features": [{"id": "f9", "type": "box", "name": "b"}]}]},
            "params",
        ),
        ({"parts": [{"id": "q", "name": "n", "rollback": "1"}]}, "rollback"),
    ]
    for record, expected in bad_records:
        with pytest.raises(ValueError, match=expected):
            doc.load_state(record)
        assert doc.to_dict() == before
    # Listeners survive every failed replacement.
    seen: list[Document] = []
    doc.add_listener(seen.append)
    doc.notify()
    assert seen == [doc]


def test_load_state_replaces_in_place_same_object():
    doc = build_document()
    doc.rebuild_all()
    original_part = doc.get_part("part1")
    seen: list[Document] = []
    doc.add_listener(seen.append)
    doc.load_state(
        {"name": "第二次", "counters": {"part": 7}, "parts": [{"id": "q", "name": "新件"}]}
    )
    assert doc.name == "第二次"
    assert [p.id for p in doc.parts] == ["q"]
    assert original_part not in doc.parts
    # Runtime junk of the old state is gone: the new part was never rebuilt.
    assert doc.get_part("q").shape is None
    assert doc.get_part("q").statuses == {}
    doc.notify()
    assert seen == [doc]
    assert Document.from_dict(doc.to_dict()).to_dict() == doc.to_dict()
    assert doc.new_id("part") == "part8"


def test_listener_exception_logged_isolated(caplog):
    doc = Document()
    order = []

    class _BoomListener:
        """Callable object with a unique repr for record-level assertions."""

        def __repr__(self) -> str:
            return "<boom-listener-repr>"

        def __call__(self, d: Document) -> None:
            order.append("bad")
            raise RuntimeError("listener exploded")

    def good_listener(d: Document) -> None:
        order.append("good")

    failing: Callable[[Document], None] = _BoomListener()
    with caplog.at_level(logging.ERROR, logger="shincad.core"):
        doc.add_listener(good_listener)
        doc.add_listener(failing)
        doc.notify()
    assert order == ["good", "bad"]
    records = caplog.records
    assert len(records) == 1
    rec = records[0]
    assert rec.name == "shincad.core"
    assert repr(failing) in rec.getMessage()  # `<boom-listener-repr>`
    assert rec.exc_info is not None
    assert rec.exc_info[0] is RuntimeError
    assert str(rec.exc_info[1]) == "listener exploded"
    doc.remove_listener(failing)
    doc.notify()
    assert order == ["good", "bad", "good"]
    with pytest.raises(ValueError, match="not registered"):
        doc.remove_listener(failing)


def test_notify_listener_can_remove_itself():
    doc = Document()
    calls = []

    def first(d: Document) -> None:
        calls.append("first")

    def self_remover(d: Document) -> None:
        calls.append("second")
        d.remove_listener(self_remover)

    def third(d: Document) -> None:
        calls.append("third")

    doc.add_listener(first)
    doc.add_listener(self_remover)
    doc.add_listener(third)
    doc.notify()
    assert calls == ["first", "second", "third"]
    doc.notify()
    assert calls == ["first", "second", "third", "first", "third"]


def test_notify_order_all_listeners_called_in_sequence():
    doc = Document()
    calls = []
    doc.add_listener(lambda d: calls.append(1))
    doc.add_listener(lambda d: calls.append(2))
    doc.notify()
    assert calls == [1, 2]



def test_new_id_bumps_counters_from_orphan_ids():
    """new_id()/to_dict()/remove_part() re-scan ids so no id is ever reused.

    A feature appended directly to ``part.features`` (bypassing Document APIs,
    e.g. by undo/redo restore) must become visible to id generation.
    """
    doc = Document()
    doc.add_part("基座", id="part9")
    doc.get_part("part9").features.append(
        Feature(id="f7", type="box", name="外掛", params={"dx": 10, "dy": 10, "dz": 10})
    )
    # new_id("f") jumps past the orphan f7 -> f8.
    assert doc.new_id("f") == "f8"
    # ...and the bump is persisted through serialization.
    assert doc._counters.by_prefix["f"] == 8
    restored = Document.from_dict(doc.to_dict())
    assert restored.to_dict() == doc.to_dict()
    assert restored.new_id("f") == "f9"
    assert restored.new_id("part") == "part10"

    # remove_part re-bumps too: recreating "part9" is still possible because
    # new_id never hands out an id already seen, and counters advanced.
    doc.remove_part("part9")
    assert doc._counters.by_prefix["part"] >= 9
    assert doc.new_id("f") not in ("f7", "f8")


def test_huge_digit_suffix_id_is_opaque_not_counter():
    """Digit suffixes longer than 18 chars are user ids, not counters (C7):
    bumping must not try to create a 5000-digit int, and add_part must leave
    the document consistent both on success and on failure."""
    doc = Document()
    huge = "part" + "9" * 5000
    doc.add_part("巨大", id=huge)
    # The counter was NOT pushed to the 5000-digit suffix (18-digit cap).
    assert doc._counters.by_prefix.get("part", 0) < 10**19
    assert [p.id for p in doc.parts] == [huge]
    # Roundtrip keeps the id intact and does not explode.
    restored = Document.from_dict(doc.to_dict())
    assert restored.get_part(huge) is not None
    assert restored._counters.by_prefix.get("part", 0) < 10**19
    # Generated ids never collide with the opaque huge id.
    assert doc.new_id("part") == "part1"
    doc2 = Document()
    with pytest.raises(ValueError, match="duplicate part id"):
        doc2.add_part("重複", id="part1")
        doc2.add_part("再重複", id="part1")
    assert doc2.parts == [doc2.parts[0]] and len(doc2.parts) == 1
