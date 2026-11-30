import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import * as timetoshare from "../src/index.js";
import { isJsonObject, JsonFloat, loads, SchemaValidationError } from "../src/index.js";
import { type JsonObject, plain } from "../src/json/value.js";
import { exact } from "../src/numbers/exact.js";
import {
  bundle,
  fixtureText,
  group,
  identityProblems,
  manifest,
  manifestWarnings,
  rejectionCase,
  repositoryRoot,
  timeline,
  unknownKeys,
  validate,
} from "./fixtures.js";

type Problem = [readonly (string | number)[], string];

function problems(value: JsonObject): Problem[] {
  return identityProblems(value).map((problem) => [problem.path, problem.detail]);
}

/** The one problem of a value, which `validate` raises too. */
function only(value: JsonObject): Problem {
  const found = problems(value);
  expect(found.length).toBe(1);
  try {
    validate(value);
  } catch (error) {
    expect(error).toBeInstanceOf(SchemaValidationError);
    expect([
      (error as SchemaValidationError).path,
      (error as SchemaValidationError).detail,
    ]).toEqual(found[0]);
    return found[0] as Problem;
  }
  throw new Error("value was accepted");
}

const stamp = (id: string, line: string, coordinate: unknown, name = "Entry"): JsonObject => ({
  id,
  timeline: line,
  coordinate,
  name,
});

/** `score` (8 quarters) with `verse` (4 at 2), and named timestamps. */
/** A named timestamp on `score` at 1 stating `display`. */
const displayed = (display: unknown): JsonObject => ({
  ...stamp("timestamp_1", "score", [1, 1]),
  display,
});

const stamped = (timestamps: JsonObject[], members: JsonObject = {}): JsonObject =>
  manifest(
    [
      timeline("score", "quarters", [8, 1], {
        children: [timeline("verse", "quarters", [4, 1], { offset: [2, 1] })],
      }),
    ],
    { graphical: { timestamps }, ...members },
  );

const targets = (...ids: string[]) =>
  ids.map((id, index) => ({
    id,
    role: "jump_target",
    manifestation: "segno",
    coordinate: [index, 1],
  }));

const jump = (id: string, at: number, to: string | null) => ({
  id,
  role: "jump",
  coordinate: [at, 1],
  targets: [to === null ? { repeat_count: 1 } : { to }],
});

const NAMES_NO_PLACE =
  "names no jump target, region or child of this timeline, nor the timeline itself";

const ROWS = [{ count: 1, qstamp: [0, 1], actual_length: [4, 1] }];

const table = (xValues: unknown[], yValues: unknown[], id = "tempo") => ({
  type: "TableMap",
  id,
  source_unit: "quarters",
  target_unit: null,
  x_values: xValues,
  y_values: yValues,
});

const piecewise = (breaks: unknown[], maps: JsonObject[]) => ({
  type: "PiecewiseMap",
  id: "sections",
  source_unit: "quarters",
  target_unit: null,
  breaks,
  maps,
});

const linear = (id: string) => ({ type: "LinearMap", id, source_unit: null, target_unit: null });

const view = (id: string, reference: string) => ({
  type: "MeasureNumberMap",
  id,
  source_unit: "quarters",
  target_unit: null,
  measure_map: reference,
});

const maps = (...conversionMaps: JsonObject[]) =>
  manifest([timeline("score", "quarters", [8, 1], { conversion_maps: conversionMaps })]);

describe("conversion maps and MeasureMaps", () => {
  it("holds a TableMap's arrays to agree", () => {
    expect(
      only(
        maps(
          table(
            [
              [0, 1],
              [4, 1],
              [8, 1],
            ],
            [60, 72],
          ),
        ),
      ),
    ).toEqual([
      ["timelines", 0, "conversion_maps", 0, "y_values"],
      "TableMap 'tempo' has 3 x values and 2 y values",
    ]);
    expect(only(maps(table([[0, 1], [2, 1], new JsonFloat(2)], [1, 2, 3])))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "x_values", 2],
      "x value 2.0 of TableMap 'tempo' does not exceed the one before it",
    ]);
    const accepted = maps(table([[0, 1], 0.5, [3, 4]], [1, 2, 3]));
    expect(problems(accepted)).toEqual([]);
    validate(accepted);
  });

  it("gives a PiecewiseMap one map per interval", () => {
    const three = [
      [0, 1],
      [8, 1],
      [16, 1],
    ];
    expect(only(maps(piecewise(three, [linear("a")])))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "maps"],
      "PiecewiseMap 'sections' has 1 map for 3 breaks; it needs 2 maps",
    ]);
    const back = [
      [0, 1],
      [8, 1],
      [4, 1],
    ];
    expect(only(maps(piecewise(back, [linear("a"), linear("b")])))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "breaks", 2],
      "break [4, 1] of PiecewiseMap 'sections' does not exceed the one before it",
    ]);
  });

  it("checks a nested map at its own path", () => {
    const repeated = (id: string) =>
      table(
        [
          [1, 1],
          [1, 1],
        ],
        [1, 2],
        id,
      );
    const chain = {
      type: "ChainMap",
      id: "chain",
      source_unit: "quarters",
      target_unit: null,
      maps: [repeated("tc")],
    };
    const both = {
      type: "CombinationMap",
      id: "both",
      source_unit: "quarters",
      target_unit: null,
      maps: { b: repeated("tb"), a: repeated("ta") },
    };
    const pieces = piecewise(
      [
        [0, 1],
        [8, 1],
      ],
      [repeated("tp")],
    );
    const child = timeline("c", "quarters", [8, 1], {
      offset: [0, 1],
      conversion_maps: [repeated("tk")],
    });
    const root = timeline("score", "quarters", [8, 1], {
      conversion_maps: [chain, both, pieces],
      children: [child],
    });
    const message = (id: string) =>
      `x value [1, 1] of TableMap '${id}' does not exceed the one before it`;
    expect(problems(manifest([root]))).toEqual([
      [["timelines", 0, "conversion_maps", 0, "maps", 0, "x_values", 1], message("tc")],
      [["timelines", 0, "conversion_maps", 1, "maps", "a", "x_values", 1], message("ta")],
      [["timelines", 0, "conversion_maps", 1, "maps", "b", "x_values", 1], message("tb")],
      [["timelines", 0, "conversion_maps", 2, "maps", 0, "x_values", 1], message("tp")],
      [["timelines", 0, "children", 0, "conversion_maps", 0, "x_values", 1], message("tk")],
    ]);
    expect(new Set(identityProblems(manifest([root])).map((problem) => problem.code))).toEqual(
      new Set(["conversion_map"]),
    );
  });

  const record = (id = "bars") => ({
    type: "MeasureRecordMap",
    id,
    source_unit: "quarters",
    target_unit: null,
    measure_map: "measures",
  });
  const scale = (source: string | null, target: string | null = "quarters", id = "scale") => ({
    type: "LinearMap",
    id,
    source_unit: source,
    target_unit: target,
    scalar: [1, 480],
  });
  const HOLDER_IDS: Readonly<Record<string, string>> = {
    ChainMap: "chain",
    CombinationMap: "both",
  };
  const holder = (
    kind: string,
    source: string | null,
    maps: JsonObject[] | JsonObject,
    rest: JsonObject = {},
  ) => ({
    type: kind,
    id: HOLDER_IDS[kind] ?? "sections",
    source_unit: source,
    target_unit: null,
    maps,
    ...rest,
  });
  const ticks = (conversionMaps: JsonObject[], children: JsonObject[] = []) =>
    manifest([timeline("score", "ticks", 3840, { conversion_maps: conversionMaps, children })], {
      measure_maps: [{ id: "measures", rows: ROWS }],
    });

  it("holds a map to convert from its timeline's unit", () => {
    expect(only(ticks([record()]))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "source_unit"],
      "MeasureRecordMap 'bars' has source unit 'quarters', its timeline 'score' has 'ticks'",
    ]);
    const child = timeline("c", "ticks", 960, { offset: 0, conversion_maps: [record()] });
    expect(only(ticks([], [child]))).toEqual([
      ["timelines", 0, "children", 0, "conversion_maps", 0, "source_unit"],
      "MeasureRecordMap 'bars' has source unit 'quarters', its timeline 'c' has 'ticks'",
    ]);
    const chained = holder("ChainMap", "ticks", [scale("ticks"), record()]);
    const loose = scale(null, null, "loose");
    const unstated = holder("PiecewiseMap", null, [scale("seconds", "quarters", "held")], {
      breaks: [0, 960],
    });
    const accepted = ticks([chained, loose, unstated]);
    expect(problems(accepted)).toEqual([]);
    validate(accepted);
  });

  it("holds a held map to convert from its holder's source unit", () => {
    const later = scale("seconds", "quarters", "later");
    const chain = holder("ChainMap", "quarters", [scale("ticks"), later]);
    expect(only(maps(chain))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "maps", 0, "source_unit"],
      "LinearMap 'scale' has source unit 'ticks', its ChainMap 'chain' has 'quarters'",
    ]);
    const both = holder("CombinationMap", "ticks", { bar: record("bar") });
    expect(only(ticks([both]))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "maps", "bar", "source_unit"],
      "MeasureRecordMap 'bar' has source unit 'quarters', its CombinationMap 'both' has 'ticks'",
    ]);
    const pieces = holder("PiecewiseMap", "quarters", [scale("seconds")], {
      breaks: [
        [0, 1],
        [8, 1],
      ],
    });
    expect(only(maps(pieces))).toEqual([
      ["timelines", 0, "conversion_maps", 0, "maps", 0, "source_unit"],
      "LinearMap 'scale' has source unit 'seconds', its PiecewiseMap 'sections' has 'quarters'",
    ]);
    expect(new Set(identityProblems(maps(chain)).map((problem) => problem.code))).toEqual(
      new Set(["conversion_map"]),
    );
  });

  it("holds a measure view to name a MeasureMap", () => {
    const both = {
      type: "CombinationMap",
      id: "both",
      source_unit: "quarters",
      target_unit: null,
      maps: { bar: view("bar", "ghost") },
    };
    const value = manifest(
      [timeline("score", "quarters", [8, 1], { conversion_maps: [view("number", "ghost"), both] })],
      { measure_maps: [{ id: "measures", rows: ROWS }] },
    );
    expect(problems(value)).toEqual([
      [
        ["timelines", 0, "conversion_maps", 0, "measure_map"],
        "'ghost' names no MeasureMap of this manifest",
      ],
      [
        ["timelines", 0, "conversion_maps", 1, "maps", "bar", "measure_map"],
        "'ghost' names no MeasureMap of this manifest",
      ],
    ]);
    expect(new Set(identityProblems(value).map((problem) => problem.code))).toEqual(
      new Set(["dangling_target"]),
    );
    const named = manifest(
      [
        timeline("score", "quarters", [8, 1], { conversion_maps: [view("number", "measures")] }),
        timeline("take", "seconds", new JsonFloat(60)),
      ],
      { measure_maps: [{ id: "measures", rows: ROWS }] },
    );
    expect(problems(named)).toEqual([]);
    validate(named);
  });

  it("shares the manifest scope between MeasureMap ids", () => {
    const value = manifest([timeline("score")], {
      groups: [group("g", ["score"])],
      measure_maps: ["score", "g", "m", "m"].map((id) => ({ id, rows: ROWS })),
    });
    expect(problems(value)).toEqual([
      [
        ["measure_maps", 0, "id"],
        "'score' is not unique in the manifest, first at #/timelines/0/id",
      ],
      [["measure_maps", 1, "id"], "'g' is not unique in the manifest, first at #/groups/0/id"],
      [
        ["measure_maps", 3, "id"],
        "'m' is not unique in the manifest, first at #/measure_maps/2/id",
      ],
    ]);
    expect(new Set(identityProblems(value).map((problem) => problem.code))).toEqual(
      new Set(["duplicate_id"]),
    );
    const named = manifest([timeline("score")], {
      id: "m",
      measure_maps: [{ id: "m", rows: ROWS }],
    });
    expect(only(named)).toEqual([
      ["id"],
      "'m' is not unique in the manifest, first at #/measure_maps/0/id",
    ]);
    expect(identityProblems(named).map((problem) => problem.code)).toEqual(["manifest_id"]);
  });
});

