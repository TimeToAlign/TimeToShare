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

/** How many edits `editsOf` makes of each fixture and each minimal twin. */
const EDITS: Readonly<Record<string, number>> = {
  bare: 36,
  "bare.minimal": 24,
  "bundles/bundle_arranged_conflict": 119,
  "bundles/bundle_arranged_conflict.minimal": 88,
  "bundles/bundle_arranged_roots": 402,
  "bundles/bundle_arranged_roots.minimal": 291,
  "bundles/bundle_elided_layerit": 460,
  "bundles/bundle_elided_layerit.minimal": 331,
  "bundles/bundle_elisions_stored": 319,
  "bundles/bundle_elisions_stored.minimal": 239,
  "bundles/bundle_free_ids": 111,
  "bundles/bundle_free_ids.minimal": 84,
  "bundles/bundle_groupstamp_shared_member": 164,
  "bundles/bundle_groupstamp_shared_member.minimal": 116,
  "bundles/bundle_matchstamp_cards": 219,
  "bundles/bundle_matchstamp_cards.minimal": 150,
  "bundles/bundle_matchstamp_groupstamp": 221,
  "bundles/bundle_matchstamp_groupstamp.minimal": 151,
  "bundles/bundle_matchstamps": 181,
  "bundles/bundle_matchstamps.minimal": 128,
  "bundles/bundle_metric_maps": 141,
  "bundles/bundle_metric_maps.minimal": 99,
  "bundles/bundle_mixed": 359,
  "bundles/bundle_mixed.minimal": 265,
  "bundles/bundle_resources": 104,
  "bundles/bundle_resources.minimal": 78,
  "bundles/bundle_shared_member": 142,
  "bundles/bundle_shared_member.minimal": 101,
  "bundles/bundle_shared_parent": 533,
  "bundles/bundle_shared_parent.minimal": 357,
  "bundles/bundle_ungrouped": 248,
  "bundles/bundle_ungrouped.minimal": 171,
  "bundles/corpus_ieee1599": 392,
  "bundles/corpus_ieee1599.minimal": 240,
  "bundles/corpus_listen_here": 50,
  "bundles/corpus_listen_here.minimal": 32,
  "bundles/corpus_matchfile": 85,
  "bundles/corpus_matchfile.minimal": 61,
  "bundles/corpus_mpm": 155,
  "bundles/corpus_mpm.minimal": 103,
  "bundles/corpus_parangonada": 319,
  "bundles/corpus_parangonada.minimal": 202,
  "bundles/corpus_tilia": 117,
  "bundles/corpus_tilia.minimal": 60,
  child_flow_control: 88,
  "child_flow_control.minimal": 58,
  child_jumps: 96,
  "child_jumps.minimal": 64,
  contiguous: 95,
  "contiguous.minimal": 54,
  continuous_graphical: 76,
  "continuous_graphical.minimal": 44,
  continuous_logical: 76,
  "continuous_logical.minimal": 44,
  continuous_physical: 76,
  "continuous_physical.minimal": 44,
  conversion_maps__maps_quarters: 176,
  "conversion_maps__maps_quarters.minimal": 144,
  conversion_maps__maps_samples: 44,
  "conversion_maps__maps_samples.minimal": 31,
  conversion_maps__maps_seconds: 44,
  "conversion_maps__maps_seconds.minimal": 31,
  conversion_maps__maps_ticks: 44,
  "conversion_maps__maps_ticks.minimal": 31,
  conversion_maps__maps_whole_notes: 48,
  "conversion_maps__maps_whole_notes.minimal": 34,
  corpus_audio_audio: 21,
  "corpus_audio_audio.minimal": 13,
  corpus_midi_score_midi: 53,
  "corpus_midi_score_midi.minimal": 39,
  corpus_parangonar_parangonada__score_dlt_1: 21,
  "corpus_parangonar_parangonada__score_dlt_1.minimal": 13,
  corpus_score_ms3: 365,
  "corpus_score_ms3.minimal": 253,
  corpus_supra_iiif: 13,
  "corpus_supra_iiif.minimal": 7,
  css_pixels: 76,
  "css_pixels.minimal": 44,
  discrete_graphical: 76,
  "discrete_graphical.minimal": 44,
  discrete_logical: 76,
  "discrete_logical.minimal": 44,
  discrete_physical: 76,
  "discrete_physical.minimal": 44,
  "flow/da_capo_al_fine": 39,
  "flow/da_capo_al_fine.minimal": 28,
  "flow/dal_segno_al_coda": 60,
  "flow/dal_segno_al_coda.minimal": 41,
  "flow/flow_map_by_hand": 63,
  "flow/flow_map_by_hand.minimal": 37,
  "flow/loop": 35,
  "flow/loop.minimal": 22,
  "flow/ossia": 83,
  "flow/ossia.minimal": 52,
  "flow/repairs": 65,
  "flow/repairs.minimal": 46,
  "flow/repeat_end_and_dal_segno": 47,
  "flow/repeat_end_and_dal_segno.minimal": 31,
  "flow/sections": 61,
  "flow/sections.minimal": 43,
  "flow/sonata_exposition": 135,
  "flow/sonata_exposition.minimal": 108,
  "flow/switched_card": 176,
  "flow/switched_card.minimal": 146,
  "flow/virtual_cards": 176,
  "flow/virtual_cards.minimal": 146,
  "flow/volta_passes": 78,
  "flow/volta_passes.minimal": 53,
  flow_control: 102,
  "flow_control.minimal": 74,
  "groups/corpus_tilia": 117,
  "groups/corpus_tilia.minimal": 60,
  "groups/group_child_member": 114,
  "groups/group_child_member.minimal": 77,
  "groups/group_child_member_stamps": 156,
  "groups/group_child_member_stamps.minimal": 104,
  "groups/group_elided_inside": 152,
  "groups/group_elided_inside.minimal": 100,
  "groups/group_elided_members": 210,
  "groups/group_elided_members.minimal": 144,
  "groups/group_grandchild": 133,
  "groups/group_grandchild.minimal": 90,
  "groups/group_grandchild_parent_on_top": 133,
  "groups/group_grandchild_parent_on_top.minimal": 90,
  "groups/group_groupstamp": 130,
  "groups/group_groupstamp.minimal": 95,
  "groups/group_groupstamp_child_member": 126,
  "groups/group_groupstamp_child_member.minimal": 83,
  "groups/group_measure_map": 116,
  "groups/group_measure_map.minimal": 87,
  "groups/group_number_types": 130,
  "groups/group_number_types.minimal": 90,
  "groups/group_parent_both": 114,
  "groups/group_parent_both.minimal": 77,
  "groups/group_parent_exact": 113,
  "groups/group_parent_exact.minimal": 76,
  "groups/group_parent_right": 114,
  "groups/group_parent_right.minimal": 77,
  "groups/group_parents_mixed": 267,
  "groups/group_parents_mixed.minimal": 189,
  "groups/group_styled": 187,
  "groups/group_styled.minimal": 138,
  "groups/group_unknown_length": 83,
  "groups/group_unknown_length.minimal": 53,
  "groups/switched_frame": 256,
  "groups/switched_frame.minimal": 203,
  "groups/virtual_member": 279,
  "groups/virtual_member.minimal": 222,
  joint_rows: 215,
  "joint_rows.minimal": 149,
  label_float_rounding: 36,
  "label_float_rounding.minimal": 24,
  locked_root: 58,
  "locked_root.minimal": 39,
  map: 86,
  "map.minimal": 64,
  map_band_order_subset: 86,
  "map_band_order_subset.minimal": 64,
  map_child_band_order: 86,
  "map_child_band_order.minimal": 64,
  map_root_band_order: 86,
  "map_root_band_order.minimal": 64,
  map_row_moved: 115,
  "map_row_moved.minimal": 83,
  map_row_siblings: 125,
  "map_row_siblings.minimal": 92,
  map_row_subslots: 125,
  "map_row_subslots.minimal": 80,
  named_without_id: 36,
  "named_without_id.minimal": 24,
  negative_offset: 37,
  "negative_offset.minimal": 25,
  nested: 76,
  "nested.minimal": 45,
  segment_children: 228,
  "segment_children.minimal": 140,
  segment_line: 172,
  "segment_line.minimal": 103,
  segment_pages: 112,
  "segment_pages.minimal": 66,
  segment_pages_accolades: 406,
  "segment_pages_accolades.minimal": 242,
  segment_pages_locked: 114,
  "segment_pages_locked.minimal": 67,
  segment_pages_mixed: 248,
  "segment_pages_mixed.minimal": 144,
  skeleton_ordinals: 573,
  "skeleton_ordinals.minimal": 338,
  "statements/djset_segment": 45,
  "statements/djset_segment.minimal": 27,
  "statements/layerit_recording": 103,
  "statements/layerit_recording.minimal": 58,
  "statements/nielsen_record": 39,
  "statements/nielsen_record.minimal": 23,
  "statements/op106_work": 91,
  "statements/op106_work.minimal": 51,
  styled__performance: 60,
  "styled__performance.minimal": 35,
  styled__score: 105,
  "styled__score.minimal": 64,
  styled_score_flow_inner: 105,
  "styled_score_flow_inner.minimal": 64,
  timestamp_wedge_rotation: 165,
  "timestamp_wedge_rotation.minimal": 112,
  timestamps: 74,
  "timestamps.minimal": 45,
  unknown_length: 61,
  "unknown_length.minimal": 32,
  unknown_length_child: 66,
  "unknown_length_child.minimal": 39,
  unknown_length_empty: 21,
  "unknown_length_empty.minimal": 10,
  unknown_length_locked: 41,
  "unknown_length_locked.minimal": 22,
  unknown_length_segments: 96,
  "unknown_length_segments.minimal": 50,
  volta_run: 224,
  "volta_run.minimal": 178,
  with_region: 84,
  "with_region.minimal": 50,
};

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
    expect(edits.length).toBe(EDITS[name]);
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

  it("covers the bundle of metric maps, the TiLiA corpus manifests and their minimal twins", () => {
    expect(metricFixtures).toEqual([
      "bundles/bundle_metric_maps",
      "bundles/bundle_metric_maps.minimal",
      "bundles/corpus_tilia",
      "bundles/corpus_tilia.minimal",
      "groups/corpus_tilia",
      "groups/corpus_tilia.minimal",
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
