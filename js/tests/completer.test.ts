import { describe, expect, expectTypeOf, it } from "vitest";
import type { CompleteManifest, LosslessManifest } from "../src/index.js";
import {
  type Completer,
  canonicalOrder,
  compactJson,
  complete,
  createCompleter,
  isJsonObject,
  JsonFloat,
  keysOf,
  loads,
} from "../src/index.js";
import type { JsonObject } from "../src/json/value.js";
import { fixtureFiles, fixtureText, rejectionCase, rejectionFileNames } from "./fixtures.js";

/**
 * A value as text, as `compactJson` writes it but for every value a rejection case holds (an
 * infinity, `undefined`): the order of keys and items and the kind of every number kept.
 */
function text(value: unknown): string {
  if (value instanceof JsonFloat) return `${Object.is(value.value, -0) ? "-0" : value.value}.0`;
  if (typeof value === "bigint") return `${value}`;
  if (typeof value === "number") return Object.is(value, -0) ? "-0" : `${value}`;
  if (Array.isArray(value)) return `[${value.map(text).join(",")}]`;
  if (isJsonObject(value)) {
    return `{${keysOf(value)
      .map((key) => `${JSON.stringify(key)}:${text(value[key])}`)
      .join(",")}}`;
  }
  return value === undefined ? "undefined" : JSON.stringify(value);
}

/** What a reading gave: the value as text, or the `TypeError`'s message. */
function outcome(read: () => unknown): string {
  try {
    return text(read());
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    return `TypeError: ${error.message}`;
  }
}

/** Whether the completer's outcome of `value` is the oracle's. */
function expectAgreement(completer: Completer, value: unknown): void {
  const whole = outcome(() => canonicalOrder(complete(value)));
  expect(outcome(() => completer.completeOrdered(value))).toBe(whole);
}

const manifests = fixtureFiles();

/** A completer that has read every fixture. */
function acquainted(): Completer {
  const completer = createCompleter();
  for (const name of manifests) completer.completeOrdered(loads(fixtureText(name)));
  return completer;
}

type Path = readonly (string | number)[];

/**
 * `value` with the member at `path` given by `change` (`undefined` removes
 * it), every object and list on the way copied and every other part shared.
 */
function changedAt(value: unknown, path: Path, change: (member: unknown) => unknown): unknown {
  const [step, ...rest] = path;
  if (step === undefined) return change(value);
  if (Array.isArray(value) && typeof step === "number") {
    return value.map((item, index) => (index === step ? changedAt(item, rest, change) : item));
  }
  if (isJsonObject(value) && typeof step === "string") {
    const member = changedAt(value[step], rest, change);
    const copy: JsonObject = {};
    for (const key of Object.keys(value)) {
      if (key !== step) copy[key] = value[key];
      else if (member !== undefined) copy[key] = member;
    }
    if (!Object.hasOwn(value, step) && member !== undefined) copy[step] = member;
    return copy;
  }
  throw new Error(`nothing at ${String(step)}`);
}

/** The lists of a manifest holding its elements, each with the path to it. */
function listsOf(manifest: JsonObject): [string, Path, unknown[]][] {
  const found: [string, Path, unknown[]][] = [];
  const add = (kind: string, path: Path, list: unknown) => {
    if (Array.isArray(list)) found.push([kind, path, list]);
  };
  const visit = (timeline: unknown, path: Path) => {
    if (!isJsonObject(timeline)) return;
    for (const kind of ["children", "regions", "flow_control", "conversion_maps"]) {
      add(kind, [...path, kind], timeline[kind]);
    }
    const children = timeline.children;
    if (Array.isArray(children)) {
      for (const [index, child] of children.entries()) visit(child, [...path, "children", index]);
    }
  };
  add("timelines", ["timelines"], manifest.timelines);
  const roots = manifest.timelines;
  if (Array.isArray(roots)) {
    for (const [index, root] of roots.entries()) visit(root, ["timelines", index]);
  }
  for (const kind of [
    "groups",
    "measure_maps",
    "resources",
    "flow_maps",
    "virtual_timelines",
    "metric_maps",
  ]) {
    add(kind, [kind], manifest[kind]);
  }
  const { graphical } = manifest;
  if (isJsonObject(graphical)) {
    for (const kind of ["timestamps", "matchstamps", "elisions"]) {
      add(kind, ["graphical", kind], graphical[kind]);
    }
  }
  return found;
}

/** The elements of a manifest by kind, each with its path; a root and a child are both timelines. */
function elementsOf(manifest: JsonObject): Map<string, [Path, JsonObject][]> {
  const found = new Map<string, [Path, JsonObject][]>();
  for (const [list, path, items] of listsOf(manifest)) {
    const kind = list === "children" || list === "timelines" ? "timeline" : list;
    for (const [index, item] of items.entries()) {
      if (isJsonObject(item))
        found.set(kind, [...(found.get(kind) ?? []), [[...path, index], item]]);
    }
  }
  return found;
}

