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
 *   pulse of `unknown` note value (`metric_definition`);
 * - its readings, in order: `varies` names a reading of the same metric map,
 *   and no reading varies itself, reading by reading; then oscillator by
 *   oscillator, each states a meter, a hypermeter or both, each use names a
 *   definition of its kind, a `cycle_shift` it states takes the form its
 *   definition's pulse selects (`metric_definition`), `overrides` stands only
 *   in a reading that varies another and, where it is a name, names a
 *   definition of its kind, and the first oscillator of a reading that varies
 *   none starts at no address (`metric_reading`); each address of `from` and
 *   `until` names an oscillator of the reading or of a reading it varies,
 *   reading by reading, earlier in that order (the oscillators of a varied
 *   reading come first), or for `until` the oscillator itself, and counts
 *   only on roles and layer names that oscillator's definitions have, as do
 *   the counts an `until` states alone on the oscillator itself
 *   (`metric_address`);
 * - its tempo maps, in order: the address of each entry's `at` names an
 *   oscillator of the metric map and counts on its roles and layer names
 *   (`metric_address`).
 *
 * The manifest is read with bare IDs; a definition, reading or oscillator
 * whose reference names nothing is passed over by the rules reading through
 * it, which have reported it first. Python's `timetoshare.validation.metric`
 * reports the same problems with the same messages.
 */

import { isJsonObject, type JsonObject } from "../json/value.js";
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

function* definitionProblems(
  definition: JsonObject,
  path: readonly PathSegment[],
  word: string,
  name: string,
  roles: readonly [string, string],
): Generator<SchemaValidationError> {
  const named = `the ${word} '${name}'`;
  const pulse = pulseOf(definition);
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
  }
  if (Object.hasOwn(definition, "cycle_shift")) {
    yield* shiftProblem(definition.cycle_shift, [...path, "cycle_shift"], named, pulse, named);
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

/** The roles and layer names of the definitions an oscillator uses. */
function layerKeys(oscillator: JsonObject, metricMap: JsonObject): Set<string> {
  const found = new Set<string>();
  for (const [key, member] of WORDS) {
    if (!Object.hasOwn(oscillator, key)) continue;
    const definition = definitionsOf(metricMap, member)[usedName(oscillator[key])];
    if (!isJsonObject(definition)) continue;
    for (const layer of entries(definition, "layers")) {
      for (const role of rolesOf(layer)) found.add(role as string);
      if (typeof layer.name === "string") found.add(layer.name);
    }
  }
  return found;
}

function* countsProblems(
  counts: JsonObject,
  path: readonly PathSegment[],
  oscillator: JsonObject,
  metricMap: JsonObject,
): Generator<SchemaValidationError> {
  const keys = layerKeys(oscillator, metricMap);
  for (const key of Object.keys(counts).sort(compareCodePoints)) {
    if (keys.has(key)) continue;
    yield new SchemaValidationError(
      "metric_address",
      [...path, key],
      `'${key}' is no role or layer name of oscillator '${text(oscillator, "id")}'`,
    );
  }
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
    const start = oscillator.from;
    if (isJsonObject(start)) {
      if (index === 0 && !Object.hasOwn(reading, "varies")) {
        yield new SchemaValidationError(
          "metric_reading",
          [...at, "from"],
          `oscillator '${oscillatorId}' begins the reading '${readingId}' and starts at an address: the first oscillator of a reading that varies none starts where the timeline starts or at a position on its axis`,
        );
      } else {
        yield* addressProblems(start, [...at, "from"], oscillator, ownStart + index, false);
      }
    }
    const end = oscillator.until;
    if (isJsonObject(end)) {
      if (Object.values(end).every(isJsonObject)) {
        yield* addressProblems(end, [...at, "until"], oscillator, ownStart + index, true);
      } else {
        yield* countsProblems(end, [...at, "until"], oscillator, metricMap);
      }
    }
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
