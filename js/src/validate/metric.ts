/**
 * Metric rules: the references of the metric maps beyond the schema.
 *
 * The schema checks the shape of every metric map; the rules here read what
 * it cannot. Metric map by metric map, in document order:
 *
 * - its `timeline` names a timeline of the manifest, at any depth, which no
 *   earlier metric map names (`metric_map_timeline`);
 * - its definitions, the meters before the hypermeters, each kind by name in
 *   code-point order: the first layer states `pulse` and no `grouping`, every
 *   later one `grouping` and no `pulse`; a layer's roles are `beat` and
 *   `measure` in a meter, `hyperbeat` and `hypermeasure` in a hypermeter;
 *   every `phase_shift` and the definition's `cycle_shift` are a Fraction
 *   under a pulse that is a note value and an integer count of pulses under a
 *   pulse of `unknown` note value; no role or name, the roles of a list
 *   counted one by one, stands on two layers, since an address names a layer
 *   by it, and no layer but the first is named `pulse`, the key of the first;
 *   the definition's `start_beat` is at least 1 (the schema refuses an
 *   integer below 1, the rule a Fraction) (`metric_definition`);
 * - its readings, in order: `varies` names a reading of the same metric map,
 *   and no reading varies itself, reading by reading; then oscillator by
 *   oscillator, each states a meter, a hypermeter or both, each use names a
 *   definition of its kind, a `cycle_shift` it states takes the form its
 *   definition's pulse selects and a `start_beat` it states is at least 1,
 *   and no key answers to a layer of its meter and to one of its hypermeter
 *   (`metric_definition`), `overrides` stands only
 *   in a reading that varies another and, where it is a name, names a
 *   definition of its kind, the first oscillator of a reading that varies
 *   none starts at no address and no other oscillator starts at a position on
 *   the axis (`metric_reading`); each address of `from` and
 *   `until` names an oscillator of the reading or of a reading it varies,
 *   reading by reading, earlier in that order (the oscillators of a varied
 *   reading come first), or for `until` the oscillator itself, and counts
 *   only on the keys of that oscillator's layers, as do the counts an `until`
 *   states alone on the oscillator itself, each count but the one on the
 *   address's highest layer being 1 or more; where `from`
 *   and `until` are both addresses on one oscillator, each with one count and
 *   the same key, `until` counts more than `from` (`metric_address`); every
 *   other pair of addresses is left to the library, which resolves them;
 * - its tempo maps, in order: the address of each entry's `at` names an
 *   oscillator of the metric map and counts on the keys of its layers, as
 *   above (`metric_address`); the `per` of an observed tempo map is `pulse`, a role
 *   or a layer name of the definitions of an oscillator that begins a reading
 *   (the first oscillator of a reading that varies none), and its `times`
 *   increase strictly (`tempo_map`).
 *
 * The keys of an oscillator's layers are their roles, their names and
 * `pulse`, the key of the oscillator's lowest layer: the first layer of its
 * meter, or of its hypermeter where it uses no meter. The layers stand
 * bottom-up, its meter's below its hypermeter's, and an address's highest
 * layer is the highest its keys name.
 *
 * The manifest is read with bare IDs; a definition, reading or oscillator
 * whose reference names nothing is passed over by the rules reading through
 * it, which have reported it first. Python's `timetoshare.validation.metric`
 * reports the same problems with the same messages.
 */

import { isJsonObject, type JsonObject } from "../json/value.js";
import { compareRationals, exact } from "../numbers/exact.js";
import { compareCodePoints, spell } from "../serialization/text.js";
import {
  entries,
  type PathSegment,
  SchemaValidationError,
  text,
  timelinesById,
} from "./diagnostics.js";

/** The member of each kind of definition, its word and the roles its layers take. */
const KINDS = [
  ["meters", "meter", ["beat", "measure"]],
  ["hypermeters", "hypermeter", ["hyperbeat", "hypermeasure"]],
] as const;

/** The member holding the definitions an oscillator's `meter` or `hypermeter` uses. */
const WORDS = [
  ["meter", "meters"],
  ["hypermeter", "hypermeters"],
] as const;

function definitionsOf(metricMap: JsonObject, member: string): JsonObject {
  const definitions = metricMap[member];
  return isJsonObject(definitions) ? definitions : {};
}

/** The `pulse` of a definition's first layer, or `undefined`. */
function pulseOf(definition: JsonObject): unknown {
  const [first] = entries(definition, "layers");
  return first?.pulse;
}

