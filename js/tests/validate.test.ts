import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { Ajv2020 } from "ajv/dist/2020.js";
import { describe, expect, it } from "vitest";
import * as timetoshare from "../src/index.js";
import {
  compactJson,
  dumps,
  type Json,
  JsonFloat,
  jsonPointer,
  type Lossless,
  type LosslessManifest,
  loads,
  type Manifest,
  parse,
  parseJson,
  SchemaValidationError,
  UnsupportedVersionError,
} from "../src/index.js";
import { type JsonObject, plain } from "../src/json/value.js";
import { pythonRepr, schemaRefusal } from "../src/validate/schemaMessages.js";
import {
  expectWrittenAsStored,
  fixtureFiles,
  fixtureText,
  group,
  manifest,
  manifestWarnings,
  rejectionCase,
  rejectionFileNames,
  rejectionText,
  repositoryRoot,
  respellable,
  timeline,
  unknownKeys,
  validate,
} from "./fixtures.js";

const SMALLEST = {
  timetoshare: "0.2.0",
  timelines: [{ id: "piece", unit: "quarters", length: [32, 1] }],
};

const REJECTIONS = [
  "address_facet_with_part",
  "address_facet_without_id",
  "after_distance_unknown",
  "after_jump_rejected",
  "after_jump_unknown",
  "after_own_jump",
  "after_place_missing",
  "after_place_unknown",
  "after_to_and_by",
  "alignment_anchor_display_unknown",
  "alignment_anchor_id_repeated",
  "alignment_anchor_one_timeline",
  "alignment_anchor_timestamp_not_match",
  "alignment_anchor_timestamp_unknown",
  "band_order_missing_line",
  "band_order_old_form",
  "band_order_unknown_entry",
  "barline_with_ends",
  "belief_actor_repeated",
  "belief_date_impossible",
  "belief_value_boolean",
  "belief_value_unknown",
  "child_end_beyond_parent",
  "child_id_control_character_newline",
  "child_missing_offset",
  "child_number_type_differs",
  "child_offset_beyond_parent",
  "child_offset_fraction_on_float_axis",
  "child_unit_differs",
  "combination_map_member_not_object",
  "context_absent_with_provenance",
  "context_absent_with_statements",
  "context_prefix_not_namespace",
  "context_prefix_reserved_name",
  "context_term_altered",
  "context_term_missing",
  "conversion_map_not_object",
  "conversion_map_null",
  "conversion_map_unknown_type",
  "destination_by_before_start",
  "destination_by_beyond_length",
  "destination_by_int_on_fraction_axis",
  "destination_to_and_by",
  "destination_to_break",
  "destination_to_child_jump_target",
  "destination_to_rejected_jump_target",
  "element_value_dangling",
  "element_value_with_label",
  "elision_depths_comma",
  "elision_depths_zero",
  "elision_display_none_with_word",
  "elision_display_strip",
  "elision_display_unknown",
  "elision_end_beyond_length",
  "elision_id_is_timeline_id",
  "elision_mode_unknown",
  "elision_name_empty",
  "elision_proportion_word",
  "elision_proportion_zero",
  "elision_ratio_zero",
  "elision_start_not_before_end",
  "elision_timeline_unknown",
  "elision_width_two_forms",
  "ends_empty",
  "float_axis_int_not_exact",
  "flow_control_coordinate_beyond_length",
  "flow_control_coordinate_dict",
  "flow_control_coordinate_negative",
  "flow_control_earlier_form",
  "flow_control_earlier_role",
  "flow_control_object",
  "flow_control_role_unknown",
  "flow_map_canonical_twice",
  "flow_map_chunk_other_root",
  "flow_map_chunk_root",
  "flow_map_chunk_unknown",
  "flow_map_gap_int_on_fraction_axis",
  "flow_map_gap_zero",
  "flow_map_id_is_region_id",
  "flow_map_timeline_child",
  "flow_map_timeline_unknown",
  "flow_rule_flow_map_of_other_timeline",
  "flow_rule_in_style",
  "flow_rule_selector_not_addresses",
  "flow_rule_value_region",
  "flow_rule_virtual_of_other_timeline",
  "group_id_duplicate",
  "group_id_is_descendant_id",
  "group_id_is_timeline_id",
  "group_member_flow_map",
  "group_member_virtual_unknown",
  "group_members_repeated",
  "group_missing_id",
  "group_missing_members",
  "group_order_not_member",
  "group_order_repeated",
  "groupstamp_child_without_group",
  "groupstamp_match_without_group",
  "groupstamp_member_parent",
  "groupstamp_without_group",
  "id_chunk_sentinel",
  "id_control_character_tab",
  "id_control_character_trailing_newline",
  "id_duplicate_across_kinds",
  "id_empty",
  "id_without_hash",
  "id_without_hash_short",
  "infinite_length",
  "iri_prefix_undeclared_id",
  "iri_prefix_undeclared_key",
  "iri_prefix_undeclared_selector_class",
  "iri_prefix_undeclared_type",
  "item_order_child",
  "item_order_grouped_root",
  "jump_destinations_both_without_place",
  "jump_destinations_same_distance",
  "jump_destinations_same_place",
  "jump_repeated",
  "jump_repeated_across_tree",
  "jump_target_with_targets",
  "jump_targets_empty",
  "jump_with_manifestation",
  "jump_without_targets",
  "later_root_missing_unit",
  "length_coordinate_dict",
  "length_float_on_int_axis",
  "length_fraction_member_not_integral",
  "length_fraction_on_int_axis",
  "length_int_on_fraction_axis",
  "length_negative",
  "length_string_fraction",
  "length_three_element_fraction",
  "length_zero_denominator",
  "manifest_id_is_descendant_id",
  "manifest_id_is_group_id",
  "manifest_id_is_measure_map_id",
  "map_source_unit_mismatch",
  "match_timestamp_coordinate_repeated",
  "match_timestamp_in_no_matchstamp",
  "matchstamp_claims_repeated",
  "matchstamp_not_connected",
  "measure_map_id_is_timeline_id",
  "measure_map_row_actual_length_negative",
  "measure_map_row_qstamp_negative",
  "measure_map_row_qstamp_string",
  "measure_map_row_volta_empty",
  "measure_map_row_volta_member_negative",
  "measure_map_row_volta_member_not_integer",
  "measure_map_row_volta_repeated",
  "measure_map_row_volta_zero",
  "measure_map_row_without_count_or_id",
  "measure_map_rows_empty",
  "measure_map_rows_not_array",
  "measure_view_dangling",
  "measure_view_source_unit_ticks",
  "member_dangling",
  "members_contain_member",
  "members_inside_member",
  "metric_address_count_negative",
  "metric_address_inner_count_zero",
  "metric_address_itself",
  "metric_address_later_oscillator",
  "metric_address_layer_unknown",
  "metric_address_not_varied",
  "metric_address_two_oscillators",
  "metric_first_oscillator_from_address",
  "metric_from_float_on_fraction_axis",
  "metric_from_position_later_oscillator",
  "metric_key_in_meter_and_hypermeter",
  "metric_layer_grouping_size_zero",
  "metric_layer_grouping_zero",
  "metric_layer_named_pulse",
  "metric_layer_pulse_later",
  "metric_layer_role_repeated",
  "metric_layer_role_unknown",
  "metric_layer_without_grouping",
  "metric_layers_without_pulse",
  "metric_map_id_is_timeline_id",
  "metric_map_timeline_twice",
  "metric_map_timeline_unknown",
  "metric_oscillator_id_repeated",
  "metric_oscillator_without_meter",
  "metric_overrides_false",
  "metric_overrides_unknown",
  "metric_overrides_without_varies",
  "metric_pulse_integer",
  "metric_reading_oscillators_empty",
  "metric_reading_varies_ring",
  "metric_reading_varies_unknown",
  "metric_role_of_another_kind",
  "metric_shift_count_under_note_value",
  "metric_shift_note_value_under_unknown_pulse",
  "metric_start_beat_below_one",
  "metric_until_before_from",
  "metric_until_layer_unknown",
  "metric_use_of_another_kind",
  "metric_use_unknown",
  "nan_offset",
  "nested_map_id_duplicate",
  "order_missing_member",
  "order_not_array",
  "order_unknown_group",
  "ordered_values_null",
  "passes_empty",
  "passes_from_zero",
  "passes_repeated",
  "passes_zero",
  "piecewise_map_breaks_not_increasing",
  "piecewise_map_maps_count",
  "provenance_basis_prefix_undeclared",
  "provenance_date_impossible",
  "provenance_date_not_written_so",
  "provenance_empty",
  "provenance_match_unknown",
  "provenance_method_unknown",
  "provenance_property_bare_word",
  "provenance_repeated",
  "reference_without_hash",
  "region_id_duplicate_across_roots",
  "region_id_is_timeline_id",
  "region_start_float_on_fraction_axis",
  "repeat_count_zero",
  "reserved_key_children_on_region",
  "reserved_key_context_on_timeline",
  "reserved_key_iri_on_region",
  "reserved_key_prefix_on_manifest",
  "reserved_key_statements_on_group",
  "reserved_key_term_on_timeline",
  "resource_event_timeline_twice",
  "resource_folder_size",
  "resource_integrity_algorithm_unknown",
  "resource_match_claim_twice",
  "resource_timeline_unknown",
  "root_missing_marker",
  "root_missing_timelines",
  "rule_select_alternate_not_boolean",
  "rule_select_coordinates_unknown",
  "rule_select_empty_addresses",
  "rule_select_inside_unknown_element",
  "rule_select_projection",
  "rule_select_unknown_element",
  "rule_set_content_not_string",
  "rule_set_dasharray_malformed",
  "rule_set_label_display_unknown",
  "rule_set_max_width_zero",
  "rule_set_neither_object_nor_string",
  "rule_set_opacity_above_one",
  "rule_set_shadow_lower_case",
  "rule_set_stroke_lower_case",
  "segment_line_flag_not_boolean",
  "segment_line_gap",
  "segment_line_gap_in_later_root",
  "segment_line_not_from_zero",
  "segment_line_short_of_length",
  "stack_item_child",
  "stack_item_twice",
  "stack_of_one",
  "statement_key_bare_word",
  "statement_key_keyword",
  "statement_value_float",
  "statement_value_integral_float",
  "statement_value_null",
  "statement_values_empty",
  "statement_values_repeated",
  "statements_empty",
  "subject_id_not_fragment",
  "table_map_kind_nearest",
  "table_map_lengths_differ",
  "table_map_missing_x_values",
  "table_map_x_not_increasing",
  "tempo_map_address_unknown",
  "tempo_map_kind_indication",
  "tempo_map_observed_with_entries",
  "tempo_map_per_unknown",
  "tempo_map_steady_without_bpm",
  "tempo_map_times_fraction_on_float_axis",
  "tempo_map_times_not_increasing",
  "timeline_missing_length",
  "timeline_name_not_string",
  "timeline_number_type_unknown",
  "timeline_quarters_int",
  "timeline_seconds_int",
  "timeline_ticks_float",
  "timeline_unit_unknown",
  "timelines_child_id_duplicate_across_roots",
  "timelines_id_duplicate_across_roots",
  "timelines_root_destination_to_dangling",
  "timestamp_coordinate_beyond_length",
  "timestamp_coordinate_negative",
  "timestamp_display_repeated",
  "timestamp_display_unknown",
  "timestamp_id_is_timeline_id",
  "timestamp_timeline_unknown",
  "type_bare_word",
  "value_node_blank_node_id",
  "value_node_empty",
  "value_object_language_and_type",
  "version_unknown",
  "virtual_timeline_cycle",
  "virtual_timeline_id_is_timeline_id",
  "virtual_timeline_length_int_on_fraction_axis",
  "virtual_timeline_length_not_the_sum",
  "virtual_timeline_map_other_root",
  "virtual_timeline_map_unknown",
  "virtual_timeline_ticks_fraction",
  "virtual_timeline_timeline_itself",
  "virtual_timeline_timeline_unknown",
  "virtual_timeline_without_length",
];

