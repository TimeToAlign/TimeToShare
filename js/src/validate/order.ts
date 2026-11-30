import { isJsonObject, type JsonObject } from "../json/value.js";
import { compareCodePoints } from "../serialization/text.js";
import { entries, type PathSegment, SchemaValidationError } from "./diagnostics.js";

/**
 * Yield each entry of `order` that `expected` lacks, then each entry of
 * `required` (all of `expected` where it is absent) that `order` lacks, in the
 * order of `expected`.
 */
function* listingProblems(
  code: "display_order" | "band_order",
  order: readonly string[],
  expected: readonly string[],
  path: readonly PathSegment[],
  stranger: (entry: string) => string,
  missing: (item: string) => string,
  required: readonly string[] = expected,
): Generator<SchemaValidationError> {
  const wanted = new Set(expected);
  const listed = new Set(order);
  const needed = new Set(required);
  for (const [index, entry] of order.entries()) {
    if (!wanted.has(entry)) {
      yield new SchemaValidationError(code, [...path, index], stranger(entry));
    }
  }
  for (const item of expected) {
    if (needed.has(item) && !listed.has(item)) {
      yield new SchemaValidationError(code, path, missing(item));
    }
  }
}

function* displayOrderProblems(
  group: JsonObject,
  order: readonly string[],
  path: readonly PathSegment[],
): Generator<SchemaValidationError> {
  const id = `'${group.id}'`;
  yield* listingProblems(
    "display_order",
    order,
    group.members as string[],
    path,
    (entry) => `'${entry}' is not a member of group ${id}`,
    (member) => `member '${member}' of group ${id} is missing`,
  );
}

/** The band order of a root without an entry: `line` and the five facets. */
const DEFAULT_BAND_ORDER: readonly string[] = [
  "children",
  "conversion_maps",
  "line",
  "markers",
  "regions",
  "flow_control",
];

/**
 * A band order lists `line` and any of the five facets, each once; a facet it
 * leaves out takes its place from the order the timeline follows without an
 * entry.
 */
function* bandOrderProblems(
  timeline: string,
  order: readonly string[],
  path: readonly PathSegment[],
): Generator<SchemaValidationError> {
  const id = `'${timeline}'`;
  yield* listingProblems(
    "band_order",
    order,
    DEFAULT_BAND_ORDER,
    path,
    (entry) => `'${entry}' is not 'line' or a facet, in the band order of ${id}`,
    (item) => `'${item}' is missing from the band order of ${id}`,
    ["line"],
  );
}

/**
 * The items of the manifest's block: its groups, its ungrouped roots (a root
 * no group names as a member and that contains no member) and the virtual
 * timelines no group names. `parents` maps every timeline ID to its parent's
 * ID (`null` for a root) and `virtual` holds every virtual timeline ID.
 */
export function bundleItems(
  manifest: JsonObject,
  parents: ReadonlyMap<string, string | null>,
  virtual: ReadonlySet<string>,
): Set<string> {
  const groups = entries(manifest, "groups");
  const named = new Set(groups.flatMap((group) => group.members as string[]));
  const grouped = new Set<string>();
  for (const member of named) {
    if (!parents.has(member)) continue;
    let root = member;
    for (let parent = parents.get(root); parent != null; parent = parents.get(root)) root = parent;
    grouped.add(root);
  }
  const items = new Set(groups.map((group) => group.id as string));
  for (const root of entries(manifest, "timelines")) {
    if (!grouped.has(root.id as string)) items.add(root.id as string);
  }
  for (const entry of virtual) if (!named.has(entry)) items.add(entry);
  return items;
}

/**
 * Yield unknown order keys, display-order, band-order and item-order problems,
 * and then the problems of the stacks (`stackProblems`).
 * The item order, the entry keyed by the manifest's own ID, lists items of
 * the manifest's block (`bundleItems`), each once, any subset of them.
 *
 * `timelines` maps every timeline ID to its parent's ID, `virtual` every virtual timeline ID
 * and `firstGroup` the index of the first group of each group ID, as the
 * identity rules collected them. A virtual timeline's entry is a band order.
 */
export function* orderProblems(
  manifest: JsonObject,
  timelines: ReadonlyMap<string, string | null>,
  virtual: ReadonlySet<string>,
  firstGroup: ReadonlyMap<string, number>,
): Generator<SchemaValidationError> {
  const groups = entries(manifest, "groups");
  const graphical = isJsonObject(manifest.graphical) ? manifest.graphical : {};
  const orders = isJsonObject(graphical.order) ? (graphical.order as Record<string, string[]>) : {};
  for (const key of Object.keys(orders).sort(compareCodePoints)) {
    const path = ["graphical", "order", key];
    const order = orders[key] ?? [];
    const index = firstGroup.get(key);
    if (index !== undefined) {
      yield* displayOrderProblems(groups[index] as JsonObject, order, path);
    } else if (timelines.has(key) || virtual.has(key)) {
      yield* bandOrderProblems(key, order, path);
    } else if (key === manifest.id) {
      const items = bundleItems(manifest, timelines, virtual);
      for (const [index, entry] of order.entries()) {
        if (!items.has(entry)) {
          yield new SchemaValidationError(
            "item_order",
            [...path, index],
            `'${entry}' is not an item of the bundle '${key}'`,
          );
        }
      }
    } else {
      yield new SchemaValidationError(
        "order_key",
        path,
        `'${key}' names no group, timeline or virtual timeline of this manifest`,
      );
    }
  }
  yield* stackProblems(manifest, timelines, virtual);
}

/**
 * Yield each entry of `graphical.stacks` that is no item of the manifest's
 * block (`bundleItems`), then, in the same pass, each item met a second time,
 * within a stack or across stacks, at that occurrence.
 */
export function* stackProblems(
  manifest: JsonObject,
  timelines: ReadonlyMap<string, string | null>,
  virtual: ReadonlySet<string>,
): Generator<SchemaValidationError> {
  const graphical = isJsonObject(manifest.graphical) ? manifest.graphical : {};
  const stacks = Array.isArray(graphical.stacks) ? (graphical.stacks as string[][]) : [];
  if (stacks.length === 0) return;
  const items = bundleItems(manifest, timelines, virtual);
  const seen = new Set<string>();
  for (const [index, stack] of stacks.entries()) {
    for (const [position, entry] of stack.entries()) {
      const path = ["graphical", "stacks", index, position];
      if (!items.has(entry)) {
        yield new SchemaValidationError(
          "stack_item",
          path,
          `'${entry}' is not an item of the manifest's block`,
        );
      } else if (seen.has(entry)) {
        yield new SchemaValidationError("stack_item", path, `'${entry}' is in more than one stack`);
      }
      seen.add(entry);
    }
  }
}
