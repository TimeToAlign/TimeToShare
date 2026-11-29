/**
 * The respelling of a manifest's own-axis values. The declared number type
 * decides how a value is read, never its spelling, and writers respell every
 * own-axis value as its axis's number type selects: an integral float on an
 * `int` axis as the integer of its exact value, an integer on a `float` axis
 * as the float that equals it exactly, a Fraction pair on a `fraction` axis
 * reduced to lowest terms with integer members. A value its number type
 * cannot take, and every value on an axis whose `unit` or `number_type` is
 * unknown, is written as given. `complete`, `minimal` and `canonicalOrder`
 * respell what they return; Python's `timetoshare` respells the same values.
 */

import type { NumberType } from "../generated/types.js";
import { isJsonObject, JsonFloat, type JsonObject } from "../json/value.js";
import { exactValue, jsonInteger } from "../numbers/exact.js";
import { isUnit, UNITS } from "./units.js";

/** A number type, or `null` for an axis whose unit or number type is unknown. */
export type Axis = NumberType | null;

const SAFE = BigInt(Number.MAX_SAFE_INTEGER);

/** An integer as a reader gives it: a `number` within the safe range, else a `bigint`. */
function integer(value: bigint): number | bigint {
  return value >= -SAFE && value <= SAFE ? Number(value) : value;
}

/** An own-axis value spelled as `axis` selects, or as given where it cannot take it. */
export function onAxis(value: unknown, axis: Axis): unknown {
  if (axis === "int") {
    const whole = jsonInteger(value);
    return whole === null || Array.isArray(value) ? value : integer(whole);
  }
  if (axis === "float") {
    if (typeof value !== "bigint" && !(typeof value === "number" && Number.isInteger(value))) {
      return value;
    }
    const whole = BigInt(value);
    const double = Number(whole);
    // An integer beyond the largest double, such as 10^400, rounds to an infinity.
    if (!Number.isFinite(double)) return value;
    return BigInt(double) === whole ? new JsonFloat(double === 0 ? 0 : double) : value;
  }
  if (axis === "fraction" && Array.isArray(value)) {
    const reduced = exactValue(value);
    return reduced === null ? value : [integer(reduced.numerator), integer(reduced.denominator)];
  }
  return value;
}

/**
 * The axis of a timeline: unknown where `unit` is missing, no string or no
 * unit, or `number_type` is present but no number type; else `number_type`,
 * or the unit's default where it is missing.
 */
export function axisOf(timeline: JsonObject): Axis {
  const { unit, number_type: numberType } = timeline;
  if (!isUnit(unit)) return null;
  if (numberType === undefined) return UNITS[unit].numberType;
  return numberType === "int" || numberType === "float" || numberType === "fraction"
    ? numberType
    : null;
}

function objects(value: unknown): JsonObject[] {
  return Array.isArray(value) ? value.filter(isJsonObject) : [];
}

function respellMembers(owner: JsonObject, keys: readonly string[], axis: Axis): void {
  for (const key of keys) {
    if (Object.hasOwn(owner, key)) owner[key] = onAxis(owner[key], axis);
  }
}

/** Respell the `by` of the `after` a destination or an `ends` holds. */
function respellCondition(holder: unknown, axis: Axis): void {
  const after = isJsonObject(holder) ? holder.after : undefined;
  if (isJsonObject(after)) respellMembers(after, ["by"], axis);
}

/**
 * Respell a timeline's own `offset` and `length`, not what it holds;
 * `offsetAxis` is its parent's axis, `undefined` for a root.
 */
export function respellTimelineMembers(timeline: JsonObject, offsetAxis: Axis | undefined): void {
  const own = axisOf(timeline);
  respellMembers(timeline, ["offset"], offsetAxis === undefined ? own : offsetAxis);
  respellMembers(timeline, ["length"], own);
}

/** Respell a region of a timeline on `axis`, the timeline's. */
export function respellRegion(region: JsonObject, axis: Axis): void {
  respellMembers(region, ["start", "end"], axis);
}

/** Respell a flow-control element of a timeline on `axis`, the timeline's, its destinations included. */
export function respellFlowControl(entry: JsonObject, axis: Axis): void {
  respellMembers(entry, ["coordinate"], axis);
  respellCondition(entry.ends, axis);
  for (const destination of objects(entry.targets)) {
    respellMembers(destination, ["by"], axis);
    respellCondition(destination, axis);
  }
}

/** Respell a timeline and its descendants; `offsetAxis` is its parent's axis, `undefined` for a root. */
function respellTimeline(timeline: JsonObject, offsetAxis: Axis | undefined): void {
  respellTimelineMembers(timeline, offsetAxis);
  const own = axisOf(timeline);
  for (const region of objects(timeline.regions)) respellRegion(region, own);
  for (const entry of objects(timeline.flow_control)) respellFlowControl(entry, own);
  for (const child of objects(timeline.children)) respellTimeline(child, own);
}

