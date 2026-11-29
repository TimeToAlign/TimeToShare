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


def _layer_named_by_its_role(value: dict[str, Any]) -> None:
    _set(value, (*FOUR, "layers", 0, "name"), "beat")


def _start_beat_one(value: dict[str, Any]) -> None:
    _set(value, (*O2, "meter"), {"use": "three_four", "start_beat": [3, 3]})


def _until_on_another_layer(value: dict[str, Any]) -> None:
    _set(value, (*O2, "until"), {"#oscillator_1": {"beat": 1}})


def _until_past_from(value: dict[str, Any]) -> None:
    _set(value, (*O2, "until"), {"#oscillator_1": {"measure": 4}})


def _observed_on_beginning_layers(value: dict[str, Any]) -> None:
    for number, per in enumerate(("pulse", "beat", "measure"), start=2):
        _at(value, (*MAP, "tempo_maps")).append(
            {
                "id": f"#tempo_map_{number}",
                "kind": "observed",
                "per": per,
                "times": [[0, 1], [1, 2], [1, 1]],
            }
        )


def _tempo_indication_as_text(value: dict[str, Any]) -> None:
    _at(value, (*MAP, "tempo_maps", 0, "entries")).append(
        {"at": {"#oscillator_1": {"measure": 2}}, "text": "Allegro"}
    )


def _pulse_addresses(value: dict[str, Any]) -> None:
    _set(value, (*O1, "until"), {"pulse": 9})
    _set(value, (*O2, "from"), {"#oscillator_1": {"measure": 3, "pulse": 1}})
    _set(
        value,
        (*MAP, "tempo_maps", 0, "entries", 0, "at"),
        {"#oscillator_1": {"pulse": 5}},
    )


def _pulse_of_a_hypermeter(value: dict[str, Any]) -> None:
    _set(value, (*O3, "until"), {"#oscillator_3": {"pulse": 5}})


def _first_layer_named_pulse(value: dict[str, Any]) -> None:
    _set(value, (*FOUR, "layers", 0, "name"), "pulse")


def _pickup_on_the_highest_layer(value: dict[str, Any]) -> None:
    _at(value, (*MAP, "tempo_maps", 0, "entries")).append(
        {"at": {"#oscillator_1": {"measure": 0, "beat": 2}}, "text": "Allegro"}
    )