/**
 * The cases whose offending value `JSON.parse` cannot read: an integer beyond
 * 2^53 comes back as the float next to it, and an integral float as the
 * integer it equals.
 */
const LOST_BY_JSON_PARSE = new Set(["float_axis_int_not_exact", "statement_value_integral_float"]);

/** The path and message of the error `validate` raises. */
function problem(value: unknown): [readonly (string | number)[], string] {
  try {
    validate(value);
  } catch (error) {
    if (!(error instanceof SchemaValidationError)) throw error;
    return [error.path, error.detail];
  }
  throw new Error("value was accepted");
}

/** Whether `validate` accepts a value; any other error than a refusal is thrown. */
function accepted(value: unknown): boolean {
  try {
    validate(value);
  } catch (error) {
    if (!(error instanceof SchemaValidationError)) throw error;
    return false;
  }
  return true;
}

describe("the units", () => {
  it.each(
    ["css_pixels", "user_units"].flatMap((unit) =>
      (
        [
          ["float", 600.5, true],
          ["fraction", [1201, 2], true],
          ["int", 600, false],
        ] as const
      ).map(([numberType, length, valid]) => [unit, numberType, length, valid] as const),
    ),
  )("reads %s with the number type %s as points is read", (unit, numberType, length, valid) => {
    const points = manifest([timeline("page", "points", length, { number_type: numberType })]);
    const root = manifest([timeline("page", unit, length, { number_type: numberType })]);
    expect(accepted(points)).toBe(valid);
    expect(accepted(root)).toBe(valid);
  });

  it.each([
    ["fraction", [7, 3], true],
    ["float", 2.5, true],
    ["int", 3, false],
  ] as const)(
    "reads ordinals with the number type %s as quarters is read",
    (numberType, length, valid) => {
      const quarters = manifest([
        timeline("piece", "quarters", length, { number_type: numberType }),
      ]);
      const root = manifest([timeline("piece", "ordinals", length, { number_type: numberType })]);
      expect(accepted(quarters)).toBe(valid);
      expect(accepted(root)).toBe(valid);
    },
  );

  /** The value 2 and the value 0 as each number type spells it. */
  const TWO: Readonly<Record<timetoshare.NumberType, unknown>> = {
    int: 2,
    float: new JsonFloat(2),
    fraction: [2, 1],
  };
  const ZERO: Readonly<Record<timetoshare.NumberType, unknown>> = {
    int: 0,
    float: new JsonFloat(0),
    fraction: [0, 1],
  };
  /** The number types a unit admits where it admits other than float and fraction. */
  const ADMITTED: Readonly<Record<string, readonly string[]>> = {
    number: ["int", "float", "fraction"],
    ticks: ["int"],
    samples: ["int"],
    frames: ["int"],
    pixels: ["int"],
  };
  const cases = Object.keys(timetoshare.UNITS).flatMap((unit) =>
    (["int", "float", "fraction"] as const).map((numberType) => [unit, numberType] as const),
  );

  /** The code and path `validate` throws for `value`, or `null` where it is valid. */
  function refusal(value: unknown): [string, readonly (string | number)[]] | null {
    try {
      validate(value);
    } catch (error) {
      if (!(error instanceof SchemaValidationError)) throw error;
      return [error.code, error.path];
    }
    return null;
  }

  it.each(cases)("admits for %s at a root exactly its number types (%s)", (unit, numberType) => {
    const admitted = (ADMITTED[unit] ?? ["float", "fraction"]).includes(numberType);
    const value = manifest([timeline("axis", unit, TWO[numberType], { number_type: numberType })]);
    expect(refusal(value)).toEqual(admitted ? null : ["schema", ["timelines", 0, "number_type"]]);
  });

  it.each(cases)("admits for %s at a child exactly its number types (%s)", (unit, numberType) => {
    const admitted = (ADMITTED[unit] ?? ["float", "fraction"]).includes(numberType);
    const fallback = timetoshare.UNITS[unit as timetoshare.TimeUnit].numberType;
    // A child has its parent's number type: the parent declares the child's
    // where the unit admits it, else keeps its unit's default.
    const parentType = admitted ? numberType : fallback;
    const child = {
      ...timeline("axis", unit, TWO[numberType], { number_type: numberType }),
      offset: ZERO[parentType],
    };
    const value = manifest([
      timeline("parent", unit, TWO[parentType], { number_type: parentType, children: [child] }),
    ]);
    expect(refusal(value)).toEqual(
      admitted ? null : ["schema", ["timelines", 0, "children", 0, "number_type"]],
    );
  });

  it.each(["px", "uu"])("refuses the abbreviation %s as no unit", (unit) => {
    try {
      validate(manifest([timeline("page", unit, 600.5)]));
    } catch (error) {
      expect(error).toBeInstanceOf(SchemaValidationError);
      expect((error as SchemaValidationError).path).toEqual(["timelines", 0, "unit"]);
      expect((error as SchemaValidationError).code).toBe("schema");
      return;
    }
    throw new Error(`${unit} was accepted`);
  });
});

describe("the version marker", () => {
  it.each([
    ["no marker", { timelines: [] }],
    ["version in meta", { meta: { schema_version: "0.2.0" }, timelines: [] }],
    ["a list", []],
    ["a string", "0.2.0"],
  ])("refuses %s at the root", (_name, value) => {
    expect(problem(value)).toEqual([[], "not a TimeToShare manifest"]);
  });

  it.each(["9.9.9", "0.1.0", "0.1", 1])("refuses version %s as unsupported", (version) => {
    try {
      validate({ timetoshare: version });
    } catch (error) {
      expect(error).toBeInstanceOf(UnsupportedVersionError);
      expect((error as UnsupportedVersionError).version).toBe(version);
      return;
    }
    throw new Error("value was accepted");
  });

  it("names the version it reads", () => {
    expect(() => validate({ timetoshare: "9.9.9", timelines: [] })).toThrow(
      'unsupported TimeToShare version "9.9.9"; this package reads 0.2.0 only',
    );
  });

  it("accepts the smallest and the empty manifest", () => {
    validate(SMALLEST);
    validate({ timetoshare: "0.2.0", timelines: [] });
  });
});

