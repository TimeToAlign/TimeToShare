import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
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
    expect(edits.length).toBeGreaterThan(0);
    for (const edit of edits) expectAgreement(validator, edit);
    expect(outcome(() => validator.validate(fixture))).toBe("accepted");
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
