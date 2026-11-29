/**
 * The complete form in canonical order, remembered part by part.
 *
 * An editor completes and orders one manifest after another, each sharing
 * most of its parts, object for object, with the one before it, and
 * `canonicalOrder(complete(value))` copies and orders the whole manifest
 * every time. A `Completer` gives the same value, reading again only what it
 * has not read before: it remembers, by identity, what every part it read
 * became, so a part it read before costs a lookup, and a part that is
 * complete and in canonical order already is given back as itself.
 *
 * Completing and ordering a part reads nothing around it but its axis: a
 * timeline reads its own members and its parent's axis (its `offset` lies on
 * it), a region and a flow-control element their timeline's axis, a named
 * timestamp, an elision, a FlowMap and a metric map the axis of the one
 * timeline or virtual timeline they name, and every other part only itself.
 * Each part is remembered with the axis it was read on, and read again on another.
 * The lists are put in canonical order from their parts' sort keys, and a
 * list already in canonical order is given back as it is, since a stable
 * sort leaves it so.
 *
 * Every value a completer gives is `canonicalOrder(complete(value))` as the
 * writers write it, `dumps` for `dumps`. Each part of it that equals the
 * part of `value` in its place, members, kinds of numbers and the order of
 * keys alike, is that part of `value`; everything else is new. Where a value
 * cannot be put in canonical order (an entry of an ordered list that is no
 * object or lacks a member it is ordered by), the completer gives what
 * `canonicalOrder(complete(value))` gives, or throws its `TypeError`; a value
 * that is no object holding a `timelines` list is read that way too.
 *
 * Every part read is remembered by identity: a value given to a completer,
 * and every value it gives, must never be changed afterwards.
 */

import {
  complete,
  completeOne,
  type Kind,
  missingDefaults,
  visitMap,
  visitMetricMap,
} from "../defaults.js";
import type { CompleteManifest, LosslessManifest } from "../generated/types.js";
import {
  clone,
  isJsonObject,
  JsonFloat,
  type JsonObject,
  keysOf,
  objectFrom,
} from "../json/value.js";
import {
  ANCHOR_DISPLAY,
  byCoordinate,
  byElision,
  byExtent,
  byId,
  byOffset,
  byPlace,
  byTimestamp,
  canonicalOrder,
  compareKeys,
  ELISION_DISPLAY,
  orderDisplay,
  orderMembers,
  type SortKey,
  sortBy,
  TIMESTAMP_DISPLAY,
} from "./order.js";
import {
  type Axis,
  axisOf,
  namedAxes,
  respellChunks,
  respellElision,
  respellFlowControl,
  respellMetricMap,
  respellRegion,
  respellTimelineMembers,
  respellTimestamp,
  respellVirtual,
} from "./spelling.js";

/** Completes values into their complete form in canonical order, remembering every part it read. */
export interface Completer {
  /**
   * `canonicalOrder(complete(value))`, every part of it equal to the part of
   * `value` in its place being that part; a part read before is given as it
   * was given then.
   *
   * @throws {TypeError} where `canonicalOrder` throws.
   */
  completeOrdered(value: LosslessManifest): CompleteManifest;
  /** Any other value as `canonicalOrder(complete(value))` gives it, read alike. */
  completeOrdered<T>(value: T): T;
}

/**
 * A new completer (`Completer`). It remembers every part of the values it
 * read, by identity: a value given to it, and every value it gives, must
 * never be changed afterwards. What it remembers of a value goes when the
 * value does.
 */
export function createCompleter(): Completer {
  const reading = new Reading();
  function completeOrdered(value: LosslessManifest): CompleteManifest;
  function completeOrdered<T>(value: T): T;
  function completeOrdered(value: unknown): unknown {
    try {
      return reading.manifest(value);
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
      return canonicalOrder(complete(value));
    }
  }
  return { completeOrdered };
}

/** The axis a part was read on, `undefined` where it reads none or names no one timeline. */
type Context = Axis | undefined;

/** What each part became, by identity, with the axis it was read on. */
class Memo {
  readonly #made = new WeakMap<object, { readonly context: Context; readonly made: JsonObject }>();

  get(value: JsonObject, context: Context): JsonObject | undefined {
    const known = this.#made.get(value);
    return known !== undefined && known.context === context ? known.made : undefined;
  }

  /** Remember that `value` became `made`, and that `made` stays itself. */
  set(value: JsonObject, context: Context, made: JsonObject): JsonObject {
    this.#made.set(value, { context, made });
    if (made !== value) this.#made.set(made, { context, made });
    return made;
  }
}

/**
 * Whether two values are the same JSON value as `loads` reads it: numbers of
 * the same kind (`2.0` is no `2`), lists with the same items in the same
 * order, objects with the same keys in the same order and the same members.
 */
function same(left: unknown, right: unknown): boolean {
  if (Object.is(left, right)) return true;
  if (left instanceof JsonFloat || right instanceof JsonFloat) {
    return (
      left instanceof JsonFloat && right instanceof JsonFloat && Object.is(left.value, right.value)
    );
  }
  if (Array.isArray(left)) {
    return (
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((item, index) => same(item, right[index]))
    );
  }
  if (!isJsonObject(left) || !isJsonObject(right)) return false;
  const keys = keysOf(left);
  const others = keysOf(right);
  return (
    keys.length === others.length &&
    keys.every((key, index) => key === others[index] && same(left[key], right[key]))
  );
}

