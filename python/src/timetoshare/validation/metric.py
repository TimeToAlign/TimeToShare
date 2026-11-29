"""Metric rules: the references of the metric maps beyond the schema.

The schema checks the shape of every metric map; the rules here read what it
cannot. Metric map by metric map, in document order:

* its ``timeline`` names a timeline of the manifest, at any depth, which no
  earlier metric map names (``metric_map_timeline``);
* its definitions, the meters before the hypermeters, each kind by name in
  code-point order: the first layer states ``pulse`` and no ``grouping``,
  every later one ``grouping`` and no ``pulse``; a layer's roles are
  ``beat`` and ``measure`` in a meter, ``hyperbeat`` and ``hypermeasure`` in
  a hypermeter; every ``phase_shift`` and the definition's ``cycle_shift``
  are a Fraction under a pulse that is a note value and an integer count of
  pulses under a pulse of ``unknown`` note value (``metric_definition``);
* its readings, in order: ``varies`` names a reading of the same metric map,
  and no reading varies itself, reading by reading; then oscillator by
  oscillator, each states a meter, a hypermeter or both, each use names a
  definition of its kind, a ``cycle_shift`` it states takes the form its
  definition's pulse selects (``metric_definition``), ``overrides`` stands
  only in a reading that varies another and, where it is a name, names a
  definition of its kind, and the first oscillator of a reading that varies
  none starts at no address (``metric_reading``); each address of ``from``
  and ``until`` names an oscillator of the reading or of a reading it
  varies, reading by reading, earlier in that order (the oscillators of a
  varied reading come first), or for ``until`` the oscillator itself, and
  counts only on roles and layer names that oscillator's definitions have,
  as do the counts an ``until`` states alone on the oscillator itself
  (``metric_address``);
* its tempo maps, in order: the address of each entry's ``at`` names an
  oscillator of the metric map and counts on its roles and layer names
  (``metric_address``).

The manifest is read with bare IDs; a definition, reading or oscillator
whose reference names nothing is passed over by the rules reading through
it, which have reported it first.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from ..serialization import spell
from .diagnostics import (
    InstancePath,
    SchemaValidationError,
    entries_of,
    timelines_by_id,
)

_KINDS = (
    ("meters", "meter", ("beat", "measure")),
    ("hypermeters", "hypermeter", ("hyperbeat", "hypermeasure")),
)
"""The member of each kind of definition, its word and the roles its layers take."""

_WORDS = {"meter": "meters", "hypermeter": "hypermeters"}
"""The member holding the definitions that ``meter`` or ``hypermeter`` uses."""


def _definitions(metric_map: Mapping[str, Any], member: str) -> Mapping[str, Any]:
    definitions = metric_map.get(member)
    return definitions if isinstance(definitions, Mapping) else {}


def _pulse(definition: Mapping[str, Any]) -> Any:
    """The ``pulse`` of a definition's first layer, or ``None``."""
    layers = definition.get("layers", [])
    return layers[0].get("pulse") if layers else None


def _roles(layer: Mapping[str, Any]) -> list[str]:
    role = layer.get("role")
    if role is None:
        return []
    return role if isinstance(role, list) else [role]


def _shift_problem(
    value: Any, path: InstancePath, of: str, pulse: Any, definition: str
) -> Iterator[SchemaValidationError]:
    """Yield the problem of a shift whose form its definition's pulse refuses.

    The shift is ``of`` the definition itself or of an oscillator using it.
    """
    key = path[-1]
    whose = "its pulse" if of == definition else f"the pulse of {definition}"
    if pulse == "unknown" and isinstance(value, list):
        yield SchemaValidationError(
            "metric_definition",
            path,
            f"{key} {spell(value)} of {of} is a note value, but {whose} is "
            "unknown: write a count of pulses",
        )
    elif pulse is not None and pulse != "unknown" and isinstance(value, int):
        yield SchemaValidationError(
            "metric_definition",
            path,
            f"{key} {spell(value)} of {of} is a count of pulses, but {whose} is "
            "a note value: write a Fraction in whole notes",
        )


