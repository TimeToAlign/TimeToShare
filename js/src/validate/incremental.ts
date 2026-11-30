/**
 * The proof that a manifest passes every rule, remembered part by part.
 *
 * `validate` reads the whole manifest for every rule. A host that edits a
 * manifest checks one manifest after another, each sharing most of its
 * parts, object for object, with the one before it. `Proof` proves of such
 * a manifest that `validate` raises nothing, reading again only what it has
 * not read before: it remembers, by identity, every part it has proved, so a
 * part shared with a manifest proved before costs a lookup. It never words a
 * problem: where it cannot prove a manifest, the caller asks `validate`,
 * whose first problem is the one to report. Its answer is therefore only
 * ever "valid" or "not proved", and a manifest it calls valid is one
 * `validate` accepts.
 *
 * Every rule of `validate` is either a rule of one timeline (it reads the
 * timeline and its children's offsets, IDs, units, number types and
 * lengths, never a grandchild) or a rule of the manifest. The rules of one
 * timeline are proved once per timeline object and remembered with the
 * facts its subtree contributes to the rules of the manifest: its IDs, its
 * jumps' positions on its own axis, the MeasureMaps its maps name, the keys
 * of its timelines and regions, the subjects carrying statements and the
 * provenance of its flow-control elements. The rules of the manifest are
 * proved from those facts each time, the rules reading few elements (the
 * groups, the graphical orders, the named timestamps, the elisions, the
 * MatchStamps, the resources, the FlowMaps, the virtual timelines, the
 * property `flow`, the selectors' classes) by the rule modules' own
 * generators. The schema is checked by Ajv on the document with each
 * reference to a definition of an element of a list (a timeline, a group, a
 * MeasureMap, a resource, a FlowMap, a virtual timeline, a region, a
 * flow-control element) replaced by a keyword that checks the element by
 * that definition once per object: JSON Schema applies a definition to a
 * value without reading anything around it, and the document holds no
 * `unevaluatedProperties`, `unevaluatedItems` or dynamic reference that
 * would read past one, and nothing but `required` and `description` beside
 * a reference to an element; `SchemaMemory` refuses a document that does.
 *
 * Every part proved is remembered by identity: a value given must never be
 * changed afterwards.
 */

import { Ajv2020, type AnySchema, type ValidateFunction } from "ajv/dist/2020.js";
import { schema } from "../generated/schema.js";
import type { NumberType, TimeUnit } from "../generated/types.js";
import { IdConversions } from "../ids.js";
import { isJsonObject, JsonFloat, type JsonObject, keysOf, objectFrom } from "../json/value.js";
import { exact, type Rational, rational } from "../numbers/exact.js";
import { type ElementEntry, heldEntries } from "../statements/statements.js";
import { ownContainmentProblems } from "./containment.js";
import {
  elementIdsBeyondTimelines,
  entries,
  jsonPointer,
  numberTypeOf,
  ownTreeIds,
  type PathSegment,
  text,
} from "./diagnostics.js";
import {
  flowMapProblems,
  flowRuleProblems,
  ownEarlierForm,
  rejected,
  timelineFlowProblems,
} from "./flow.js";
import { membershipProblems, parentsOf } from "./identity.js";
import { MEASURE_VIEWS, ownMapProblems, timelineMaps } from "./maps.js";
import { metricMapsProblems } from "./metric.js";
import {
  offsetRepresentation,
  ownRepresentation,
  representationBeyondTimelines,
} from "./representation.js";
import { OPTIONS } from "./schemaMessages.js";
import { segmentLineProblems } from "./segments.js";
import {
  carries,
  contextPrefixes,
  describedProblems,
  type ElementKind,
  reserved,
  selectorClassProblems,
} from "./statements.js";
import {
  elisionProblems,
  matchstampProblems,
  resourceProblems,
  timestampProblems,
} from "./timestamps.js";

/** The definitions of the elements of a list, checked once per object. */
const ELEMENTS: ReadonlySet<string> = new Set([
  "Timeline",
  "Group",
  "MeasureMap",
  "Resource",
  "FlowMap",
  "VirtualTimeline",
  "Region",
  "FlowControlElement",
]);

/** The keyword standing for a reference to one of `ELEMENTS`. */
const ELEMENT_KEYWORD = "x-timetoshare-element";

const DEFINITIONS = "#/$defs/";

/**
 * A copy of a schema node with every `$ref` to one of `ELEMENTS` replaced by
 * `ELEMENT_KEYWORD` naming the definition, but where the reference is itself
 * a branch of a `oneOf` or an `anyOf` (`branch`), which a discriminator may
 * read. Values that are data (`const`, `enum`, `default`) are kept as they
 * are.
 */