describe("own-axis representation", () => {
  it.each([
    [
      timeline("score", "quarters", 32),
      "length 32 of 'score' is an int on a fraction axis: write [32, 1]",
    ],
    [
      timeline("score", "quarters", 0.5),
      "length 0.5 of 'score' is a float on a fraction axis: write [1, 2]",
    ],
    [
      timeline("score", "quarters", 0.1),
      "length 0.1 of 'score' is a float on a fraction axis: write [3602879701896397, 36028797018963968]",
    ],
    [
      timeline("take", "seconds", [3, 4]),
      "length [3, 4] of 'take' is a fraction on a float axis: write 0.75",
    ],
    [
      timeline("take", "seconds", [1, 3]),
      "length [1, 3] of 'take' is a fraction on a float axis: write a float",
    ],
    [
      timeline("midi", "ticks", [480, 1]),
      "length [480, 1] of 'midi' is a fraction on an int axis: write 480",
    ],
    [
      timeline("midi", "ticks", 0.5),
      "length 0.5 of 'midi' is a float on an int axis: write an int",
    ],
    [
      timeline("midi", "ticks", [1, 2]),
      "length [1, 2] of 'midi' is a fraction on an int axis: write an int",
    ],
    [
      timeline("take", "seconds", 9007199254740993n),
      "length 9007199254740993 of 'take' is an int on a float axis: write a float",
    ],
    [
      timeline("take", "seconds", new JsonFloat(2), { number_type: "fraction" }),
      "length 2.0 of 'take' is a float on a fraction axis: write [2, 1]",
    ],
    [
      timeline("score", "quarters", [2, 1], { number_type: "float" }),
      "length [2, 1] of 'score' is a fraction on a float axis: write 2.0",
    ],
    [
      timeline("score", "quarters", [8, 1], { offset: 3 }),
      "offset 3 of 'score' is an int on a fraction axis: write [3, 1]",
    ],
  ])("refuses %o", (root, message) => {
    const key = message.split(" ", 1)[0] as string;
    expect(problem(manifest([root]))).toEqual([["timelines", 0, key], message]);
  });

  it.each([
    [
      timeline("score"),
      3,
      "coordinate 3 of 'timestamp_1' is an int on a fraction axis: write [3, 1]",
    ],
    [
      timeline("take", "seconds", new JsonFloat(60)),
      [1, 2],
      "coordinate [1, 2] of 'timestamp_1' is a fraction on a float axis: write 0.5",
    ],
    [
      timeline("midi", "ticks", 480),
      0.5,
      "coordinate 0.5 of 'timestamp_1' is a float on an int axis: write an int",
    ],
  ])(
    "reads a named timestamp's coordinate on its timeline's axis: %o",
    (root, coordinate, message) => {
      const stamp = { id: "timestamp_1", timeline: root.id, coordinate, name: "Entry" };
      expect(problem(manifest([root], { graphical: { timestamps: [stamp] } }))).toEqual([
        ["graphical", "timestamps", 0, "coordinate"],
        message,
      ]);
    },
  );

  it("reads a named timestamp on a child on the child's axis", () => {
    const child = timeline("verse", "seconds", new JsonFloat(4), { offset: new JsonFloat(1) });
    const root = timeline("take", "seconds", new JsonFloat(60), { children: [child] });
    const stamp = { id: "timestamp_1", timeline: "verse", coordinate: 2, name: "x" };
    validate(manifest([root], { graphical: { timestamps: [stamp] } }));
    const fraction = { ...stamp, coordinate: [2, 1] };
    expect(problem(manifest([root], { graphical: { timestamps: [fraction] } }))).toEqual([
      ["graphical", "timestamps", 0, "coordinate"],
      "coordinate [2, 1] of 'timestamp_1' is a fraction on a float axis: write 2.0",
    ]);
  });

  it.each(["seconds", "quarters"])("reads a %s child's offset on its parent's axis", (unit) => {
    const child = timeline("take", unit, unit === "seconds" ? 4.5 : [4, 1], { offset: [1, 2] });
    expect(
      problem(manifest([timeline("recording", "seconds", 60.5, { children: [child] })])),
    ).toEqual([
      ["timelines", 0, "children", 0, "offset"],
      "offset [1, 2] of 'take' is a fraction on a float axis: write 0.5",
    ]);
  });

  it.each([
    ["regions", { id: "intro", start: 1, end: [2, 1] }, "start"],
    ["regions", { id: "intro", start: [1, 1], end: 2 }, "end"],
    [
      "flow_control",
      { id: "fine", role: "break", manifestation: "fine", coordinate: 4 },
      "coordinate",
    ],
    [
      "flow_control",
      { id: "segno", role: "jump_target", manifestation: "segno", coordinate: 4 },
      "coordinate",
    ],
    [
      "flow_control",
      { id: "back", role: "jump", targets: [{ repeat_count: 1 }], coordinate: 4 },
      "coordinate",
    ],
  ] as const)("checks every own-axis value: %s %o", (member, entry, key) => {
    const root = timeline("score", "quarters", [8, 1], { [member]: [entry] });
    const path = ["timelines", 0, member, 0, key];
    const value = (entry as JsonObject)[key];
    expect(problem(manifest([root]))).toEqual([
      path,
      `${key} ${value} of '${entry.id}' is an int on a fraction axis: write [${value}, 1]`,
    ]);
  });

  it.each([
    timeline("midi", "ticks", 8),
    timeline("midi", "ticks", new JsonFloat(8)),
    timeline("take", "seconds", 8),
    timeline("take", "seconds", 0.5),
    timeline("take", "seconds", 9007199254740992n),
    timeline("take", "seconds", 10n ** 20n),
    timeline("score"),
    timeline("score", "quarters", null),
    timeline("take", "seconds", 2.5, { offset: -1700000000.25 }),
    timeline("score", "quarters", [8, 1], { offset: [-3, 2] }),
  ])("accepts %o", (root) => {
    validate(manifest([root]));
  });

  it("raises the first problem", () => {
    const root = timeline("score", "quarters", 8, {
      regions: [{ id: "r", start: 0, end: [1, 1] }],
    });
    expect(problem(manifest([root]))[0]).toEqual(["timelines", 0, "length"]);
  });

  it("reads every value by its declared number type", () => {
    const value: unknown = respellable();
    const text = () => compactJson(value);
    const written = text();
    validate(value);
    expect(unknownKeys(value)).toEqual([]);
    expect(text()).toBe(written);
  });
});

describe("unknown length", () => {
  it.each([
    ["a root", manifest([timeline("score", "quarters", null)])],
    ["a locked root", manifest([timeline("score", "quarters", null, { locked: true })])],
    [
      "a child",
      manifest([
        timeline("score", "quarters", [8, 1], {
          children: [timeline("c", "quarters", null, { offset: [2, 1] })],
        }),
      ]),
    ],
    [
      "a known child of an unknown parent",
      manifest([
        timeline("score", "quarters", null, {
          children: [timeline("c", "quarters", [8, 1], { offset: [2, 1] })],
        }),
      ]),
    ],
    [
      "a group member",
      manifest([timeline("score"), timeline("perf", "seconds", null)], {
        groups: [{ id: "g", members: ["perf", "score"] }],
      }),
    ],
  ])("is no violation on %s", (_name, value) => {
    validate(value);
  });
});

