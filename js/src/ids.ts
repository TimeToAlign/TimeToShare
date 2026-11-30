/**
 * IDs in a manifest file and in memory.
 *
 * A manifest file writes every ID with a leading `#`: an element's own ID
 * (`"id": "#clt_1"`) as well as every reference to one (a group's members,
 * the keys of `graphical.order`, a named timestamp's timeline, an elision's
 * timeline, an alignment anchor's timestamps, a resource's timelines, an address's `id`, a
 * selector's `within`, a declaration's `flow`, the `to` of a jump's destination, the `jump` and `to`
 * of an `after`, a FlowMap's `timeline` and the IDs among its `chunks`, a
 * virtual timeline's `map`, `timeline` and `through`, a measure view's
 * `measure_map`, a metric map's `timeline`, a reading's `varies`, and the key
 * of every address: an oscillator's `from` and `until`, a tempo entry's
 * `at`). The IDs of MatchClaims a MatchStamp lists name rows of a
 * MatchClaim table, not elements, and are no ID position. In memory an ID
 * is bare: `clt_1`. Exactly one `#`
 * is stripped, so the file text `##x` is the bare ID `#x`.
 *
 * One position holds an ID or something else: the values of a group's entry
 * in `graphical.order` are member IDs, and those of the entry keyed by the
 * manifest's own ID the IDs of the bundle's items, while a timeline's entry holds band
 * words, which stay bare; an address's key is an oscillator's ID where its
 * value is an object of counts, while the counts an `until` states alone are
 * keyed by layers and stay as they are. The IRIs of `statements` and `provenance`, an
 * element named `#clt_1` among them, are IRI references, the same text in
 * the file and in memory, and are never converted.
 *
 * `withFileIds` and `withBareIds` convert a whole manifest between the two
 * forms. Both are pure: they return a new value, keep unknown keys and the
 * order of every object's keys (an order key renamed in place keeps its
 * position) and leave every number as `loads` read it. Both are driven by
 * one table of the positions of IDs, `ID_POSITIONS`, by schema definition
 * and member, and one table of where each definition occurs, `CONTAINERS`.
 * Python's `timetoshare.ids` holds the same tables and gives the same values
 * and messages.
 */

import { clone, isJsonObject, type JsonObject, keysOf, objectFrom } from "./json/value.js";

/** The character that marks an ID in a manifest file. */
export const HASH = "#";

/**
 * The event ID of a NOMATCH node in a MatchClaim table: a MatchClaim that is
 * not synchronous states that the events of its other nodes have no
 * counterpart on this node's timeline. It is no event, holds no coordinate,
 * and no element has it as its ID. Python's
 * `timetoshare.tables.NOMATCH_SENTINEL` is the same string.
 */
export const NOMATCH_SENTINEL = "NOMATCH_SENTINEL";

/**
 * The event ID of a CHUNK node of a MatchClaim: the node states a coordinate,
 * its `start` (and `end`), on a timeline that holds no event for it. It is no
 * event and never an element's ID. Python's
 * `timetoshare.tables.CHUNK_SENTINEL` is the same string.
 */
export const CHUNK_SENTINEL = "CHUNK_SENTINEL";

/**
 * How a member holds IDs: `id` the member is one ID; `ids` a list of IDs, an
 * item that is no string (a FlowMap's gap) kept as it is; `stacks` a list of
 * such lists (the stacks of `graphical`); `order` an object keyed by IDs whose value, where the key names a group, is
 * a list of member IDs, where it is the manifest's own ID a list of the IDs of
 * the bundle's items (a timeline's value holds band words); `keyed` an
 * object (an address) whose keys are IDs where their values are objects, any
 * other key a layer's (counts stated alone), and a value that is no object
 * kept as it is (a position on the axis).
 */
export type IdShape = "id" | "ids" | "stacks" | "order" | "keyed";