function rolesOf(layer: JsonObject): unknown[] {
  const { role } = layer;
  if (role === undefined) return [];
  return Array.isArray(role) ? role : [role];
}

/** The name an oscillator's `meter` or `hypermeter` uses. */
function usedName(use: unknown): string {
  return typeof use === "string" ? use : text(use as JsonObject, "use");
}

/**
 * The problem of a shift whose form its definition's pulse refuses; the
 * shift is `of` the definition itself or of an oscillator using it.
 */
function* shiftProblem(
  value: unknown,
  path: readonly PathSegment[],
  of: string,
  pulse: unknown,
  definition: string,
): Generator<SchemaValidationError> {
  const key = path[path.length - 1];
  const whose = of === definition ? "its pulse" : `the pulse of ${definition}`;
  if (pulse === "unknown" && Array.isArray(value)) {
    yield new SchemaValidationError(
      "metric_definition",
      path,
      `${key} ${spell(value)} of ${of} is a note value, but ${whose} is unknown: write a count of pulses`,
    );
  } else if (pulse !== undefined && pulse !== "unknown" && !Array.isArray(value)) {
    yield new SchemaValidationError(
      "metric_definition",
      path,
      `${key} ${spell(value)} of ${of} is a count of pulses, but ${whose} is a note value: write a Fraction in whole notes`,
    );
  }
}

/** The problem of a `start_beat` before beat 1, the start beat `of`. */
function* startBeatProblem(
  value: unknown,
  path: readonly PathSegment[],
  of: string,
): Generator<SchemaValidationError> {
  if (compareRationals(exact(value), exact(1)) >= 0) return;
  yield new SchemaValidationError(
    "metric_definition",
    path,
    `start_beat ${spell(value)} of ${of} lies before beat 1: a start beat counts from 1`,
  );
}

function* definitionProblems(
  definition: JsonObject,
  path: readonly PathSegment[],
  word: string,
  name: string,
  roles: readonly [string, string],
): Generator<SchemaValidationError> {
  const named = `the ${word} '${name}'`;
  const pulse = pulseOf(definition);
  const keyed = new Map<string, number>();
  for (const [index, layer] of entries(definition, "layers").entries()) {
    const at = [...path, "layers", index];
    if (index === 0) {
      if (!Object.hasOwn(layer, "pulse")) {
        yield new SchemaValidationError(
          "metric_definition",
          at,
          `the first layer of ${named} has no pulse: the layers begin with the pulse`,
        );
      }
      if (Object.hasOwn(layer, "grouping")) {
        yield new SchemaValidationError(
          "metric_definition",
          [...at, "grouping"],
          `the first layer of ${named} is the pulse and has no grouping`,
        );
      }
    } else {
      if (Object.hasOwn(layer, "pulse")) {
        yield new SchemaValidationError(
          "metric_definition",
          [...at, "pulse"],
          `layer ${index} of ${named} has a pulse: only the first layer is the pulse`,
        );
      }
      if (!Object.hasOwn(layer, "grouping")) {
        yield new SchemaValidationError(
          "metric_definition",
          at,
          `layer ${index} of ${named} has no grouping: every layer but the first groups units of the layer below`,
        );
      }
      if (layer.name === "pulse") {
        yield new SchemaValidationError(
          "metric_definition",
          [...at, "name"],
          `layer ${index} of ${named} is named 'pulse': an address names the first layer by 'pulse'`,
        );
      }
    }
    const listed = Array.isArray(layer.role);
    for (const [number, role] of rolesOf(layer).entries()) {
      if (roles.includes(role as string)) continue;
      yield new SchemaValidationError(
        "metric_definition",
        listed ? [...at, "role", number] : [...at, "role"],
        `'${role as string}' is no role of a ${word}: the layers of a ${word} take '${roles[0]}' and '${roles[1]}'`,
      );
    }
    if (Object.hasOwn(layer, "phase_shift")) {
      yield* shiftProblem(layer.phase_shift, [...at, "phase_shift"], named, pulse, named);
    }
    const keys: [string, PathSegment[]][] = rolesOf(layer).map((role, number) => [
      role as string,
      listed ? [...at, "role", number] : [...at, "role"],
    ]);
    if (typeof layer.name === "string") keys.push([layer.name, [...at, "name"]]);
    for (const [key, where] of keys) {
      const first = keyed.get(key) ?? index;
      if (!keyed.has(key)) keyed.set(key, index);
      if (first === index) continue;
      yield new SchemaValidationError(
        "metric_definition",
        where,
        `'${key}' names layer ${first} and layer ${index} of ${named}: an address names a layer by its role or name, so no two layers share one`,
      );
    }
  }
  if (Object.hasOwn(definition, "cycle_shift")) {
    yield* shiftProblem(definition.cycle_shift, [...path, "cycle_shift"], named, pulse, named);
  }
  if (Object.hasOwn(definition, "start_beat")) {
    yield* startBeatProblem(definition.start_beat, [...path, "start_beat"], named);
  }
}