describe("the shared rejection cases", () => {
  it("are stated", () => {
    expect(rejectionFileNames()).toEqual(REJECTIONS);
  });

  it.each(rejectionFileNames())("refuse %s at the stored path", (name) => {
    expectWrittenAsStored(rejectionText(name));
    const testCase = rejectionCase(name);
    const { message } = loads(rejectionText(name)) as { message: string };
    // JSON text holds no non-finite number, so a case about the finite rule
    // has one reading: the reader's, with the value in place.
    const readings =
      testCase.code === "finite_number"
        ? [() => timetoshare.validate(testCase.manifest)]
        : [
            () => timetoshare.validate(testCase.manifest),
            () => timetoshare.validate(plain(testCase.manifest)),
            () => parse(compactJson(testCase.manifest)),
          ];
    for (const [index, read] of readings.entries()) {
      if (index === 1 && LOST_BY_JSON_PARSE.has(name)) {
        // JSON.parse reads the offending number as another one, which validates.
        read();
        continue;
      }
      if (testCase.error === "UnsupportedVersionError") {
        expect(testCase.path).toEqual(["timetoshare"]);
        expect(testCase.code).toBeNull();
        expect(read).toThrow(new UnsupportedVersionError("0.1.0"));
        expect(new UnsupportedVersionError("0.1.0").message).toBe(message);
        continue;
      }
      expect(testCase.error).toBeNull();
      try {
        read();
      } catch (error) {
        expect(error).toBeInstanceOf(SchemaValidationError);
        expect((error as SchemaValidationError).path).toEqual(testCase.path);
        expect((error as SchemaValidationError).code).toBe(testCase.code);
        // The plain reading spells the value as JSON.parse reads it (`2` for `2.0`).
        if (index !== 1) expect((error as SchemaValidationError).detail).toBe(message);
        continue;
      }
      throw new Error(`${name} was accepted`);
    }
  });

  it("are read with the non-finite value in place", () => {
    const nan = rejectionCase("nan_offset");
    expect(nan.manifest).toMatchObject({ timelines: [{ children: [{ offset: Number.NaN }] }] });
    expect(nan.path).toEqual(["timelines", 0, "children", 0, "offset"]);
    expect(problem(timetoshare.withBareIds(nan.manifest))).toEqual([
      ["timelines", 0, "children", 0, "offset"],
      "offset of 'take' is not a finite number",
    ]);
    const infinite = rejectionCase("infinite_length");
    expect(infinite.manifest).toMatchObject({
      timelines: [{ length: Number.POSITIVE_INFINITY }],
    });
    expect([infinite.path, infinite.code, infinite.error]).toEqual([
      ["timelines", 0, "length"],
      "finite_number",
      null,
    ]);
    expect(problem(timetoshare.withBareIds(infinite.manifest))).toEqual([
      ["timelines", 0, "length"],
      "length of 'recording' is not a finite number",
    ]);
  });

  it("are read as written where no value is substituted", () => {
    const text = rejectionText("id_empty");
    const testCase = rejectionCase("id_empty");
    expect(compactJson(testCase.manifest)).toBe(
      compactJson((loads(text) as { manifest: Lossless<Json> }).manifest),
    );
    expect([testCase.path, testCase.code, testCase.error, testCase.reason]).toEqual([
      ["timelines", 0, "flow_control", 0, "id"],
      "schema",
      null,
      "An id must not be empty.",
    ]);
  });

  it("covers every schema and semantic rule code", () => {
    const codes = new Set(rejectionFileNames().map((name) => rejectionCase(name).code));
    expect([...codes].filter((code) => code !== null).sort()).toEqual([
      "alignment_anchor",
      "band_order",
      "belief_actor",
      "calendar_date",
      "child_end",
      "child_number_type",
      "child_offset",
      "child_unit",
      "context",
      "conversion_map",
      "dangling_target",
      "display_order",
      "duplicate_id",
      "element_value",
      "elision_stretch",
      "elision_timeline",
      "finite_number",
      "flow_control_form",
      "flow_coordinate",
      "flow_map_canonical",
      "flow_map_chunk",
      "flow_map_timeline",
      "flow_rule",
      "folder_descriptor",
      "group_member",
      "groupstamp",
      "iri",
      "item_order",
      "jump_destination",
      "jump_repeated",
      "manifest_id",
      "match_timestamp",
      "matchstamp",
      "metric_address",
      "metric_definition",
      "metric_map_timeline",
      "metric_reading",
      "not_a_manifest",
      "order_key",
      "provenance_duplicate",
      "representation",
      "reserved_key",
      "resource_timeline",
      "resource_type",
      "schema",
      "segment_line",
      "stack_item",
      "tempo_map",
      "timestamp_coordinate",
      "timestamp_timeline",
      "virtual_timeline",
    ]);
  });
});

describe("a MeasureMap row's volta", () => {
  /** The volta of row `index` of the first MeasureMap, as compact JSON spells it. */
  function voltaOf(value: unknown, index: number): string {
    const rows = ((value as JsonObject).measure_maps as JsonObject[])[0]?.rows as JsonObject[];
    return compactJson(rows[index]?.volta as Json);
  }

  it.each(["1", "[1]", "[1,3]", "[3,1]"])("is one pass or several, kept as written: %s", (text) => {
    const testCase = rejectionCase("measure_map_row_volta_empty");
    expect(testCase.path).toEqual(["measure_maps", 0, "rows", 2, "volta"]);
    const value = loads(compactJson(testCase.manifest)) as JsonObject;
    const rows = (value.measure_maps as JsonObject[])[0]?.rows as JsonObject[];
    (rows[2] as JsonObject).volta = parseJson(text);
    timetoshare.validate(value);
    const read = [
      timetoshare.minimal(value),
      timetoshare.complete(value),
      timetoshare.canonicalOrder(value),
      ...timetoshare.SERIALIZATIONS.map((serialization) => loads(dumps(value, { serialization }))),
    ];
    expect(read.length).toBe(6);
    for (const written of read) {
      expect(voltaOf(written, 2)).toBe(text);
      expect(voltaOf(written, 3)).toBe("[2]");
    }
  });
});

describe("a MeasureMap row's offset_within_measure", () => {
  const file = resolve(
    repositoryRoot,
    "fixtures",
    "acceptances",
    "0.2.0",
    "measure_map_row_offset_within_measure_zero.yaml",
  );
  const text = readFileSync(file, "utf8");
  const OFFSET: readonly (string | number)[] = [
    "measure_maps",
    0,
    "rows",
    1,
    "offset_within_measure",
  ];

  /** The rows of the first MeasureMap of `value`. */
  function rowsOf(value: unknown): JsonObject[] {
    return ((value as JsonObject).measure_maps as JsonObject[])[0]?.rows as JsonObject[];
  }

  /** The acceptance case's manifest with `offset` (JSON text) in the second row. */
  function withOffset(offset: string): JsonObject {
    const value = (loads(text) as JsonObject).manifest as JsonObject;
    (rowsOf(value)[1] as JsonObject).offset_within_measure = parseJson(offset);
    return value;
  }

  it("is accepted as 0 and written as stated", () => {
    expectWrittenAsStored(text);
    const testCase = loads(text) as JsonObject;
    expect(Object.keys(testCase).sort()).toEqual(["manifest", "reason"]);
    const value = testCase.manifest as JsonObject;
    expect(
      rowsOf(value)
        .slice(0, 3)
        .map((row) =>
          "offset_within_measure" in row ? compactJson(row.offset_within_measure as Json) : null,
        ),
    ).toEqual(["[3,1]", "0", "null"]);
    timetoshare.validate(value);
    expect(timetoshare.unknownKeys(value)).toEqual([]);
    expect(timetoshare.manifestWarnings(value)).toEqual([
      { code: "context_absent", path: [], message: "the manifest has no @context" },
    ]);
  });

  it.each(["0", "[0,1]"])("keeps a stated offset of zero as written: %s", (offset) => {
    const value = withOffset(offset);
    timetoshare.validate(value);
    const read = [
      timetoshare.minimal(value),
      timetoshare.complete(value),
      timetoshare.canonicalOrder(value),
      ...timetoshare.SERIALIZATIONS.map((serialization) => loads(dumps(value, { serialization }))),
    ];
    expect(read.length).toBe(6);
    for (const written of read) {
      const rows = rowsOf(written);
      expect(compactJson(rows[1]?.offset_within_measure as Json)).toBe(offset);
      expect(compactJson(rows[0]?.offset_within_measure as Json)).toBe("[3,1]");
      expect("offset_within_measure" in (rows[2] as JsonObject)).toBe(true);
      expect(compactJson(rows[2]?.offset_within_measure as Json)).toBe("null");
    }
  });

  it.each([
    ["-1", OFFSET],
    ["[-1,4]", [...OFFSET, 0]],
  ])("refuses a negative offset: %s", (offset, path) => {
    try {
      timetoshare.validate(withOffset(offset));
    } catch (error) {
      expect(error).toBeInstanceOf(SchemaValidationError);
      const { code, path: reported, detail } = error as SchemaValidationError;
      expect([code, reported, detail]).toEqual([
        "schema",
        path,
        "-1 is less than the minimum of 0",
      ]);
      return;
    }
    throw new Error(`${offset} was accepted`);
  });
});

describe("a MeasureMap row's null offset_within_measure", () => {
  const text = readFileSync(
    resolve(
      repositoryRoot,
      "fixtures",
      "acceptances",
      "0.2.0",
      "measure_map_row_offset_within_measure_null_after_zero.yaml",
    ),
    "utf8",
  );

  /** Each row's offset_within_measure as compact JSON, "absent" where the row leaves it out. */
  function offsetsOf(value: unknown): string[] {
    const rows = ((value as JsonObject).measure_maps as JsonObject[])[0]?.rows as JsonObject[];
    return rows.map((row) =>
      "offset_within_measure" in row ? compactJson(row.offset_within_measure as Json) : "absent",
    );
  }

  it("states no offset after a row stating 0 and is kept as null", () => {
    expectWrittenAsStored(text);
    const testCase = loads(text) as JsonObject;
    expect(Object.keys(testCase).sort()).toEqual(["manifest", "reason"]);
    const value = testCase.manifest as JsonObject;
    expect(offsetsOf(value)).toEqual(["0", "absent", "null"]);
    timetoshare.validate(value);
    expect(timetoshare.unknownKeys(value)).toEqual([]);
    expect(timetoshare.manifestWarnings(value)).toEqual([
      { code: "context_absent", path: [], message: "the manifest has no @context" },
    ]);
    const read = [
      timetoshare.minimal(value),
      timetoshare.complete(value),
      timetoshare.canonicalOrder(value),
      ...timetoshare.SERIALIZATIONS.map((serialization) => loads(dumps(value, { serialization }))),
    ];
    expect(read.length).toBe(6);
    for (const written of read) expect(offsetsOf(written)).toEqual(["0", "absent", "null"]);
  });
});

