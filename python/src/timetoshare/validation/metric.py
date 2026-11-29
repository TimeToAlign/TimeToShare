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
  pulses under a pulse of ``unknown`` note value; no role or name, the roles
  of a list counted one by one, stands on two layers, since an address names
  a layer by it, and no layer but the first is named ``pulse``, the key of
  the first; the definition's ``start_beat`` is at least 1 (the schema
  refuses an integer below 1, the rule a Fraction) (``metric_definition``);
* its readings, in order: ``varies`` names a reading of the same metric map,
  and no reading varies itself, reading by reading; then oscillator by
  oscillator, each states a meter, a hypermeter or both, each use names a
  definition of its kind, a ``cycle_shift`` it states takes the form its
  definition's pulse selects and a ``start_beat`` it states is at least 1,
  and no key answers to a layer of its meter and to one of its hypermeter
  (``metric_definition``), ``overrides`` stands
  only in a reading that varies another and, where it is a name, names a
  definition of its kind, the first oscillator of a reading that varies
  none starts at no address and no other oscillator starts at a position on
  the axis (``metric_reading``); each address of ``from``
  and ``until`` names an oscillator of the reading or of a reading it
  varies, reading by reading, earlier in that order (the oscillators of a
  varied reading come first), or for ``until`` the oscillator itself, and
  counts only on the keys of that oscillator's layers, as do the counts an
  ``until`` states alone on the oscillator itself, each count but the one on
  the address's highest layer being 1 or more; where
  ``from`` and ``until`` are both addresses on one oscillator, each with one
  count and the same key, ``until`` counts more than ``from``
  (``metric_address``); every other pair of addresses is left to the
  library, which resolves them;
* its tempo maps, in order: the address of each entry's ``at`` names an
  oscillator of the metric map and counts on the keys of its layers, as
  above (``metric_address``); the ``per`` of an observed tempo map is ``pulse``,
  a role or a layer name of the definitions of an oscillator that begins a
  reading (the first oscillator of a reading that varies none), and its
  ``times`` increase strictly (``tempo_map``).

The keys of an oscillator's layers are their roles, their names and
``pulse``, the key of the oscillator's lowest layer: the first layer of its
meter, or of its hypermeter where it uses no meter. The layers stand
bottom-up, its meter's below its hypermeter's, and an address's highest
layer is the highest its keys name.

The manifest is read with bare IDs; a definition, reading or oscillator
whose reference names nothing is passed over by the rules reading through
it, which have reported it first.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from ..manifest import exact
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