/**
 * The reading and those it varies, reading by reading, the earliest varied
 * first; the walk stops at a reading it has met, or where `varies` names none.
 */
function chainOf(reading: JsonObject, readings: ReadonlyMap<string, JsonObject>): JsonObject[] {
  const chain = [reading];
  const seen = new Set([text(reading, "id")]);
  let varied = readings.get(reading.varies as string);
  while (varied !== undefined && !seen.has(text(varied, "id"))) {
    chain.push(varied);
    seen.add(text(varied, "id"));
    varied = readings.get(varied.varies as string);
  }
  return chain.reverse();
}

function* variesProblems(
  reading: JsonObject,
  path: readonly PathSegment[],
  readings: ReadonlyMap<string, JsonObject>,
  metricMap: string,
): Generator<SchemaValidationError> {
  if (!Object.hasOwn(reading, "varies")) return;
  const varies = text(reading, "varies");
  let varied = readings.get(varies);
  if (varied === undefined) {
    yield new SchemaValidationError(
      "metric_reading",
      [...path, "varies"],
      `'${varies}' names no reading of the metric map '${metricMap}'`,
    );
    return;
  }
  const id = text(reading, "id");
  const through: string[] = [];
  while (varied !== undefined && text(varied, "id") !== id) {
    if (through.includes(text(varied, "id"))) return;
    through.push(text(varied, "id"));
    varied = readings.get(varied.varies as string);
  }
  if (varied === undefined) return;
  const detail =
    through.length > 0 ? ` through ${through.map((other) => `'${other}'`).join(", ")}` : "";
  yield new SchemaValidationError(
    "metric_reading",
    [...path, "varies"],
    `'${id}' varies itself${detail}: no reading varies itself, reading by reading`,
  );
}

/** One layer of an oscillator, with its definition's kind, its definition's name and its index there. */
interface Placed {
  readonly word: string;
  readonly name: string;
  readonly index: number;
  readonly layer: JsonObject;
}

/**
 * The layers of the definitions an oscillator uses, bottom-up: its meter's
 * first, its hypermeter's above them.
 */
function stackOf(oscillator: JsonObject, metricMap: JsonObject): Placed[] {
  const stack: Placed[] = [];
  for (const [key, member] of WORDS) {
    if (!Object.hasOwn(oscillator, key)) continue;
    const name = usedName(oscillator[key]);
    const definition = definitionsOf(metricMap, member)[name];
    if (!isJsonObject(definition)) continue;
    for (const [index, layer] of entries(definition, "layers").entries()) {
      stack.push({ word: key, name, index, layer });
    }
  }
  return stack;
}

/** The keys a layer answers to: its roles, its name, `pulse` if `lowest`. */
function keysOf(layer: JsonObject, lowest: boolean): string[] {
  const keys = rolesOf(layer).map((role) => role as string);
  if (typeof layer.name === "string") keys.push(layer.name);
  if (lowest) keys.push("pulse");
  return keys;
}

/**
 * Each key of an oscillator's layers, with the place of the first layer
 * answering to it; places count the oscillator's layers bottom-up from 0.
 */
function placesOf(oscillator: JsonObject, metricMap: JsonObject): Map<string, number> {
  const places = new Map<string, number>();
  for (const [place, { layer }] of stackOf(oscillator, metricMap).entries()) {
    for (const key of keysOf(layer, place === 0)) {
      if (!places.has(key)) places.set(key, place);
    }
  }
  return places;
}

/**
 * The problem of each key a meter layer and a hypermeter layer answer to;
 * `path` is the oscillator's hypermeter. A key two layers of one definition
 * answer to is that definition's problem.
 */