/**
 * `value` with every number spelled otherwise, a timeline's `children` and every `id` kept: an
 * integer as the float of its value, an integral float as the integer, a Fraction pair with
 * both members doubled; respelling gives each back where its axis selects the first spelling.
 */
function unspelled(value: unknown): unknown {
  if (value instanceof JsonFloat) return Number.isSafeInteger(value.value) ? value.value : value;
  if (typeof value === "number") return Number.isInteger(value) ? new JsonFloat(value) : value;
  if (Array.isArray(value)) {
    const [numerator, denominator] = value;
    if (value.length === 2 && Number.isInteger(numerator) && Number.isInteger(denominator)) {
      return [(numerator as number) * 2, (denominator as number) * 2];
    }
    return value.map(unspelled);
  }
  if (!isJsonObject(value)) return value;
  const copy: JsonObject = {};
  for (const key of Object.keys(value)) {
    copy[key] = key === "children" || key === "id" ? value[key] : unspelled(value[key]);
  }
  return copy;
}

/**
 * Every edit of `manifest`: of each element, each member removed, each
 * member given the next element of the same kind's value of it where the
 * two differ, and every number spelled otherwise (`unspelled`); and each
 * list of elements reversed.
 */
function editsOf(manifest: JsonObject): unknown[] {
  const edits: unknown[] = [];
  for (const elements of elementsOf(manifest).values()) {
    elements.forEach(([path, element], index) => {
      edits.push(changedAt(manifest, path, unspelled));
      const [, next] = elements[(index + 1) % elements.length] ?? [path, element];
      for (const key of Object.keys(element)) {
        edits.push(changedAt(manifest, [...path, key], () => undefined));
        const other = next[key];
        if (other !== undefined && compactJson(other) !== compactJson(element[key])) {
          edits.push(changedAt(manifest, [...path, key], () => other));
        }
      }
    });
  }
  for (const [, path, items] of listsOf(manifest)) {
    if (items.length > 1) edits.push(changedAt(manifest, path, () => [...items].reverse()));
  }
  return edits;
}

/** Whether `value` is a number of any kind, or a Fraction pair. */
function isNumeric(value: unknown): boolean {
  if (value instanceof JsonFloat || typeof value === "number" || typeof value === "bigint") {
    return true;
  }
  return (
    Array.isArray(value) &&
    value.length === 2 &&
    value.every((member) => typeof member === "number" && Number.isInteger(member))
  );
}

/** The path to every number and Fraction pair in `value`, below `path`. */
function numbersIn(value: unknown, path: Path): Path[] {
  if (isNumeric(value)) return [path];
  if (Array.isArray(value))
    return value.flatMap((item, index) => numbersIn(item, [...path, index]));
  if (!isJsonObject(value)) return [];
  return keysOf(value).flatMap((key) => numbersIn(value[key], [...path, key]));
}

/** The path to every layer of a metric map's meters and hypermeters, below `path`. */
function layersIn(metricMap: JsonObject, path: Path): [Path, JsonObject][] {
  const found: [Path, JsonObject][] = [];
  for (const member of ["meters", "hypermeters"]) {
    const definitions = metricMap[member];
    if (!isJsonObject(definitions)) continue;
    for (const name of keysOf(definitions)) {
      const layers = (definitions[name] as JsonObject).layers as JsonObject[];
      for (const [index, layer] of layers.entries()) {
        found.push([[...path, member, name, "layers", index], layer]);
      }
    }
  }
  return found;
}

/**
 * `manifest` with every position its metric maps state as a number (an oscillator's `from`, a
 * tempo entry's `at`, an item of a tempo map's `times`) given as `position`.
 */
function withPositions(manifest: JsonObject, position: unknown): JsonObject {
  let edited: unknown = manifest;
  for (const [index, metricMap] of (manifest.metric_maps as JsonObject[]).entries()) {
    for (const at of numbersIn(metricMap, ["metric_maps", index])) {
      const [last, before] = [at.at(-1), at.at(-2)];
      if (last === "from" || last === "at" || before === "times") {
        edited = changedAt(edited, at, () => position);
      }
    }
  }
  return edited as JsonObject;
}

/** The fixtures holding `metric_maps`. */
const metricFixtures = manifests.filter((name) =>
  Array.isArray((loads(fixtureText(name)) as JsonObject).metric_maps),
);