describe("identity", () => {
  it("finds nothing in the bundle document", () => {
    expect(problems(bundle())).toEqual([]);
    validate(bundle());
  });

  it("reports a repeated id within a root at its later occurrence", () => {
    const child = timeline("c", "quarters", [8, 1], { offset: [0, 1], flow_control: targets("m") });
    const root = timeline("bare", "quarters", [8, 1], {
      flow_control: targets("m", "m", "bare"),
      children: [child],
    });
    expect(problems(manifest([root]))).toEqual([
      [
        ["timelines", 0, "flow_control", 1, "id"],
        "'m' is not unique in the manifest, first at #/timelines/0/flow_control/0/id",
      ],
      [
        ["timelines", 0, "flow_control", 2, "id"],
        "'bare' is not unique in the manifest, first at #/timelines/0/id",
      ],
      [
        ["timelines", 0, "children", 0, "flow_control", 0, "id"],
        "'m' is not unique in the manifest, first at #/timelines/0/flow_control/0/id",
      ],
    ]);
  });

  it("scopes a nested map id with its root", () => {
    const units = { source_unit: null, target_unit: null };
    const linear = (id: string): JsonObject => ({ type: "LinearMap", id, ...units });
    const chain = { type: "ChainMap", id: "c", maps: [linear("l"), linear("l")], ...units };
    const piecewise = {
      type: "PiecewiseMap",
      id: "p",
      breaks: [
        [0, 1],
        [4, 1],
      ],
      maps: [linear("l")],
      ...units,
    };
    const combination = {
      type: "CombinationMap",
      id: "cmap_1",
      maps: { output: linear("cmap_1") },
      ...units,
    };
    const region = { id: "l", start: [0, 1], end: [1, 1] };
    const held = ["timelines", 0, "conversion_maps", 0, "maps"];
    expect(
      only(manifest([timeline("s", "quarters", [8, 1], { conversion_maps: [chain] })])),
    ).toEqual([
      [...held, 1, "id"],
      "'l' is not unique in the manifest, first at #/timelines/0/conversion_maps/0/maps/0/id",
    ]);
    expect(
      only(
        manifest([
          timeline("s", "quarters", [8, 1], { conversion_maps: [piecewise], regions: [region] }),
        ]),
      ),
    ).toEqual([
      [...held, 0, "id"],
      "'l' is not unique in the manifest, first at #/timelines/0/regions/0/id",
    ]);
    expect(
      only(manifest([timeline("s", "quarters", [8, 1], { conversion_maps: [combination] })])),
    ).toEqual([
      [...held, "output", "id"],
      "'cmap_1' is not unique in the manifest, first at #/timelines/0/conversion_maps/0/id",
    ]);
  });

  it("holds every id unique across the manifest", () => {
    expect(
      only(
        manifest([
          timeline("a", "quarters", [8, 1], { flow_control: targets("m") }),
          timeline("b", "quarters", [8, 1], { flow_control: targets("m") }),
        ]),
      ),
    ).toEqual([
      ["timelines", 1, "flow_control", 0, "id"],
      "'m' is not unique in the manifest, first at #/timelines/0/flow_control/0/id",
    ]);
    const score = () =>
      timeline("score", "quarters", [8, 1], {
        regions: [{ id: "perf", start: [0, 1], end: [1, 1] }],
      });
    const take = timeline("take", "quarters", [8, 1], {
      children: [timeline("perf", "quarters", [8, 1], { offset: [0, 1] })],
    });
    expect(only(manifest([score(), take]))).toEqual([
      ["timelines", 1, "children", 0, "id"],
      "'perf' is not unique in the manifest, first at #/timelines/0/regions/0/id",
    ]);
    const chain = (id: string) => ({
      type: "ChainMap",
      id,
      source_unit: null,
      target_unit: null,
      maps: [linear("l")],
    });
    expect(
      only(
        manifest([
          timeline("a", "quarters", [8, 1], { conversion_maps: [chain("c")] }),
          timeline("b", "quarters", [8, 1], { conversion_maps: [chain("d")] }),
        ]),
      ),
    ).toEqual([
      ["timelines", 1, "conversion_maps", 0, "maps", 0, "id"],
      "'l' is not unique in the manifest, first at #/timelines/0/conversion_maps/0/maps/0/id",
    ]);
    expect(only(manifest([score()], { groups: [group("perf", ["score"])] }))).toEqual([
      ["groups", 0, "id"],
      "'perf' is not unique in the manifest, first at #/timelines/0/regions/0/id",
    ]);
    const named = manifest([score()], { id: "perf" });
    expect(only(named)).toEqual([
      ["id"],
      "'perf' is not unique in the manifest, first at #/timelines/0/regions/0/id",
    ]);
    expect(identityProblems(named).map((problem) => problem.code)).toEqual(["manifest_id"]);
  });

  it("keeps targets within their timeline", () => {
    const child = timeline("c", "quarters", [7, 1], {
      offset: [1, 2],
      regions: [{ id: "inner", start: [0, 1], end: [1, 1] }],
      flow_control: [...targets("there"), jump("cj", 1, "here"), jump("ck", 2, "c")],
    });
    const fine = { id: "fine", role: "break", manifestation: "fine", coordinate: [6, 1] };
    const root = timeline("bare", "quarters", [8, 1], {
      regions: [{ id: "part", start: [2, 1], end: [3, 1] }],
      flow_control: [
        ...targets("here"),
        fine,
        jump("j1", 1, "here"),
        jump("j2", 2, null),
        jump("j3", 3, "there"),
        jump("j4", 4, "fine"),
        jump("j5", 5, "part"),
        jump("j6", 6, "c"),
        jump("j7", 7, "bare"),
        jump("j8", 8, "inner"),
      ],
      children: [child],
    });
    expect(problems(manifest([root]))).toEqual([
      [["timelines", 0, "flow_control", 4, "targets", 0, "to"], `'there' ${NAMES_NO_PLACE}`],
      [["timelines", 0, "flow_control", 5, "targets", 0, "to"], `'fine' ${NAMES_NO_PLACE}`],
      [["timelines", 0, "flow_control", 9, "targets", 0, "to"], `'inner' ${NAMES_NO_PLACE}`],
      [
        ["timelines", 0, "children", 0, "flow_control", 1, "targets", 0, "to"],
        `'here' ${NAMES_NO_PLACE}`,
      ],
    ]);
  });

  /** A document for each place an id is checked, with the path of `word` in it. */
  const idDocuments = (word: string): [JsonObject, (string | number)[]][] => {
    const linear = { type: "LinearMap", id: word, source_unit: null, target_unit: null };
    const holders: [JsonObject, (string | number)[]][] = [
      [{ type: "ChainMap", id: "c", maps: [linear] }, ["maps", 0, "id"]],
      [
        {
          type: "PiecewiseMap",
          id: "p",
          breaks: [
            [0, 1],
            [4, 1],
          ],
          maps: [linear],
        },
        ["maps", 0, "id"],
      ],
      [{ type: "CombinationMap", id: "o", maps: { output: linear } }, ["maps", "output", "id"]],
    ];
    const flow: JsonObject[] = [
      { id: word, role: "break", manifestation: "fine", coordinate: [1, 1] },
      {
        id: word,
        role: "jump",
        coordinate: [1, 1],
        targets: [{ repeat_count: 1, manifestation: "da_capo" }],
      },
      { id: word, role: "jump_target", manifestation: "coda", coordinate: [1, 1] },
    ];
    return [
      [manifest([timeline(word)]), ["timelines", 0, "id"]],
      [
        manifest([
          timeline("s", "quarters", [8, 1], {
            children: [timeline(word, "quarters", [8, 1], { offset: [0, 1] })],
          }),
        ]),
        ["timelines", 0, "children", 0, "id"],
      ],
      [
        manifest([timeline("s", "quarters", [8, 1], { conversion_maps: [linear] })]),
        ["timelines", 0, "conversion_maps", 0, "id"],
      ],
      ...holders.map(([holder, at]): [JsonObject, (string | number)[]] => [
        manifest([
          timeline("s", "quarters", [8, 1], {
            conversion_maps: [{ source_unit: null, target_unit: null, ...holder }],
          }),
        ]),
        ["timelines", 0, "conversion_maps", 0, ...at],
      ]),
      [
        manifest([
          timeline("s", "quarters", [8, 1], {
            regions: [{ id: word, start: [0, 1], end: [1, 1] }],
          }),
        ]),
        ["timelines", 0, "regions", 0, "id"],
      ],
      [manifest([timeline("s")], { groups: [group(word, ["s"])] }), ["groups", 0, "id"]],
      [
        manifest([timeline("s")], { measure_maps: [{ id: word, rows: ROWS }] }),
        ["measure_maps", 0, "id"],
      ],
      [manifest([timeline("s")], { id: word }), ["id"]],
      ...flow.map((element): [JsonObject, (string | number)[]] => [
        manifest([timeline("s", "quarters", [8, 1], { flow_control: [element] })]),
        ["timelines", 0, "flow_control", 0, "id"],
      ]),
    ];
  };

  it.each([
    "start",
    "end",
    "name",
    "label",
    "card",
    "regions_1",
    "flow_control_907",
    "perf/take 2",
    "https://example.org/piece/score#exposition",
  ])("accepts %s as any id", (word) => {
    for (const [document] of idDocuments(word)) {
      expect(problems(document)).toEqual([]);
      validate(document);
    }
  });

  it("keeps timeline ids unique across roots", () => {
    expect(only(manifest([timeline("piece"), timeline("piece")]))).toEqual([
      ["timelines", 1, "id"],
      "'piece' is not unique in the manifest, first at #/timelines/0/id",
    ]);
    const child = () => timeline("excerpt", "quarters", [8, 1], { offset: [0, 1] });
    const value = manifest([
      timeline("a", "quarters", [8, 1], { children: [child()] }),
      timeline("b", "quarters", [8, 1], { children: [child()] }),
    ]);
    expect(only(value)).toEqual([
      ["timelines", 1, "children", 0, "id"],
      "'excerpt' is not unique in the manifest, first at #/timelines/0/children/0/id",
    ]);
  });

  it("reports a timeline id repeated within a root once", () => {
    const value = manifest([
      timeline("a", "quarters", [8, 1], {
        children: [timeline("a", "quarters", [8, 1], { offset: [0, 1] })],
      }),
    ]);
    expect(problems(value)).toEqual([
      [
        ["timelines", 0, "children", 0, "id"],
        "'a' is not unique in the manifest, first at #/timelines/0/id",
      ],
    ]);
  });

  it("keeps group ids apart", () => {
    expect(only(manifest([timeline("score")], { groups: [group("score", [])] }))).toEqual([
      ["groups", 0, "id"],
      "'score' is not unique in the manifest, first at #/timelines/0/id",
    ]);
    expect(
      only(manifest([timeline("score")], { groups: [group("g", []), group("g", [])] })),
    ).toEqual([["groups", 1, "id"], "'g' is not unique in the manifest, first at #/groups/0/id"]);
  });

  it("keeps the manifest id apart", () => {
    expect(only(manifest([timeline("score")], { id: "score" }))).toEqual([
      ["id"],
      "'score' is not unique in the manifest, first at #/timelines/0/id",
    ]);
    expect(only(manifest([timeline("score")], { id: "g", groups: [group("g", [])] }))).toEqual([
      ["id"],
      "'g' is not unique in the manifest, first at #/groups/0/id",
    ]);
    expect(problems(manifest([timeline("g")], { id: "g", groups: [group("g", [])] }))).toEqual([
      [["groups", 0, "id"], "'g' is not unique in the manifest, first at #/timelines/0/id"],
      [["id"], "'g' is not unique in the manifest, first at #/timelines/0/id"],
    ]);
  });

  it("checks members", () => {
    expect(only(manifest([timeline("score")], { groups: [group("g", ["tempo"])] }))).toEqual([
      ["groups", 0, "members", 0],
      "'tempo' names no timeline or virtual timeline of this manifest",
    ]);
    const piece = () =>
      timeline("piece", "quarters", [8, 1], {
        children: [timeline("half", "quarters", [4, 1], { offset: [4, 1] })],
      });
    expect(only(manifest([piece()], { groups: [group("g", ["piece", "half"])] }))).toEqual([
      ["groups", 0, "members", 1],
      "member 'half' lies inside member 'piece' of the same group",
    ]);
    expect(only(manifest([piece()], { groups: [group("g", ["half", "piece"])] }))).toEqual([
      ["groups", 0, "members", 1],
      "member 'piece' contains member 'half' of the same group",
    ]);
  });

  it("accepts a child and its root in other groups or none", () => {
    const value = bundle();
    validate(value);
    ((value.groups as unknown as [JsonObject])[0].members as string[]).push("recording");
    (((value.graphical as unknown as JsonObject).order as JsonObject).group_1 as string[]).push(
      "recording",
    );
    validate(value);
  });

  it("accepts a timeline in two groups", () => {
    const value = manifest([timeline("t"), timeline("u"), timeline("v")], {
      groups: [group("g1", ["t", "u"]), group("g2", ["t", "v"])],
    });
    expect(problems(value)).toEqual([]);
    validate(value);
  });

  it("keeps a group without members", () => {
    validate(manifest([timeline("score")], { groups: [group("empty", [])] }));
  });

  it("checks display orders", () => {
    const order = (value: JsonObject) => (value.graphical as JsonObject).order as JsonObject;
    let value = bundle();
    order(value).g9 = [];
    expect(only(value)).toEqual([
      ["graphical", "order", "g9"],
      "'g9' names no group, timeline or virtual timeline of this manifest",
    ]);
    value = bundle();
    order(value).group_1 = ["score", "page", "performance"];
    expect(only(value)).toEqual([
      ["graphical", "order", "group_1", 1],
      "'page' is not a member of group 'group_1'",
    ]);
    value = bundle();
    order(value).group_2 = ["page"];
    expect(only(value)).toEqual([
      ["graphical", "order", "group_2"],
      "member 'excerpt' of group 'group_2' is missing",
    ]);
    value = bundle();
    delete order(value).group_2;
    validate(value);
  });

  /** `score` with a region `intro` and a child `take` holding a child `bar`. */
  const banded = (order: JsonObject, rest: JsonObject = {}) =>
    manifest(
      [
        timeline("score", "quarters", [8, 1], {
          regions: [{ id: "intro", start: [0, 1], end: [1, 1] }],
          children: [
            timeline("take", "quarters", [4, 1], {
              offset: [0, 1],
              children: [timeline("bar", "quarters", [2, 1], { offset: [0, 1] })],
            }),
          ],
        }),
      ],
      { ...rest, graphical: { order } },
    );

  const DEFAULT_BANDS = [
    "children",
    "conversion_maps",
    "line",
    "markers",
    "regions",
    "flow_control",
  ];
  const SCORE_BANDS = ["children", "markers", "line", "conversion_maps", "regions", "flow_control"];

  it("accepts a band order at a root and at a descendant", () => {
    for (const value of [
      banded({ score: DEFAULT_BANDS }),
      banded({ score: SCORE_BANDS }),
      banded({
        take: [...DEFAULT_BANDS].reverse(),
        bar: ["line", "children", "conversion_maps", "markers", "regions", "flow_control"],
      }),
    ]) {
      expect(problems(value)).toEqual([]);
      validate(value);
    }
  });

  it.each(["annotations", "region", "score", "score/regions_1", "Regions"])(
    "refuses %s in a band order",
    (stranger) => {
      expect(only(banded({ score: [...SCORE_BANDS, stranger] }))).toEqual([
        ["graphical", "order", "score", 6],
        `'${stranger}' is not 'line' or a facet, in the band order of 'score'`,
      ]);
    },
  );

  it.each([
    [["markers", "line"]],
    [["line", "flow_control"]],
    [["line"]],
    [["regions", "line"]],
    [SCORE_BANDS.slice(0, -1)],
  ])("accepts the band order %j, which leaves facets out", (order) => {
    const value = banded({ score: order, take: ["line", "children"] });
    expect(problems(value)).toEqual([]);
    validate(value);
  });

  it.each([[["markers", "regions"]], [[]]])("refuses the band order %j without line", (order) => {
    expect(only(banded({ score: order }))).toEqual([
      ["graphical", "order", "score"],
      "'line' is missing from the band order of 'score'",
    ]);
  });

  it("checks band orders", () => {
    expect(only(banded({ intro: DEFAULT_BANDS }))).toEqual([
      ["graphical", "order", "intro"],
      "'intro' names no group, timeline or virtual timeline of this manifest",
    ]);
    expect(only(banded({ nothing: [] }))).toEqual([
      ["graphical", "order", "nothing"],
      "'nothing' names no group, timeline or virtual timeline of this manifest",
    ]);
  });

  it("reads a key naming a group and a timeline as the group's", () => {
    const value = banded({ score: ["score"] }, { groups: [group("score", [])] });
    expect(problems(value)).toEqual([
      [["groups", 0, "id"], "'score' is not unique in the manifest, first at #/timelines/0/id"],
      [["graphical", "order", "score", 0], "'score' is not a member of group 'score'"],
    ]);
  });

  it("requires a child to share its parent's unit", () => {
    expect(
      only(
        manifest([
          timeline("score", "quarters", [8, 1], {
            children: [
              timeline("take", "seconds", [4, 1], { offset: [2, 1], number_type: "fraction" }),
            ],
          }),
        ]),
      ),
    ).toEqual([
      ["timelines", 0, "children", 0, "unit"],
      "child 'take' has unit 'seconds', its parent 'score' has 'quarters'",
    ]);
    const number = timeline("n", "number", [4, 1], { offset: [0, 1], number_type: "fraction" });
    expect(only(manifest([timeline("score", "quarters", [8, 1], { children: [number] })]))).toEqual(
      [
        ["timelines", 0, "children", 0, "unit"],
        "child 'n' has unit 'number', its parent 'score' has 'quarters'",
      ],
    );
    const grandchild = timeline("b", "ticks", 4, { offset: [1, 1] });
    const parent = timeline("a", "quarters", [8, 1], { offset: [0, 1], children: [grandchild] });
    // ticks admit int alone, so the grandchild breaks the number type as
    // well: reported after its unit, at its unit, as it states none.
    expect(
      problems(manifest([timeline("score", "quarters", [8, 1], { children: [parent] })])),
    ).toEqual([
      [
        ["timelines", 0, "children", 0, "children", 0, "unit"],
        "child 'b' has unit 'ticks', its parent 'a' has 'quarters'",
      ],
      [
        ["timelines", 0, "children", 0, "children", 0, "unit"],
        "child 'b' has the number type 'int', its parent 'a' has 'fraction'",
      ],
    ]);
    const same = timeline("c", "quarters", [8, 1], { offset: [0, 1] });
    expect(
      problems(manifest([timeline("score", "quarters", [8, 1], { children: [same] })])),
    ).toEqual([]);
  });

  it("accepts a negative offset, of a child or a root", () => {
    const take = (offset: unknown) =>
      manifest([
        timeline("recording", "seconds", 60, {
          children: [timeline("take", "seconds", 4, { offset })],
        }),
      ]);
    const child = (offset: unknown) =>
      manifest([
        timeline("score", "quarters", [8, 1], {
          children: [timeline("c", "quarters", [8, 1], { offset })],
        }),
      ]);
    const grandchild = timeline("b", "quarters", [8, 1], { offset: [-1, 2] });
    const parent = timeline("a", "quarters", [8, 1], { offset: [0, 1], children: [grandchild] });
    for (const value of [
      take(-1.5),
      child([-1, 1000000]),
      manifest([timeline("score", "quarters", [8, 1], { children: [parent] })]),
      {
        timetoshare: "0.2.0",
        timelines: [
          {
            id: "piece",
            unit: "quarters",
            length: [32, 1],
            children: [{ id: "take", unit: "quarters", offset: [-3, 2], length: [4, 1] }],
          },
        ],
      },
      child([0, 1]),
      take(-0),
      manifest([timeline("take", "seconds", 2.5, { offset: -1700000000.25 })]),
      manifest([timeline("score", "quarters", [8, 1], { offset: [-3, 2] })]),
    ]) {
      expect(problems(value)).toEqual([]);
      validate(value);
    }
    const long = timeline("take", "quarters", [40, 1], { offset: [-3, 2] });
    expect(only(manifest([timeline("piece", "quarters", [32, 1], { children: [long] })]))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'take' ends at [77, 2], beyond the length [32, 1] of its parent 'piece'",
    ]);
  });

  it("requires a child to lie within its parent's known length", () => {
    const recording = (length: unknown, ...children: JsonObject[]) =>
      manifest([timeline("recording", "seconds", length, { children })]);
    const take = (length: unknown, offset: unknown) =>
      timeline("take", "seconds", length, { offset });
    const score = (length: unknown, ...children: JsonObject[]) =>
      manifest([timeline("score", "quarters", length, { children })]);
    expect(only(recording(new JsonFloat(60), take(null, new JsonFloat(75))))).toEqual([
      ["timelines", 0, "children", 0, "offset"],
      "offset 75.0 of 'take' is beyond the length 60.0 of its parent 'recording'",
    ]);
    expect(only(score([8, 1], timeline("c", "quarters", [2, 1], { offset: [9, 1] })))).toEqual([
      ["timelines", 0, "children", 0, "offset"],
      "offset [9, 1] of 'c' is beyond the length [8, 1] of its parent 'score'",
    ]);
    expect(only(score([10, 1], timeline("coda", "quarters", [4, 1], { offset: [8, 1] })))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'coda' ends at [12, 1], beyond the length [10, 1] of its parent 'score'",
    ]);
    expect(only(recording(0.75, take(0.5, 0.5)))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'take' ends at 1.0, beyond the length 0.75 of its parent 'recording'",
    ]);
    expect(only(recording(0.3, take(0.2, 0.1)))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'take' ends at 0.30000000000000004, beyond the length 0.3 of its parent 'recording'",
    ]);
    // A length no double equals, a Fraction pair, is added exactly on a float
    // axis too (the schema refuses the pair there, as a representation).
    const third = timeline("take", "seconds", [1, 3], { offset: 0.5 });
    expect(problems(recording(0.75, third))).toEqual([
      [
        ["timelines", 0, "children", 0, "length"],
        "child 'take' ends at [5, 6], beyond the length 0.75 of its parent 'recording'",
      ],
    ]);
    const midi = timeline("midi", "ticks", 480, {
      children: [timeline("m", "ticks", 240, { offset: 480 })],
    });
    expect(only(manifest([midi]))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'm' ends at 720, beyond the length 480 of its parent 'midi'",
    ]);
    const loose = timeline("f", "quarters", 2.5, {
      offset: new JsonFloat(7),
      number_type: "float",
    });
    const floating = timeline("score", "quarters", new JsonFloat(8), {
      number_type: "float",
      children: [loose],
    });
    expect(only(manifest([floating]))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'f' ends at 9.5, beyond the length 8.0 of its parent 'score'",
    ]);
    const other = timeline("take", "seconds", [100, 1], {
      offset: [2, 1],
      number_type: "fraction",
    });
    expect(problems(score([8, 1], other))).toEqual([
      [
        ["timelines", 0, "children", 0, "unit"],
        "child 'take' has unit 'seconds', its parent 'score' has 'quarters'",
      ],
    ]);
    const grandchild = timeline("b", "quarters", [2, 1], { offset: [3, 1] });
    const child = timeline("a", "quarters", [4, 1], { offset: [0, 1], children: [grandchild] });
    expect(only(score([8, 1], child))).toEqual([
      ["timelines", 0, "children", 0, "children", 0, "length"],
      "child 'b' ends at [5, 1], beyond the length [4, 1] of its parent 'a'",
    ]);
    const line = timeline("line", "quarters", [8, 1], {
      is_segment_line: true,
      children: [
        timeline("a", "quarters", null, { offset: [0, 1] }),
        timeline("b", "quarters", [1, 1], { offset: [10, 1] }),
      ],
    });
    expect(problems(manifest([line]))).toEqual([
      [
        ["timelines", 0, "children", 0, "length"],
        "child 'a' ends at [10, 1], beyond the length [8, 1] of its parent 'line'",
      ],
      [
        ["timelines", 0, "children", 1, "offset"],
        "offset [10, 1] of 'b' is beyond the length [8, 1] of its parent 'line'",
      ],
      [["timelines", 0, "length"], "the segments of segment line 'line' do not end at its length"],
    ]);
    for (const value of [
      recording(new JsonFloat(60), take(null, new JsonFloat(60))),
      score([10, 1], timeline("c", "quarters", [2, 1], { offset: [8, 1] })),
      recording(0.75, take(0.25, 0.5)),
      score(null, timeline("c", "quarters", [8, 1], { offset: [100, 1] })),
    ]) {
      expect(problems(value)).toEqual([]);
      validate(value);
    }
  });

  it("ends a child on a float axis at the double sum", () => {
    const nested = (length: unknown, childLength: unknown, offset: unknown, numberType: string) =>
      manifest([
        timeline("outer", "points", length, {
          number_type: numberType,
          children: [timeline("inner", "points", childLength, { offset, number_type: numberType })],
        }),
      ]);
    // Three doubles whose exact sum exceeds the parent by 3/2^46 while their double sum equals it.
    const fits = nested(932.2326510101616, 855.5289364103584, 76.70371459980326, "float");
    expect(76.70371459980326 + 855.5289364103584).toBe(932.2326510101616);
    expect(problems(fits)).toEqual([]);
    validate(fits);
    expect(only(nested(932.2326510101616, 855.53, 76.70371459980326, "float"))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'inner' ends at 932.2337145998032, beyond the length 932.2326510101616 of its parent 'outer'",
    ]);
    const pairs = [
      [2050001279156237, 2199023255552],
      [7525312107856185, 8796093022208],
      [5397544070150107, 70368744177664],
    ];
    expect(pairs.map((pair) => exact(pair))).toEqual(
      [932.2326510101616, 855.5289364103584, 76.70371459980326].map((value) => exact(value)),
    );
    expect(only(nested(pairs[0], pairs[1], pairs[2], "fraction"))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      "child 'inner' ends at [65600040932999587, 70368744177664], beyond the length [2050001279156237, 2199023255552] of its parent 'outer'",
    ]);
  });

  it("ends a child without a double sum at the exact sum", () => {
    const nested = (length: unknown, childLength: unknown, offset: unknown) =>
      manifest([
        timeline("outer", "points", length, {
          children: [timeline("inner", "points", childLength, { offset })],
        }),
      ]);
    const huge = new JsonFloat(1e308);
    expect(1e308 + 1e308).toBe(Number.POSITIVE_INFINITY);
    expect(only(nested(new JsonFloat(1.7976931348623157e308), huge, huge))).toEqual([
      ["timelines", 0, "children", 0, "length"],
      `child 'inner' ends at [${2n * BigInt(1e308)}, 1], beyond the length 1.7976931348623157e+308 of its parent 'outer'`,
    ]);
    const beyond = nested(new JsonFloat(1), 10n ** 400n, 0.5);
    expect(Number(10n ** 400n)).toBe(Number.POSITIVE_INFINITY);
    expect(problems(beyond)).toEqual([
      [
        ["timelines", 0, "children", 0, "length"],
        `child 'inner' ends at [${2n * 10n ** 400n + 1n}, 2], beyond the length 1.0 of its parent 'outer'`,
      ],
    ]);
    expect(() => validate(beyond)).toThrow(expect.objectContaining({ code: "representation" }));
  });

  it.each([
    [
      "region_id_duplicate_across_roots",
      "'region_1' is not unique in the manifest, first at #/timelines/0/regions/0/id",
    ],
    ["band_order_missing_line", "'line' is missing from the band order of 'score'"],
    [
      "band_order_unknown_entry",
      "'annotations' is not 'line' or a facet, in the band order of 'score'",
    ],
    [
      "band_order_old_form",
      "'score/regions_1' is not 'line' or a facet, in the band order of 'score'",
    ],
    [
      "order_unknown_group",
      "'group_9' names no group, timeline or virtual timeline of this manifest",
    ],
    ["child_unit_differs", "child 'take' has unit 'seconds', its parent 'score' has 'quarters'"],
    [
      "child_offset_beyond_parent",
      "offset 75.0 of 'take' is beyond the length 60.0 of its parent 'recording'",
    ],
    [
      "child_end_beyond_parent",
      "child 'coda' ends at [12, 1], beyond the length [10, 1] of its parent 'score'",
    ],
    [
      "timestamp_timeline_unknown",
      "'ghost' names no timeline or virtual timeline of this manifest",
    ],
    [
      "timestamp_coordinate_beyond_length",
      "coordinate [5, 1] of 'timestamp_1' is beyond the length [4, 1] of its timeline 'verse'",
    ],
    [
      "timestamp_coordinate_negative",
      "coordinate [-1, 1] of 'timestamp_1' lies before the start of its timeline 'score'",
    ],
    [
      "timestamp_id_is_timeline_id",
      "'timestamp_1' is not unique in the manifest, first at #/timelines/0/id",
    ],
    [
      "groupstamp_without_group",
      "'timestamp_1' is a groupstamp, but its timeline 'clt_1' is a member of no group and lies in none",
    ],
    [
      "groupstamp_child_without_group",
      "'timestamp_3' is a groupstamp, but its timeline 'clt_2' is a member of no group and lies in none",
    ],
    [
      "groupstamp_member_parent",
      "'timestamp_5' is a groupstamp, but its timeline 'piece' is a member of no group and lies in none",
    ],
  ])("states the message of the shared case %s", (name, message) => {
    const testCase = rejectionCase(name);
    if (!isJsonObject(testCase.manifest)) throw new Error(`${name} holds no manifest object`);
    expect(only(timetoshare.withBareIds(testCase.manifest))).toEqual([testCase.path, message]);
  });

  it("accepts named timestamps on their timelines", () => {
    const segments = timeline("form", "quarters", [8, 1], {
      is_segment_line: true,
      children: [
        timeline("a", "quarters", [4, 1], { offset: [0, 1] }),
        timeline("b", "quarters", [4, 1], { offset: [4, 1] }),
      ],
    });
    for (const value of [
      stamped([
        stamp("timestamp_1", "score", [0, 1]),
        stamp("timestamp_2", "score", [8, 1]),
        stamp("timestamp_3", "verse", [0, 1]),
        stamp("timestamp_4", "verse", [4, 1]),
        stamp("timestamp_5", "score", [3, 2], "Climax"),
        stamp("timestamp_6", "score", [3, 2], "Climax"),
      ]),
      manifest([timeline("score"), segments], {
        graphical: { timestamps: [stamp("timestamp_1", "b", [4, 1])] },
      }),
      manifest([timeline("take", "seconds", null)], {
        graphical: { timestamps: [stamp("timestamp_1", "take", new JsonFloat(1e6))] },
      }),
      manifest([timeline("midi", "ticks", 480)], {
        graphical: { timestamps: [stamp("timestamp_1", "midi", 480)] },
      }),
    ]) {
      expect(problems(value)).toEqual([]);
      validate(value);
    }
  });

  it("accepts a named timestamp displaying any set of its parts", () => {
    const every = ["wedge", "name", "id", "coordinate", "cross_section"];
    for (const display of [[], ["id"], every, [...every].reverse()]) {
      const value = stamped([displayed(display)]);
      expect(problems(value)).toEqual([]);
      validate(value);
    }
  });

  it("accepts any ID for a named timestamp", () => {
    const value = stamped([
      stamp("timestamp_3kq9x0m2ztb7a", "score", [1, 1]),
      stamp("Bar 2", "score", [2, 1]),
      stamp("timestamp_01", "verse", [1, 1]),
    ]);
    expect(problems(value)).toEqual([]);
    validate(value);
  });

  it("accepts any ID for a resource, a MatchStamp and an alignment anchor", () => {
    const free = new Map([
      ["#matchstamp_1", "#matchstamp_3kq9x0m2ztb7a"],
      ["#matchstamp_2", "#Take 2, downbeat"],
      ["#anchor_1", "#anchor_00000000000zz"],
      ["#anchor_2", "#Bar 2"],
      ["#timestamp_1", "#score at bar 2"],
    ]);
    const renamed = (item: unknown): unknown => {
      if (Array.isArray(item)) return item.map(renamed);
      if (isJsonObject(item)) {
        return Object.fromEntries(
          Object.entries(item).map(([key, member]) => [key, renamed(member)]),
        );
      }
      return typeof item === "string" ? (free.get(item) ?? item) : item;
    };
    const value = renamed(plain(loads(fixtureText("bundles/bundle_matchstamps")))) as JsonObject;
    value.resources = [
      {
        id: "#MatchClaims of both takes",
        type: "MatchClaim",
        timelines: ["#score", "#take_1", "#take_2"],
        url: "match_claims.parquet",
      },
      {
        id: "#resource_0a1b2c3d4e5f6",
        type: "MidiNote",
        timelines: ["#take_2"],
        url: "notes.parquet",
      },
    ];
    expect(timetoshare.identityProblems(value)).toEqual([]);
    expect(timetoshare.matchstampProblems(value)).toEqual([]);
    timetoshare.validate(value);
  });

  it("holds a named timestamp to name a timeline", () => {
    expect(only(stamped([stamp("timestamp_1", "ghost", [1, 1])]))).toEqual([
      ["graphical", "timestamps", 0, "timeline"],
      "'ghost' names no timeline or virtual timeline of this manifest",
    ]);
    const value = stamped([stamp("timestamp_1", "g", [1, 1])], {
      groups: [group("g", ["score"])],
    });
    expect(only(value)).toEqual([
      ["graphical", "timestamps", 0, "timeline"],
      "'g' names no timeline or virtual timeline of this manifest",
    ]);
  });

  it("holds a named timestamp within its timeline", () => {
    expect(only(stamped([stamp("timestamp_1", "score", [17, 2])]))).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate [17, 2] of 'timestamp_1' is beyond the length [8, 1] of its timeline 'score'",
    ]);
    expect(problems(stamped([stamp("timestamp_1", "score", [16, 2])]))).toEqual([]);
    expect(only(stamped([stamp("timestamp_1", "verse", [5, 1])]))).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate [5, 1] of 'timestamp_1' is beyond the length [4, 1] of its timeline 'verse'",
    ]);
    expect(only(stamped([stamp("timestamp_1", "verse", [-1, 2])]))).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate [-1, 2] of 'timestamp_1' lies before the start of its timeline 'verse'",
    ]);
    const take = manifest([timeline("take", "seconds", new JsonFloat(60))], {
      graphical: { timestamps: [stamp("timestamp_1", "take", 60.5)] },
    });
    expect(only(take)).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate 60.5 of 'timestamp_1' is beyond the length 60.0 of its timeline 'take'",
    ]);
    const openEnded = manifest([timeline("take", "seconds", null)], {
      graphical: { timestamps: [stamp("timestamp_1", "take", -0.5)] },
    });
    expect(only(openEnded)).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate -0.5 of 'timestamp_1' lies before the start of its timeline 'take'",
    ]);
  });

  it("shares the manifest scope with named timestamp ids", () => {
    const named = manifest([timeline("timestamp_1")], {
      graphical: { timestamps: [stamp("timestamp_1", "timestamp_1", [1, 1])] },
    });
    expect(only(named)).toEqual([
      ["graphical", "timestamps", 0, "id"],
      "'timestamp_1' is not unique in the manifest, first at #/timelines/0/id",
    ]);
    const grouped = stamped([stamp("timestamp_1", "score", [1, 1])], {
      groups: [group("timestamp_1", ["score"])],
    });
    expect(only(grouped)).toEqual([
      ["graphical", "timestamps", 0, "id"],
      "'timestamp_1' is not unique in the manifest, first at #/groups/0/id",
    ]);
    const twice = stamped([
      stamp("timestamp_1", "score", [1, 1]),
      stamp("timestamp_1", "verse", [1, 1]),
    ]);
    expect(only(twice)).toEqual([
      ["graphical", "timestamps", 1, "id"],
      "'timestamp_1' is not unique in the manifest, first at #/graphical/timestamps/0/id",
    ]);
    const identified = stamped([stamp("timestamp_1", "score", [1, 1])], { id: "timestamp_1" });
    expect(only(identified)).toEqual([
      ["id"],
      "'timestamp_1' is not unique in the manifest, first at #/graphical/timestamps/0/id",
    ]);
  });

  it.each([
    [
      "empty name",
      stamp("timestamp_1", "score", [1, 1], ""),
      ["graphical", "timestamps", 0, "name"],
    ],
    [
      "null name",
      { ...stamp("timestamp_1", "score", [1, 1]), name: null },
      ["graphical", "timestamps", 0, "name"],
    ],
    [
      "no coordinate",
      { id: "timestamp_1", timeline: "score", name: "Entry" },
      ["graphical", "timestamps", 0],
    ],
    ["display not an array", displayed("wedge"), ["graphical", "timestamps", 0, "display"]],
    [
      "display word in another case",
      displayed(["wedge", "Wedge"]),
      ["graphical", "timestamps", 0, "display", 1],
    ],
    ["display part word", displayed(["line"]), ["graphical", "timestamps", 0, "display", 0]],
    ["display number", displayed([1]), ["graphical", "timestamps", 0, "display", 0]],
    [
      "display repeated word",
      displayed(["name", "name"]),
      ["graphical", "timestamps", 0, "display"],
    ],
  ])("lets the schema shape a named timestamp: %s", (_, entry, path) => {
    try {
      validate(stamped([entry]));
    } catch (error) {
      if (!(error instanceof SchemaValidationError)) throw error;
      expect([error.code, error.path]).toEqual(["schema", path]);
      return;
    }
    throw new Error("value was accepted");
  });

  it("reports every step in order", () => {
    const first = timeline("first", "quarters", [8, 1], {
      flow_control: [jump("j", 1, "nowhere")],
      conversion_maps: [
        view("bars", "no-measures"),
        table(
          [
            [0, 1],
            [4, 1],
            [8, 1],
          ],
          [60, 72],
        ),
      ],
      children: [
        timeline("kid", "seconds", [1, 1], { offset: [-1, 1], number_type: "fraction" }),
        timeline("gone", "quarters", null, { offset: [9, 1] }),
        timeline("late", "quarters", [8, 1], { offset: [6, 1] }),
      ],
    });
    const second = timeline("second", "quarters", [8, 1], {
      regions: [{ id: "kid", start: [0, 1], end: [1, 1] }],
    });
    const value = manifest([first, second, timeline("second")], {
      id: "g2",
      groups: [group("first", ["ghost", "second"]), group("g2", ["second"])],
      measure_maps: [{ id: "first", rows: ROWS }],
      graphical: {
        order: {
          zz: [],
          kid: ["regions_2", "children", "conversion_maps", "markers", "regions", "flow_control"],
          g2: ["stranger"],
        },
        timestamps: [
          stamp("timestamp_1", "nowhere", [1, 1]),
          stamp("timestamp_2", "first", [9, 1]),
          stamp("timestamp_2", "first", [-1, 1]),
        ],
      },
    });
    expect(problems(value)).toEqual([
      [["timelines", 0, "flow_control", 0, "targets", 0, "to"], `'nowhere' ${NAMES_NO_PLACE}`],
      [
        ["timelines", 0, "conversion_maps", 0, "measure_map"],
        "'no-measures' names no MeasureMap of this manifest",
      ],
      [
        ["timelines", 0, "conversion_maps", 1, "y_values"],
        "TableMap 'tempo' has 3 x values and 2 y values",
      ],
      [
        ["timelines", 0, "children", 0, "unit"],
        "child 'kid' has unit 'seconds', its parent 'first' has 'quarters'",
      ],
      [
        ["timelines", 0, "children", 1, "offset"],
        "offset [9, 1] of 'gone' is beyond the length [8, 1] of its parent 'first'",
      ],
      [
        ["timelines", 0, "children", 2, "length"],
        "child 'late' ends at [14, 1], beyond the length [8, 1] of its parent 'first'",
      ],
      [
        ["timelines", 1, "regions", 0, "id"],
        "'kid' is not unique in the manifest, first at #/timelines/0/children/0/id",
      ],
      [["timelines", 2, "id"], "'second' is not unique in the manifest, first at #/timelines/1/id"],
      [["groups", 0, "id"], "'first' is not unique in the manifest, first at #/timelines/0/id"],
      [
        ["measure_maps", 0, "id"],
        "'first' is not unique in the manifest, first at #/timelines/0/id",
      ],
      [
        ["graphical", "timestamps", 2, "id"],
        "'timestamp_2' is not unique in the manifest, first at #/graphical/timestamps/1/id",
      ],
      [["id"], "'g2' is not unique in the manifest, first at #/groups/1/id"],
      [
        ["groups", 0, "members", 0],
        "'ghost' names no timeline or virtual timeline of this manifest",
      ],
      [["graphical", "order", "g2", 0], "'stranger' is not a member of group 'g2'"],
      [["graphical", "order", "g2"], "member 'second' of group 'g2' is missing"],
      [
        ["graphical", "order", "kid", 0],
        "'regions_2' is not 'line' or a facet, in the band order of 'kid'",
      ],
      [["graphical", "order", "kid"], "'line' is missing from the band order of 'kid'"],
      [
        ["graphical", "order", "zz"],
        "'zz' names no group, timeline or virtual timeline of this manifest",
      ],
      [
        ["graphical", "timestamps", 0, "timeline"],
        "'nowhere' names no timeline or virtual timeline of this manifest",
      ],
      [
        ["graphical", "timestamps", 1, "coordinate"],
        "coordinate [9, 1] of 'timestamp_2' is beyond the length [8, 1] of its timeline 'first'",
      ],
      [
        ["graphical", "timestamps", 2, "coordinate"],
        "coordinate [-1, 1] of 'timestamp_2' lies before the start of its timeline 'first'",
      ],
    ]);
    expect(identityProblems(value).map((problem) => problem.code)).toEqual([
      ...Array<string>(2).fill("dangling_target"),
      "conversion_map",
      "child_unit",
      "child_offset",
      "child_end",
      ...Array<string>(5).fill("duplicate_id"),
      "manifest_id",
      "group_member",
      ...Array<string>(2).fill("display_order"),
      ...Array<string>(2).fill("band_order"),
      "order_key",
      "timestamp_timeline",
      ...Array<string>(2).fill("timestamp_coordinate"),
    ]);
    expect(() => validate(value)).toThrow(identityProblems(value)[0]?.message);
  });
});