function* sharedKeyProblems(
  oscillator: JsonObject,
  path: readonly PathSegment[],
  metricMap: JsonObject,
): Generator<SchemaValidationError> {
  const owners = new Map<string, Placed>();
  const reported = new Set<string>();
  for (const [place, placed] of stackOf(oscillator, metricMap).entries()) {
    for (const key of keysOf(placed.layer, place === 0)) {
      const first = owners.get(key) ?? placed;
      if (!owners.has(key)) owners.set(key, placed);
      if (first.word === placed.word || reported.has(key)) continue;
      reported.add(key);
      yield new SchemaValidationError(
        "metric_definition",
        path,
        `'${key}' names layer ${first.index} of the ${first.word} '${first.name}' and layer ${placed.index} of the ${placed.word} '${placed.name}' of oscillator '${text(oscillator, "id")}': an address names a layer by its key, so no two layers of an oscillator share one`,
      );
    }
  }
}

function* countsProblems(
  counts: JsonObject,
  path: readonly PathSegment[],
  oscillator: JsonObject,
  metricMap: JsonObject,
): Generator<SchemaValidationError> {
  const places = placesOf(oscillator, metricMap);
  const sorted = Object.keys(counts).sort(compareCodePoints);
  const unknown = sorted.filter((key) => !places.has(key));
  for (const key of unknown) {
    yield new SchemaValidationError(
      "metric_address",
      [...path, key],
      `'${key}' is no role or layer name of oscillator '${text(oscillator, "id")}'`,
    );
  }
  if (unknown.length > 0) return;
  const placeOf = (key: string): number => places.get(key) as number;
  const highest = Math.max(...sorted.map(placeOf));
  const top = sorted.find((key) => placeOf(key) === highest) as string;
  for (const key of sorted) {
    if (placeOf(key) === highest || (counts[key] as number) >= 1) continue;
    yield new SchemaValidationError(
      "metric_address",
      [...path, key],
      `${key} ${spell(counts[key])} of oscillator '${text(oscillator, "id")}' counts inside ${top} ${spell(counts[top])}: every count below an address's highest layer is 1 or more, only the highest may be 0`,
    );
  }
}

/**
 * The problem of an `until` counting no further than its `from`. Only two
 * addresses on one oscillator, each with one count of the same key, are
 * compared; the library resolves every other pair.
 */
function* spanProblem(
  start: JsonObject,
  end: JsonObject,
  path: readonly PathSegment[],
  oscillator: string,
): Generator<SchemaValidationError> {
  const [key] = Object.keys(start) as [string];
  const counts = start[key] as JsonObject;
  const untilCounts = end[key];
  if (!isJsonObject(untilCounts)) return;
  const layers = Object.keys(counts);
  const untilLayers = Object.keys(untilCounts);
  if (layers.length !== 1 || untilLayers.length !== 1 || layers[0] !== untilLayers[0]) return;
  const layer = layers[0] as string;
  const first = counts[layer] as number;
  const last = untilCounts[layer] as number;
  if (last > first) return;
  yield new SchemaValidationError(
    "metric_address",
    [...path, key, layer],
    `oscillator '${oscillator}' stops at ${layer} ${last} of '${key}', not after its start at ${layer} ${first}: an oscillator stops after it starts`,
  );
}