def _start_beat_problem(
    value: Any, path: InstancePath, of: str
) -> Iterator[SchemaValidationError]:
    """Yield the problem of a ``start_beat`` before beat 1, the start beat ``of``."""
    if exact(value) < 1:
        yield SchemaValidationError(
            "metric_definition",
            path,
            f"start_beat {spell(value)} of {of} lies before beat 1: a start beat "
            "counts from 1",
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
    keyed: dict[str, int] = {}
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
            if layer.get("name") == "pulse":
                yield SchemaValidationError(
                    "metric_definition",
                    (*at, "name"),
                    f"layer {index} of {named} is named 'pulse': an address names the "
                    "first layer by 'pulse'",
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
        keys = [
            (role, (*at, "role", number) if listed else (*at, "role"))
            for number, role in enumerate(_roles(layer))
        ]
        if "name" in layer:
            keys.append((layer["name"], (*at, "name")))
        for key, where in keys:
            first = keyed.setdefault(key, index)
            if first != index:
                yield SchemaValidationError(
                    "metric_definition",
                    where,
                    f"'{key}' names layer {first} and layer {index} of {named}: an "
                    "address names a layer by its role or name, so no two layers "
                    "share one",
                )
    if "cycle_shift" in definition:
        yield from _shift_problem(
            definition["cycle_shift"], (*path, "cycle_shift"), named, pulse, named
        )
    if "start_beat" in definition:
        yield from _start_beat_problem(
            definition["start_beat"], (*path, "start_beat"), named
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


def _stack(
    oscillator: Mapping[str, Any], metric_map: Mapping[str, Any]
) -> list[tuple[str, str, int, Mapping[str, Any]]]:
    """The layers of the definitions an oscillator uses, bottom-up.

    Its meter's layers come first, its hypermeter's above them; each stands
    with the word of its definition's kind, the definition's name and its
    index in the definition.
    """
    stack: list[tuple[str, str, int, Mapping[str, Any]]] = []
    for key, member in _WORDS.items():
        use = oscillator.get(key)
        name = use if isinstance(use, str) else use.get("use") if use else None
        definition = _definitions(metric_map, member).get(name) if name else None
        if not isinstance(definition, Mapping):
            continue
        for index, layer in enumerate(definition["layers"]):
            stack.append((key, name, index, layer))
    return stack


def _keys(layer: Mapping[str, Any], lowest: bool) -> list[str]:
    """The keys a layer answers to: its roles, its name, ``pulse`` if ``lowest``."""
    keys = list(_roles(layer))
    if "name" in layer:
        keys.append(layer["name"])
    if lowest:
        keys.append("pulse")
    return keys


def _places(
    oscillator: Mapping[str, Any], metric_map: Mapping[str, Any]
) -> dict[str, int]:
    """Each key of an oscillator's layers, with the place of the first answering to it.

    Places count the oscillator's layers bottom-up from 0.
    """
    places: dict[str, int] = {}
    for place, (_, _, _, layer) in enumerate(_stack(oscillator, metric_map)):
        for key in _keys(layer, place == 0):
            places.setdefault(key, place)
    return places


def _shared_key_problems(
    oscillator: Mapping[str, Any], path: InstancePath, metric_map: Mapping[str, Any]
) -> Iterator[SchemaValidationError]:
    """Yield the problem of each key a meter layer and a hypermeter layer answer to.

    ``path`` is the oscillator's hypermeter. A key two layers of one
    definition answer to is that definition's problem.
    """
    owners: dict[str, tuple[str, str, int]] = {}
    reported: set[str] = set()
    for place, (word, name, index, layer) in enumerate(_stack(oscillator, metric_map)):
        for key in _keys(layer, place == 0):
            first = owners.setdefault(key, (word, name, index))
            if first[0] == word or key in reported:
                continue
            reported.add(key)
            yield SchemaValidationError(
                "metric_definition",
                path,
                f"'{key}' names layer {first[2]} of the {first[0]} '{first[1]}' and "
                f"layer {index} of the {word} '{name}' of oscillator "
                f"'{oscillator['id']}': an address names a layer by its key, so no "
                "two layers of an oscillator share one",
            )


def _counts_problems(
    counts: Mapping[str, Any],
    path: InstancePath,
    oscillator: Mapping[str, Any],
    metric_map: Mapping[str, Any],
) -> Iterator[SchemaValidationError]:
    places = _places(oscillator, metric_map)
    unknown = [key for key in sorted(counts) if key not in places]
    for key in unknown:
        yield SchemaValidationError(
            "metric_address",
            (*path, key),
            f"'{key}' is no role or layer name of oscillator '{oscillator['id']}'",
        )
    if unknown:
        return
    highest = max(places[key] for key in counts)
    top, *_ = [key for key in sorted(counts) if places[key] == highest]
    for key in sorted(counts):
        if places[key] < highest and counts[key] < 1:
            yield SchemaValidationError(
                "metric_address",
                (*path, key),
                f"{key} {spell(counts[key])} of oscillator '{oscillator['id']}' counts "
                f"inside {top} {spell(counts[top])}: every count below an address's "
                "highest layer is 1 or more, only the highest may be 0",
            )


def _span_problem(
    start: Mapping[str, Any],
    end: Mapping[str, Any],
    path: InstancePath,
    oscillator: str,
) -> Iterator[SchemaValidationError]:
    """Yield the problem of an ``until`` counting no further than its ``from``.

    Only two addresses on one oscillator, each with one count of the same
    key, are compared; the library resolves every other pair.
    """
    ((key, counts),) = start.items()
    ((until_key, until_counts),) = end.items()
    if key != until_key or len(counts) != 1 or counts.keys() != until_counts.keys():
        return
    ((layer, first),) = counts.items()
    last = until_counts[layer]
    if last <= first:
        yield SchemaValidationError(
            "metric_address",
            (*path, key, layer),
            f"oscillator '{oscillator}' stops at {layer} {last} of '{key}', not after "
            f"its start at {layer} {first}: an oscillator stops after it starts",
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
            if "start_beat" in use:
                yield from _start_beat_problem(
                    use["start_beat"],
                    (*at, key, "start_beat"),
                    f"oscillator '{oscillator_id}'",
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
        if "meter" in oscillator and "hypermeter" in oscillator:
            use = oscillator["hypermeter"]
            yield from _shared_key_problems(
                oscillator,
                (
                    (*at, "hypermeter")
                    if isinstance(use, str)
                    else (*at, "hypermeter", "use")
                ),
                metric_map,
            )
        begins = index == 0 and "varies" not in reading
        start = oscillator.get("from")
        start_problems: list[SchemaValidationError] = []
        if isinstance(start, Mapping):
            if begins:
                start_problems.append(
                    SchemaValidationError(
                        "metric_reading",
                        (*at, "from"),
                        f"oscillator '{oscillator_id}' begins the reading "
                        f"'{reading_id}' and starts at an address: the first "
                        "oscillator of a reading that varies none starts where the "
                        "timeline starts or at a position on its axis",
                    )
                )
            else:
                start_problems.extend(
                    address_problems(
                        start, (*at, "from"), oscillator, own_start + index, False
                    )
                )
        elif start is not None and not begins:
            start_problems.append(
                SchemaValidationError(
                    "metric_reading",
                    (*at, "from"),
                    f"oscillator '{oscillator_id}' of the reading '{reading_id}' "
                    "starts at a position on the axis: only the first oscillator of a "
                    "reading that varies none starts at one, every other starts at an "
                    "address",
                )
            )
        yield from start_problems
        end = oscillator.get("until")
        if not isinstance(end, Mapping):
            continue
        if not all(isinstance(value, Mapping) for value in end.values()):
            yield from _counts_problems(end, (*at, "until"), oscillator, metric_map)
            continue
        end_problems = list(
            address_problems(end, (*at, "until"), oscillator, own_start + index, True)
        )
        yield from end_problems
        if isinstance(start, Mapping) and not start_problems and not end_problems:
            yield from _span_problem(start, end, (*at, "until"), oscillator_id)


def _tempo_map_problems(
    tempo_map: Mapping[str, Any],
    path: InstancePath,
    beginning: set[str],
    metric_map: str,
) -> Iterator[SchemaValidationError]:
    """Yield the problems of an observed tempo map's ``per`` and ``times``.

    ``beginning`` holds ``pulse`` and the roles and layer names of the
    oscillators that begin a reading of the metric map.
    """
    per = tempo_map.get("per")
    if per is not None and per not in beginning:
        yield SchemaValidationError(
            "tempo_map",
            (*path, "per"),
            f"'{per}' is no layer of an oscillator beginning a reading of the metric "
            f"map '{metric_map}': per names 'pulse', a role or a layer name of one",
        )
    times = tempo_map.get("times", [])
    for number in range(1, len(times)):
        if exact(times[number]) <= exact(times[number - 1]):
            yield SchemaValidationError(
                "tempo_map",
                (*path, "times", number),
                f"times[{number}] {spell(times[number])} of '{tempo_map['id']}' does "
                "not exceed the one before it",
            )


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
    beginning: set[str] = set()
    for reading in entries_of(metric_map, "readings"):
        if "varies" not in reading:
            beginning |= {"pulse", *_places(reading["oscillators"][0], metric_map)}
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
        yield from _tempo_map_problems(
            tempo_map, (*path, "tempo_maps", index), beginning, map_id
        )


def metric_map_problems(manifest: Mapping[str, Any]) -> Iterator[SchemaValidationError]:
    """Yield the problems of the metric maps in the order of the module's rules."""
    timelines = timelines_by_id(manifest)
    taken: dict[str, str] = {}
    for index, metric_map in enumerate(entries_of(manifest, "metric_maps")):
        yield from _metric_map_problems(
            metric_map, ("metric_maps", index), timelines, taken
        )