const elision = (
  id: string,
  line: string,
  start: unknown,
  end: unknown,
  rest: JsonObject = {},
): JsonObject => ({ id, timeline: line, start, end, ...rest });

/** `score` (8 quarters) with `verse` (4 at 2), and elisions. */
const elided = (elisions: JsonObject[], members: JsonObject = {}): JsonObject =>
  manifest(
    [
      timeline("score", "quarters", [8, 1], {
        children: [timeline("verse", "quarters", [4, 1], { offset: [2, 1] })],
      }),
    ],
    { graphical: { elisions }, ...members },
  );

describe("elisions", () => {
  it("accepts overlapping elisions without a warning", () => {
    const value = elided(
      [
        elision("elision_1", "score", [0, 1], [4, 1]),
        elision("elision_2", "score", [2, 1], [6, 1]),
        elision("elision_3", "verse", [0, 1], [4, 1]),
        elision("elision_4", "score", [0, 1], [4, 1], { width: { canvas: 12 } }),
      ],
      { "@context": timetoshare.FORMAT_CONTEXT },
    );
    expect(problems(value)).toEqual([]);
    validate(value);
    expect(manifestWarnings(value)).toEqual([]);
    expect(unknownKeys(value)).toEqual([]);
  });

  it("accepts elisions on their timelines", () => {
    const segments = timeline("form", "quarters", [8, 1], {
      is_segment_line: true,
      children: [
        timeline("a", "quarters", [4, 1], { offset: [0, 1] }),
        timeline("b", "quarters", [4, 1], { offset: [4, 1] }),
      ],
    });
    for (const value of [
      elided([elision("elision_1", "score", [0, 1], [8, 1])]),
      manifest([timeline("score"), segments], {
        graphical: { elisions: [elision("elision_1", "b", [1, 1], [4, 1])] },
      }),
      manifest([timeline("take", "quarters", null)], {
        graphical: { elisions: [elision("elision_1", "take", [100, 1], [200, 1])] },
      }),
      manifest([timeline("take", "seconds", new JsonFloat(60))], {
        graphical: { elisions: [elision("elision_1", "take", 1, 2.5)] },
      }),
    ]) {
      expect(problems(value)).toEqual([]);
      validate(value);
    }
  });

  it("holds an elision to name a timeline", () => {
    expect(only(elided([elision("elision_1", "ghost", [1, 1], [3, 1])]))).toEqual([
      ["graphical", "elisions", 0, "timeline"],
      "'ghost' names no timeline or virtual timeline of this manifest",
    ]);
    const value = elided([elision("elision_1", "g", [1, 1], [3, 1])], {
      groups: [group("g", ["score"])],
    });
    expect(only(value)).toEqual([
      ["graphical", "elisions", 0, "timeline"],
      "'g' names no timeline or virtual timeline of this manifest",
    ]);
  });

  it("holds an elision in order within its timeline", () => {
    expect(only(elided([elision("elision_1", "score", [-1, 1], [3, 1])]))).toEqual([
      ["graphical", "elisions", 0, "start"],
      "start [-1, 1] of 'elision_1' lies before the start of its timeline 'score'",
    ]);
    expect(only(elided([elision("elision_1", "verse", [1, 1], [5, 1])]))).toEqual([
      ["graphical", "elisions", 0, "end"],
      "end [5, 1] of 'elision_1' is beyond the length [4, 1] of its timeline 'verse'",
    ]);
    expect(only(elided([elision("elision_1", "score", [5, 1], [2, 1])]))).toEqual([
      ["graphical", "elisions", 0, "end"],
      "end [2, 1] of 'elision_1' does not lie after its start [5, 1]",
    ]);
    expect(only(elided([elision("elision_1", "score", [3, 1], [3, 1])]))).toEqual([
      ["graphical", "elisions", 0, "end"],
      "end [3, 1] of 'elision_1' does not lie after its start [3, 1]",
    ]);
    // The start is reported before anything else of the same elision.
    expect(problems(elided([elision("elision_1", "verse", [-1, 1], [-2, 1])]))[0]).toEqual([
      ["graphical", "elisions", 0, "start"],
      "start [-1, 1] of 'elision_1' lies before the start of its timeline 'verse'",
    ]);
    const openEnded = manifest([timeline("take", "quarters", null)], {
      graphical: { elisions: [elision("elision_1", "take", [-1, 1], [2, 1])] },
    });
    expect(only(openEnded)).toEqual([
      ["graphical", "elisions", 0, "start"],
      "start [-1, 1] of 'elision_1' lies before the start of its timeline 'take'",
    ]);
  });

  it("shares the manifest's ID scope", () => {
    const value = elided([elision("timestamp_1", "score", [1, 1], [3, 1])]);
    (value.graphical as JsonObject).timestamps = [stamp("timestamp_1", "score", [1, 1])];
    expect(only(value)).toEqual([
      ["graphical", "elisions", 0, "id"],
      "'timestamp_1' is not unique in the manifest, first at #/graphical/timestamps/0/id",
    ]);
    expect(
      only(elided([elision("elision_1", "score", [1, 1], [3, 1])], { id: "elision_1" })),
    ).toEqual([
      ["id"],
      "'elision_1' is not unique in the manifest, first at #/graphical/elisions/0/id",
    ]);
  });

  it.each([
    [
      elision("elision_1", "score", new JsonFloat(1), [3, 1]),
      ["graphical", "elisions", 0, "start"],
      "start 1.0 of 'elision_1' is a float on a fraction axis: write [1, 1]",
    ],
    [
      elision("elision_1", "score", [1, 1], [3, 1], { width: { span: 2 } }),
      ["graphical", "elisions", 0, "width", "span"],
      "span 2 of 'elision_1' is an int on a fraction axis: write [2, 1]",
    ],
  ])("reads an elision as its timeline's number type", (value, path, message) => {
    try {
      validate(elided([value]));
    } catch (error) {
      expect(error).toBeInstanceOf(SchemaValidationError);
      const { code, path: at, detail } = error as SchemaValidationError;
      expect([code, at, detail]).toEqual(["representation", path, message]);
      return;
    }
    throw new Error("value was accepted");
  });
});

