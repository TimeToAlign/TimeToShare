import type { NumberType, TimeUnit } from "../generated/types.js";
import { JsonFloat, type JsonObject } from "../json/value.js";
import { compareExact, exact, exactNumber, type Rational, rational } from "../numbers/exact.js";
import { compareCodePoints, spell } from "../serialization/text.js";
import {
  entries,
  lengthOf,
  numberTypeOf,
  type PathSegment,
  SchemaValidationError,
  text,
} from "./diagnostics.js";
import { rewritten } from "./representation.js";

/** The indices of children in offset order, ties by id in code-point order. */
export function offsetOrder(children: readonly JsonObject[]): number[] {
  return [...children.keys()].sort(
    (a, b) =>
      compareExact(children[a]?.offset, children[b]?.offset) ||
      compareCodePoints(
        text(children[a] as JsonObject, "id"),
        text(children[b] as JsonObject, "id"),
      ),
  );
}

/** The exact sum of two rationals. */
function add(left: Rational, right: Rational): Rational {
  return rational(
    left.numerator * right.denominator + right.numerator * left.denominator,
    left.denominator * right.denominator,
  );
}

/**
 * The double a reader reads from a JSON number, or `null` for none: a
 * Fraction pair and an integer beyond the range of doubles have none.
 */
function double(value: unknown): number | null {
  const number =
    value instanceof JsonFloat ? value.value : typeof value === "bigint" ? Number(value) : value;
  return typeof number === "number" && Number.isFinite(number) ? number : null;
}

type Axis = { unit: TimeUnit; number_type?: NumberType };

/**
 * Where a child of known length ends on its parent's axis.
 *
 * The offset lies on the parent's axis and the length on the child's, which
 * has the parent's number type. On a `float` axis a reader adds the two JSON
 * numbers as doubles, so the end is their double sum, which may differ from
 * the exact sum by a rounding; on an `int` or `fraction` axis the end is the
 * exact sum. The end of a child of another number type, which the format
 * refuses (`child_number_type`), is not specified.
 */
export function childEnd(timeline: JsonObject, child: JsonObject, length: unknown): Rational {
  if (numberTypeOf(timeline as Axis) === "float") {
    const offset = double(child.offset);
    const extent = double(length);
    if (offset !== null && extent !== null && Number.isFinite(offset + extent)) {
      return exactNumber(offset + extent) as Rational;
    }
  }
  return add(exact(child.offset), exact(length));
}

/**
 * Where each child ends on its parent's axis, as an exact rational.
 *
 * A child's end is its `offset` plus its `length`. On a `float` axis (a child
 * has its parent's number type) the two JSON numbers are summed in IEEE
 * double arithmetic, as a reader adds them, so the end may differ from the
 * exact sum by a rounding. In every other case (`int`, `fraction`, a value
 * with no double such as a Fraction pair or an integer beyond the
 * range of doubles, or a double sum that overflows) the sum is exact. A child
 * with no length, or on another unit than its parent, has end `null`, except a
 * child of a segment line without a length, whose end is the offset of the next
 * child in offset order.
 */
export function childEnds(timeline: JsonObject): (Rational | null)[] {
  const children = entries(timeline, "children");
  const ends = children.map((child) => {
    const length = lengthOf(child);
    return length !== null && child.unit === timeline.unit
      ? childEnd(timeline, child, length)
      : null;
  });
  if (timeline.is_segment_line === true) {
    const order = offsetOrder(children);
    for (const [position, index] of order.entries()) {
      const successor = order[position + 1];
      if (successor !== undefined && lengthOf(children[index] as JsonObject) === null) {
        ends[index] = exact(children[successor]?.offset);
      }
    }
  }
  return ends;
}

function exceeds(left: Rational, right: Rational): boolean {
  return left.numerator * right.denominator > right.numerator * left.denominator;
}

/** Yield children that do not sit on their parent's axis (unit and number type) or within its known end. */
export function* timelineContainmentProblems(
  timeline: JsonObject,
  path: readonly PathSegment[],
): Generator<SchemaValidationError> {
  const ends = childEnds(timeline);
  for (const [index, child] of entries(timeline, "children").entries()) {
    const at = [...path, "children", index];
    yield* childProblems(timeline, child, ends[index] ?? null, at);
    yield* timelineContainmentProblems(child, at);
  }
}

/**
 * The containment problems of a timeline's own children, theirs left out:
 * child by child, those `timelineContainmentProblems` yields of it before
 * its subtree's.
 */
export function* ownContainmentProblems(
  timeline: JsonObject,
  path: readonly PathSegment[],
): Generator<SchemaValidationError> {
  const ends = childEnds(timeline);
  for (const [index, child] of entries(timeline, "children").entries()) {
    yield* childProblems(timeline, child, ends[index] ?? null, [...path, "children", index]);
  }
}

/** The problems of one child at `at` of `timeline`, which ends at `end` on its parent's axis. */
function* childProblems(
  timeline: JsonObject,
  child: JsonObject,
  end: Rational | null,
  at: readonly PathSegment[],
): Generator<SchemaValidationError> {
  const length = lengthOf(timeline);
  const offset = exact(child.offset);
  const id = text(child, "id");
  const parent = `its parent '${text(timeline, "id")}'`;
  if (child.unit !== timeline.unit) {
    yield new SchemaValidationError(
      "child_unit",
      [...at, "unit"],
      `child '${id}' has unit '${text(child, "unit")}', ${parent} has '${text(timeline, "unit")}'`,
    );
  }
  const childType = numberTypeOf(child as Axis);
  const parentType = numberTypeOf(timeline as Axis);
  if (childType !== parentType) {
    yield new SchemaValidationError(
      "child_number_type",
      [...at, child.number_type === undefined ? "unit" : "number_type"],
      `child '${id}' has the number type '${childType}', ${parent} has '${parentType}'`,
    );
  }
  if (length !== null && exceeds(offset, exact(length))) {
    yield new SchemaValidationError(
      "child_offset",
      [...at, "offset"],
      `offset ${spell(child.offset)} of '${id}' is beyond the length ${spell(length)} of ${parent}`,
    );
  } else if (length !== null && end !== null && exceeds(end, exact(length))) {
    const pair = [end.numerator, end.denominator];
    const spelled = rewritten(pair, numberTypeOf(timeline as Axis)) ?? spell(pair);
    yield new SchemaValidationError(
      "child_end",
      [...at, "length"],
      `child '${id}' ends at ${spelled}, beyond the length ${spell(length)} of ${parent}`,
    );
  }
}