/** Every member of a schema definition that holds IDs, and how it holds them. */
export const ID_POSITIONS: readonly (readonly [string, string, IdShape])[] = [
  ["Manifest", "id", "id"],
  ["Timeline", "id", "id"],
  ["Group", "id", "id"],
  ["Group", "members", "ids"],
  ["Graphical", "order", "order"],
  ["Graphical", "stacks", "stacks"],
  ["Timestamp", "id", "id"],
  ["Timestamp", "timeline", "id"],
  ["Elision", "id", "id"],
  ["Elision", "timeline", "id"],
  ["MatchStamp", "id", "id"],
  ["AlignmentAnchor", "id", "id"],
  ["AlignmentAnchor", "timestamps", "ids"],
  ["Resource", "id", "id"],
  ["Resource", "timelines", "ids"],
  ["Address", "id", "id"],
  ["MeasureMap", "id", "id"],
  ["Region", "id", "id"],
  ["FlowControlElement", "id", "id"],
  ["JumpDestination", "to", "id"],
  ["DestinationReference", "jump", "id"],
  ["DestinationReference", "to", "id"],
  ["FlowMap", "id", "id"],
  ["FlowMap", "timeline", "id"],
  ["FlowMap", "chunks", "ids"],
  ["VirtualTimeline", "id", "id"],
  ["VirtualTimeline", "map", "id"],
  ["VirtualTimeline", "timeline", "id"],
  ["VirtualTimeline", "through", "id"],
  ["Selector", "within", "id"],
  ["Declaration", "flow", "id"],
  ["MapBase", "id", "id"],
  ["MeasureView", "measure_map", "id"],
  ["MetricMap", "id", "id"],
  ["MetricMap", "timeline", "id"],
  ["MetricReading", "id", "id"],
  ["MetricReading", "varies", "id"],
  ["MetricOscillator", "id", "id"],
  ["MetricOscillator", "from", "keyed"],
  ["MetricOscillator", "until", "keyed"],
  ["TempoMap", "id", "id"],
  ["TempoEntry", "at", "keyed"],
];

/** How a member holds a definition: one object, a list, or an object's values. */
export type Holding = "one" | "list" | "values";

/** Every member through which a definition holds another that holds IDs. */
export const CONTAINERS: readonly (readonly [string, string, Holding, string])[] = [
  ["Manifest", "timelines", "list", "Timeline"],
  ["Manifest", "groups", "list", "Group"],
  ["Manifest", "measure_maps", "list", "MeasureMap"],
  ["Manifest", "resources", "list", "Resource"],
  ["Manifest", "graphical", "one", "Graphical"],
  ["Manifest", "flow_maps", "list", "FlowMap"],
  ["Manifest", "virtual_timelines", "list", "VirtualTimeline"],
  ["Manifest", "metric_maps", "list", "MetricMap"],
  ["Timeline", "children", "list", "Timeline"],
  ["Timeline", "conversion_maps", "list", "ConversionMap"],
  ["Timeline", "regions", "list", "Region"],
  ["Timeline", "flow_control", "list", "FlowControlElement"],
  ["FlowControlElement", "targets", "list", "JumpDestination"],
  ["FlowControlElement", "ends", "one", "BreakCondition"],
  ["JumpDestination", "after", "one", "DestinationReference"],
  ["BreakCondition", "after", "one", "DestinationReference"],
  ["Graphical", "styles", "values", "Declaration"],
  ["Graphical", "rules", "list", "Rule"],
  ["Graphical", "timestamps", "list", "Timestamp"],
  ["Graphical", "elisions", "list", "Elision"],
  ["Graphical", "matchstamps", "list", "MatchStamp"],
  ["MatchStamp", "alignment_anchors", "list", "AlignmentAnchor"],
  ["Rule", "select", "one", "Selector"],
  ["Rule", "set", "one", "Declaration"],
  ["Selector", "addresses", "list", "Address"],
  ["ChainMap", "maps", "list", "ConversionMap"],
  ["PiecewiseMap", "maps", "list", "ConversionMap"],
  ["CombinationMap", "maps", "values", "ConversionMap"],
  ["MetricMap", "readings", "list", "MetricReading"],
  ["MetricMap", "tempo_maps", "list", "TempoMap"],
  ["MetricReading", "oscillators", "list", "MetricOscillator"],
  ["TempoMap", "entries", "list", "TempoEntry"],
];

/** The conversion-map types built on `MeasureView`; every other one on `MapBase`. */
export const MEASURE_VIEWS: readonly string[] = [
  "FloatingMeasureMap",
  "MeasureBeatMap",
  "MeasureNumberMap",
  "MeasureRecordMap",
];

const POSITIONS = new Map<string, Map<string, IdShape>>();
for (const [definition, member, shape] of ID_POSITIONS) {
  const members = POSITIONS.get(definition) ?? new Map<string, IdShape>();
  members.set(member, shape);
  POSITIONS.set(definition, members);
}
const HELD = new Map<string, Map<string, readonly [Holding, string]>>();
for (const [definition, member, holding, child] of CONTAINERS) {
  const members = HELD.get(definition) ?? new Map<string, readonly [Holding, string]>();
  members.set(member, [holding, child]);
  HELD.set(definition, members);
}

type Path = readonly (string | number)[];

/** Thrown for a text that is not an ID in the file form; `path` says where it stands. */
export class FileIdError extends RangeError {
  readonly path: Path;

  constructor(message: string, path: Path = []) {
    super(message);
    this.name = "FileIdError";
    this.path = path;
  }
}

/** The file form of a bare ID: `#` followed by the ID. */
export function toFileId(id: string): string {
  if (typeof id !== "string") throw new TypeError(`an ID is a string, not ${typeof id}`);
  return HASH + id;
}