describe("virtual timelines named where timelines are", () => {
  /**
   * `score` (8 quarters, regions `a` 0 to 4 and `b` 4 to 8), `recording`
   * (10.0 seconds), the FlowMap `flow_map_1` playing `a a b` and the virtual
   * timeline `virtual_1` (12 quarters) it gives `score`.
   */
  const virtually = (members: JsonObject = {}): JsonObject =>
    manifest(
      [
        timeline("score", "quarters", [8, 1], {
          regions: [
            { id: "a", start: [0, 1], end: [4, 1] },
            { id: "b", start: [4, 1], end: [8, 1] },
          ],
        }),
        timeline("recording", "seconds", new JsonFloat(10)),
      ],
      {
        flow_maps: [{ id: "flow_map_1", timeline: "score", chunks: ["a", "a", "b"] }],
        virtual_timelines: [
          {
            id: "virtual_1",
            map: "flow_map_1",
            timeline: "score",
            unit: "quarters",
            number_type: "fraction",
            length: [12, 1],
          },
        ],
        ...members,
      },
    );

  it("take a virtual timeline as a group member", () => {
    const value = virtually({
      groups: [group("g1", ["recording", "virtual_1"]), group("g2", ["score", "virtual_1"])],
      graphical: { order: { virtual_1: ["markers", "line"] } },
    });
    expect(problems(value)).toEqual([]);
    validate(value);
    expect(only(virtually({ groups: [group("g", ["flow_map_1", "recording"])] }))).toEqual([
      ["groups", 0, "members", 0],
      "'flow_map_1' names no timeline or virtual timeline of this manifest",
    ]);
    expect(only(virtually({ groups: [group("g", ["recording", "virtual_2"])] }))).toEqual([
      ["groups", 0, "members", 1],
      "'virtual_2' names no timeline or virtual timeline of this manifest",
    ]);
  });

  it("take a virtual timeline as an item of the bundle unless a group names it", () => {
    const graphical = { order: { bundle_1: ["virtual_1", "score"] } };
    const value = virtually({ id: "bundle_1", graphical });
    expect(problems(value)).toEqual([]);
    validate(value);
    const grouped = virtually({
      id: "bundle_1",
      groups: [group("g", ["recording", "virtual_1"])],
      graphical,
    });
    expect(only(grouped)).toEqual([
      ["graphical", "order", "bundle_1", 0],
      "'virtual_1' is not an item of the bundle 'bundle_1'",
    ]);
  });

  it("let a named timestamp and a resource name a virtual timeline", () => {
    const ends = [
      stamp("timestamp_1", "virtual_1", [0, 1]),
      stamp("timestamp_2", "virtual_1", [12, 1]),
    ];
    const grouped = { ...stamp("timestamp_3", "virtual_1", [6, 1]), groupstamp: true };
    const claims = {
      id: "resource_1",
      type: "MatchClaim",
      timelines: ["recording", "virtual_1"],
      url: "claims.parquet",
    };
    const value = virtually({
      groups: [group("g", ["recording", "virtual_1"])],
      graphical: { timestamps: [...ends, grouped] },
      resources: [claims],
    });
    expect(problems(value)).toEqual([]);
    validate(value);
    const beyond = virtually({
      graphical: { timestamps: [stamp("timestamp_1", "virtual_1", [25, 2])] },
    });
    expect(only(beyond)).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate [25, 2] of 'timestamp_1' is beyond the length [12, 1] of its timeline 'virtual_1'",
    ]);
    expect(only(virtually({ graphical: { timestamps: [grouped] } }))).toEqual([
      ["graphical", "timestamps", 0, "groupstamp"],
      "'timestamp_3' is a groupstamp, but its timeline 'virtual_1' is a member of no group and lies in none",
    ]);
  });

  it("lays an elision on a virtual timeline's own axis", () => {
    const inside = elision("elision_1", "virtual_1", [1, 1], [2, 1]);
    const whole = elision("elision_2", "virtual_1", [0, 1], [12, 1]);
    const value = virtually({ graphical: { elisions: [inside, whole] } });
    expect(problems(value)).toEqual([]);
    validate(value);
    const beyond = elision("elision_1", "virtual_1", [1, 1], [25, 2]);
    expect(only(virtually({ graphical: { elisions: [beyond] } }))).toEqual([
      ["graphical", "elisions", 0, "end"],
      "end [25, 2] of 'elision_1' is beyond the length [12, 1] of its timeline 'virtual_1'",
    ]);
    const floated = elision("elision_1", "virtual_1", new JsonFloat(1), [2, 1]);
    try {
      validate(virtually({ graphical: { elisions: [floated] } }));
    } catch (error) {
      expect(error).toBeInstanceOf(SchemaValidationError);
      const { code, path, detail } = error as SchemaValidationError;
      expect([code, path, detail]).toEqual([
        "representation",
        ["graphical", "elisions", 0, "start"],
        "start 1.0 of 'elision_1' is a float on a fraction axis: write [1, 1]",
      ]);
      return;
    }
    throw new Error("value was accepted");
  });

  it("respells values on a virtual timeline in canonical order", () => {
    const value = virtually({
      graphical: {
        elisions: [elision("elision_1", "virtual_1", [2, 4], [2, 1])],
        timestamps: [stamp("timestamp_1", "virtual_1", [12, 2])],
      },
    });
    const graphical = timetoshare.canonicalOrder(value).graphical as JsonObject;
    expect(plain((graphical.elisions as JsonObject[])[0]?.start)).toEqual([1, 2]);
    expect(plain((graphical.timestamps as JsonObject[])[0]?.coordinate)).toEqual([6, 1]);
  });
});