describe("the worded refusals", () => {
  /** The code, path and message `check` throws for `value`. */
  function thrownBy(
    check: (value: unknown) => void,
    value: unknown,
  ): [string, readonly (string | number)[], string] {
    try {
      check(value);
    } catch (error) {
      const { code, path, detail } = error as SchemaValidationError;
      return [code, path, detail];
    }
    throw new Error("the value was accepted");
  }

  /** The refusal of an inline document, its IDs written as the file form writes them. */
  const refusal = (value: unknown) => thrownBy(validate, value);
  /** The refusal of a document in the file form. */
  const fileRefusal = (value: unknown) => thrownBy(timetoshare.validate, value);

  /** The minimal fixture `name` with the member at `path` set to `value`. */
  function edited(name: string, path: readonly (string | number)[], value: unknown): JsonObject {
    const document = loads(fixtureText(name)) as JsonObject;
    let holder: unknown = document;
    for (const key of path.slice(0, -1)) holder = (holder as Record<string, unknown>)[key];
    (holder as Record<string, unknown>)[path[path.length - 1] as string | number] = value;
    return document;
  }

  it.each([
    [null, "None"],
    [true, "True"],
    [false, "False"],
    [0n, "0"],
    [-7, "-7"],
    [12345678901234567890n, "12345678901234567890"],
    [new JsonFloat(2), "2.0"],
    [-0.5, "-0.5"],
    [0.1, "0.1"],
    [1e-5, "1e-05"],
    [1.5e-5, "1.5e-05"],
    [new JsonFloat(1e16), "1e+16"],
    [new JsonFloat(1.25e300), "1.25e+300"],
    [123456789012345.6, "123456789012345.6"],
    ["it's", `"it's"`],
    [`say "hi" it's`, `'say "hi" it\\'s'`],
    ["back\\slash", "'back\\\\slash'"],
    ["tab\there", "'tab\\there'"],
    ["\u0000\u001f\u007f", "'\\x00\\x1f\\x7f'"],
    ["\u0085 é", "'\\x85\\xa0é'"],
    ["​ 　﻿", "'\\u200b\\u2028\\u3000\\ufeff'"],
    ["\u{1d15d}", "'\u{1d15d}'"],
    ["\u{e0001}", "'\\U000e0001'"],
    ["\ud800", "'\\ud800'"],
    [[1n, [new JsonFloat(2)]], "[1, [2.0]]"],
    [{ a: null, b: [true] }, "{'a': None, 'b': [True]}"],
    [{}, "{}"],
  ])("spell %o as Python's repr spells it", (value, spelled) => {
    expect(pythonRepr(value)).toBe(spelled);
  });

  it("name the admitted units for an unknown unit", () => {
    expect(refusal(manifest([timeline("score", "furlongs")]))).toEqual([
      "schema",
      ["timelines", 0, "unit"],
      "'furlongs' is not one of ['number', 'floating_measures', 'whole_notes', " +
        "'quarters', 'ordinals', 'ticks', 'milliseconds', 'seconds', 'minutes', " +
        "'samples', 'frames', 'pixels', 'meters', 'centimeters', 'millimeters', " +
        "'inches', 'points', 'css_pixels', 'user_units']",
    ]);
  });

  it("keep the type message for a unit of another type", () => {
    expect(refusal(manifest([timeline("score", 4n as unknown as string)]))).toEqual([
      "schema",
      ["timelines", 0, "unit"],
      "4 is not of type 'string'",
    ]);
  });

  it.each([
    [{ role: "jump", targets: [{ to: "s" }], manifestation: "dal_segno" }, "manifestation"],
    [{ role: "jump", targets: [{ to: "s" }], ends: { passes: [2] } }, "ends"],
    [{ role: "jump_target", targets: [{ to: "s" }] }, "targets"],
    [{ role: "break", targets: [{ to: "s" }] }, "targets"],
    [{ role: "barline", ends: { passes: [2] } }, "ends"],
    [{ role: "section_break", ends: { passes: [2] } }, "ends"],
    [{ role: "jump_target", ends: { passes: [2] } }, "ends"],
  ])("name the forbidden flow-control member of %o", (element, key) => {
    const flow = [
      { id: "s", role: "jump_target", manifestation: "segno", coordinate: [2, 1] },
      { id: "e", coordinate: [6, 1], ...element },
    ];
    expect(
      refusal(manifest([timeline("score", "quarters", [8, 1], { flow_control: flow })])),
    ).toEqual([
      "schema",
      ["timelines", 0, "flow_control", 1, key],
      `the key '${key}' is not admitted here`,
    ]);
  });

  const STYLED = "styled__score.minimal";
  const RESOURCES = "bundles/bundle_resources.minimal";
  const STATEMENTS = "statements/nielsen_record.minimal";
  const CONTROL = "no control character (U+0000 to U+001F) is admitted here";
  const SPACE = "no whitespace and no control character is admitted here";
  const BANDS = ["children", "markers", "line\t", "conversion_maps", "regions", "flow_control"];

  it.each([
    [STYLED, ["timelines", 0, "id"], "#a\tb", [], `'#a\\tb' holds U+0009: ${CONTROL}`],
    [
      STYLED,
      ["timelines", 0, "id"],
      "#NOMATCH_SENTINEL",
      [],
      "'NOMATCH_SENTINEL' is reserved for a sentinel",
    ],
    [
      STYLED,
      ["timelines", 0, "id"],
      "#CHUNK_SENTINEL",
      [],
      "'CHUNK_SENTINEL' is reserved for a sentinel",
    ],
    [STYLED, ["graphical", "order", "#score"], BANDS, [2], `'line\\t' holds U+0009: ${CONTROL}`],
    [
      STYLED,
      ["graphical", "rules", 0, "set", "fill"],
      "#404040\n",
      [],
      `'#404040\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      STYLED,
      ["graphical", "rules", 0, "set", "stroke-dasharray"],
      "3 3\n",
      [],
      `'3 3\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      STYLED,
      ["graphical", "rules", 0, "set", "elision-depths"],
      "1 2\n",
      [],
      `'1 2\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      STYLED,
      ["graphical", "rules", 0, "set", "elision-display"],
      "name\n",
      [],
      `'name\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      STYLED,
      ["graphical", "rules", 0, "set", "label-display"],
      "label\n",
      [],
      `'label\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      RESOURCES,
      ["resources", 0, "media_type"],
      "application/x\n",
      [],
      `'application/x\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      RESOURCES,
      ["resources", 0, "integrity"],
      { algorithm: "SHA-256", digest: "ab\n" },
      ["digest"],
      `'ab\\n' holds U+000A: ${CONTROL}`,
    ],
    [
      RESOURCES,
      ["resources", 0, "url"],
      "match claims.parquet",
      [],
      `'match claims.parquet' holds U+0020: ${SPACE}`,
    ],
    [
      RESOURCES,
      ["resources", 0, "url"],
      "_:b0",
      [],
      "'_:b0' begins with '_:': no blank node identifier is admitted here",
    ],
    [
      RESOURCES,
      ["resources", 0, "url"],
      "@id",
      [],
      "'@id' begins with '@': no keyword is admitted here",
    ],
    [
      STATEMENTS,
      ["@context", "wd"],
      "http://www.wikidata.org/ entity/",
      [],
      `'http://www.wikidata.org/\\xa0entity/' holds U+00A0: ${SPACE}`,
    ],
    [
      STATEMENTS,
      ["statements", "rdfs:label"],
      [{ "@value": "Sang", "@type": "xsd:da te" }],
      [0, "@type"],
      `'xsd:da te' holds U+0020: ${SPACE}`,
    ],
    [
      STATEMENTS,
      ["statements", "rdfs:label"],
      [{ "@value": "Sang", "@language": "en_GB" }],
      [0, "@language"],
      "'en_GB' holds '_': only A-Z, a-z, 0-9 and '-' are admitted here",
    ],
  ] as const)("name the refused part of %s at %j", (name, path, value, at, message) => {
    expect(fileRefusal(edited(name, path, value))).toEqual(["schema", [...path, ...at], message]);
  });

  it.each([
    ["my.wd", "'my.wd' holds '.': only A-Z, a-z, 0-9, '_' and '-' are admitted here"],
    [
      "https",
      "'https' is not admitted here: it names a key of the manifest's elements " +
        "or a URI scheme the format reads as such",
    ],
  ])("name the refused part of the prefix name %j", (value, message) => {
    const definitions = (timetoshare.schema as JsonObject).$defs;
    const root = { $defs: definitions, $ref: "#/$defs/PrefixName" };
    const check = new Ajv2020({ strict: false, allErrors: true, verbose: true }).compile(root);
    expect(check(value)).toBe(false);
    const refused = schemaRefusal(check.errors ?? [], value, value, root, () => false);
    expect(refused).toEqual({ path: [], message });
  });

  it("keep the term list for a context key that is no prefix name", () => {
    const value = loads(fixtureText(STATEMENTS)) as JsonObject;
    (value["@context"] as JsonObject)["my.wd"] = "http://www.wikidata.org/entity/";
    const [code, path, message] = fileRefusal(value);
    expect([code, path]).toEqual(["schema", ["@context"]]);
    expect(message.startsWith("'my.wd' is not one of ['@version', 'id', 'type', ")).toBe(true);
  });

  it("keep the library's message for a not requiring members", () => {
    const address = { id: "#a", facet: "markers", part: ["name"] };
    const value = edited(STYLED, ["graphical", "rules", 2, "select", "addresses"], [address]);
    expect(fileRefusal(value)).toEqual([
      "schema",
      ["graphical", "rules", 2, "select", "addresses", 0],
      "{'id': '#a', 'facet': 'markers', 'part': ['name']} should not be valid " +
        "under {'required': ['facet', 'part'], " +
        "'properties': {'part': {'items': {'type': 'string'}}}}",
    ]);
  });
});

