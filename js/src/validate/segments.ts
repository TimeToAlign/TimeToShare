import type { JsonObject } from "../json/value.js";
import { exact, type Rational, rational } from "../numbers/exact.js";
import { childEnd, offsetOrder } from "./containment.js";
import { entries, lengthOf, type PathSegment, SchemaValidationError } from "./diagnostics.js";

function equal(left: Rational, right: Rational): boolean {
  return left.numerator === right.numerator && left.denominator === right.denominator;
}

/** Yield segment-line violations for one timeline tree. */
export function* timelineSegmentProblems(
  timeline: JsonObject,
  path: readonly PathSegment[],
): Generator<SchemaValidationError> {
  yield* segmentLineProblems(timeline, path);
  for (const [index, child] of entries(timeline, "children").entries()) {
    yield* timelineSegmentProblems(child, [...path, "children", index]);
  }
}

/** Yield the segment-line violations of one timeline, its children's left out. */
export function* segmentLineProblems(
  timeline: JsonObject,
  path: readonly PathSegment[],
): Generator<SchemaValidationError> {
  const children = entries(timeline, "children");
  if (timeline.is_segment_line === true) {
    const order = offsetOrder(children);
    const id = `'${timeline.id}'`;
    let end: Rational | null = rational(0n, 1n);
    for (const [position, index] of order.entries()) {
      const segment = children[index] as JsonObject;
      const at = [...path, "children", index];
      const name = `'${segment.id}'`;
      const offset = exact(segment.offset);
      if (end !== null && !equal(offset, end)) {
        yield new SchemaValidationError(
          "segment_line",
          [...at, "offset"],
          `segment ${name} of segment line ${id} does not ${position === 0 ? "start at 0" : "start where the one before it ends"}`,
        );
      }
      const length = lengthOf(segment);
      end = length === null ? null : childEnd(timeline, segment, length);
    }
    const length = lengthOf(timeline);
    if (end !== null && length !== null && !equal(end, exact(length))) {
      yield new SchemaValidationError(
        "segment_line",
        [...path, "length"],
        `the segments of segment line ${id} do not end at its length`,
      );
    }
  }
}