/** A shallow copy of an object, its keys in their order. */
function shallow(value: JsonObject): JsonObject {
  return objectFrom(keysOf(value).map((key) => [key, value[key]]));
}

/**
 * `made`, a shallow copy of `value` that may hold new members and members
 * added after the others, or `value` itself where it holds no other key and
 * every member is the member of `value`.
 */
function keptOr(value: JsonObject, made: JsonObject): JsonObject {
  const keys = keysOf(value);
  if (keysOf(made).length !== keys.length) return made;
  return keys.every((key) => Object.is(made[key], value[key])) ? value : made;
}

/** Add to `owner`, a copy, the members the complete form adds to an object of `kind`. */
function withDefaults(owner: JsonObject, kind: Kind): void {
  for (const [key, member] of missingDefaults(owner, kind)) owner[key] = member;
}

/**
 * The items of a list, each made by `each`, in canonical order by `keyOf`:
 * `items` itself where every item is its own and in place, a new list
 * otherwise. A member that is no list is left as it is.
 *
 * @throws {TypeError} if an item is no object or `keyOf` cannot read it.
 */
function ordered(
  items: unknown,
  where: string,
  each: (item: JsonObject) => JsonObject,
  keyOf: (entry: JsonObject, where: string) => SortKey[],
): unknown {
  if (!Array.isArray(items)) return items;
  const made = items.map((item) => {
    if (!isJsonObject(item)) throw new TypeError(`${where} holds an entry that is not an object`);
    return each(item);
  });
  let previous: SortKey[] | undefined;
  let sorted = true;
  for (const item of made) {
    const key = keyOf(item, where);
    if (previous !== undefined && compareKeys(previous, key) > 0) sorted = false;
    previous = key;
  }
  if (!sorted) sortBy(made, where, keyOf);
  return made.every((item, index) => item === items[index]) ? items : made;
}

/** The reading of manifests into their complete form in canonical order, part by part. */
class Reading {
  readonly #timelines = new Memo();
  readonly #regions = new Memo();
  readonly #flow = new Memo();
  readonly #maps = new Memo();
  readonly #groups = new Memo();
  readonly #measureMaps = new Memo();
  readonly #flowMaps = new Memo();
  readonly #virtual = new Memo();
  readonly #metricMaps = new Memo();
  readonly #timestamps = new Memo();
  readonly #matchstamps = new Memo();
  readonly #elisions = new Memo();
  readonly #manifests = new Memo();