/** One case of several problems: a fixture, the members set on it and what is reported. */
interface PrecedenceCase {
  readonly name: string;
  readonly fixture: string;
  readonly set: readonly { readonly path: readonly (string | number)[]; readonly value: unknown }[];
  readonly code: string;
  readonly path: readonly (string | number)[];
  readonly message: string;
}

const PRECEDENCE = resolve(repositoryRoot, "fixtures", "precedence", "0.2.0", "cases.yaml");

function precedenceCases(): PrecedenceCase[] {
  return loads(readFileSync(PRECEDENCE, "utf8")) as unknown as PrecedenceCase[];
}

/** The case's fixture as read, with the case's members set. */
function withEdits(testCase: PrecedenceCase): JsonObject {
  const value = loads(fixtureText(testCase.fixture)) as JsonObject;
  for (const { path, value: member } of testCase.set) {
    let owner: unknown = value;
    for (const step of path.slice(0, -1)) owner = (owner as Record<string, unknown>)[step];
    (owner as Record<string, unknown>)[path[path.length - 1] as string | number] = member;
  }
  return value;
}

describe("the cases of several problems", () => {
  it("are stated", () => {
    expectWrittenAsStored(readFileSync(PRECEDENCE, "utf8"));
    expect(precedenceCases().map((testCase) => testCase.name)).toEqual([
      "declarations_by_key",
      "prefixes_by_key",
      "deeper_root_wins",
      "timeline_members_by_key",
      "conversion_maps_by_index",
      "number_type_first_applied",
    ]);
  });

  it.each(precedenceCases().map((testCase) => [testCase.name, testCase] as const))(
    "report the problem the path rule selects in %s",
    (_name, testCase) => {
      let thrown: unknown;
      try {
        timetoshare.validate(withEdits(testCase));
      } catch (error) {
        thrown = error;
      }
      expect(thrown).toBeInstanceOf(SchemaValidationError);
      const { code, path, detail } = thrown as SchemaValidationError;
      expect([code, path, detail]).toEqual([testCase.code, testCase.path, testCase.message]);
    },
  );
});
describe("the finite-number rule", () => {
  it.each([
    [
      manifest([timeline("take", "seconds", Number.POSITIVE_INFINITY)]),
      ["timelines", 0, "length"],
      "length of 'take' is not a finite number",
    ],
    [
      manifest([
        timeline("score", "quarters", [8, 1], {
          regions: [{ id: "r", start: [0, 1], end: [Number.NaN, 1] }],
        }),
      ]),
      ["timelines", 0, "regions", 0, "end", 0],
      "end of 'r' is not a finite number",
    ],
    [
      manifest([timeline("take")], {
        graphical: { styles: { s: { opacity: Number.NEGATIVE_INFINITY } } },
      }),
      ["graphical", "styles", "s", "opacity"],
      "#/graphical/styles/s/opacity is not a finite number",
    ],
  ])("refuses a non-finite number before any other rule", (value, path, detail) => {
    // A repeated root breaks the identity rules too; the finite rule runs first.
    const roots = value.timelines as JsonObject[];
    roots.push(roots[0] as JsonObject);
    try {
      validate(value);
    } catch (error) {
      const { code, path: at, detail: text } = error as SchemaValidationError;
      expect([code, at, text]).toEqual(["finite_number", path, detail]);
      return;
    }
    throw new Error("value was accepted");
  });
});

describe("unknown keys of one run", () => {
  it("never carry over from an earlier run", () => {
    const refused = manifest([timeline("score", "beats")], { stale: 1 });
    expect(() => unknownKeys(refused)).toThrow(SchemaValidationError);
    expect(unknownKeys(manifest([timeline("score")], { fresh: 1 }))).toEqual([
      { path: [], key: "fresh" },
    ]);
  });
});

describe("errors and paths", () => {
  it("render as JSON pointers", () => {
    try {
      validate(manifest([timeline("score", "beats")]));
    } catch (error) {
      expect((error as SchemaValidationError).path).toEqual(["timelines", 0, "unit"]);
      expect((error as Error).message.startsWith("#/timelines/0/unit: ")).toBe(true);
    }
    expect(jsonPointer([])).toBe("#");
    expect(jsonPointer(["a/b", "c~d", 0])).toBe("#/a~1b/c~0d/0");
  });
});

describe("a checked value", () => {
  it("is typed as the lossless form the reader returns", () => {
    const value: unknown = parseJson(
      '{"timetoshare": "0.2.0", "timelines": [' +
        '{"id": "#midi", "unit": "ticks", "length": 9007199254740993},' +
        '{"id": "#audio", "unit": "seconds", "length": 2.0}]}',
    );
    timetoshare.validate(value);
    // The compiler is the test of the next two lines: a checked value is a
    // LosslessManifest, whose numbers may be bigints and JsonFloats.
    const checked: LosslessManifest = value;
    // @ts-expect-error a lossless number is no plain number, so the value is no Manifest
    const unchecked: Manifest = value;
    expect(unchecked).toBe(checked);
    expect(checked.timelines[0]?.length).toBe(9007199254740993n);
    expect(checked.timelines[1]?.length).toEqual(new JsonFloat(2));
  });
});

describe("integer boundaries", () => {
  it("reads beyond the safe range only with parseJson", () => {
    expect(JSON.parse("9007199254740993")).toBe(9007199254740992);
    expect(parseJson("9007199254740993")).toBe(9007199254740993n);
  });

  it.each([9007199254740993n, 9223372036854775807n])("validates and writes %s exactly", (value) => {
    const document = manifest([timeline("midi", "ticks", value)]);
    validate(document);
    const text = dumps(document);
    expect(text).toContain(`\n    length: ${value}\n`);
    const read = loads(text) as JsonObject;
    expect(((read.timelines as JsonObject[])[0] as JsonObject).length).toBe(value);
  });
});