def _definition_problems(
    definition: Mapping[str, Any],
    path: InstancePath,
    word: str,
    name: str,
    roles: tuple[str, str],
) -> Iterator[SchemaValidationError]:
    named = f"the {word} '{name}'"
    layers = definition["layers"]
    pulse = _pulse(definition)
    for index, layer in enumerate(layers):
        at = (*path, "layers", index)
        if index == 0:
            if "pulse" not in layer:
                yield SchemaValidationError(
                    "metric_definition",
                    at,
                    f"the first layer of {named} has no pulse: the layers begin "
                    "with the pulse",
                )
            if "grouping" in layer:
                yield SchemaValidationError(
                    "metric_definition",
                    (*at, "grouping"),
                    f"the first layer of {named} is the pulse and has no grouping",
                )
        else:
            if "pulse" in layer:
                yield SchemaValidationError(
                    "metric_definition",
                    (*at, "pulse"),
                    f"layer {index} of {named} has a pulse: only the first layer "
                    "is the pulse",
                )
            if "grouping" not in layer:
                yield SchemaValidationError(
                    "metric_definition",
                    at,
                    f"layer {index} of {named} has no grouping: every layer but the "
                    "first groups units of the layer below",
                )
        listed = isinstance(layer.get("role"), list)
        for number, role in enumerate(_roles(layer)):
            if role not in roles:
                yield SchemaValidationError(
                    "metric_definition",
                    (*at, "role", number) if listed else (*at, "role"),
                    f"'{role}' is no role of a {word}: the layers of a {word} take "
                    f"'{roles[0]}' and '{roles[1]}'",
                )
        if "phase_shift" in layer:
            yield from _shift_problem(
                layer["phase_shift"], (*at, "phase_shift"), named, pulse, named
            )
    if "cycle_shift" in definition:
        yield from _shift_problem(
            definition["cycle_shift"], (*path, "cycle_shift"), named, pulse, named
        )