function withElementKeyword(node: unknown, branch: boolean): unknown {
  if (Array.isArray(node)) return node.map((item) => withElementKeyword(item, false));
  if (typeof node !== "object" || node === null) return node;
  const copy: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(node)) {
    if (key === "$ref" && typeof value === "string" && value.startsWith(DEFINITIONS)) {
      const name = value.slice(DEFINITIONS.length);
      if (!branch && ELEMENTS.has(name)) {
        copy[ELEMENT_KEYWORD] = name;
        continue;
      }
    }
    if ((key === "oneOf" || key === "anyOf") && Array.isArray(value)) {
      copy[key] = value.map((item) => withElementKeyword(item, true));
    } else if (key === "const" || key === "enum" || key === "default") copy[key] = value;
    else copy[key] = withElementKeyword(value, false);
  }
  return copy;
}

/** The keywords that make a schema read past the value it is applied to. */
const READING_PAST: readonly string[] = [
  "unevaluatedProperties",
  "unevaluatedItems",
  "$dynamicRef",
  "$recursiveRef",
];

/** The keywords allowed beside a reference to one of `ELEMENTS`. */
const BESIDE_ELEMENT: ReadonlySet<string> = new Set(["$ref", "required", "description"]);

/** The keywords whose value maps names to schemas. */
const NAMED_SCHEMAS: ReadonlySet<string> = new Set([
  "properties",
  "patternProperties",
  "$defs",
  "dependentSchemas",
]);

/** The keywords whose value is data, never a schema. */
const DATA: ReadonlySet<string> = new Set(["const", "enum", "default", "examples"]);

/**
 * Throw where `node`, a schema at `path`, could make an element checked once
 * per object wrong: a keyword reading past the value it is applied to
 * (`READING_PAST`), or a keyword beside a reference to an element other than
 * `required` and `description`. The element keyword checks an element by its
 * definition alone, which is what the whole document does only where nothing
 * evaluates the element from around it.
 */
function assertElementsStandAlone(node: unknown, path: PathSegment[]): void {
  if (Array.isArray(node)) {
    for (const [index, item] of node.entries()) assertElementsStandAlone(item, [...path, index]);
    return;
  }
  if (typeof node !== "object" || node === null) return;
  const keys = Object.keys(node);
  const banned = keys.find((key) => READING_PAST.includes(key));
  if (banned !== undefined) {
    throw new Error(
      `the schema holds ${banned} at ${jsonPointer([...path, banned])}, which reads past the value it is applied to`,
    );
  }
  const reference: unknown = (node as { readonly $ref?: unknown }).$ref;
  if (
    typeof reference === "string" &&
    reference.startsWith(DEFINITIONS) &&
    ELEMENTS.has(reference.slice(DEFINITIONS.length))
  ) {
    const beside = keys.find((key) => !BESIDE_ELEMENT.has(key));
    if (beside !== undefined) {
      throw new Error(
        `the schema holds ${beside} beside the reference to ${reference.slice(DEFINITIONS.length)} at ${jsonPointer([...path, beside])}`,
      );
    }
  }
  for (const [key, value] of Object.entries(node)) {
    if (DATA.has(key)) continue;
    if (NAMED_SCHEMAS.has(key) && typeof value === "object" && value !== null) {
      for (const [name, member] of Object.entries(value)) {
        assertElementsStandAlone(member, [...path, key, name]);
      }
    } else assertElementsStandAlone(value, [...path, key]);
  }
}

/**
 * The schema check, each element of `ELEMENTS` checked once per object.
 * Only validity is read, so Ajv stops at the first error.
 */
export class SchemaMemory {
  readonly #valid = new Map<string, WeakSet<object>>();
  readonly #checks = new Map<string, ValidateFunction>();
  readonly #ajv: Ajv2020;
  readonly #id: string;
  readonly #manifest: ValidateFunction;