describe("the graphical object", () => {
  const styled = (declaration: JsonObject) =>
    manifest([timeline("score")], {
      graphical: { rules: [{ select: { element: "timeline" }, set: declaration }] },
    });

  it.each([
    { "stroke-width": 0, rx: 0 },
    { opacity: 0 },
    { opacity: 1 },
    { "font-size": 0.5, "max-width": 1 },
    { "max-width": "none", content: "Score" },
    { "stroke-dasharray": "none" },
    { "stroke-dasharray": "4 2.5" },
    { rotation: -45 },
    { rotation: 180 },
    { rotation: -180 },
    { rotation: new JsonFloat(45) },
  ])("accepts %o", (declaration) => {
    validate(styled(declaration));
  });

  it.each([
    [{ "stroke-width": -1 }, "stroke-width"],
    [{ rx: -0.5 }, "rx"],
    [{ opacity: -0.1 }, "opacity"],
    [{ opacity: 1.1 }, "opacity"],
    [{ "font-size": 0 }, "font-size"],
    [{ "max-width": 0 }, "max-width"],
    [{ content: 5 }, "content"],
    [{ "stroke-dasharray": "4,2" }, "stroke-dasharray"],
    [{ rotation: 181 }, "rotation"],
    [{ rotation: -180.5 }, "rotation"],
    [{ rotation: "45" }, "rotation"],
  ])("refuses %o at the property", (declaration, member) => {
    expect(problem(styled(declaration))[0]).toEqual(["graphical", "rules", 0, "set", member]);
  });

  it.each([
    { select: { element: "card" }, set: { rx: 5 } },
    { select: { inside: "ancestor" }, set: { opacity: 0.35 } },
    { select: { element: "card" }, set: { shadow: "#B8BEC8" } },
    { select: { element: "frame" }, set: { stroke: "#7F00FF" } },
    { select: { element: "ancestor_card" }, set: { display: "none" } },
    {
      select: { element: "ancestor_card", addresses: [{ id: "score", part: ["card"] }] },
      set: { display: "none" },
    },
    { select: { element: "band" }, set: { display: "none" } },
    { select: { inside: "band" }, set: { opacity: 0.5 } },
    { select: { addresses: [{ id: "score", facet: "regions" }] }, set: { display: "inline" } },
    ...["markers", "conversion_maps", "children", "regions", "flow_control"].map((facet) => ({
      select: { element: "band", facet },
      set: { display: "none" },
    })),
  ])("accepts %o", (rule) => {
    validate(manifest([timeline("score")], { graphical: { rules: [rule] } }));
  });

  it.each([{ coordinates: "primary" }, { element: "wedge", coordinates: "secondary" }])(
    "accepts the selector %o choosing a stamp's coordinates",
    (select) => {
      const rule = { select, set: { display: "none" } };
      const value = manifest([timeline("score")], { graphical: { rules: [rule] } });
      validate(value);
      expect(unknownKeys(value)).toEqual([]);
    },
  );

  it.each([{ alternate: true }, { element: "region", alternate: false }])(
    "accepts the selector %o choosing a region by its place in its row",
    (select) => {
      const rule = { select, set: { stroke: "#595959" } };
      const value = manifest([timeline("score")], { graphical: { rules: [rule] } });
      validate(value);
      expect(unknownKeys(value)).toEqual([]);
    },
  );

  it("accepts a selector naming every card of a timeline in several groups", () => {
    const card = { id: "t", part: ["card"] };
    const rule = { select: { addresses: [card] }, set: { stroke: "#B8BEC8" } };
    validate(
      manifest([timeline("t"), timeline("u"), timeline("v")], {
        groups: [group("g1", ["t", "u"]), group("g2", ["t", "v"])],
        graphical: { rules: [rule] },
      }),
    );
  });

  it("refuses an empty order entry by the schema", () => {
    const value = manifest([timeline("score")], { graphical: { order: { score: [""] } } });
    expect(problem(value)).toEqual([["graphical", "order", "#score", 0], "'' should be non-empty"]);
  });

  it("refuses a repeated band order entry by the schema", () => {
    const value = manifest([timeline("score")], {
      graphical: { order: { score: ["line", "markers", "line"] } },
    });
    expect(problem(value)).toEqual([
      ["graphical", "order", "#score"],
      "['line', 'markers', 'line'] has non-unique elements",
    ]);
  });

  it.each([
    [{ class: "regions" }, "class"],
    [{ class: "band" }, "class"],
    [{ element: "group" }, "element"],
    [{ inside: "group" }, "inside"],
    [{ addresses: [] }, "addresses"],
  ])("refuses the older vocabulary %o at the selector's member", (select, member) => {
    const rule = { select, set: { display: "none" } };
    const value = manifest([timeline("score")], { graphical: { rules: [rule] } });
    expect(problem(value)[0]).toEqual(["graphical", "rules", 0, "select", member]);
  });

  it("needs no place and no condition on a destination", () => {
    const jump = (id: string, at: number, destination: JsonObject) => ({
      id,
      role: "jump",
      coordinate: [at, 1],
      targets: [destination],
    });
    const value = manifest([
      timeline("score", "quarters", [8, 1], {
        flow_control: [
          jump("dc", 2, { manifestation: "da_capo", repeat_count: 1, reset: false }),
          jump("ds", 4, { manifestation: "dal_segno" }),
          jump("again", 6, { manifestation: "repeat_end", repeat_count: 2 }),
          jump("bare", 8, {}),
        ],
      }),
    ]);
    validate(value);
    expect(unknownKeys(value)).toEqual([]);
    expect(manifestWarnings(value).map((warning) => warning.code)).toEqual(["context_absent"]);
  });

  it("accepts the defaults of the drawing specification", () => {
    const text = readFileSync(resolve(repositoryRoot, "docs", "drawing.md"), "utf8");
    const section = text.split("\n## 4. Defaults\n", 2)[1] as string;
    const block = (section.split("```json\n", 2)[1] as string).split("\n```", 1)[0] as string;
    const defaults = parseJson(block) as JsonObject;
    expect(Object.keys(defaults.styles as JsonObject).length).toBe(3);
    expect((defaults.rules as unknown[]).length).toBe(48);
    validate({ ...SMALLEST, graphical: defaults });
  });

  it("accepts the flow drawing's vocabulary", () => {
    const rules = [
      { select: { element: "symbol" }, set: { fill: "#000000", "font-size": 12 } },
      { select: { element: "fork" }, set: { stroke: "#000000" } },
      { select: { element: "leader" }, set: { stroke: "#9CA3AF" } },
      { select: { addresses: [{ id: "score", part: ["symbol"] }] }, set: { display: "none" } },
      { select: { addresses: [{ id: "score", part: ["fork"] }] }, set: { display: "none" } },
      { select: { addresses: [{ id: "score", part: ["leader"] }] }, set: { display: "none" } },
      { select: { element: "region", class: "tts:AtomicSection" }, set: { display: "none" } },
      {
        select: {
          element: "region",
          class: "https://timetoalign.github.io/timetoshare/ns#AtomicSection",
        },
        set: { display: "inline" },
      },
      { select: { element: "jump" }, set: { "label-display": "none" } },
      { select: { element: "break" }, set: { "label-display": "label" } },
      { select: { element: "barline" }, set: { "label-display": "name id label" } },
    ];
    const value = manifest([timeline("score", "quarters", [8, 1])], { graphical: { rules } });
    validate(value);
    expect(unknownKeys(value)).toEqual([]);
  });

  it("validates the tick properties of a boundary and refuses values outside them", () => {
    const rules = [
      { select: { element: "boundary" }, set: { "tick-length": 0, "tick-side": "above" } },
      { select: { element: "boundary" }, set: { "tick-length": 2.5, "tick-side": "below" } },
      { select: { element: "boundary" }, set: { "tick-side": "both" } },
    ];
    const value = manifest([timeline("score", "quarters", [8, 1])], { graphical: { rules } });
    validate(value);
    expect(unknownKeys(value)).toEqual([]);
    for (const [key, wrong] of [
      ["tick-length", -1],
      ["tick-side", "left"],
    ] as const) {
      const refused = manifest([timeline("score", "quarters", [8, 1])], {
        graphical: { rules: [{ select: { element: "boundary" }, set: { [key]: wrong } }] },
      });
      expect(problem(refused)[0]).toEqual(["graphical", "rules", 0, "set", key]);
    }
  });

  it("refuses a class that is neither a class word nor an IRI", () => {
    const rules = [{ select: { class: "tts AtomicSection" }, set: { display: "none" } }];
    const value = manifest([timeline("score", "quarters", [8, 1])], { graphical: { rules } });
    expect(problem(value)[0]).toEqual(["graphical", "rules", 0, "select", "class"]);
  });

  it("refuses the element type and the part bracket", () => {
    const byElement = [{ select: { element: "bracket" }, set: { display: "none" } }];
    const byPart = [
      { select: { addresses: [{ id: "score", part: ["bracket"] }] }, set: { display: "none" } },
    ];
    const first = manifest([timeline("score", "quarters", [8, 1])], {
      graphical: { rules: byElement },
    });
    expect(problem(first)[0]).toEqual(["graphical", "rules", 0, "select", "element"]);
    const second = manifest([timeline("score", "quarters", [8, 1])], {
      graphical: { rules: byPart },
    });
    expect(problem(second)[0]).toEqual([
      "graphical",
      "rules",
      0,
      "select",
      "addresses",
      0,
      "part",
      0,
    ]);
  });

  it("leaves names unrestricted", () => {
    validate(manifest([timeline("score", "quarters", [8, 1], { name: "tab\there\nnewline" })]));
  });
});

describe("the acceptance table", () => {
  const file = resolve(repositoryRoot, "fixtures", "acceptances", "0.2.0", "numbers.yaml");
  const text = readFileSync(file, "utf8");
  const rows = loads(text) as JsonObject[];
  /** The number type and the value, as JSON spells it, of every row in order. */
  const ROWS = [
    ["fraction", "[2,4]"],
    ["fraction", "[1,8.0]"],
    ["fraction", "[4,8.0]"],
    ["fraction", "[-3,6]"],
    ["int", "480"],
    ["int", "480.0"],
    ["float", "2"],
    ["float", "0.1"],
    ["int", "[480,1]"],
    ["int", "2.5"],
    ["fraction", "12"],
    ["fraction", "12.0"],
    ["float", "[25,2]"],
    ["float", "9007199254740993"],
  ];
  /** A unit taking each number type, the axis of the rows. */
  const UNITS: Readonly<Record<string, string>> = {
    int: "ticks",
    float: "seconds",
    fraction: "quarters",
  };

  it("states its rows", () => {
    expect(rows.map((row) => [row.number_type, compactJson(row.value)])).toEqual(ROWS);
    expect(dumps(rows)).toBe(text);
  });

  it.each(ROWS.map((_, index) => index))("reads row %i as stated", (index) => {
    const row = rows[index] as JsonObject;
    const numberType = row.number_type as string;
    const value = manifest([
      timeline("axis", UNITS[numberType], null, {
        number_type: numberType,
        offset: row.value as Json,
      }),
    ]);
    if ("refused" in row) {
      expect(Object.keys(row).sort()).toEqual(["number_type", "refused", "value"]);
      let caught: unknown;
      try {
        validate(value);
      } catch (error) {
        caught = error;
      }
      expect(caught).toBeInstanceOf(SchemaValidationError);
      const problem = caught as SchemaValidationError;
      expect([problem.code, problem.path]).toEqual([row.refused, ["timelines", 0, "offset"]]);
      return;
    }
    expect(Object.keys(row).sort()).toEqual(["number_type", "read", "value"]);
    validate(value);
    expect(timetoshare.exactValue(row.value)).toEqual(timetoshare.exactValue(row.read));
    expect(timetoshare.exactValue(row.value)).not.toBeNull();
    const written = (
      (timetoshare.canonicalOrder(value) as JsonObject).timelines as JsonObject[]
    )[0] as JsonObject;
    expect(dumps(written.offset as Json)).toBe(dumps(row.read as Json));
  });
});

