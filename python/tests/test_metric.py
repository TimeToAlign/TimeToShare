"""Metric maps beyond the shared cases (see "Metric maps" in tests/README.md)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from timetoshare import (
    SchemaValidationError,
    canonical_order,
    complete,
    dumps,
    fixture_paths,
    loads,
    minimal,
    validate,
    with_bare_ids,
    with_file_ids,
)

BASE = """
timetoshare: "0.2.0"
timelines:
  - {id: "#score", name: Score, unit: quarters, length: [48, 1]}
  - {id: "#take", name: Take, unit: seconds, length: 20.0}
metric_maps:
  - id: "#metric_map_1"
    timeline: "#score"
    meters:
      four_four:
        layers: [{pulse: [1, 4], role: beat}, {grouping: 4, role: measure}]
      three_four:
        layers: [{pulse: [1, 4], role: beat}, {grouping: 3, role: measure}]
    hypermeters:
      four_bars:
        layers: [{pulse: [1, 1], role: hyperbeat}, {grouping: 4, role: hypermeasure}]
    readings:
      - id: "#reading_1"
        oscillators:
          - {id: "#oscillator_1", meter: four_four, until: {measure: 3}}
          - id: "#oscillator_2"
            meter: three_four
            from: {"#oscillator_1": {measure: 3}}
      - id: "#reading_2"
        varies: "#reading_1"
        oscillators:
          - id: "#oscillator_3"
            hypermeter: {use: four_bars, overrides: true}
            from: {"#oscillator_1": {measure: 1}}
    tempo_maps:
      - id: "#tempo_map_1"
        kind: tempo_indication
        entries:
          - {at: {"#oscillator_1": {measure: 1}}, bpm: 120, per: [1, 4]}