function bare(text: string, path: Path): string {
  if (typeof text !== "string") throw new TypeError(`an ID is a string, not ${typeof text}`);
  if (!text.startsWith(HASH)) {
    throw new FileIdError(`'${text}' is not written as an ID: it does not start with '#'`, path);
  }
  if (text.length === 1) {
    throw new FileIdError("'#' is not written as an ID: nothing follows the '#'", path);
  }
  return text.slice(1);
}

/**
 * The bare ID that a file's `#id` text writes. Exactly one leading `#` is
 * stripped: `#x` is `x` and `##x` is `#x`.
 *
 * @throws {FileIdError} a `RangeError`, if the text does not start with `#`
 * or nothing follows it.
 */
export function fromFileId(text: string): string {
  return bare(text, []);
}

/** The bare ID of a text in the file form; any other text as it is. */
function leniently(text: string): string {
  return text.startsWith(HASH) && text.length > 1 ? text.slice(1) : text;
}

/**
 * The definitions whose members `value`, held as `definition`, carries: a
 * conversion map is its type's definition and that definition's bases; every
 * other value is its definition alone.
 */
export function definitionsOf(definition: string, value: JsonObject): readonly string[] {
  if (definition !== "ConversionMap") return [definition];
  const kind = value.type;
  if (typeof kind === "string" && MEASURE_VIEWS.includes(kind)) {
    return [kind, "MeasureView", "MapBase"];
  }
  return [typeof kind === "string" ? kind : "", "MapBase"];
}

/**
 * The definition whose conversion reads more than the value itself: a
 * `Graphical` object's `order` gains or loses its `#`s where a key names a
 * group of the manifest holding it or is that manifest's own ID.
 */
const GROUP_READING = "Graphical";

/** Conversions remembered by definition: each value converted, with what it was converted to. */
type Remembered = Map<string, WeakMap<object, unknown>>;

function rememberedAs(remembered: Remembered, definition: string): WeakMap<object, unknown> {
  let known = remembered.get(definition);
  if (known === undefined) {
    known = new WeakMap();
    remembered.set(definition, known);
  }
  return known;
}

/**
 * The conversions of one memory both ways: `toFile` what each value held as
 * a definition was converted to in the file form, `toBare` in the bare form.
 * A conversion is recorded both ways, since converting the result back gives
 * a value equal to the one converted.
 */
interface Memory {
  readonly toFile: Remembered;
  readonly toBare: Remembered;
}

/** One conversion of a whole manifest, to the file form or to the bare form. */
class Converter {
  readonly #toFile: boolean;
  readonly #strict: boolean;
  /** The keys of `graphical.order` whose entry holds IDs: the groups and the manifest's own ID. */
  readonly #idKeys: ReadonlySet<string>;
  readonly #memory: Memory | undefined;

