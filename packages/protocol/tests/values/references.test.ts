import { describe, expect, test } from "vite-plus/test";

import cases from "../../../../protocols/studio/values/conformance/cases/references.json" with { type: "json" };
import * as Reference from "../../src/Reference.ts";

describe("references", () => {
  test.each(cases.parse)("$reference splits at its source", ({ reference, source, target }) => {
    const parsed = Reference.parse(reference);

    expect(parsed).toEqual({ source, target });
    expect(Reference.format(parsed)).toBe(reference);
  });

  test.each(cases.bind)("$name", ({ sources, reference, source, target, code, message, hint }) => {
    expect(Reference.bind(reference, new Set(sources))).toEqual(
      code === undefined ? { source, target } : { unbound: { code, message, hint } },
    );
  });
});