  /**
   * The check of `document`, a schema document; throws where the document
   * could make an element checked once per object wrong
   * (`assertElementsStandAlone`).
   */
  constructor(document: Readonly<Record<string, unknown>>) {
    assertElementsStandAlone(document, []);
    this.#ajv = new Ajv2020({ ...OPTIONS, allErrors: false });
    this.#ajv.addKeyword({
      keyword: ELEMENT_KEYWORD,
      schemaType: "string",
      errors: false,
      validate: (definition: string, data: unknown) => this.#holds(definition, data),
    });
    this.#id = String(document.$id);
    this.#ajv.addSchema(withElementKeyword(document, false) as AnySchema);
    this.#manifest = this.#compiled(this.#id);
  }

  /** Whether the schema accepts `value`, a manifest with every number plain. */
  accepts(value: unknown): boolean {
    return this.#manifest(value);
  }

  #compiled(key: string): ValidateFunction {
    let check = this.#checks.get(key);
    if (check === undefined) {
      check = this.#ajv.getSchema(key);
      if (check === undefined) throw new Error(`the schema has no ${key}`);
      this.#checks.set(key, check);
    }
    return check;
  }

  #holds(definition: string, data: unknown): boolean {
    const check = this.#compiled(`${this.#id}${DEFINITIONS}${definition}`);
    if (typeof data !== "object" || data === null) return check(data);
    let valid = this.#valid.get(definition);
    if (valid === undefined) {
      valid = new WeakSet();
      this.#valid.set(definition, valid);
    }
    if (valid.has(data)) return true;
    const accepted = check(data);
    if (accepted) valid.add(data);
    return accepted;
  }
}

type Axis = { unit: TimeUnit; number_type?: NumberType };

/** Whether an object is an element: it holds a string `id`. Elements are what is remembered. */
function isElement(value: JsonObject): boolean {
  return typeof value.id === "string";
}

/** The facts a timeline's subtree contributes to the rules of the manifest. */
interface Tree {
  /** Every ID the subtree holds, as `treeIds` gives them. */
  readonly ids: readonly string[];
  /** Every timeline of the subtree, in document order, each before its children. */
  readonly timelines: readonly JsonObject[];
  /** The position of every jump read (not rejected), on the timeline's own axis. */
  readonly jumps: readonly Rational[];
  /** The MeasureMaps the measure views of the subtree name. */
  readonly measureMaps: readonly string[];
  /** The keys of every timeline and region of the subtree. */
  readonly keys: ReadonlySet<string>;
  /** The timelines and regions carrying statements or provenance, in subject order. */
  readonly subjects: readonly JsonObject[];
  /** The provenance entries of the subtree's flow-control elements, in document order. */
  readonly provenance: readonly ElementEntry[];
}

/** Whether a rule's generator yields no problem. */
function clean(problems: Iterator<unknown>): boolean {
  return problems.next().done === true;
}

const NO_PREFIXES: ReadonlySet<string> = new Set();

/**
 * Whether a timeline or region holds a key reserved whatever the prefixes;
 * each key it holds is added to `keys`, for the check against the prefixes.
 */
function anyReserved(element: JsonObject, kind: ElementKind, keys: Set<string>): boolean {
  for (const key of Object.keys(element)) {
    if (reserved(key, kind, NO_PREFIXES)) return true;
    keys.add(key);
  }
  return false;
}

/** A position `by` further along an axis. */
function shifted(position: Rational, by: Rational): Rational {
  return rational(
    position.numerator * by.denominator + by.numerator * position.denominator,
    position.denominator * by.denominator,
  );
}

/** A position as a text equal for equal positions. */
function positionKey(position: Rational): string {
  const sign = position.denominator < 0n ? -1n : 1n;
  return `${position.numerator * sign}/${position.denominator * sign}`;
}

/**
 * What a validator remembers of the manifests it proved: the ID
 * conversions, the schema's elements, the numbers found finite, the plain
 * forms the schema reads and the trees proved.
 */
export class Proof {
  readonly ids = new IdConversions();
  readonly #schema: SchemaMemory;
  readonly #finite = new WeakSet<object>();
  readonly #plain = new WeakMap<object, unknown>();
  readonly #trees = new WeakMap<object, Tree>();
  readonly #proved = new WeakSet<object>();
  readonly #version: string;

  /** A proof of manifests of `version`, the schema version the validator reads. */
  constructor(version: string) {
    this.#version = version;
    this.#schema = new SchemaMemory(schema);
  }

