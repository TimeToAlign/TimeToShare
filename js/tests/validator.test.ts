import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { schema } from "../src/generated/schema.js";
import {
  compactJson,
  createValidator,
  isJsonObject,
  loads,
  type Validator,
  validate,
  withBareIds,
  withFileIds,
} from "../src/index.js";
import type { JsonObject } from "../src/json/value.js";
import { SchemaMemory } from "../src/validate/incremental.js";
import {
  fixtureFiles,
  fixtureText,
  rejectionCase,
  rejectionFileNames,
  repositoryRoot,
} from "./fixtures.js";

/** What a check gave: `accepted`, or the error's name, code, path, detail and message. */
function outcome(check: () => void): string {
  try {
    check();
    return "accepted";
  } catch (error) {
    if (!(error instanceof Error)) throw error;
    const { code, path, detail } = error as Error & Record<string, unknown>;
    return JSON.stringify([error.name, code, path, detail, error.message]);
  }
}

/** Whether the validator's outcome of `value` is `validate`'s. */
function expectAgreement(validator: Validator, value: unknown): void {
  const whole = outcome(() => validate(value));
  expect(outcome(() => validator.validate(value))).toBe(whole);
}

const manifests = fixtureFiles();
const complete = manifests.filter((name) => !name.endsWith(".minimal"));

/** How many edits `editsOf` makes of each complete fixture. */
const EDITS: Readonly<Record<string, number>> = {
  bare: 12,
  "bundles/bundle_arranged_conflict": 51,
  "bundles/bundle_arranged_roots": 169,
  "bundles/bundle_elided_layerit": 224,
  "bundles/bundle_elisions_stored": 124,
  "bundles/bundle_free_ids": 54,
  "bundles/bundle_groupstamp_shared_member": 51,
  "bundles/bundle_matchstamp_cards": 71,
  "bundles/bundle_matchstamp_groupstamp": 71,
  "bundles/bundle_matchstamps": 49,
  "bundles/bundle_metric_maps": 74,
  "bundles/bundle_mixed": 199,
  "bundles/bundle_resources": 34,
  "bundles/bundle_shared_member": 51,
  "bundles/bundle_shared_parent": 364,
  "bundles/bundle_ungrouped": 164,
  "bundles/corpus_ieee1599": 308,
  "bundles/corpus_listen_here": 30,
  "bundles/corpus_matchfile": 73,
  "bundles/corpus_mpm": 128,
  "bundles/corpus_parangonada": 251,
  "bundles/corpus_tilia": 98,
  child_flow_control: 60,
  child_jumps: 67,
  contiguous: 67,
  continuous_graphical: 49,
  continuous_logical: 49,
  continuous_physical: 49,
  conversion_maps__maps_quarters: 134,
  conversion_maps__maps_samples: 19,
  conversion_maps__maps_seconds: 19,
  conversion_maps__maps_ticks: 19,
  conversion_maps__maps_whole_notes: 18,
  corpus_audio_audio: 19,
  corpus_midi_score_midi: 43,
  corpus_parangonar_parangonada__score_dlt_1: 19,
  corpus_score_ms3: 326,
  corpus_supra_iiif: 12,
  css_pixels: 49,
  discrete_graphical: 49,
  discrete_logical: 49,
  discrete_physical: 49,
  "flow/da_capo_al_fine": 35,
  "flow/dal_segno_al_coda": 54,
  "flow/flow_map_by_hand": 52,
  "flow/loop": 31,
  "flow/ossia": 76,
  "flow/repairs": 59,
  "flow/repeat_end_and_dal_segno": 42,
  "flow/sections": 55,
  "flow/sonata_exposition": 83,
  "flow/switched_card": 83,
  "flow/virtual_cards": 83,
  "flow/volta_passes": 70,
  flow_control: 72,
  "groups/corpus_tilia": 98,
  "groups/group_child_member": 54,
  "groups/group_child_member_stamps": 54,
  "groups/group_elided_inside": 89,
  "groups/group_elided_members": 89,
  "groups/group_grandchild": 72,
  "groups/group_grandchild_parent_on_top": 72,
  "groups/group_groupstamp": 58,
  "groups/group_groupstamp_child_member": 54,
  "groups/group_measure_map": 54,
  "groups/group_number_types": 51,
  "groups/group_parent_both": 54,
  "groups/group_parent_exact": 53,
  "groups/group_parent_right": 54,
  "groups/group_parents_mixed": 151,
  "groups/group_styled": 103,
  "groups/group_unknown_length": 39,
  "groups/switched_frame": 109,
  "groups/virtual_member": 109,
  joint_rows: 177,
  label_float_rounding: 12,
  locked_root: 33,
  map: 59,
  map_band_order_subset: 59,
  map_child_band_order: 59,
  map_root_band_order: 59,
  map_row_moved: 84,
  map_row_siblings: 92,
  map_row_subslots: 94,
  named_without_id: 12,
  negative_offset: 13,
  nested: 50,
  segment_children: 200,
  segment_line: 148,
  segment_pages: 83,
  segment_pages_accolades: 374,
  segment_pages_locked: 85,
  segment_pages_mixed: 210,
  skeleton_ordinals: 514,
  "statements/djset_segment": 43,
  "statements/layerit_recording": 90,
  "statements/nielsen_record": 36,
  "statements/op106_work": 85,
  styled__performance: 35,
  styled__score: 75,
  styled_score_flow_inner: 75,
  timestamp_wedge_rotation: 35,
  timestamps: 33,
  unknown_length: 49,
  unknown_length_child: 40,
  unknown_length_empty: 12,
  unknown_length_locked: 31,
  unknown_length_segments: 81,
  volta_run: 150,
  with_region: 56,
};