  /**
   * A small part, copied whole and finished by `finish`, which changes the
   * copy in place; `value` itself where the finished copy equals it.
   */
  #part(memo: Memo, value: JsonObject, context: Context, finish: (copy: JsonObject) => void) {
    const known = memo.get(value, context);
    if (known !== undefined) return known;
    const copy = clone(value);
    finish(copy);
    return memo.set(value, context, same(copy, value) ? value : copy);
  }

  #timeline(value: JsonObject, offsetAxis: Axis | undefined): JsonObject {
    const known = this.#timelines.get(value, offsetAxis);
    if (known !== undefined) return known;
    const own = axisOf(value);
    const made = shallow(value);
    respellTimelineMembers(made, offsetAxis);
    for (const key of ["offset", "length"]) {
      if (Object.hasOwn(made, key) && same(made[key], value[key])) made[key] = value[key];
    }
    if (Object.hasOwn(value, "children")) {
      made.children = ordered(
        value.children,
        "children",
        (child) => this.#timeline(child, own),
        byOffset,
      );
    }
    if (Object.hasOwn(value, "conversion_maps")) {
      made.conversion_maps = ordered(
        value.conversion_maps,
        "conversion_maps",
        (map) => this.#part(this.#maps, map, undefined, (copy) => visitMap(copy, completeOne)),
        byId,
      );
    }
    if (Object.hasOwn(value, "regions")) {
      made.regions = ordered(
        value.regions,
        "regions",
        (region) =>
          this.#part(this.#regions, region, own, (copy) => {
            respellRegion(copy, own);
            completeOne(copy, "region");
          }),
        byExtent,
      );
    }
    if (Object.hasOwn(value, "flow_control")) {
      made.flow_control = ordered(
        value.flow_control,
        "flow_control",
        (entry) =>
          this.#part(this.#flow, entry, own, (copy) => {
            respellFlowControl(copy, own);
            completeOne(copy, "flow_control_element");
            const { targets } = copy;
            if (!Array.isArray(targets)) return;
            for (const target of targets) {
              if (isJsonObject(target)) completeOne(target, "jump_destination");
            }
            sortBy(targets, "targets", byPlace);
          }),
        byCoordinate,
      );
    }
    withDefaults(made, "timeline");
    return this.#timelines.set(value, offsetAxis, keptOr(value, made));
  }

  #graphicalOf(value: JsonObject, axisNamed: (id: unknown) => Axis | undefined): JsonObject {
    const made = shallow(value);
    withDefaults(made, "graphical");
    made.timestamps = ordered(
      made.timestamps,
      "graphical.timestamps",
      (timestamp) => {
        const axis = axisNamed(timestamp.timeline);
        return this.#part(this.#timestamps, timestamp, axis, (copy) => {
          if (axis !== undefined) respellTimestamp(copy, axis);
          orderDisplay(copy, TIMESTAMP_DISPLAY);
          completeOne(copy, copy.matchstamp === true ? "match_timestamp" : "timestamp");
        });
      },
      byTimestamp,
    );
    made.matchstamps = ordered(
      made.matchstamps,
      "graphical.matchstamps",
      (matchstamp) =>
        this.#part(this.#matchstamps, matchstamp, undefined, (copy) => {
          const anchors = copy.alignment_anchors;
          if (!Array.isArray(anchors)) return;
          for (const anchor of anchors) {
            if (!isJsonObject(anchor)) continue;
            orderDisplay(anchor, ANCHOR_DISPLAY);
            completeOne(anchor, "alignment_anchor");
          }
          sortBy(anchors, "alignment_anchors", byId);
        }),
      byId,
    );
    made.elisions = ordered(
      made.elisions,
      "graphical.elisions",
      (elision) => {
        const axis = axisNamed(elision.timeline);
        return this.#part(this.#elisions, elision, axis, (copy) => {
          if (axis !== undefined) respellElision(copy, axis);
          orderDisplay(copy, ELISION_DISPLAY);
          completeOne(copy, "elision");
        });
      },
      byElision,
    );
    return keptOr(value, made);
  }

  /**
   * The complete form in canonical order of `value`, a manifest holding a
   * `timelines` list, else of any other value as `canonicalOrder(complete(value))` gives it.
   */
  manifest(value: unknown): unknown {
    if (!isJsonObject(value) || !Array.isArray(value.timelines)) {
      return canonicalOrder(complete(value));
    }
    const known = this.#manifests.get(value, undefined);
    if (known !== undefined) return known;
    const made = shallow(value);
    made.timelines = ordered(
      value.timelines,
      "timelines",
      (timeline) => this.#timeline(timeline, undefined),
      byId,
    );
    const axisNamed = namedAxes(value, namedTimelines(value));
    // Each list of the manifest ordered by id: its key, the memo of its entries (none where an
    // entry is kept as it is), whether an entry is respelled on the axis of the timeline it
    // names, and what finishes a copy of an entry, given that axis (`undefined` where the
    // entry names no one timeline, and is left as `respell` leaves it).
    const lists: readonly [
      string,
      Memo | undefined,
      boolean,
      (copy: JsonObject, axis: Context) => void,
    ][] = [
      [
        "groups",
        this.#groups,
        false,
        (copy) => {
          completeOne(copy, "group");
          orderMembers(copy, "group");
        },
      ],
      ["measure_maps", this.#measureMaps, false, (copy) => completeOne(copy, "measure_map")],
      // A resource has no defaults and holds no list in canonical order.
      ["resources", undefined, false, () => {}],
      [
        "flow_maps",
        this.#flowMaps,
        true,
        (copy, axis) => {
          completeOne(copy, "flow_map");
          if (axis !== undefined) respellChunks(copy, axis);
        },
      ],
      [
        "virtual_timelines",
        this.#virtual,
        false,
        (copy) => {
          completeOne(copy, "virtual_timeline");
          respellVirtual(copy);
        },
      ],
      [
        "metric_maps",
        this.#metricMaps,
        true,
        (copy, axis) => {
          visitMetricMap(copy, completeOne);
          if (axis !== undefined) respellMetricMap(copy, axis);
        },
      ],
    ];
    for (const [key, memo, named, finish] of lists) {
      if (!Object.hasOwn(value, key)) continue;
      made[key] = ordered(
        value[key],
        key,
        (entry) => {
          if (memo === undefined) return entry;
          const axis = named ? axisNamed(entry.timeline) : undefined;
          return this.#part(memo, entry, axis, (copy) => finish(copy, axis));
        },
        byId,
      );
    }
    const { graphical } = value;
    if (isJsonObject(graphical)) made.graphical = this.#graphicalOf(graphical, axisNamed);
    withDefaults(made, "manifest");
    return this.#manifests.set(value, undefined, keptOr(value, made));
  }
}

/**
 * The IDs of timelines a manifest's named timestamps, elisions, FlowMaps and
 * metric maps name, the parts respelled on the axis of the timeline they name.
 */
function namedTimelines(manifest: JsonObject): Set<string> {
  const named = new Set<string>();
  const note = (holders: unknown): void => {
    if (!Array.isArray(holders)) return;
    for (const holder of holders) {
      if (isJsonObject(holder) && typeof holder.timeline === "string") named.add(holder.timeline);
    }
  };
  const { graphical } = manifest;
  if (isJsonObject(graphical)) {
    note(graphical.timestamps);
    note(graphical.elisions);
  }
  note(manifest.flow_maps);
  note(manifest.metric_maps);
  return named;
}