  /**
   * Whether `value`, a manifest in the file form, passes every rule of
   * `validate`: `true` only where `validate` raises nothing; `false` where
   * that is not proved.
   */
  proves(value: unknown): boolean {
    if (typeof value === "object" && value !== null && this.#proved.has(value)) return true;
    let proved: boolean;
    try {
      proved = this.#proves(value);
    } catch {
      proved = false;
    }
    if (proved && typeof value === "object" && value !== null) this.#proved.add(value);
    return proved;
  }

  #proves(value: unknown): boolean {
    if (!isJsonObject(value) || value.timetoshare !== this.#version) return false;
    if (!this.#schema.accepts(this.#plainOf(value))) return false;
    const manifest = this.ids.withBareIds(value);
    for (const [key, member] of Object.entries(manifest)) {
      if (key !== "timelines" && !this.#isFinite(member)) return false;
    }
    const roots = entries(manifest, "timelines");
    const trees: Tree[] = [];
    for (const root of roots) {
      const tree = isJsonObject(root) ? this.#tree(root) : null;
      if (tree === null) return false;
      if (!clean(offsetRepresentation(root, [], numberTypeOf(root as Axis)))) return false;
      trees.push(tree);
    }
    const ids = this.#uniqueIds(manifest, trees);
    return (
      ids !== null &&
      this.#provesTimelineFacts(manifest, trees) &&
      this.#provesElements(manifest, roots, trees) &&
      this.#provesStatements(manifest, trees, ids)
    );
  }

  /** The value with every `JsonFloat` and `bigint` a plain number (`plain`), each element's once. */
  #plainOf(value: unknown): unknown {
    if (value instanceof JsonFloat) return value.value;
    if (typeof value === "bigint") return Number(value);
    if (Array.isArray(value)) return value.map((item) => this.#plainOf(item));
    if (!isJsonObject(value)) return value;
    const element = isElement(value);
    if (element) {
      const known = this.#plain.get(value);
      if (known !== undefined) return known;
    }
    const converted = objectFrom(keysOf(value).map((key) => [key, this.#plainOf(value[key])]));
    if (element) this.#plain.set(value, converted);
    return converted;
  }

  /** Whether every number of `value` is finite, as the finite rule reads it; each element's once. */
  #isFinite(value: unknown): boolean {
    if (typeof value === "number") return Number.isFinite(value);
    if (Array.isArray(value)) return value.every((item) => this.#isFinite(item));
    if (!isJsonObject(value)) return true;
    if (this.#finite.has(value)) return true;
    for (const member of Object.values(value)) if (!this.#isFinite(member)) return false;
    if (isElement(value)) this.#finite.add(value);
    return true;
  }

  /**
   * The facts of a timeline's subtree where every rule of one timeline holds
   * of each of its timelines, else `null`.
   */
  #tree(timeline: JsonObject): Tree | null {
    const known = this.#trees.get(timeline);
    if (known !== undefined) return known;
    for (const [key, member] of Object.entries(timeline)) {
      if (key !== "children" && !this.#isFinite(member)) return null;
    }
    const own = numberTypeOf(timeline as Axis);
    const children = entries(timeline, "children");
    if (
      !clean(ownEarlierForm(timeline, [])) ||
      !clean(ownRepresentation(timeline, [])) ||
      !children.every((child) => clean(offsetRepresentation(child, [], own))) ||
      !clean(timelineFlowProblems(timeline, [])) ||
      !clean(ownMapProblems(timeline, [])) ||
      !clean(ownContainmentProblems(timeline, [])) ||
      !clean(segmentLineProblems(timeline, []))
    ) {
      return null;
    }
    const keys = new Set<string>();
    if (anyReserved(timeline, "timeline", keys)) return null;
    const subjects: JsonObject[] = carries(timeline) ? [timeline] : [];
    for (const region of entries(timeline, "regions")) {
      if (!isJsonObject(region) || anyReserved(region, "region", keys)) return null;
      if (carries(region)) subjects.push(region);
    }
    const ids = [...ownTreeIds(timeline)];
    const timelines = [timeline];
    const jumps: Rational[] = [];
    const provenance: ElementEntry[] = [];
    for (const entry of entries(timeline, "flow_control")) {
      if (entry.role === "jump" && !rejected(entry)) jumps.push(exact(entry.coordinate));
      provenance.push(...heldEntries(entry, []));
    }
    const measureMaps: string[] = [];
    for (const [map] of timelineMaps(timeline, [])) {
      if (MEASURE_VIEWS.has(text(map, "type"))) measureMaps.push(map.measure_map as string);
    }
    for (const child of children) {
      const tree = isJsonObject(child) ? this.#tree(child) : null;
      if (tree === null) return null;
      ids.push(...tree.ids);
      timelines.push(...tree.timelines);
      const offset = exact(child.offset);
      for (const jump of tree.jumps) jumps.push(shifted(jump, offset));
      measureMaps.push(...tree.measureMaps);
      for (const key of tree.keys) keys.add(key);
      subjects.push(...tree.subjects);
      provenance.push(...tree.provenance);
    }
    const tree: Tree = { ids, timelines, jumps, measureMaps, keys, subjects, provenance };
    this.#trees.set(timeline, tree);
    return tree;
  }

  /** Every ID of the manifest where none repeats (the identity rules' IDs), else `null`. */
  #uniqueIds(manifest: JsonObject, trees: readonly Tree[]): Set<string> | null {
    const ids = new Set<string>();
    for (const tree of trees) {
      for (const id of tree.ids) {
        if (ids.has(id)) return null;
        ids.add(id);
      }
    }
    for (const [id] of elementIdsBeyondTimelines(manifest)) {
      if (ids.has(id)) return null;
      ids.add(id);
    }
    return ids;
  }

  /** The rules of a root's tree read from its facts: one jump per position, MeasureMaps named. */
  #provesTimelineFacts(manifest: JsonObject, trees: readonly Tree[]): boolean {
    const measureMaps = new Set(entries(manifest, "measure_maps").map((map) => text(map, "id")));
    for (const tree of trees) {
      if (!tree.measureMaps.every((name) => measureMaps.has(name))) return false;
      const positions = new Set(tree.jumps.map(positionKey));
      if (positions.size !== tree.jumps.length) return false;
    }
    return true;
  }

  /**
   * The rules reading the elements beyond the timelines: their own-axis
   * values, the group members, graphical orders and stacks, the named timestamps,
   * the elisions, the MatchStamps, the resources, the FlowMaps, the virtual
   * timelines and the property `flow`.
   */
  #provesElements(
    manifest: JsonObject,
    roots: readonly JsonObject[],
    trees: readonly Tree[],
  ): boolean {
    const graphical = isJsonObject(manifest.graphical) ? manifest.graphical : {};
    const order = isJsonObject(graphical.order) ? graphical.order : {};
    const flowMaps = entries(manifest, "flow_maps");
    const virtual = entries(manifest, "virtual_timelines");
    // `timelinesById` and `axesById`, read from the trees: no ID repeats, as proved.
    const timelines = new Map<string, JsonObject>();
    for (const tree of trees) {
      for (const timeline of tree.timelines) timelines.set(text(timeline, "id"), timeline);
    }
    const axes = virtual.length === 0 ? timelines : new Map(timelines);
    for (const entry of virtual) axes.set(text(entry, "id"), entry);
    const stacked = Array.isArray(graphical.stacks) && graphical.stacks.length > 0;
    if (entries(manifest, "groups").length > 0 || Object.keys(order).length > 0 || stacked) {
      if (!clean(membershipProblems(manifest, parentsOf(roots)))) return false;
    }
    return (
      clean(representationBeyondTimelines(manifest, timelines, axes)) &&
      clean(timestampProblems(manifest, axes)) &&
      clean(elisionProblems(manifest, axes)) &&
      clean(matchstampProblems(manifest)) &&
      clean(resourceProblems(manifest, axes)) &&
      (flowMaps.length === 0 && virtual.length === 0 ? true : clean(flowMapProblems(manifest))) &&
      clean(flowRuleProblems(manifest)) &&
      (entries(manifest, "metric_maps").length === 0 || clean(metricMapsProblems(manifest)))
    );
  }

  /**
   * The statement rules: statements need a `@context`, no key is reserved,
   * the subjects carrying statements and the provenance of the flow-control
   * elements and the FlowMaps hold, the selectors' classes are declared.
   */
  #provesStatements(
    manifest: JsonObject,
    trees: readonly Tree[],
    ids: ReadonlySet<string>,
  ): boolean {
    const subjects = [manifest, ...trees.flatMap((tree) => tree.subjects)];
    if (!Object.hasOwn(manifest, "@context") && subjects.some(carries)) return false;
    const prefixes = contextPrefixes(manifest);
    if (Object.keys(manifest).some((key) => reserved(key, "manifest", prefixes))) return false;
    for (const group of entries(manifest, "groups")) {
      if (!isJsonObject(group)) continue;
      if (Object.keys(group).some((key) => reserved(key, "group", prefixes))) return false;
    }
    for (const tree of trees) for (const key of tree.keys) if (prefixes.has(key)) return false;
    const provenance = (): ElementEntry[] => [
      ...trees.flatMap((tree) => tree.provenance),
      ...entries(manifest, "flow_maps").flatMap((flowMap) => [...heldEntries(flowMap, [])]),
    ];
    const elements = subjects.map((element) => ({ element, path: [] }));
    return (
      clean(describedProblems(manifest["@context"], ids, elements, provenance)) &&
      clean(selectorClassProblems(manifest))
    );
  }
}