  constructor(manifest: JsonObject, toFile: boolean, strict = true, memory?: Memory) {
    this.#toFile = toFile;
    this.#strict = strict;
    this.#idKeys = new Set([
      ...this.#ids(manifest, "groups"),
      ...this.#ids({ own: [manifest] }, "own"),
    ]);
    this.#memory = strict ? memory : undefined;
  }

  /** The bare IDs of a top-level list, read leniently: a check comes later. */
  #ids(manifest: JsonObject, member: string): ReadonlySet<string> {
    const found = new Set<string>();
    const entries = manifest[member];
    if (!Array.isArray(entries)) return found;
    for (const entry of entries) {
      if (!isJsonObject(entry) || typeof entry.id !== "string") continue;
      const text = entry.id;
      if (this.#toFile) found.add(text);
      else if (text.startsWith(HASH) && text.length > 1) found.add(text.slice(1));
    }
    return found;
  }

  id(text: unknown, path: Path): unknown {
    if (typeof text !== "string") return clone(text);
    if (this.#toFile) return toFileId(text);
    return this.#strict ? bare(text, path) : leniently(text);
  }

  ids(value: unknown, path: Path): unknown {
    if (!Array.isArray(value)) return clone(value);
    return value.map((item, index) => this.id(item, [...path, index]));
  }

  stacks(value: unknown, path: Path): unknown {
    if (!Array.isArray(value)) return clone(value);
    return value.map((item, index) => this.ids(item, [...path, index]));
  }

  order(value: unknown, path: Path): unknown {
    if (!isJsonObject(value)) return clone(value);
    return objectFrom(
      keysOf(value).map((key) => {
        const renamed = this.id(key, [...path, key]) as string;
        const owner = this.#toFile ? key : renamed;
        const entry = this.#idKeys.has(owner)
          ? this.ids(value[key], [...path, key])
          : clone(value[key]);
        return [renamed, entry] as const;
      }),
    );
  }

  keyed(value: unknown, path: Path): unknown {
    if (!isJsonObject(value)) return clone(value);
    return objectFrom(
      keysOf(value).map((key) => {
        const entry = value[key];
        const renamed = isJsonObject(entry) ? (this.id(key, [...path, key]) as string) : key;
        return [renamed, clone(entry)] as const;
      }),
    );
  }

  held(value: unknown, definition: string, path: Path): unknown {
    if (!isJsonObject(value)) return clone(value);
    const memory = this.#memory;
    if (memory === undefined || definition === GROUP_READING) {
      return this.#converted(value, definition, path);
    }
    const [forward, backward] = this.#toFile
      ? [memory.toFile, memory.toBare]
      : [memory.toBare, memory.toFile];
    const known = rememberedAs(forward, definition);
    const found = known.get(value);
    if (found !== undefined) return found;
    const converted = this.#converted(value, definition, path);
    known.set(value, converted);
    if (isJsonObject(converted)) rememberedAs(backward, definition).set(converted, value);
    return converted;
  }

  #converted(value: JsonObject, definition: string, path: Path): unknown {
    const shapes = new Map<string, IdShape>();
    const holds = new Map<string, readonly [Holding, string]>();
    for (const name of definitionsOf(definition, value)) {
      for (const [member, shape] of POSITIONS.get(name) ?? []) shapes.set(member, shape);
      for (const [member, held] of HELD.get(name) ?? []) holds.set(member, held);
    }
    return objectFrom(
      keysOf(value).map((key) => {
        const member = value[key];
        const at = [...path, key];
        const shape = shapes.get(key);
        if (shape !== undefined) return [key, this[shape](member, at)] as const;
        const held = holds.get(key);
        if (held !== undefined) return [key, this.holding(member, held[0], held[1], at)] as const;
        return [key, clone(member)] as const;
      }),
    );
  }

  holding(value: unknown, holding: Holding, child: string, path: Path): unknown {
    if (holding === "one") return this.held(value, child, path);
    if (holding === "list" && Array.isArray(value)) {
      return value.map((item, index) => this.held(item, child, [...path, index]));
    }
    if (holding === "values" && isJsonObject(value)) {
      return objectFrom(
        keysOf(value).map((key) => [key, this.held(value[key], child, [...path, key])] as const),
      );
    }
    return clone(value);
  }
}

/**
 * The manifest with every ID in the file form, `#` + the bare ID; a value of
 * `graphical.order` gains the `#` where its key names a group or is the
 * manifest's own ID.
 */
export function withFileIds<T>(manifest: T): T {
  if (!isJsonObject(manifest)) return clone(manifest);
  return new Converter(manifest, true).held(manifest, "Manifest", []) as T;
}

/**
 * The manifest with every ID bare, read from its file form `#id`. A
 * timeline's entry in `graphical.order` holds band words, which stay as they
 * are.
 *
 * @throws {FileIdError} a `RangeError` with the `path` of the first text
 * that is not an ID in the file form.
 */
export function withBareIds<T>(manifest: T): T {
  if (!isJsonObject(manifest)) return clone(manifest);
  return new Converter(manifest, false).held(manifest, "Manifest", []) as T;
}

/**
 * `withFileIds` and `withBareIds` that remember what they converted: a
 * value converted before, or one either direction gave, is given back as it
 * was converted then, without being read again; a manifest's `graphical`
 * object, whose `order` reads the manifest's groups, is converted each time.
 * A value given to either, and every value either gives, must never be
 * changed afterwards. For a host converting the manifests it edits, each
 * sharing most of its parts with the one before it.
 */
export class IdConversions {
  readonly #memory: Memory = { toFile: new Map(), toBare: new Map() };

  /** The manifest with every ID in the file form, as `withFileIds` gives it. */
  withFileIds<T>(manifest: T): T {
    if (!isJsonObject(manifest)) return clone(manifest);
    return new Converter(manifest, true, true, this.#memory).held(manifest, "Manifest", []) as T;
  }

  /**
   * The manifest with every ID bare, as `withBareIds` gives it.
   *
   * @throws {FileIdError} as `withBareIds` does.
   */
  withBareIds<T>(manifest: T): T {
    if (!isJsonObject(manifest)) return clone(manifest);
    return new Converter(manifest, false, true, this.#memory).held(manifest, "Manifest", []) as T;
  }
}

/**
 * `withBareIds` that keeps every text not in the file form as it is: for a
 * check of one part of a manifest, which must not refuse an ID outside that
 * part.
 */
export function lenientlyBareIds<T>(manifest: T): T {
  if (!isJsonObject(manifest)) return clone(manifest);
  return new Converter(manifest, false, false).held(manifest, "Manifest", []) as T;
}
