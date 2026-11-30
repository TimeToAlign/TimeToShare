/**
 * The validator's diagnostics and the small readers every rule module shares:
 * the error a rule raises with its code and path, the JSON pointer of a path,
 * the readers of a schema-checked object's members, and the walk of the IDs of
 * a root's tree, which reads any value. A leaf module: it imports no rule
 * module and no validator, so the rule modules and `validate.ts` both import
 * it without a cycle.
 */

import type { NumberType, TimeUnit } from "../generated/types.js";
import { isJsonObject, type JsonObject } from "../json/value.js";
import { UNITS } from "../manifest/units.js";
import { compareCodePoints } from "../serialization/text.js";

/** One step of a path into a value: an object key or an array index. */
export type PathSegment = string | number;

/** A stable machine-readable schema or semantic rule identifier. */
export type ValidationCode =
  | "not_a_manifest"
  | "not_a_package"
  | "schema"
  | "representation"
  | "duplicate_id"
  | "dangling_target"
  | "flow_control_form"
  | "flow_coordinate"
  | "jump_repeated"
  | "jump_destination"
  | "flow_map_timeline"
  | "flow_map_chunk"
  | "flow_map_canonical"
  | "virtual_timeline"
  | "flow_rule"
  | "conversion_map"
  | "child_unit"
  | "child_number_type"
  | "child_offset"
  | "child_end"
  | "segment_line"
  | "group_member"
  | "manifest_id"
  | "order_key"
  | "display_order"
  | "item_order"
  | "stack_item"
  | "band_order"
  | "timestamp_timeline"
  | "timestamp_coordinate"
  | "groupstamp"
  | "elision_timeline"
  | "elision_stretch"
  | "match_timestamp"
  | "alignment_anchor"
  | "matchstamp"
  | "resource_timeline"
  | "resource_type"
  | "folder_descriptor"
  | "duplicate_url"
  | "calendar_date"
  | "finite_number"
  | "context"
  | "reserved_key"
  | "iri"
  | "element_value"
  | "provenance_duplicate"
  | "belief_actor"
  | "metric_map_timeline"
  | "metric_definition"
  | "metric_reading"
  | "metric_address"
  | "tempo_map";

/** Order paths segment by segment: indices by number, keys by code point, prefixes first. */
export function comparePaths(left: readonly PathSegment[], right: readonly PathSegment[]): number {
  for (let index = 0; index < Math.min(left.length, right.length); index += 1) {
    const a = left[index] as PathSegment;
    const b = right[index] as PathSegment;
    if (a === b) continue;
    if (typeof a === "number" && typeof b === "number") return a < b ? -1 : 1;
    return compareCodePoints(String(a), String(b));
  }
  return left.length - right.length;
}