def _chain(
    reading: Mapping[str, Any], readings: Mapping[str, Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """The reading and those it varies, reading by reading, the earliest varied first.

    The walk stops at a reading it has met, or where ``varies`` names none.
    """
    chain = [reading]
    seen = {reading["id"]}
    varied = readings.get(reading.get("varies", ""))
    while varied is not None and varied["id"] not in seen:
        chain.append(varied)
        seen.add(varied["id"])
        varied = readings.get(varied.get("varies", ""))
    return chain[::-1]


def _varies_problems(
    reading: Mapping[str, Any],
    path: InstancePath,
    readings: Mapping[str, Mapping[str, Any]],
    metric_map: str,
) -> Iterator[SchemaValidationError]:
    if "varies" not in reading:
        return
    varies = reading["varies"]
    if varies not in readings:
        yield SchemaValidationError(
            "metric_reading",
            (*path, "varies"),
            f"'{varies}' names no reading of the metric map '{metric_map}'",
        )
        return
    through: list[str] = []
    varied: Mapping[str, Any] | None = readings[varies]
    while varied is not None and varied["id"] != reading["id"]:
        if varied["id"] in through:
            return
        through.append(varied["id"])
        varied = readings.get(varied.get("varies", ""))
    if varied is None:
        return
    quoted = ", ".join(f"'{other}'" for other in through)
    detail = f" through {quoted}" if through else ""
    yield SchemaValidationError(
        "metric_reading",
        (*path, "varies"),
        f"'{reading['id']}' varies itself{detail}: no reading varies itself, "
        "reading by reading",
    )


def _layer_keys(
    oscillator: Mapping[str, Any], metric_map: Mapping[str, Any]
) -> set[str]:
    """The roles and layer names of the definitions an oscillator uses."""
    found: set[str] = set()
    for key, member in _WORDS.items():
        use = oscillator.get(key)
        name = use if isinstance(use, str) else use.get("use") if use else None
        definition = _definitions(metric_map, member).get(name) if name else None
        if not isinstance(definition, Mapping):
            continue
        for layer in definition["layers"]:
            found.update(_roles(layer))
            if "name" in layer:
                found.add(layer["name"])
    return found


def _counts_problems(
    counts: Mapping[str, Any],
    path: InstancePath,
    oscillator: Mapping[str, Any],
    metric_map: Mapping[str, Any],
) -> Iterator[SchemaValidationError]:
    keys = _layer_keys(oscillator, metric_map)
    for key in sorted(counts):
        if key not in keys:
            yield SchemaValidationError(
                "metric_address",
                (*path, key),
                f"'{key}' is no role or layer name of oscillator '{oscillator['id']}'",
            )


def _reading_problems(
    reading: Mapping[str, Any],
    path: InstancePath,
    readings: Mapping[str, Mapping[str, Any]],
    metric_map: Mapping[str, Any],
) -> Iterator[SchemaValidationError]:
    map_id = metric_map["id"]
    reading_id = reading["id"]
    yield from _varies_problems(reading, path, readings, map_id)
    order: list[Mapping[str, Any]] = [
        oscillator
        for member in _chain(reading, readings)
        for oscillator in entries_of(member, "oscillators")
    ]
    place: dict[str, int] = {}
    for index, oscillator in enumerate(order):
        place.setdefault(oscillator["id"], index)
    own_start = len(order) - len(reading["oscillators"])

    def address_problems(
        address: Mapping[str, Any],
        at: InstancePath,
        oscillator: Mapping[str, Any],
        here: int,
        itself: bool,
    ) -> Iterator[SchemaValidationError]:
        ((key, counts),) = address.items()
        target = place.get(key)
        if target is None:
            yield SchemaValidationError(
                "metric_address",
                (*at, key),
                f"'{key}' names no oscillator of the reading '{reading_id}' or of a "
                "reading it varies",
            )
            return
        if target > here or (target == here and not itself):
            word = (
                "an earlier oscillator or the oscillator itself"
                if itself
                else ("an earlier oscillator")
            )
            subject = (
                f"oscillator '{oscillator['id']}' starts at an address on itself"
                if target == here
                else f"'{key}' comes after oscillator '{oscillator['id']}' in the "
                f"reading '{reading_id}'"
            )
            yield SchemaValidationError(
                "metric_address", (*at, key), f"{subject}: an address names {word}"
            )
            return
        yield from _counts_problems(counts, (*at, key), order[target], metric_map)

    for index, oscillator in enumerate(reading["oscillators"]):
        at = (*path, "oscillators", index)
        oscillator_id = oscillator["id"]
        if "meter" not in oscillator and "hypermeter" not in oscillator:
            yield SchemaValidationError(
                "metric_reading",
                at,
                f"oscillator '{oscillator_id}' states no meter and no hypermeter: "
                "an oscillator states at least one",
            )
        for key, member in _WORDS.items():
            if key not in oscillator:
                continue
            use = oscillator[key]
            definitions = _definitions(metric_map, member)
            name = use if isinstance(use, str) else use["use"]
            if name not in definitions:
                yield SchemaValidationError(
                    "metric_reading",
                    (*at, key) if isinstance(use, str) else (*at, key, "use"),
                    f"'{name}' names no {key} of the metric map '{map_id}'",
                )
            if isinstance(use, str):
                continue
            if "cycle_shift" in use and name in definitions:
                yield from _shift_problem(
                    use["cycle_shift"],
                    (*at, key, "cycle_shift"),
                    f"oscillator '{oscillator_id}'",
                    _pulse(definitions[name]),
                    f"the {key} '{name}'",
                )
            if "overrides" not in use:
                continue
            overrides = use["overrides"]
            if "varies" not in reading:
                yield SchemaValidationError(
                    "metric_reading",
                    (*at, key, "overrides"),
                    f"oscillator '{oscillator_id}' overrides, but the reading "
                    f"'{reading_id}' varies no reading",
                )
            elif isinstance(overrides, str) and overrides not in definitions:
                yield SchemaValidationError(
                    "metric_reading",
                    (*at, key, "overrides"),
                    f"'{overrides}' names no {key} of the metric map '{map_id}'",
                )
        start = oscillator.get("from")
        if isinstance(start, Mapping):
            if index == 0 and "varies" not in reading:
                yield SchemaValidationError(
                    "metric_reading",
                    (*at, "from"),
                    f"oscillator '{oscillator_id}' begins the reading '{reading_id}' "
                    "and starts at an address: the first oscillator of a reading that "
                    "varies none starts where the timeline starts or at a position on "
                    "its axis",
                )
            else:
                yield from address_problems(
                    start, (*at, "from"), oscillator, own_start + index, False
                )
        end = oscillator.get("until")
        if isinstance(end, Mapping):
            if all(isinstance(value, Mapping) for value in end.values()):
                yield from address_problems(
                    end, (*at, "until"), oscillator, own_start + index, True
                )
            else:
                yield from _counts_problems(end, (*at, "until"), oscillator, metric_map)


def _metric_map_problems(
    metric_map: Mapping[str, Any],
    path: InstancePath,
    timelines: Mapping[str, Any],
    taken: dict[str, str],
) -> Iterator[SchemaValidationError]:
    map_id = metric_map["id"]
    timeline = metric_map["timeline"]
    if timeline not in timelines:
        yield SchemaValidationError(
            "metric_map_timeline",
            (*path, "timeline"),
            f"'{timeline}' names no timeline of this manifest",
        )
    elif timeline in taken:
        yield SchemaValidationError(
            "metric_map_timeline",
            (*path, "timeline"),
            f"'{timeline}' has the metric map '{taken[timeline]}' already: a timeline "
            "has at most one metric map",
        )
    else:
        taken[timeline] = map_id
    for member, word, roles in _KINDS:
        definitions = _definitions(metric_map, member)
        for name in sorted(definitions):
            yield from _definition_problems(
                definitions[name], (*path, member, name), word, name, roles
            )
    readings: dict[str, Mapping[str, Any]] = {}
    for reading in entries_of(metric_map, "readings"):
        readings.setdefault(reading["id"], reading)
    for index, reading in enumerate(entries_of(metric_map, "readings")):
        yield from _reading_problems(
            reading, (*path, "readings", index), readings, metric_map
        )
    oscillators: dict[str, Mapping[str, Any]] = {}
    for reading in entries_of(metric_map, "readings"):
        for oscillator in reading["oscillators"]:
            oscillators.setdefault(oscillator["id"], oscillator)
    for index, tempo_map in enumerate(entries_of(metric_map, "tempo_maps")):
        for number, entry in enumerate(entries_of(tempo_map, "entries")):
            at = entry["at"]
            if not isinstance(at, Mapping):
                continue
            ((key, counts),) = at.items()
            here = (*path, "tempo_maps", index, "entries", number, "at", key)
            if key not in oscillators:
                yield SchemaValidationError(
                    "metric_address",
                    here,
                    f"'{key}' names no oscillator of the metric map '{map_id}'",
                )
            else:
                yield from _counts_problems(counts, here, oscillators[key], metric_map)


def metric_map_problems(manifest: Mapping[str, Any]) -> Iterator[SchemaValidationError]:
    """Yield the problems of the metric maps in the order of the module's rules."""
    timelines = timelines_by_id(manifest)
    taken: dict[str, str] = {}
    for index, metric_map in enumerate(entries_of(manifest, "metric_maps")):
        yield from _metric_map_problems(
            metric_map, ("metric_maps", index), timelines, taken
        )
