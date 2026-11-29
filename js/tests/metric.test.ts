import { describe, expect, it } from "vitest";
import {
  canonicalOrder,
  complete,
  dumps,
  isJsonObject,
  JsonFloat,
  loads,
  minimal,
  SchemaValidationError,
  validate,
  withBareIds,
  withFileIds,
} from "../src/index.js";
import type { JsonObject } from "../src/json/value.js";
import { fixtureText } from "./fixtures.js";

/** The base manifest of the shared rejection cases `metric_*`, as Python's `test_metric.py` holds it. */
const BASE = `
timetoshare: "0.2.0"
timelines:
  - {id: "#score", name: Score, unit: quarters, length: [48, 1]}
  - {id: "#take", name: Take, unit: seconds, length: 20.0}
metric_maps:
  - id: "#metric_map_1"
    timeline: "#score"
    meters:
      four_four: {layers: [{pulse: [1, 4], role: beat}, {grouping: 4, role: measure}]}
      three_four: {layers: [{pulse: [1, 4], role: beat}, {grouping: 3, role: measure}]}
    hypermeters:
      four_bars: {layers: [{pulse: [1, 1], role: hyperbeat}, {grouping: 4, role: hypermeasure}]}
    readings:
      - id: "#reading_1"
        oscillators:
          - {id: "#oscillator_1", meter: four_four, until: {measure: 3}}
          - {id: "#oscillator_2", meter: three_four, from: {"#oscillator_1": {measure: 3}}}
      - id: "#reading_2"
        varies: "#reading_1"
        oscillators:
          - id: "#oscillator_3"
            hypermeter: {use: four_bars, overrides: true}
            from: {"#oscillator_1": {measure: 1}}
    tempo_maps:
      - id: "#tempo_map_1"
        kind: tempo_indication
        entries:
          - {at: {"#oscillator_1": {measure: 1}}, bpm: 120, per: [1, 4]}
`;

type Path = readonly (string | number)[];
const MAP: Path = ["metric_maps", 0];
const FOUR: Path = [...MAP, "meters", "four_four"];
const O1: Path = [...MAP, "readings", 0, "oscillators", 0];
const O2: Path = [...MAP, "readings", 0, "oscillators", 1];
const O3: Path = [...MAP, "readings", 1, "oscillators", 0];

const base = (): JsonObject => loads(BASE) as JsonObject;

function at(value: unknown, path: Path): unknown {
  let cursor = value;
  for (const step of path) cursor = (cursor as Record<string | number, unknown>)[step];
  return cursor;
}

function set(value: unknown, path: Path, member: unknown): void {
  (at(value, path.slice(0, -1)) as Record<string | number, unknown>)[path.at(-1) as string] =
    member;
}

const parsed = (text: string): JsonObject => loads(text) as JsonObject;
const fixture = (): JsonObject => parsed(fixtureText("bundles/bundle_metric_maps"));
const twin = (): JsonObject => parsed(fixtureText("bundles/bundle_metric_maps.minimal"));

function layersOf(manifest: JsonObject): JsonObject[] {
  const found: JsonObject[] = [];
  for (const metricMap of manifest.metric_maps as JsonObject[]) {
    for (const member of ["meters", "hypermeters"]) {
      const definitions = metricMap[member];
      if (!isJsonObject(definitions)) continue;
      for (const definition of Object.values(definitions)) {
        found.push(...((definition as JsonObject).layers as JsonObject[]));
      }
    }
  }
  return found;
}