function* readingProblems(
  reading: JsonObject,
  path: readonly PathSegment[],
  readings: ReadonlyMap<string, JsonObject>,
  metricMap: JsonObject,
): Generator<SchemaValidationError> {
  const mapId = text(metricMap, "id");
  const readingId = text(reading, "id");
  yield* variesProblems(reading, path, readings, mapId);
  const order = chainOf(reading, readings).flatMap((member) => entries(member, "oscillators"));
  const place = new Map<string, number>();
  for (const [index, oscillator] of order.entries()) {
    const id = text(oscillator, "id");
    if (!place.has(id)) place.set(id, index);
  }
  const own = entries(reading, "oscillators");
  const ownStart = order.length - own.length;

  function* addressProblems(
    address: JsonObject,
    at: readonly PathSegment[],
    oscillator: JsonObject,
    here: number,
    itself: boolean,
  ): Generator<SchemaValidationError> {
    const [key] = Object.keys(address) as [string];
    const target = place.get(key);
    if (target === undefined) {
      yield new SchemaValidationError(
        "metric_address",
        [...at, key],
        `'${key}' names no oscillator of the reading '${readingId}' or of a reading it varies`,
      );
      return;
    }
    const id = text(oscillator, "id");
    if (target > here || (target === here && !itself)) {
      const word = itself
        ? "an earlier oscillator or the oscillator itself"
        : "an earlier oscillator";
      const subject =
        target === here
          ? `oscillator '${id}' starts at an address on itself`
          : `'${key}' comes after oscillator '${id}' in the reading '${readingId}'`;
      yield new SchemaValidationError(
        "metric_address",
        [...at, key],
        `${subject}: an address names ${word}`,
      );
      return;
    }
    yield* countsProblems(
      address[key] as JsonObject,
      [...at, key],
      order[target] as JsonObject,
      metricMap,
    );
  }

  for (const [index, oscillator] of own.entries()) {
    const at = [...path, "oscillators", index];
    const oscillatorId = text(oscillator, "id");
    if (!Object.hasOwn(oscillator, "meter") && !Object.hasOwn(oscillator, "hypermeter")) {
      yield new SchemaValidationError(
        "metric_reading",
        at,
        `oscillator '${oscillatorId}' states no meter and no hypermeter: an oscillator states at least one`,
      );
    }
    for (const [key, member] of WORDS) {
      if (!Object.hasOwn(oscillator, key)) continue;
      const use = oscillator[key];
      const definitions = definitionsOf(metricMap, member);
      const name = usedName(use);
      const known = Object.hasOwn(definitions, name);
      if (!known) {
        yield new SchemaValidationError(
          "metric_reading",
          typeof use === "string" ? [...at, key] : [...at, key, "use"],
          `'${name}' names no ${key} of the metric map '${mapId}'`,
        );
      }
      if (!isJsonObject(use)) continue;
      if (Object.hasOwn(use, "cycle_shift") && known) {
        yield* shiftProblem(
          use.cycle_shift,
          [...at, key, "cycle_shift"],
          `oscillator '${oscillatorId}'`,
          pulseOf(definitions[name] as JsonObject),
          `the ${key} '${name}'`,
        );
      }
      if (Object.hasOwn(use, "start_beat")) {
        yield* startBeatProblem(
          use.start_beat,
          [...at, key, "start_beat"],
          `oscillator '${oscillatorId}'`,
        );
      }
      if (!Object.hasOwn(use, "overrides")) continue;
      const { overrides } = use;
      if (!Object.hasOwn(reading, "varies")) {
        yield new SchemaValidationError(
          "metric_reading",
          [...at, key, "overrides"],
          `oscillator '${oscillatorId}' overrides, but the reading '${readingId}' varies no reading`,
        );
      } else if (typeof overrides === "string" && !Object.hasOwn(definitions, overrides)) {
        yield new SchemaValidationError(
          "metric_reading",
          [...at, key, "overrides"],
          `'${overrides}' names no ${key} of the metric map '${mapId}'`,
        );
      }
    }
    if (Object.hasOwn(oscillator, "meter") && Object.hasOwn(oscillator, "hypermeter")) {
      const use = oscillator.hypermeter;
      yield* sharedKeyProblems(
        oscillator,
        typeof use === "string" ? [...at, "hypermeter"] : [...at, "hypermeter", "use"],
        metricMap,
      );
    }
    const begins = index === 0 && !Object.hasOwn(reading, "varies");
    const start = oscillator.from;
    const startProblems: SchemaValidationError[] = [];
    if (isJsonObject(start)) {
      if (begins) {
        startProblems.push(
          new SchemaValidationError(
            "metric_reading",
            [...at, "from"],
            `oscillator '${oscillatorId}' begins the reading '${readingId}' and starts at an address: the first oscillator of a reading that varies none starts where the timeline starts or at a position on its axis`,
          ),
        );
      } else {
        startProblems.push(
          ...addressProblems(start, [...at, "from"], oscillator, ownStart + index, false),
        );
      }
    } else if (start !== undefined && !begins) {
      startProblems.push(
        new SchemaValidationError(
          "metric_reading",
          [...at, "from"],
          `oscillator '${oscillatorId}' of the reading '${readingId}' starts at a position on the axis: only the first oscillator of a reading that varies none starts at one, every other starts at an address`,
        ),
      );
    }
    yield* startProblems;
    const end = oscillator.until;
    if (!isJsonObject(end)) continue;
    if (!Object.values(end).every(isJsonObject)) {
      yield* countsProblems(end, [...at, "until"], oscillator, metricMap);
      continue;
    }
    const endProblems = [
      ...addressProblems(end, [...at, "until"], oscillator, ownStart + index, true),
    ];
    yield* endProblems;
    if (isJsonObject(start) && startProblems.length === 0 && endProblems.length === 0) {
      yield* spanProblem(start, end, [...at, "until"], oscillatorId);
    }
  }
}