describe("the item order of a bundle", () => {
  const acceptance = resolve(
    repositoryRoot,
    "fixtures",
    "acceptances",
    "0.2.0",
    "item_order_subset.yaml",
  );
  const text = readFileSync(acceptance, "utf8");
  const notAnItem = (entry: string): string => `'${entry}' is not an item of the bundle 'bundle_1'`;

  /** The bare manifest of the acceptance case, its item order replaced. */
  const withItemOrder = (order: string[]): JsonObject => {
    const value = timetoshare.withBareIds((loads(text) as JsonObject).manifest) as JsonObject;
    ((value.graphical as JsonObject).order as JsonObject).bundle_1 = order;
    return value;
  };

  it("reads the acceptance case as its canonical text and validates it", () => {
    const testCase = loads(text) as JsonObject;
    expect(Object.keys(testCase).sort()).toEqual(["manifest", "reason"]);
    expect(timetoshare.dumps(testCase)).toBe(text);
    const order = ((testCase.manifest as JsonObject).graphical as JsonObject).order as JsonObject;
    expect(order["#bundle_1"]).toEqual(["#annotations", "#group_2"]);
    timetoshare.validate(testCase.manifest);
  });

  it.each([[["annotations", "group_2"]], [["group_2", "annotations", "group_1"]], [[]]])(
    "admits the item order %j",
    (order) => {
      const value = withItemOrder(order);
      expect(problems(value)).toEqual([]);
      validate(value);
    },
  );

  it("reports every stranger as one item_order problem at its entry", () => {
    const order = ["excerpt", "annotations", "recording", "performance", "ghost"];
    const found = identityProblems(withItemOrder(order)).map((problem) => [
      problem.code,
      problem.path,
      problem.detail,
    ]);
    expect(found).toEqual(
      [0, 2, 3, 4].map((index) => [
        "item_order",
        ["graphical", "order", "bundle_1", index],
        notAnItem(order[index] as string),
      ]),
    );
  });

  it.each([
    ["item_order_child", "excerpt"],
    ["item_order_grouped_root", "recording"],
  ])("states the message of the shared case %s", (name, entry) => {
    const testCase = rejectionCase(name);
    if (!isJsonObject(testCase.manifest)) throw new Error(`${name} holds no manifest object`);
    expect(testCase.code).toBe("item_order");
    expect(only(timetoshare.withBareIds(testCase.manifest))).toEqual([
      ["graphical", "order", "bundle_1", 1],
      notAnItem(entry),
    ]);
  });

  it("reads the key as an order_key without the manifest's id", () => {
    const value = withItemOrder(["annotations"]);
    delete value.id;
    const found = identityProblems(value).map((problem) => [problem.code, problem.path]);
    expect(found).toEqual([["order_key", ["graphical", "order", "bundle_1"]]]);
  });
});