describe("a completer that remembers", () => {
  it("completes and orders every fixture and its minimal twin as the oracle does", () => {
    const completer = createCompleter();
    for (const name of manifests) {
      const value = loads(fixtureText(name));
      expectAgreement(completer, value);
      const made = completer.completeOrdered(value);
      if (name.endsWith(".minimal")) {
        expect(made).not.toBe(value);
        expect(completer.completeOrdered(made)).toBe(made);
      } else {
        expect(made).toBe(value);
      }
      expect(completer.completeOrdered(value)).toBe(made);
    }
  });

  it("reads every shared rejection case as the oracle does", () => {
    const completer = acquainted();
    for (const name of rejectionFileNames()) {
      expectAgreement(completer, rejectionCase(name).manifest);
    }
  });

  it.each(manifests)("reads every edit of %s as the oracle does", { timeout: 300_000 }, (name) => {
    const fixture = loads(fixtureText(name)) as JsonObject;
    const completer = createCompleter();
    const before = completer.completeOrdered(fixture) as JsonObject;
    const edits = editsOf(fixture);
    expect(edits.length).toBeGreaterThan(0);
    for (const edit of edits) {
      expectAgreement(completer, edit);
      if (name.endsWith(".minimal")) continue;
      // Every root the edit did not copy is given back as itself: the fixture is complete and
      // in canonical order.
      const kept = (fixture.timelines as unknown[]).filter((root) =>
        ((edit as JsonObject).timelines as unknown[]).includes(root),
      );
      let made: JsonObject;
      try {
        made = completer.completeOrdered(edit) as JsonObject;
      } catch {
        continue;
      }
      for (const root of kept) expect((made.timelines as unknown[]).includes(root)).toBe(true);
    }
    expect(completer.completeOrdered(fixture)).toBe(before);
  });

  it("is typed as completeManifest for a manifest, and keeps any other value's type", () => {
    const completer = createCompleter();
    const manifest = loads(fixtureText("bare.minimal")) as LosslessManifest;
    expectTypeOf(completer.completeOrdered(manifest)).toEqualTypeOf<CompleteManifest>();
    expectTypeOf(completer.completeOrdered({ timelines: [] as JsonObject[] })).toEqualTypeOf<{
      timelines: JsonObject[];
    }>();
    expect(compactJson(completer.completeOrdered(manifest))).toBe(
      compactJson(canonicalOrder(complete(manifest))),
    );
  });

  it("does not read again what it read", () => {
    const value = loads(fixtureText("bare.minimal")) as JsonObject;
    const completer = createCompleter();
    const made = compactJson(completer.completeOrdered(value));
    const [root] = value.timelines as JsonObject[];
    if (root === undefined) throw new Error("bare holds a root");
    root.name = "changed in place";
    expect(compactJson(completer.completeOrdered(value))).toBe(made);
    expect(outcome(() => canonicalOrder(complete(value)))).not.toBe(made);
    expectAgreement(createCompleter(), value);
  });

  it("covers the bundle of metric maps and its minimal twin", () => {
    expect(metricFixtures).toEqual([
      "bundles/bundle_metric_maps",
      "bundles/bundle_metric_maps.minimal",
    ]);
  });

  it.each(metricFixtures)(
    "reads every edit inside a metric map of %s as the oracle does",
    (name) => {
      const fixture = loads(fixtureText(name)) as JsonObject;
      const completer = createCompleter();
      expectAgreement(completer, fixture);
      const before = completer.completeOrdered(fixture) as JsonObject;
      const given = before.metric_maps as JsonObject[];
      const metricMaps = fixture.metric_maps as JsonObject[];
      for (const [index, metricMap] of metricMaps.entries()) {
        const path = ["metric_maps", index];
        const edits = numbersIn(metricMap, path).flatMap((at) => [
          changedAt(fixture, at, unspelled),
          changedAt(fixture, at, () => 2),
          changedAt(fixture, at, () => [4, 2]),
        ]);
        for (const [at, layer] of layersIn(metricMap, path)) {
          const weight = Object.hasOwn(layer, "weight") ? undefined : new JsonFloat(1);
          edits.push(changedAt(fixture, [...at, "weight"], () => weight));
        }
        for (const edit of edits) {
          expectAgreement(completer, edit);
          const made = (completer.completeOrdered(edit) as JsonObject).metric_maps as JsonObject[];
          for (const [other, kept] of given.entries()) {
            if (other !== index) expect(made[other]).toBe(kept);
          }
        }
      }
    },
  );

  it.each(metricFixtures)(
    "reads every edit beside the metric maps of %s as the oracle does",
    (name) => {
      const fixture = loads(fixtureText(name)) as JsonObject;
      for (const position of [undefined, 2, [4, 2]]) {
        const base = position === undefined ? fixture : withPositions(fixture, position);
        const completer = createCompleter();
        expectAgreement(completer, base);
        const before = completer.completeOrdered(base) as JsonObject;
        const kept = before.metric_maps as JsonObject[];
        for (const index of (base.timelines as JsonObject[]).keys()) {
          const renamed = changedAt(base, ["timelines", index, "name"], () => "renamed");
          expectAgreement(completer, renamed);
          const made = (completer.completeOrdered(renamed) as JsonObject).metric_maps;
          expect((made as JsonObject[]).every((map, at) => map === kept[at])).toBe(true);
        }
        // A part is remembered on the axis it was read on last, so the changed axes come after
        // the renames: reading a metric map again on its first axis gives an equal value, not
        // the same object, where the fixture is not complete.
        for (const [index, root] of (before.timelines as JsonObject[]).entries()) {
          for (const numberType of ["int", "float", "fraction"]) {
            if (numberType === root.number_type) continue;
            expectAgreement(
              completer,
              changedAt(base, ["timelines", index, "number_type"], () => numberType),
            );
          }
        }
      }
    },
  );
});