"""
"""The base manifest of the shared rejection cases ``metric_*``."""

MAP = ("metric_maps", 0)
FOUR = (*MAP, "meters", "four_four")
O1 = (*MAP, "readings", 0, "oscillators", 0)
O2 = (*MAP, "readings", 0, "oscillators", 1)
O3 = (*MAP, "readings", 1, "oscillators", 0)


def base() -> dict[str, Any]:
    return loads(BASE)


def _at(value: Any, path: tuple[str | int, ...]) -> Any:
    for step in path:
        value = value[step]
    return value


def _set(value: dict[str, Any], path: tuple[str | int, ...], member: Any) -> None:
    _at(value, path[:-1])[path[-1]] = member


def _fixture() -> dict[str, Any]:
    (path,) = [
        path for path in fixture_paths() if path.name == "bundle_metric_maps.yaml"
    ]
    return loads(path.read_text(encoding="utf-8"))


def _twin() -> dict[str, Any]:
    (path,) = [
        path
        for path in fixture_paths()
        if path.name == "bundle_metric_maps.minimal.yaml"
    ]
    return loads(path.read_text(encoding="utf-8"))


def _layers(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        layer
        for metric_map in manifest["metric_maps"]
        for member in ("meters", "hypermeters")
        for definition in metric_map.get(member, {}).values()
        for layer in definition["layers"]
    ]


# -- what the rules admit ---------------------------------------------------------


def _without_from(value: dict[str, Any]) -> None:
    del _at(value, O2)["from"]


def _until_itself(value: dict[str, Any]) -> None:
    _set(value, (*O2, "until"), {"#oscillator_2": {"measure": 2}})


def _override_by_name(value: dict[str, Any]) -> None:
    _set(value, (*O3, "hypermeter", "overrides"), "four_bars")


def _count_past_until(value: dict[str, Any]) -> None:
    _set(value, (*O3, "from"), {"#oscillator_1": {"measure": 40}})


def _unknown_pulse_counts(value: dict[str, Any]) -> None:
    _set(value, (*FOUR, "layers", 0, "pulse"), "unknown")
    _set(value, (*FOUR, "cycle_shift"), 1)
    _set(value, (*FOUR, "layers", 1, "phase_shift"), -2)


def _start_beat_share(value: dict[str, Any]) -> None:
    _set(value, (*O2, "meter"), {"use": "three_four", "start_beat": [5, 3]})


def _one_layer_two_roles(value: dict[str, Any]) -> None:
    _set(
        value,
        (*MAP, "meters", "fast_three_eight"),
        {"layers": [{"pulse": [1, 8]}, {"grouping": 3, "role": ["beat", "measure"]}]},
    )


def _fractional_grouping(value: dict[str, Any]) -> None:
    _set(
        value,
        (*MAP, "meters", "dotted"),
        {
            "layers": [
                {"pulse": [1, 8]},
                {"grouping": 2, "name": "quarter"},
                {"grouping": [[3, 2]], "role": "beat", "name": "dotted quarter"},
                {"grouping": 2, "role": "measure"},
            ]
        },
    )


@pytest.mark.parametrize(
    "change",
    [
        _without_from,
        _until_itself,
        _override_by_name,
        _count_past_until,
        _unknown_pulse_counts,
        _start_beat_share,
        _one_layer_two_roles,
        _fractional_grouping,
    ],
    ids=lambda change: change.__name__.strip("_"),
)
def test_the_rules_admit_the_forms_of_the_format(
    change: Callable[[dict[str, Any]], None],
) -> None:
    value = base()
    validate(value)
    change(value)
    validate(value)


def test_the_fixture_validates() -> None:
    validate(_fixture())
    validate(_twin())


def test_the_first_oscillator_of_a_varying_reading_starts_at_an_address() -> None:
    value = base()
    assert "from" in _at(value, O3)
    validate(value)


def test_the_timeline_is_read_before_the_definitions() -> None:
    value = base()
    _set(value, (*MAP, "timeline"), "#recording")
    _set(value, (*FOUR, "layers", 0), {"role": "beat"})
    with pytest.raises(SchemaValidationError) as caught:
        validate(value)
    assert (caught.value.code, caught.value.path) == (
        "metric_map_timeline",
        (*MAP, "timeline"),
    )


# -- the default --------------------------------------------------------------------


def test_a_layer_weighs_one_unless_it_states_another_weight() -> None:
    fixture, twin = _fixture(), _twin()
    assert len(_layers(fixture)) == 76
    assert [layer["weight"] for layer in _layers(fixture)].count(1) == 75
    weighted = [layer for layer in _layers(twin) if "weight" in layer]
    assert weighted == [
        {"grouping": 2, "name": "backbeat", "phase_shift": [1, 4], "weight": 2}
    ]
    assert dumps(complete(twin)) == dumps(fixture)
    assert dumps(minimal(fixture)) == dumps(twin)


# -- IDs in a file --------------------------------------------------------------------


def test_an_address_key_is_an_id_and_counts_stated_alone_are_not() -> None:
    fixture = _fixture()
    bare = with_bare_ids(fixture)
    maps = {metric_map["timeline"]: metric_map for metric_map in bare["metric_maps"]}
    beethoven, examples = maps["clt_0g4k1m9p2qz7c"], maps["clt_3g7h1j5k9lz0x"]
    assert beethoven["id"] == "metric_map_0e1r5t8y2ui4o"
    assert beethoven["timeline"] == "clt_0g4k1m9p2qz7c"
    edition, jo, _ = beethoven["readings"]
    assert jo["varies"] == "reading_1p7j3e9y5wb0d"
    assert edition["oscillators"][1]["from"] == {
        "oscillator_0k3f9a2m7xq1b": {"measure": 177}
    }
    assert beethoven["tempo_maps"][0]["entries"][0]["at"] == {
        "oscillator_0k3f9a2m7xq1b": {"measure": 1}
    }
    change = examples["readings"][0]
    assert change["oscillators"][0]["until"] == {"measure": 3}
    assert with_file_ids(bare) == fixture


# -- order and spelling ---------------------------------------------------------------


def test_metric_maps_are_sorted_by_id_and_keep_their_inner_order() -> None:
    value = base()
    value["metric_maps"].insert(
        0, {"id": "#metric_map_2", "timeline": "#take", "readings": []}
    )
    readings = _at(value, (*MAP[:1], 1, "readings"))
    readings.reverse()
    readings[1]["oscillators"].reverse()
    ordered = canonical_order(value)
    assert [entry["id"] for entry in ordered["metric_maps"]] == [
        "#metric_map_1",
        "#metric_map_2",
    ]
    kept = ordered["metric_maps"][0]["readings"]
    assert [reading["id"] for reading in kept] == ["#reading_2", "#reading_1"]
    assert [oscillator["id"] for oscillator in kept[1]["oscillators"]] == [
        "#oscillator_2",
        "#oscillator_1",
    ]


def test_positions_on_the_axis_are_respelled_and_addresses_kept() -> None:
    value = base()
    _set(value, (*O3, "from"), [2, 4])
    value["metric_maps"].append(
        {
            "id": "#metric_map_2",
            "timeline": "#take",
            "tempo_maps": [
                {
                    "id": "#tempo_map_2",
                    "kind": "observed",
                    "per": "pulse",
                    "times": [1, 2],
                },
                {
                    "id": "#tempo_map_3",
                    "kind": "steady",
                    "entries": [{"at": 3, "bpm": 160, "per": [1, 4]}],
                },
            ],
        }
    )
    validate(value)
    ordered = canonical_order(value)
    assert _at(ordered, (*O3, "from")) == [1, 2]
    assert _at(ordered, (*O2, "from")) == {"#oscillator_1": {"measure": 3}}
    observed, steady = ordered["metric_maps"][1]["tempo_maps"]
    assert observed["times"] == [1.0, 2.0]
    assert [type(time) for time in observed["times"]] == [float, float]
    assert steady["entries"][0]["at"] == 3.0
    assert type(steady["entries"][0]["at"]) is float
    tempo = _at(ordered, (*MAP, "tempo_maps", 0, "entries", 0))
    assert tempo["at"] == {"#oscillator_1": {"measure": 1}}
    assert copy.deepcopy(ordered) == canonical_order(ordered)


# -- provenance -----------------------------------------------------------------------


def test_the_provenance_of_an_oscillator_is_read_as_an_elements() -> None:
    value = base()
    _set(value, (*O1, "provenance"), [{"method": "imported", "basis": ["ex:source"]}])
    with pytest.raises(SchemaValidationError) as caught:
        validate(value)
    assert (caught.value.code, caught.value.path, caught.value.message) == (
        "iri",
        (*O1, "provenance", 0, "basis", 0),
        "'ex:source': the prefix 'ex' is not declared in @context",
    )