/** Render a path as a JSON pointer in URI fragment form (`#` for the root). */
export function jsonPointer(path: readonly PathSegment[]): string {
  const segments = path.map((segment) => String(segment).replace(/~/g, "~0").replace(/\//g, "~1"));
  return `#${segments.map((segment) => `/${segment}`).join("")}`;
}

/** Thrown when a value violates the schema or a semantic rule. */
export class SchemaValidationError extends Error {
  readonly code: ValidationCode;
  readonly path: readonly PathSegment[];
  readonly detail: string;

  constructor(code: ValidationCode, path: readonly PathSegment[], detail: string) {
    super(`${jsonPointer(path)}: ${detail}`);
    this.name = "SchemaValidationError";
    this.code = code;
    this.path = path;
    this.detail = detail;
  }
}

/** The problem of an ID at `path` that the manifest holds first at `first`. */
export function duplicateProblem(
  id: string,
  path: readonly PathSegment[],
  first: readonly PathSegment[],
  code: "duplicate_id" | "manifest_id" = "duplicate_id",
): SchemaValidationError {
  return new SchemaValidationError(
    code,
    path,
    `'${id}' is not unique in the manifest, first at ${jsonPointer(first)}`,
  );
}

/** The objects of an array member, or none where it is absent. */
export function entries(owner: unknown, key: string): JsonObject[] {
  const value = isJsonObject(owner) ? owner[key] : undefined;
  return Array.isArray(value) ? (value as JsonObject[]) : [];
}

/** An element's `id` where it is an object holding a string `id`, else null. */
export function stringId(element: unknown): string | null {
  const id = isJsonObject(element) ? element.id : undefined;
  return typeof id === "string" ? id : null;
}

type FoundId = [string, PathSegment[]];

/** The IDs a timeline holds itself: its own, then its conversion maps', regions' and flow-control elements'. */
function* ownElementIds(timeline: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  const id = stringId(timeline);
  if (id !== null) yield [id, [...path, "id"]];
  for (const member of ["conversion_maps", "regions", "flow_control"]) {
    for (const [index, entry] of entries(timeline, member).entries()) {
      const entryId = stringId(entry);
      if (entryId !== null) yield [entryId, [...path, member, index, "id"]];
    }
  }
}

function* elementIds(timeline: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  yield* ownElementIds(timeline, path);
  for (const [index, child] of entries(timeline, "children").entries()) {
    yield* elementIds(child, [...path, "children", index]);
  }
}

function* heldIds(map: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  const maps = isJsonObject(map) ? map.maps : undefined;
  let held: [PathSegment, unknown][];
  if (Array.isArray(maps)) held = [...maps.entries()];
  else if (isJsonObject(maps)) {
    held = Object.keys(maps)
      .sort(compareCodePoints)
      .map((name) => [name, maps[name]]);
  } else return;
  for (const [key, entry] of held) {
    const at = [...path, "maps", key];
    const id = stringId(entry);
    if (id !== null) yield [id, [...at, "id"]];
    yield* heldIds(entry, at);
  }
}

/** The IDs of the maps a timeline's own conversion maps hold. */
function* ownNestedMapIds(timeline: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  for (const [index, entry] of entries(timeline, "conversion_maps").entries()) {
    yield* heldIds(entry, [...path, "conversion_maps", index]);
  }
}

function* nestedMapIds(timeline: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  yield* ownNestedMapIds(timeline, path);
  for (const [index, child] of entries(timeline, "children").entries()) {
    yield* nestedMapIds(child, [...path, "children", index]);
  }
}

/**
 * The IDs one timeline holds, its children's left out: those `treeIds`
 * gives of it, in that order.
 */
export function* ownTreeIds(timeline: unknown): Generator<string> {
  for (const [id] of ownElementIds(timeline, [])) yield id;
  for (const [id] of ownNestedMapIds(timeline, [])) yield id;
}

/**
 * Every ID of a root's tree with its path, in the order of the rules: the
 * timelines depth first, each with its conversion maps', regions' and
 * flow-control elements' IDs before its children's; then the IDs of the maps
 * other maps hold, timeline by timeline in the same order, each held map
 * before those it holds, a `CombinationMap`'s outputs by name in code-point
 * order. An element that is no object or holds no string `id` is passed over,
 * so the walk reads any value.
 */
export function* treeIds(root: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  yield* elementIds(root, path);
  yield* nestedMapIds(root, path);
}

/** An ID of a manifest, its path, and the index of the root whose tree holds it (else null). */
export type ManifestId = readonly [id: string, path: PathSegment[], root: number | null];

/**
 * Every ID of a manifest with its path, in the order of the identity rules:
 * each root's tree (as `treeIds` walks it), the groups', the MeasureMaps',
 * the named timestamps' IDs, the elisions', the named MatchStamps', each followed by its
 * alignment anchors', the resources', the FlowMaps', the virtual timelines',
 * the metric maps', each followed by its readings', each reading's by its
 * oscillators', and then by its tempo maps', then the manifest's own at
 * `["id"]`.
 * What holds no string `id` is passed over.
 */
export function* manifestIds(manifest: unknown): Generator<ManifestId> {
  for (const [index, root] of entries(manifest, "timelines").entries()) {
    for (const [id, path] of treeIds(root, ["timelines", index])) yield [id, path, index];
  }
  yield* elementIdsBeyondTimelines(manifest);
}

/**
 * The IDs of a manifest that no root's tree holds, as `manifestIds` gives
 * them after the trees: the groups', the MeasureMaps', the named
 * timestamps', the elisions', the named MatchStamps' with their alignment
 * anchors', the resources', the FlowMaps', the virtual timelines', the
 * manifest's own.
 */
export function* elementIdsBeyondTimelines(manifest: unknown): Generator<ManifestId> {
  const keyed: [PathSegment[], JsonObject[]][] = [
    [["groups"], entries(manifest, "groups")],
    [["measure_maps"], entries(manifest, "measure_maps")],
    [["graphical", "timestamps"], timestampsOf(manifest)],
    [["graphical", "elisions"], elisionsOf(manifest)],
  ];
  for (const [key, list] of keyed) {
    for (const [index, entry] of list.entries()) {
      const id = stringId(entry);
      if (id !== null) yield [id, [...key, index, "id"], null];
    }
  }
  for (const [index, matchstamp] of matchstampsOf(manifest).entries()) {
    const at = ["graphical", "matchstamps", index];
    const id = stringId(matchstamp);
    if (id !== null) yield [id, [...at, "id"], null];
    for (const [number, anchor] of entries(matchstamp, "alignment_anchors").entries()) {
      const anchorId = stringId(anchor);
      if (anchorId !== null) yield [anchorId, [...at, "alignment_anchors", number, "id"], null];
    }
  }
  for (const key of ["resources", "flow_maps", "virtual_timelines"]) {
    for (const [index, entry] of entries(manifest, key).entries()) {
      const id = stringId(entry);
      if (id !== null) yield [id, [key, index, "id"], null];
    }
  }
  for (const [index, metricMap] of entries(manifest, "metric_maps").entries()) {
    for (const [id, path] of metricMapIds(metricMap, ["metric_maps", index]))
      yield [id, path, null];
  }
  const own = stringId(manifest);
  if (own !== null) yield [own, ["id"], null];
}

/** A metric map's ID, its readings' each before its oscillators', then its tempo maps'. */
function* metricMapIds(metricMap: unknown, path: readonly PathSegment[]): Generator<FoundId> {
  const id = stringId(metricMap);
  if (id !== null) yield [id, [...path, "id"]];
  for (const [index, reading] of entries(metricMap, "readings").entries()) {
    const at = [...path, "readings", index];
    const readingId = stringId(reading);
    if (readingId !== null) yield [readingId, [...at, "id"]];
    for (const [number, oscillator] of entries(reading, "oscillators").entries()) {
      const oscillatorId = stringId(oscillator);
      if (oscillatorId !== null) yield [oscillatorId, [...at, "oscillators", number, "id"]];
    }
  }
  for (const [index, tempoMap] of entries(metricMap, "tempo_maps").entries()) {
    const tempoId = stringId(tempoMap);
    if (tempoId !== null) yield [tempoId, [...path, "tempo_maps", index, "id"]];
  }
}

/** A string member of an object the schema has already checked. */
export function text(owner: JsonObject, key: string): string {
  return owner[key] as string;
}

/**
 * Every timeline of a manifest, at any depth, by ID; of a repeated ID the
 * first timeline in document order is kept.
 */
export function timelinesById(manifest: unknown): Map<string, JsonObject> {
  const found = new Map<string, JsonObject>();
  const visit = (timeline: JsonObject): void => {
    const id = text(timeline, "id");
    if (!found.has(id)) found.set(id, timeline);
    for (const child of entries(timeline, "children")) visit(child);
  };
  for (const root of entries(manifest, "timelines")) visit(root);
  return found;
}

/**
 * Every timeline of a manifest, at any depth, and every virtual timeline, by
 * ID: what a named timestamp, a group member or a resource may name. Of a
 * repeated ID the first in this order is kept, the timelines in document
 * order before the virtual timelines.
 */
export function axesById(manifest: unknown): Map<string, JsonObject> {
  const found = timelinesById(manifest);
  for (const entry of entries(manifest, "virtual_timelines")) {
    const id = text(entry, "id");
    if (!found.has(id)) found.set(id, entry);
  }
  return found;
}

/** The named timestamps of a manifest's `graphical` object, or none. */
export function timestampsOf(manifest: unknown): JsonObject[] {
  return entries(isJsonObject(manifest) ? manifest.graphical : undefined, "timestamps");
}

/** The elisions of a manifest's `graphical` object, or none. */
export function elisionsOf(manifest: unknown): JsonObject[] {
  return entries(isJsonObject(manifest) ? manifest.graphical : undefined, "elisions");
}

/** The named MatchStamps of a manifest's `graphical` object, or none. */
export function matchstampsOf(manifest: unknown): JsonObject[] {
  return entries(isJsonObject(manifest) ? manifest.graphical : undefined, "matchstamps");
}

/** A timeline's length, or `null` where it is not known. */
export function lengthOf(timeline: JsonObject): unknown {
  return timeline.length ?? null;
}

/** The number type of a timeline's axis: its own, or its unit's default. */
export function numberTypeOf(timeline: { unit: TimeUnit; number_type?: NumberType }): NumberType {
  return timeline.number_type ?? UNITS[timeline.unit].numberType;
}