describe("what the rules admit", () => {
  const changes: [string, (value: JsonObject) => void][] = [
    ["without_from", (value) => delete (at(value, O2) as JsonObject).from],
    ["until_itself", (value) => set(value, [...O2, "until"], { "#oscillator_2": { measure: 2 } })],
    ["override_by_name", (value) => set(value, [...O3, "hypermeter", "overrides"], "four_bars")],
    [
      "count_past_until",
      (value) => set(value, [...O3, "from"], { "#oscillator_1": { measure: 40 } }),
    ],
    [
      "unknown_pulse_counts",
      (value) => {
        set(value, [...FOUR, "layers", 0, "pulse"], "unknown");
        set(value, [...FOUR, "cycle_shift"], 1);
        set(value, [...FOUR, "layers", 1, "phase_shift"], -2);
      },
    ],
    [
      "start_beat_share",
      (value) => set(value, [...O2, "meter"], { use: "three_four", start_beat: [5, 3] }),
    ],
    [
      "one_layer_two_roles",
      (value) =>
        set(value, [...MAP, "meters", "fast_three_eight"], {
          layers: [{ pulse: [1, 8] }, { grouping: 3, role: ["beat", "measure"] }],
        }),
    ],
    [
      "fractional_grouping",
      (value) =>
        set(value, [...MAP, "meters", "dotted"], {
          layers: [
            { pulse: [1, 8] },
            { grouping: 2, name: "quarter" },
            { grouping: [[3, 2]], role: "beat", name: "dotted quarter" },
            { grouping: 2, role: "measure" },
          ],
        }),
    ],
    ["layer_named_by_its_role", (value) => set(value, [...FOUR, "layers", 0, "name"], "beat")],
    [
      "start_beat_one",
      (value) => set(value, [...O2, "meter"], { use: "three_four", start_beat: [3, 3] }),
    ],
    [
      "until_on_another_layer",
      (value) => set(value, [...O2, "until"], { "#oscillator_1": { beat: 1 } }),
    ],
    [
      "until_past_from",
      (value) => set(value, [...O2, "until"], { "#oscillator_1": { measure: 4 } }),
    ],
    [
      "observed_on_beginning_layers",
      (value) => {
        const tempoMaps = at(value, [...MAP, "tempo_maps"]) as JsonObject[];
        for (const [number, per] of ["pulse", "beat", "measure"].entries()) {
          tempoMaps.push({
            id: `#tempo_map_${number + 2}`,
            kind: "observed",
            per,
            times: [
              [0, 1],
              [1, 2],
              [1, 1],
            ],
          });
        }
      },
    ],
    [
      "tempo_indication_as_text",
      (value) =>
        (at(value, [...MAP, "tempo_maps", 0, "entries"]) as JsonObject[]).push({
          at: { "#oscillator_1": { measure: 2 } },
          text: "Allegro",
        }),
    ],
    [
      "pulse_addresses",
      (value) => {
        set(value, [...O1, "until"], { pulse: 9 });
        set(value, [...O2, "from"], { "#oscillator_1": { measure: 3, pulse: 1 } });
        set(value, [...MAP, "tempo_maps", 0, "entries", 0, "at"], {
          "#oscillator_1": { pulse: 5 },
        });
      },
    ],
    [
      "pulse_of_a_hypermeter",
      (value) => set(value, [...O3, "until"], { "#oscillator_3": { pulse: 5 } }),
    ],
    ["first_layer_named_pulse", (value) => set(value, [...FOUR, "layers", 0, "name"], "pulse")],
    [
      "pickup_on_the_highest_layer",
      (value) =>
        (at(value, [...MAP, "tempo_maps", 0, "entries"]) as JsonObject[]).push({
          at: { "#oscillator_1": { measure: 0, beat: 2 } },
          text: "Allegro",
        }),
    ],
    [
      "pickup_across_meter_and_hypermeter",
      (value) => {
        set(value, [...O1, "hypermeter"], "four_bars");
        (at(value, [...MAP, "tempo_maps", 0, "entries"]) as JsonObject[]).push({
          at: { "#oscillator_1": { hyperbeat: 0, measure: 1 } },
          text: "Allegro",
        });
      },
    ],
  ];

  it.each(changes)("admits %s", (_, change) => {
    const value = base();
    validate(value);
    change(value);
    validate(value);
  });

  it("admits the fixture and its twin", () => {
    validate(fixture());
    validate(twin());
  });

  it("finds the fixture counting on pulse once", () => {
    const found: unknown[] = [];
    for (const metricMap of fixture().metric_maps as JsonObject[]) {
      for (const reading of metricMap.readings as JsonObject[]) {
        for (const oscillator of reading.oscillators as JsonObject[]) {
          const { until } = oscillator;
          if (isJsonObject(until) && Object.hasOwn(until, "pulse")) found.push(until);
        }
      }
    }
    expect(found).toEqual([{ pulse: 7 }]);
  });

  it("admits the first oscillator of a varying reading at an address", () => {
    const value = base();
    expect(at(value, [...O3, "from"])).toEqual({ "#oscillator_1": { measure: 1 } });
    validate(value);
  });

  const observed = (per: string, times: unknown[]): JsonObject => ({
    id: "#tempo_map_2",
    kind: "observed",
    per,
    times,
  });
  const tempoMapsOf = (value: JsonObject): JsonObject[] =>
    at(value, [...MAP, "tempo_maps"]) as JsonObject[];
  const edges: [string, (value: JsonObject) => void, string, Path, string][] = [
    [
      "start_beat_share_on_a_use",
      (value) => set(value, [...O2, "meter"], { use: "three_four", start_beat: [1, 2] }),
      "metric_definition",
      [...O2, "meter", "start_beat"],
      "start_beat [1, 2] of oscillator 'oscillator_2' lies before beat 1: a start beat counts from 1",
    ],
    [
      "start_beat_zero_on_a_definition",
      (value) => set(value, [...FOUR, "start_beat"], 0),
      "schema",
      [...FOUR, "start_beat"],
      "0 is less than the minimum of 1",
    ],
    [
      "name_of_another_layers_role",
      (value) => set(value, [...FOUR, "layers", 1, "name"], "beat"),
      "metric_definition",
      [...FOUR, "layers", 1, "name"],
      "'beat' names layer 0 and layer 1 of the meter 'four_four': an address names a layer by its role or name, so no two layers share one",
    ],
    [
      "position_on_a_varying_readings_first",
      (value) => set(value, [...O3, "from"], [4, 1]),
      "metric_reading",
      [...O3, "from"],
      "oscillator 'oscillator_3' of the reading 'reading_2' starts at a position on the axis: only the first oscillator of a reading that varies none starts at one, every other starts at an address",
    ],
    [
      "observed_on_a_layer_of_no_beginning_oscillator",
      (value) => tempoMapsOf(value).push(observed("hyperbeat", [[0, 1]])),
      "tempo_map",
      [...MAP, "tempo_maps", 1, "per"],
      "'hyperbeat' is no layer of an oscillator beginning a reading of the metric map 'metric_map_1': per names 'pulse', a role or a layer name of one",
    ],
    [
      "inner_zero_across_meter_and_hypermeter",
      (value) => {
        set(value, [...O1, "hypermeter"], "four_bars");
        set(value, [...O2, "from"], { "#oscillator_1": { hyperbeat: 1, measure: 0 } });
      },
      "metric_address",
      [...O2, "from", "oscillator_1", "measure"],
      "measure 0 of oscillator 'oscillator_1' counts inside hyperbeat 1: every count below an address's highest layer is 1 or more, only the highest may be 0",
    ],
    [
      "hypermeter_pulse_named_under_a_meter",
      (value) => {
        set(value, [...O1, "hypermeter"], "four_bars");
        set(value, [...MAP, "hypermeters", "four_bars", "layers", 0, "name"], "pulse");
      },
      "metric_definition",
      [...O1, "hypermeter"],
      "'pulse' names layer 0 of the meter 'four_four' and layer 0 of the hypermeter 'four_bars' of oscillator 'oscillator_1': an address names a layer by its key, so no two layers of an oscillator share one",
    ],
    [
      "inner_zero_in_counts_alone",
      (value) => set(value, [...O1, "until"], { measure: 3, beat: 0 }),
      "metric_address",
      [...O1, "until", "beat"],
      "beat 0 of oscillator 'oscillator_1' counts inside measure 3: every count below an address's highest layer is 1 or more, only the highest may be 0",
    ],
    [
      "observed_time_repeated",
      (value) =>
        tempoMapsOf(value).push(
          observed("pulse", [
            [1, 1],
            [1, 1],
          ]),
        ),
      "tempo_map",
      [...MAP, "tempo_maps", 1, "times", 1],
      "times[1] [1, 1] of 'tempo_map_2' does not exceed the one before it",
    ],
    [
      "modelled_entry_as_text",
      (value) =>
        tempoMapsOf(value).push({
          id: "#tempo_map_2",
          kind: "modelled",
          entries: [{ at: [0, 1], text: "rit." }],
        }),
      "schema",
      [...MAP, "tempo_maps", 1, "entries", 0],
      "'bpm' is a required property",
    ],
    [
      "bpm_without_per",
      (value) =>
        (at(value, [...MAP, "tempo_maps", 0, "entries"]) as JsonObject[]).push({
          at: { "#oscillator_1": { measure: 2 } },
          bpm: 96,
        }),
      "schema",
      [...MAP, "tempo_maps", 0, "entries", 1],
      "'per' is a dependency of 'bpm'",
    ],
  ];

  it.each(edges)("refuses %s", (_, change, code, path, message) => {
    const value = base();
    validate(value);
    change(value);
    let caught: unknown;
    try {
      validate(value);
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(SchemaValidationError);
    const problem = caught as SchemaValidationError;
    expect([problem.code, problem.path, problem.detail]).toEqual([code, path, message]);
  });

  it("reads the timeline before the definitions", () => {
    const value = base();
    set(value, [...MAP, "timeline"], "#recording");
    set(value, [...FOUR, "layers", 0], { role: "beat" });
    let caught: unknown;
    try {
      validate(value);
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(SchemaValidationError);
    const problem = caught as SchemaValidationError;
    expect([problem.code, problem.path]).toEqual(["metric_map_timeline", [...MAP, "timeline"]]);
  });
});

describe("the default", () => {
  it("weighs a layer one unless it states another weight", () => {
    const layers = layersOf(fixture());
    expect(layers).toHaveLength(76);
    expect(layers.filter((layer) => layer.weight === 1)).toHaveLength(75);
    expect(layersOf(twin()).filter((layer) => Object.hasOwn(layer, "weight"))).toEqual([
      { grouping: 2, name: "backbeat", phase_shift: [1, 4], weight: 2 },
    ]);
    expect(dumps(complete(twin()))).toBe(dumps(fixture()));
    expect(dumps(minimal(fixture()))).toBe(dumps(twin()));
  });
});

describe("IDs in a file", () => {
  it("reads an address key as an ID and counts stated alone as layers", () => {
    const filed = fixture();
    const bare = withBareIds(filed);
    const maps = new Map(
      (bare.metric_maps as JsonObject[]).map((entry) => [entry.timeline as string, entry]),
    );
    const beethoven = maps.get("clt_0g4k1m9p2qz7c") as JsonObject;
    const examples = maps.get("clt_3g7h1j5k9lz0x") as JsonObject;
    expect(beethoven.id).toBe("metric_map_0e1r5t8y2ui4o");
    expect(at(beethoven, ["readings", 1, "varies"])).toBe("reading_1p7j3e9y5wb0d");
    expect(at(beethoven, ["readings", 0, "oscillators", 1, "from"])).toEqual({
      oscillator_0k3f9a2m7xq1b: { measure: 177 },
    });
    expect(at(beethoven, ["tempo_maps", 0, "entries", 0, "at"])).toEqual({
      oscillator_0k3f9a2m7xq1b: { measure: 1 },
    });
    expect(at(examples, ["readings", 0, "oscillators", 0, "until"])).toEqual({ measure: 3 });
    expect(dumps(withFileIds(bare))).toBe(dumps(filed));
  });
});

describe("order and spelling", () => {
  it("sorts the metric maps by ID and keeps their inner order", () => {
    const value = base();
    (value.metric_maps as JsonObject[]).unshift({
      id: "#metric_map_2",
      timeline: "#take",
      readings: [],
    });
    const readings = at(value, ["metric_maps", 1, "readings"]) as JsonObject[];
    readings.reverse();
    ((readings[1] as JsonObject).oscillators as JsonObject[]).reverse();
    const ordered = canonicalOrder(value) as JsonObject;
    expect((ordered.metric_maps as JsonObject[]).map((entry) => entry.id)).toEqual([
      "#metric_map_1",
      "#metric_map_2",
    ]);
    const kept = at(ordered, [...MAP, "readings"]) as JsonObject[];
    expect(kept.map((reading) => reading.id)).toEqual(["#reading_2", "#reading_1"]);
    expect(((kept[1] as JsonObject).oscillators as JsonObject[]).map((entry) => entry.id)).toEqual([
      "#oscillator_2",
      "#oscillator_1",
    ]);
  });

  it("respells the positions on the axis and keeps the addresses", () => {
    const value = base();
    set(value, [...O1, "from"], [2, 4]);
    (value.metric_maps as JsonObject[]).push({
      id: "#metric_map_2",
      timeline: "#take",
      meters: { beats: { layers: [{ pulse: "unknown", role: "beat" }] } },
      readings: [{ id: "#reading_3", oscillators: [{ id: "#oscillator_4", meter: "beats" }] }],
      tempo_maps: [
        { id: "#tempo_map_2", kind: "observed", per: "pulse", times: [1, 2] },
        { id: "#tempo_map_3", kind: "steady", entries: [{ at: 3, bpm: 160, per: [1, 4] }] },
      ],
    });
    validate(value);
    const ordered = canonicalOrder(value) as JsonObject;
    expect(at(ordered, [...O1, "from"])).toEqual([1, 2]);
    expect(at(ordered, [...O2, "from"])).toEqual({ "#oscillator_1": { measure: 3 } });
    expect(at(ordered, ["metric_maps", 1, "tempo_maps", 0, "times"])).toEqual([
      new JsonFloat(1),
      new JsonFloat(2),
    ]);
    expect(at(ordered, ["metric_maps", 1, "tempo_maps", 1, "entries", 0, "at"])).toEqual(
      new JsonFloat(3),
    );
    expect(at(ordered, [...MAP, "tempo_maps", 0, "entries", 0, "at"])).toEqual({
      "#oscillator_1": { measure: 1 },
    });
    expect(dumps(canonicalOrder(ordered))).toBe(dumps(ordered));
  });
});

describe("provenance", () => {
  it("reads an oscillator's provenance as an element's", () => {
    const value = base();
    set(value, [...O1, "provenance"], [{ method: "imported", basis: ["ex:source"] }]);
    let caught: unknown;
    try {
      validate(value);
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(SchemaValidationError);
    const problem = caught as SchemaValidationError;
    expect([problem.code, problem.path, problem.detail]).toEqual([
      "iri",
      [...O1, "provenance", 0, "basis", 0],
      "'ex:source': the prefix 'ex' is not declared in @context",
    ]);
  });
});