/**
 * The problems of an observed tempo map's `per` and `times`; `beginning`
 * holds `pulse` and the roles and layer names of the oscillators that begin a
 * reading of the metric map.
 */
function* tempoMapProblems(
  tempoMap: JsonObject,
  path: readonly PathSegment[],
  beginning: ReadonlySet<string>,
  metricMap: string,
): Generator<SchemaValidationError> {
  const { per } = tempoMap;
  if (typeof per === "string" && !beginning.has(per)) {
    yield new SchemaValidationError(
      "tempo_map",
      [...path, "per"],
      `'${per}' is no layer of an oscillator beginning a reading of the metric map '${metricMap}': per names 'pulse', a role or a layer name of one`,
    );
  }
  const times = Array.isArray(tempoMap.times) ? tempoMap.times : [];
  for (let number = 1; number < times.length; number++) {
    if (compareRationals(exact(times[number]), exact(times[number - 1])) > 0) continue;
    yield new SchemaValidationError(
      "tempo_map",
      [...path, "times", number],
      `times[${number}] ${spell(times[number])} of '${text(tempoMap, "id")}' does not exceed the one before it`,
    );
  }
}

function* metricMapProblems(
  metricMap: JsonObject,
  path: readonly PathSegment[],
  timelines: ReadonlyMap<string, JsonObject>,
  taken: Map<string, string>,
): Generator<SchemaValidationError> {
  const mapId = text(metricMap, "id");
  const timeline = text(metricMap, "timeline");
  const holder = taken.get(timeline);
  if (!timelines.has(timeline)) {
    yield new SchemaValidationError(
      "metric_map_timeline",
      [...path, "timeline"],
      `'${timeline}' names no timeline of this manifest`,
    );
  } else if (holder !== undefined) {
    yield new SchemaValidationError(
      "metric_map_timeline",
      [...path, "timeline"],
      `'${timeline}' has the metric map '${holder}' already: a timeline has at most one metric map`,
    );
  } else {
    taken.set(timeline, mapId);
  }
  for (const [member, word, roles] of KINDS) {
    const definitions = definitionsOf(metricMap, member);
    for (const name of Object.keys(definitions).sort(compareCodePoints)) {
      yield* definitionProblems(
        definitions[name] as JsonObject,
        [...path, member, name],
        word,
        name,
        roles,
      );
    }
  }
  const readings = new Map<string, JsonObject>();
  for (const reading of entries(metricMap, "readings")) {
    const id = text(reading, "id");
    if (!readings.has(id)) readings.set(id, reading);
  }
  for (const [index, reading] of entries(metricMap, "readings").entries()) {
    yield* readingProblems(reading, [...path, "readings", index], readings, metricMap);
  }
  const oscillators = new Map<string, JsonObject>();
  for (const reading of entries(metricMap, "readings")) {
    for (const oscillator of entries(reading, "oscillators")) {
      const id = text(oscillator, "id");
      if (!oscillators.has(id)) oscillators.set(id, oscillator);
    }
  }
  const beginning = new Set<string>();
  for (const reading of entries(metricMap, "readings")) {
    if (Object.hasOwn(reading, "varies")) continue;
    const [first] = entries(reading, "oscillators") as [JsonObject];
    beginning.add("pulse");
    for (const key of placesOf(first, metricMap).keys()) beginning.add(key);
  }
  for (const [index, tempoMap] of entries(metricMap, "tempo_maps").entries()) {
    for (const [number, entry] of entries(tempoMap, "entries").entries()) {
      const { at } = entry;
      if (!isJsonObject(at)) continue;
      const [key] = Object.keys(at) as [string];
      const here = [...path, "tempo_maps", index, "entries", number, "at", key];
      const target = oscillators.get(key);
      if (target === undefined) {
        yield new SchemaValidationError(
          "metric_address",
          here,
          `'${key}' names no oscillator of the metric map '${mapId}'`,
        );
      } else {
        yield* countsProblems(at[key] as JsonObject, here, target, metricMap);
      }
    }
    yield* tempoMapProblems(tempoMap, [...path, "tempo_maps", index], beginning, mapId);
  }
}

/** The problems of the metric maps, in the order of the module's rules. */
export function* metricMapsProblems(manifest: JsonObject): Generator<SchemaValidationError> {
  const timelines = timelinesById(manifest);
  const taken = new Map<string, string>();
  for (const [index, metricMap] of entries(manifest, "metric_maps").entries()) {
    yield* metricMapProblems(metricMap, ["metric_maps", index], timelines, taken);
  }
}