/** A validator that has accepted every fixture. */
function acquainted(): Validator {
  const validator: Validator = createValidator();
  for (const name of manifests) validator.validate(loads(fixtureText(name)));
  return validator;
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

/** The elements an edit changes, by kind, each with its path: timelines, regions, flow control, maps. */
function elementsOf(manifest: JsonObject): Map<string, [Path, JsonObject][]> {
  const found = new Map<string, [Path, JsonObject][]>();
  const add = (kind: string, path: Path, element: unknown) => {
    if (!isJsonObject(element)) return;
    found.set(kind, [...(found.get(kind) ?? []), [path, element]]);
  };
  const visit = (timeline: unknown, path: Path) => {
    if (!isJsonObject(timeline)) return;
    add("timeline", path, timeline);
    for (const kind of ["regions", "flow_control", "conversion_maps"]) {
      const list = timeline[kind];
      if (Array.isArray(list)) {
        for (const [index, entry] of list.entries()) add(kind, [...path, kind, index], entry);
      }
    }
    const children = timeline.children;
    if (Array.isArray(children)) {
      for (const [index, child] of children.entries()) visit(child, [...path, "children", index]);
    }
  };
  const roots = manifest.timelines;
  if (Array.isArray(roots)) {
    for (const [index, root] of roots.entries()) visit(root, ["timelines", index]);
  }
  return found;
}

/**
 * Every edit of `manifest`: of each element, each member removed, and each
 * member given the next element of the same kind's value of it where the
 * two differ.
 */
function editsOf(manifest: JsonObject): unknown[] {
  const edits: unknown[] = [];
  for (const elements of elementsOf(manifest).values()) {
    elements.forEach(([path, element], index) => {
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
  return edits;
}

/** A generator of numbers in [0, 1), the same sequence for the same seed (mulberry32). */
function seeded(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let mixed = Math.imul(state ^ (state >>> 15), state | 1);
    mixed ^= mixed + Math.imul(mixed ^ (mixed >>> 7), mixed | 61);
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296;
  };
}

/** At most `count` of `items`, drawn without repetition by `random`, in the order drawn. */
function drawn<T>(items: readonly T[], count: number, random: () => number): T[] {
  const pool = [...items];
  const chosen: T[] = [];
  while (chosen.length < count && pool.length > 0) {
    const [item] = pool.splice(Math.floor(random() * pool.length), 1);
    chosen.push(item as T);
  }
  return chosen;
}

/** The member of `value` at `path`. */
function memberAt(value: unknown, path: Path): unknown {
  return path.reduce<unknown>((member, step) => (member as JsonObject)[step], value);
}

/** Whether `path` is `prefix` or lies below it. */
function within(path: Path, prefix: Path): boolean {
  return prefix.every((step, index) => path[index] === step);
}

/** `value` with `item` appended to the list at `path` (a missing list becomes `[item]`). */
function appendedAt(value: unknown, path: Path, item: unknown): unknown {
  return changedAt(value, path, (list) => [...(Array.isArray(list) ? list : []), item]);
}

/** `value` with the list item at `path` (a list path followed by an index) removed. */
function removedAt(value: unknown, path: Path): unknown {
  const index = path.at(-1);
  return changedAt(value, path.slice(0, -1), (list) =>
    (list as unknown[]).filter((_, at) => at !== index),
  );
}

/** How many edits each class draws from one fixture. */
const DRAWN = 4;

/** The lists a timeline holds whose elements a swap reuses on another timeline. */
const SWAPPED = ["regions", "flow_control", "conversion_maps"] as const;

/** The manifest-level members given another fixture's value. */
const REPLACED = ["@context", "groups", "flow_maps"] as const;

/**
 * The edits of `manifest` that put an element object, unchanged, in a new
 * place, by class, each drawn by a generator seeded with `seed`: a child
 * moved under another timeline, a child added to a second timeline, a child
 * promoted to a root, two timelines' `regions`, `flow_control` or
 * `conversion_maps` swapped, and a manifest-level member removed or given
 * another fixture's value (`others`), every timeline shared. Each edit
 * copies the paths it changes and shares every other part.
 */
function reusingEditsOf(
  manifest: JsonObject,
  others: readonly JsonObject[],
  seed: number,
): Map<string, unknown[]> {
  const random = seeded(seed);
  const timelines = elementsOf(manifest).get("timeline") ?? [];
  const children = timelines.filter(([path]) => path.at(-2) === "children");
  const moves: [Path, JsonObject, Path][] = [];
  for (const [path, child] of children) {
    const parent = path.slice(0, -2);
    for (const [target] of timelines) {
      if (!within(target, path) && JSON.stringify(target) !== JSON.stringify(parent)) {
        moves.push([path, child, target]);
      }
    }
  }
  const swaps: [string, Path, Path][] = [];
  for (const kind of SWAPPED) {
    timelines.forEach(([first, a], index) => {
      for (const [second, b] of timelines.slice(index + 1)) {
        if (a[kind] !== b[kind]) swaps.push([kind, first, second]);
      }
    });
  }
  const levels: [string, unknown][] = [];
  for (const key of Object.keys(manifest)) {
    if (key !== "timetoshare" && key !== "timelines") levels.push([key, undefined]);
  }
  for (const key of REPLACED) {
    const values = others
      .filter((other) => Object.hasOwn(other, key))
      .map((other) => other[key])
      .filter(
        (value) =>
          !Object.hasOwn(manifest, key) || compactJson(value) !== compactJson(manifest[key]),
      );
    levels.push(...drawn(values, 1, random).map((value): [string, unknown] => [key, value]));
  }
  return new Map<string, unknown[]>([
    [
      "moved",
      drawn(moves, DRAWN, random).map(([path, child, target]) =>
        removedAt(appendedAt(manifest, [...target, "children"], child), path),
      ),
    ],
    [
      "added again",
      drawn(moves, DRAWN, random).map(([, child, target]) =>
        appendedAt(manifest, [...target, "children"], child),
      ),
    ],
    [
      "promoted",
      drawn(children, DRAWN, random).map(([path, child]) =>
        removedAt(appendedAt(manifest, ["timelines"], child), path),
      ),
    ],
    [
      "swapped",
      drawn(swaps, DRAWN, random).map(([kind, first, second]) => {
        const firstList = memberAt(manifest, [...first, kind]);
        const secondList = memberAt(manifest, [...second, kind]);
        const half = changedAt(manifest, [...first, kind], () => secondList);
        return changedAt(half, [...second, kind], () => firstList);
      }),
    ],
    ["manifest-level", levels.map(([key, value]) => changedAt(manifest, [key], () => value))],
  ]);
}

describe("the schema a validator remembers", () => {
  it("is a schema whose elements each check alone", () => {
    expect(() => new SchemaMemory(schema)).not.toThrow();
  });

  it("may name a keyword as a property and hold one as data", () => {
    const document = {
      $id: "https://example.org/names",
      properties: { unevaluatedProperties: { type: "string" } },
      const: { $dynamicRef: "#node" },
    };
    expect(() => new SchemaMemory(document)).not.toThrow();
  });

  it.each([
    [
      { $defs: { Open: { type: "object", unevaluatedProperties: false } } },
      "the schema holds unevaluatedProperties at #/$defs/Open/unevaluatedProperties, which reads past the value it is applied to",
    ],
    [
      { properties: { list: { type: "array", unevaluatedItems: false } } },
      "the schema holds unevaluatedItems at #/properties/list/unevaluatedItems, which reads past the value it is applied to",
    ],
    [
      { $defs: { Node: { items: { $dynamicRef: "#node" } } } },
      "the schema holds $dynamicRef at #/$defs/Node/items/$dynamicRef, which reads past the value it is applied to",
    ],
    [
      { anyOf: [{ $recursiveRef: "#" }] },
      "the schema holds $recursiveRef at #/anyOf/0/$recursiveRef, which reads past the value it is applied to",
    ],
    [
      {
        properties: {
          timelines: { items: { $ref: "#/$defs/Timeline", required: ["id"], minProperties: 1 } },
        },
      },
      "the schema holds minProperties beside the reference to Timeline at #/properties/timelines/items/minProperties",
    ],
  ])("refuses a schema reading past an element: %j", (document, message) => {
    expect(() => new SchemaMemory({ $id: "https://example.org/banned", ...document })).toThrow(
      new Error(message),
    );
  });
});

describe("a validator that remembers", () => {
  it("accepts every fixture, and each again, as validate does", () => {
    const validator: Validator = createValidator();
    for (const name of manifests) {
      const value = loads(fixtureText(name));
      validate(value);
      expect(outcome(() => validator.validate(value))).toBe("accepted");
      expect(outcome(() => validator.validate(value))).toBe("accepted");
    }
  });

  it("refuses every shared rejection case as validate does", () => {
    const validator = acquainted();
    for (const name of rejectionFileNames()) {
      expectAgreement(validator, rejectionCase(name).manifest);
    }
  });

  it("refuses a stack of a manifest without groups and orders as validate does", () => {
    const validator = acquainted();
    const stacked = (stacks: string[][]): JsonObject => ({
      timetoshare: "0.2.0",
      timelines: ["#first", "#second"].map((id) => ({
        id,
        unit: "quarters",
        number_type: "fraction",
        length: [4, 1],
      })),
      graphical: { stacks },
    });
    expect(outcome(() => validator.validate(stacked([["#first", "#second"]])))).toBe("accepted");
    for (const stacks of [
      [["#first", "#ghost"]],
      [
        ["#first", "#second"],
        ["#second", "#first"],
      ],
    ]) {
      expect(outcome(() => validate(stacked(stacks)))).toContain('"stack_item"');
      expectAgreement(validator, stacked(stacks));
    }
  });

  it("reports the cases of several problems as validate does", () => {
    const cases = loads(
      readFileSync(
        resolve(repositoryRoot, "fixtures", "precedence", "0.2.0", "cases.yaml"),
        "utf8",
      ),
    ) as unknown as { fixture: string; set: { path: Path; value: unknown }[] }[];
    expect(cases.length).toBe(6);
    for (const testCase of cases) {
      const fixture = loads(fixtureText(testCase.fixture));
      const validator: Validator = createValidator();
      validator.validate(fixture);
      const edited = testCase.set.reduce<unknown>(
        (value, { path, value: member }) => changedAt(value, path, () => member),
        fixture,
      );
      expectAgreement(validator, edited);
      expect(outcome(() => validator.validate(fixture))).toBe("accepted");
    }
  });

  it.each(complete)("checks every edit of %s as validate does", { timeout: 300_000 }, (name) => {
    const fixture = loads(fixtureText(name)) as JsonObject;
    const validator: Validator = createValidator();
    validator.validate(fixture);
    const edits = editsOf(fixture);
    expect(edits.length).toBe(EDITS[name]);
    for (const edit of edits) expectAgreement(validator, edit);
    expect(outcome(() => validator.validate(fixture))).toBe("accepted");
  });

  it("checks every edit putting an element in a new place as validate does", {
    timeout: 300_000,
  }, () => {
    const values = manifests.map((name) => loads(fixtureText(name)) as JsonObject);
    const totals = new Map<string, [number, number]>();
    values.forEach((fixture, index) => {
      const name = manifests[index];
      const validator: Validator = createValidator();
      validator.validate(fixture);
      for (const [kind, edits] of reusingEditsOf(fixture, values, 0x7e57)) {
        const [checked, accepted] = totals.get(kind) ?? [0, 0];
        let found = accepted;
        edits.forEach((edit, at) => {
          const whole = outcome(() => validate(edit));
          expect(
            outcome(() => validator.validate(edit)),
            `${name}, ${kind} ${at}`,
          ).toBe(whole);
          if (whole === "accepted") found += 1;
        });
        totals.set(kind, [checked + edits.length, found]);
      }
      expect(outcome(() => validator.validate(fixture))).toBe("accepted");
    });
    // Per class: the edits checked, and how many of them validate accepts.
    expect(Object.fromEntries(totals)).toEqual({
      moved: [266, 46],
      "added again": [266, 0],
      promoted: [264, 174],
      swapped: [401, 332],
      "manifest-level": [1846, 1274],
    });
  });

  it("reads the tree it proved where only the root above it is new", () => {
    const value = loads(fixtureText("unknown_length_child")) as JsonObject;
    const validator: Validator = createValidator();
    validator.validate(value);
    const [root] = value.timelines as JsonObject[];
    const [child] = (root?.children ?? []) as JsonObject[];
    const [region] = (child?.regions ?? []) as JsonObject[];
    if (root === undefined || region === undefined) throw new Error("a child holds a region");
    region.start = "later";
    const next = { ...value, timelines: [{ ...root }] };
    expect(outcome(() => validator.validate(next))).toBe("accepted");
    expect(outcome(() => validate(next))).toBe(
      JSON.stringify([
        "SchemaValidationError",
        "schema",
        ["timelines", 0, "children", 0, "regions", 0, "start"],
        "'later' is not of type 'number'",
        "#/timelines/0/children/0/regions/0/start: 'later' is not of type 'number'",
      ]),
    );
  });

  it("does not read again what it read", () => {
    const value = loads(fixtureText("bare")) as JsonObject;
    const validator: Validator = createValidator();
    validator.validate(value);
    const [root] = value.timelines as JsonObject[];
    if (root === undefined) throw new Error("bare holds a root");
    root.unit = "furlongs";
    expect(outcome(() => validator.validate(value))).toBe("accepted");
    expect(outcome(() => validate(value))).not.toBe("accepted");
    expectAgreement(createValidator(), value);
  });

  it("converts to the file form as withFileIds does, each part once", () => {
    const validator: Validator = createValidator();
    for (const name of manifests) {
      const bare = withBareIds(loads(fixtureText(name))) as JsonObject;
      const file = validator.withFileIds(bare);
      expect(compactJson(file)).toBe(compactJson(withFileIds(bare)));
      expect(validator.withFileIds(bare)).toBe(file);
      const roots = bare.timelines as JsonObject[];
      if (roots.length === 0) continue;
      const replaced = { ...bare, timelines: [{ ...roots[0] }, ...roots.slice(1)] };
      const again = validator.withFileIds(replaced) as JsonObject;
      const before = (file as JsonObject).timelines as JsonObject[];
      const after = again.timelines as JsonObject[];
      expect(after[0]).not.toBe(before[0]);
      expect(compactJson(after[0])).toBe(compactJson(before[0]));
      for (const [index, root] of after.entries()) if (index > 0) expect(root).toBe(before[index]);
    }
  });
});