describe("the stacks of a bundle", () => {
  const acceptance = resolve(
    repositoryRoot,
    "fixtures",
    "acceptances",
    "0.2.0",
    "stack_group_and_roots.yaml",
  );
  const text = readFileSync(acceptance, "utf8");
  const notAnItem = (entry: string): string => `'${entry}' is not an item of the manifest's block`;
  const repeated = (entry: string): string => `'${entry}' is in more than one stack`;

  /** The bare manifest of the acceptance case, its stacks replaced. */
  const withStacks = (stacks: string[][]): JsonObject => {
    const value = timetoshare.withBareIds((loads(text) as JsonObject).manifest) as JsonObject;
    (value.graphical as JsonObject).stacks = stacks;
    return value;
  };

  it("reads the acceptance case as its canonical text and validates it", () => {
    const testCase = loads(text) as JsonObject;
    expect(Object.keys(testCase).sort()).toEqual(["manifest", "reason"]);
    expect(timetoshare.dumps(testCase)).toBe(text);
    const graphical = (testCase.manifest as JsonObject).graphical as JsonObject;
    expect(graphical.stacks).toEqual([["#group_2", "#annotations", "#page"]]);
    timetoshare.validate(testCase.manifest);
  });

  it.each([
    [[["group_2", "annotations", "page"]]],
    [
      [
        ["page", "group_1"],
        ["annotations", "group_2"],
      ],
    ],
    [[]],
  ])("admits the stacks %j", (stacks) => {
    const value = withStacks(stacks);
    expect(problems(value)).toEqual([]);
    validate(value);
  });

  it("reports every stranger and every repeat as one stack_item problem", () => {
    const value = withStacks([
      ["excerpt", "group_2", "recording", "group_2"],
      ["ghost", "annotations", "group_2"],
    ]);
    const found = identityProblems(value).map((problem) => [
      problem.code,
      problem.path,
      problem.detail,
    ]);
    expect(found).toEqual([
      ["stack_item", ["graphical", "stacks", 0, 0], notAnItem("excerpt")],
      ["stack_item", ["graphical", "stacks", 0, 2], notAnItem("recording")],
      ["stack_item", ["graphical", "stacks", 0, 3], repeated("group_2")],
      ["stack_item", ["graphical", "stacks", 1, 0], notAnItem("ghost")],
      ["stack_item", ["graphical", "stacks", 1, 2], repeated("group_2")],
    ]);
  });

  it("admits stacks in a manifest without an id", () => {
    const value = withStacks([["group_2", "annotations"]]);
    delete value.id;
    expect(problems(value)).toEqual([]);
  });

  it.each([
    ["stack_item_child", ["graphical", "stacks", 0, 1], notAnItem("excerpt")],
    ["stack_item_twice", ["graphical", "stacks", 1, 1], repeated("annotations")],
  ])("states the message of the shared case %s", (name, path, message) => {
    const testCase = rejectionCase(name);
    if (!isJsonObject(testCase.manifest)) throw new Error(`${name} holds no manifest object`);
    expect(testCase.code).toBe("stack_item");
    expect(only(timetoshare.withBareIds(testCase.manifest))).toEqual([path, message]);
  });
});