/**
 * The axis of the one timeline or virtual timeline of `manifest` whose ID
 * is `id`, by ID: `undefined` where no timeline or several have it, or the
 * ID is no string. With `wanted`, only the IDs it holds are looked up.
 */
export function namedAxes(
  manifest: JsonObject,
  wanted?: ReadonlySet<string>,
): (id: unknown) => Axis | undefined {
  const axes = new Map<string, Axis[]>();
  const note = (holder: JsonObject): void => {
    const { id } = holder;
    if (typeof id !== "string" || (wanted !== undefined && !wanted.has(id))) return;
    const known = axes.get(id);
    if (known === undefined) axes.set(id, [axisOf(holder)]);
    else known.push(axisOf(holder));
  };
  const visit = (timeline: JsonObject): void => {
    note(timeline);
    for (const child of objects(timeline.children)) visit(child);
  };
  for (const timeline of objects(manifest.timelines)) visit(timeline);
  for (const virtual of objects(manifest.virtual_timelines)) note(virtual);
  return (id) => {
    const found = typeof id === "string" ? axes.get(id) : undefined;
    return found?.length === 1 ? found[0] : undefined;
  };
}

/** Respell a named timestamp's `coordinate` on `axis`, its timeline's. */
export function respellTimestamp(timestamp: JsonObject, axis: Axis): void {
  respellMembers(timestamp, ["coordinate"], axis);
}

/** Respell an elision's `start`, `end` and width `span` on `axis`, its timeline's. */
export function respellElision(elision: JsonObject, axis: Axis): void {
  respellMembers(elision, ["start", "end"], axis);
  if (isJsonObject(elision.width)) respellMembers(elision.width, ["span"], axis);
}

/** Respell the gaps of a FlowMap's chunks on `axis`, its timeline's. */
export function respellChunks(flowMap: JsonObject, axis: Axis): void {
  for (const chunk of objects(flowMap.chunks)) respellMembers(chunk, ["gap"], axis);
}

/** Respell a virtual timeline's `length` on its own axis. */
export function respellVirtual(virtual: JsonObject): void {
  respellMembers(virtual, ["length"], axisOf(virtual));
}

/**
 * Respell every own-axis value of a manifest as its number type selects, in
 * place: a timeline's `length`, a root's `offset` on its own axis, a child's
 * `offset` on its parent's, region `start` and `end`, flow-control
 * `coordinate`s and the `by` of every destination and of every `after`, every
 * named timestamp's `coordinate`, every elision's `start`, `end` and width
 * `span` and every gap of a FlowMap, on the axis of the one timeline or
 * virtual timeline its `timeline` names (as given where it names none or
 * several), a virtual timeline's `length` on the virtual timeline's own
 * axis, and every position a metric map states on the axis of its
 * `timeline` (an oscillator's `from`, a tempo entry's `at`, a tempo map's
 * `times`; an address kept as it is). Anything else is left as it is, so any value may be given.
 */
export function respell(manifest: unknown): void {
  if (!isJsonObject(manifest)) return;
  for (const timeline of objects(manifest.timelines)) respellTimeline(timeline, undefined);
  const axisNamed = namedAxes(manifest);
  const { graphical } = manifest;
  for (const timestamp of objects(isJsonObject(graphical) ? graphical.timestamps : undefined)) {
    const axis = axisNamed(timestamp.timeline);
    if (axis !== undefined) respellTimestamp(timestamp, axis);
  }
  for (const elision of objects(isJsonObject(graphical) ? graphical.elisions : undefined)) {
    const axis = axisNamed(elision.timeline);
    if (axis !== undefined) respellElision(elision, axis);
  }
  for (const flowMap of objects(manifest.flow_maps)) {
    const axis = axisNamed(flowMap.timeline);
    if (axis !== undefined) respellChunks(flowMap, axis);
  }
  for (const virtual of objects(manifest.virtual_timelines)) respellVirtual(virtual);
  for (const metricMap of objects(manifest.metric_maps)) {
    const axis = axisNamed(metricMap.timeline);
    if (axis !== undefined) respellMetricMap(metricMap, axis);
  }
}

/** Respell the positions a metric map states on `axis`, its timeline's. */
export function respellMetricMap(metricMap: JsonObject, axis: Axis): void {
  for (const reading of objects(metricMap.readings)) {
    for (const oscillator of objects(reading.oscillators))
      respellMembers(oscillator, ["from"], axis);
  }
  for (const tempoMap of objects(metricMap.tempo_maps)) {
    for (const entry of objects(tempoMap.entries)) respellMembers(entry, ["at"], axis);
    if (Array.isArray(tempoMap.times)) {
      tempoMap.times = tempoMap.times.map((time) => onAxis(time, axis));
    }
  }
}