def _pickup_across_meter_and_hypermeter(value: dict[str, Any]) -> None:
    _set(value, (*O1, "hypermeter"), "four_bars")
    _at(value, (*MAP, "tempo_maps", 0, "entries")).append(
        {"at": {"#oscillator_1": {"hyperbeat": 0, "measure": 1}}, "text": "Allegro"}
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
        _layer_named_by_its_role,
        _start_beat_one,
        _until_on_another_layer,
        _until_past_from,
        _observed_on_beginning_layers,
        _tempo_indication_as_text,
        _pulse_addresses,
        _pulse_of_a_hypermeter,
        _first_layer_named_pulse,
        _pickup_on_the_highest_layer,
        _pickup_across_meter_and_hypermeter,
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


def test_the_fixture_counts_on_pulse_once() -> None:
    found = [
        oscillator["until"]
        for metric_map in _fixture()["metric_maps"]
        for reading in metric_map["readings"]
        for oscillator in reading["oscillators"]
        if "pulse" in oscillator.get("until", {})
    ]
    assert found == [{"pulse": 7}]


def test_the_first_oscillator_of_a_varying_reading_starts_at_an_address() -> None:
    value = base()
    assert "from" in _at(value, O3)
    validate(value)


def _observed(per: str, times: list[Any]) -> dict[str, Any]:
    return {"id": "#tempo_map_2", "kind": "observed", "per": per, "times": times}


def _inner_zero_across_meter_and_hypermeter(value: dict[str, Any]) -> None:
    _set(value, (*O1, "hypermeter"), "four_bars")
    _set(value, (*O2, "from"), {"#oscillator_1": {"hyperbeat": 1, "measure": 0}})


def _hypermeter_pulse_named_under_a_meter(value: dict[str, Any]) -> None:
    _set(value, (*O1, "hypermeter"), "four_bars")
    _set(value, (*MAP, "hypermeters", "four_bars", "layers", 0, "name"), "pulse")


EDGES: list[tuple[str, Callable[[dict[str, Any]], None], str, tuple, str]] = [
    (
        "start_beat_share_on_a_use",
        lambda value: _set(
            value, (*O2, "meter"), {"use": "three_four", "start_beat": [1, 2]}
        ),
        "metric_definition",
        (*O2, "meter", "start_beat"),
        "start_beat [1, 2] of oscillator 'oscillator_2' lies before beat 1: a start "
        "beat counts from 1",
    ),
    (
        "start_beat_zero_on_a_definition",
        lambda value: _set(value, (*FOUR, "start_beat"), 0),
        "schema",
        (*FOUR, "start_beat"),
        "0 is less than the minimum of 1",
    ),
    (
        "name_of_another_layers_role",
        lambda value: _set(value, (*FOUR, "layers", 1, "name"), "beat"),
        "metric_definition",
        (*FOUR, "layers", 1, "name"),
        "'beat' names layer 0 and layer 1 of the meter 'four_four': an address names "
        "a layer by its role or name, so no two layers share one",
    ),
    (
        "position_on_a_varying_readings_first",
        lambda value: _set(value, (*O3, "from"), [4, 1]),
        "metric_reading",
        (*O3, "from"),
        "oscillator 'oscillator_3' of the reading 'reading_2' starts at a position on "
        "the axis: only the first oscillator of a reading that varies none starts at "
        "one, every other starts at an address",
    ),
    (
        "observed_on_a_layer_of_no_beginning_oscillator",
        lambda value: _at(value, (*MAP, "tempo_maps")).append(
            _observed("hyperbeat", [[0, 1]])
        ),
        "tempo_map",
        (*MAP, "tempo_maps", 1, "per"),
        "'hyperbeat' is no layer of an oscillator beginning a reading of the metric "
        "map 'metric_map_1': per names 'pulse', a role or a layer name of one",
    ),
    (
        "inner_zero_across_meter_and_hypermeter",
        _inner_zero_across_meter_and_hypermeter,
        "metric_address",
        (*O2, "from", "oscillator_1", "measure"),
        "measure 0 of oscillator 'oscillator_1' counts inside hyperbeat 1: every "
        "count below an address's highest layer is 1 or more, only the highest may "
        "be 0",
    ),
    (
        "hypermeter_pulse_named_under_a_meter",
        _hypermeter_pulse_named_under_a_meter,
        "metric_definition",
        (*O1, "hypermeter"),
        "'pulse' names layer 0 of the meter 'four_four' and layer 0 of the "
        "hypermeter 'four_bars' of oscillator 'oscillator_1': an address names a "
        "layer by its key, so no two layers of an oscillator share one",
    ),
    (
        "inner_zero_in_counts_alone",
        lambda value: _set(value, (*O1, "until"), {"measure": 3, "beat": 0}),
        "metric_address",
        (*O1, "until", "beat"),
        "beat 0 of oscillator 'oscillator_1' counts inside measure 3: every count "
        "below an address's highest layer is 1 or more, only the highest may be 0",
    ),
    (
        "observed_time_repeated",
        lambda value: _at(value, (*MAP, "tempo_maps")).append(
            _observed("pulse", [[1, 1], [1, 1]])
        ),
        "tempo_map",
        (*MAP, "tempo_maps", 1, "times", 1),
        "times[1] [1, 1] of 'tempo_map_2' does not exceed the one before it",
    ),
    (
        "modelled_entry_as_text",
        lambda value: _at(value, (*MAP, "tempo_maps")).append(
            {
                "id": "#tempo_map_2",
                "kind": "modelled",
                "entries": [{"at": [0, 1], "text": "rit."}],
            }
        ),
        "schema",
        (*MAP, "tempo_maps", 1, "entries", 0),
        "'bpm' is a required property",
    ),
    (
        "bpm_without_per",
        lambda value: _at(value, (*MAP, "tempo_maps", 0, "entries")).append(
            {"at": {"#oscillator_1": {"measure": 2}}, "bpm": 96}
        ),
        "schema",
        (*MAP, "tempo_maps", 0, "entries", 1),
        "'per' is a dependency of 'bpm'",
    ),
]


@pytest.mark.parametrize(
    ("change", "code", "path", "message"),
    [edge[1:] for edge in EDGES],
    ids=[edge[0] for edge in EDGES],
)
def test_the_edges_of_the_rules_are_refused(
    change: Callable[[dict[str, Any]], None], code: str, path: tuple, message: str
) -> None:
    value = base()
    validate(value)
    change(value)
    with pytest.raises(SchemaValidationError) as caught:
        validate(value)
    assert (caught.value.code, caught.value.path, caught.value.message) == (
        code,
        path,
        message,
    )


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
    _set(value, (*O1, "from"), [2, 4])
    value["metric_maps"].append(
        {
            "id": "#metric_map_2",
            "timeline": "#take",
            "meters": {"beats": {"layers": [{"pulse": "unknown", "role": "beat"}]}},
            "readings": [
                {
                    "id": "#reading_3",
                    "oscillators": [{"id": "#oscillator_4", "meter": "beats"}],
                }
            ],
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
    assert _at(ordered, (*O1, "from")) == [1, 2]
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