describe("the MatchStamp and resource rules", () => {
  const MESSAGES: Readonly<Record<string, string>> = {
    alignment_anchor_timestamp_unknown: "'timestamp_99' names no timestamp of this manifest",
    alignment_anchor_timestamp_not_match: "'timestamp_2' is no match timestamp",
    alignment_anchor_one_timeline: "the timestamps of 'anchor_2' both lie on the timeline 'score'",
    groupstamp_match_without_group:
      "'timestamp_1' is a groupstamp, but its timeline 'score' is a member of no group and lies in none",
    match_timestamp_in_no_matchstamp: "the match timestamp 'timestamp_11' belongs to no MatchStamp",
    match_timestamp_coordinate_repeated:
      "'timestamp_11' lies on the coordinate of the match timestamp 'timestamp_1'",
    matchstamp_not_connected: "the alignment anchors of 'matchstamp_1' are not one connected set",
    alignment_anchor_id_repeated:
      "'anchor_1' is not unique in the manifest, first at #/graphical/matchstamps/0/alignment_anchors/0/id",
    resource_timeline_unknown: "'take_3' names no timeline or virtual timeline of this manifest",
    resource_match_claim_twice:
      "'score' is listed by the resource 'resource_1' of the type MatchClaim already",
    resource_event_timeline_twice:
      "'take_2' is listed by the resource 'resource_2' of the type Box already",
    resource_folder_size: "'../tables/MatchClaim/' names a folder, which has no size",
  };

  /** A resource case's manifest, read plainly so that it may be changed. */
  const resourceCase = (name: string): JsonObject =>
    plain(rejectionCase(name).manifest) as JsonObject;
  const resources = (value: JsonObject): JsonObject[] => value.resources as JsonObject[];

  it("admit resources of one type over disjoint timelines", () => {
    const claims = resourceCase("resource_match_claim_twice");
    (resources(claims)[1] as JsonObject).timelines = ["#take_2"];
    expect(() => timetoshare.validate(claims)).not.toThrow();
    const boxes = resourceCase("resource_event_timeline_twice");
    resources(boxes).pop();
    expect(() => timetoshare.validate(boxes)).not.toThrow();
  });

  it("admit one timeline listed by a resource of each of two types", () => {
    const value = resourceCase("resource_match_claim_twice");
    (resources(value)[1] as JsonObject).type = "Box";
    expect(() => timetoshare.validate(value)).not.toThrow();
  });

  it("refuse a folder with a size or an integrity, and admit a file with both", () => {
    const value = resourceCase("resource_folder_size");
    const resource = resources(value)[0] as JsonObject;
    delete resource.size;
    expect(() => timetoshare.validate(value)).not.toThrow();
    resource.integrity = { algorithm: "SHA-256", digest: "00ff" };
    let refusal: timetoshare.SchemaValidationError | undefined;
    try {
      timetoshare.validate(value);
    } catch (error) {
      refusal = error as timetoshare.SchemaValidationError;
    }
    expect([refusal?.code, refusal?.path, refusal?.detail]).toEqual([
      "folder_descriptor",
      ["resources", 0, "integrity"],
      "'../tables/MatchClaim/' names a folder, which has no integrity",
    ]);
    resource.url = "match_claims.parquet";
    resource.size = 1024;
    expect(() => timetoshare.validate(value)).not.toThrow();
  });

  it.each(Object.keys(MESSAGES).sort())("pin the message of %s", (name) => {
    const testCase = rejectionCase(name);
    let message: string | undefined;
    try {
      timetoshare.validate(testCase.manifest);
    } catch (error) {
      message = (error as timetoshare.SchemaValidationError).detail;
    }
    expect(message).toBe(MESSAGES[name]);
  });

  it("report every problem", () => {
    const value = plain(rejectionCase("matchstamp_not_connected").manifest) as JsonObject;
    const graphical = value.graphical as JsonObject;
    (graphical.timestamps as JsonObject[]).push({
      coordinate: [6, 1],
      display: ["cross_section"],
      groupstamp: true,
      id: "#timestamp_12",
      matchstamp: true,
      timeline: "#score",
    });
    const [first] = graphical.matchstamps as JsonObject[];
    const [anchor] = (first as JsonObject).alignment_anchors as JsonObject[];
    (anchor as JsonObject).timestamps = ["#timestamp_7", "#timestamp_8"];
    const anchors = ["graphical", "matchstamps", 0, "alignment_anchors"];
    expect(
      timetoshare.identityProblems(value).map((problem) => [problem.code, problem.path]),
    ).toEqual([
      ["groupstamp", ["graphical", "timestamps", 10, "groupstamp"]],
      ["alignment_anchor", [...anchors, 0, "timestamps", 0]],
      ["alignment_anchor", [...anchors, 0, "timestamps", 1]],
      ["matchstamp", anchors],
      ["match_timestamp", ["graphical", "timestamps", 1]],
      ["match_timestamp", ["graphical", "timestamps", 4]],
      ["match_timestamp", ["graphical", "timestamps", 10]],
      ["match_timestamp", ["graphical", "timestamps", 10]],
    ]);
  });
});

describe("the MatchStamps alone", () => {
  /** The rejection cases whose fault lies in the named MatchStamps. */
  const MATCHSTAMP_CASES = [
    "alignment_anchor_display_unknown",
    "alignment_anchor_id_repeated",
    "alignment_anchor_one_timeline",
    "alignment_anchor_timestamp_not_match",
    "alignment_anchor_timestamp_unknown",
    "match_timestamp_coordinate_repeated",
    "match_timestamp_in_no_matchstamp",
    "matchstamp_claims_repeated",
    "matchstamp_not_connected",
  ];

  /** The code, path and message `validate` throws for `value`. */
  function thrown(value: unknown): [string, readonly (string | number)[], string] {
    try {
      timetoshare.validate(value);
    } catch (error) {
      const problem = error as SchemaValidationError;
      return [problem.code, problem.path, problem.detail];
    }
    throw new Error("the value is valid");
  }

  it.each(MATCHSTAMP_CASES)("give the first problem of validate for %s", (name) => {
    const testCase = rejectionCase(name);
    const [first] = timetoshare.matchstampProblems(testCase.manifest as JsonObject);
    expect(first && [first.code, first.path, first.detail]).toEqual(thrown(testCase.manifest));
    expect(first?.path).toEqual(testCase.path);
  });

  it("pass every other case and every fixture", () => {
    const others = rejectionFileNames().filter(
      (name) =>
        !MATCHSTAMP_CASES.includes(name) &&
        timetoshare.matchstampProblems(rejectionCase(name).manifest as JsonObject).length > 0,
    );
    expect(others).toEqual([]);
    for (const file of fixtureFiles()) {
      expect(timetoshare.matchstampProblems(loads(fixtureText(file)) as JsonObject)).toEqual([]);
    }
  });

  it("report a malformed match timestamp by the schema", () => {
    const value = plain(rejectionCase("matchstamp_not_connected").manifest) as JsonObject;
    const timestamps = (value.graphical as JsonObject).timestamps as JsonObject[];
    delete (timestamps[1] as JsonObject).timeline;
    expect(
      timetoshare.matchstampProblems(value).map((problem) => [problem.code, problem.path]),
    ).toEqual([["schema", ["graphical", "timestamps", 1]]]);
  });

  it.each([
    [
      "coordinate",
      ["graphical", "timestamps", 1, "coordinate"],
      "coordinate of 'timestamp_1' is not a finite number",
    ],
    [
      "match_claims",
      ["graphical", "matchstamps", 0, "match_claims", 2],
      "match_claims of 'matchstamp_1' is not a finite number",
    ],
  ])("refuse a non-finite %s as validate does", (member, path, message) => {
    const value = plain(rejectionCase("matchstamp_not_connected").manifest) as JsonObject;
    const graphical = value.graphical as JsonObject;
    if (member === "coordinate") {
      ((graphical.timestamps as JsonObject[])[1] as JsonObject).coordinate =
        Number.POSITIVE_INFINITY;
    } else {
      const [matchstamp] = graphical.matchstamps as JsonObject[];
      ((matchstamp as JsonObject).match_claims as unknown[]).push(Number.POSITIVE_INFINITY);
    }
    const expected = ["finite_number", path, message];
    expect(
      timetoshare
        .matchstampProblems(value)
        .map((problem) => [problem.code, problem.path, problem.detail]),
    ).toEqual([expected]);
    expect(thrown(value)).toEqual(expected);
  });

  it("pass over a timestamp that is no object", () => {
    const value = plain(loads(fixtureText("bundles/bundle_matchstamps"))) as JsonObject;
    ((value.graphical as JsonObject).timestamps as unknown[]).push(null);
    expect(timetoshare.matchstampProblems(value)).toEqual([]);
  });
});
