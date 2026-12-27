import { it } from "@effect/vitest";
import { compile, hostTarget } from "@marimo-studio/protocol/experimental/ValueNames";
import * as Operations from "@marimo-studio/protocol/Operations";
import { Arbitrary, Schema } from "effect";
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vite-plus/test";

import * as Access from "../src/internal/browser/access.ts";

const OPERATIONS = [...Access.STABLE, ...Operations.all];
const operations = Arbitrary.array(Arbitrary.schema(Schema.Literals(OPERATIONS)), {
  maxLength: OPERATIONS.length,
});

it.prop(
  "a record lists exactly the operations the page reaches",
  { offered: operations, granted: operations },
  ({ offered, granted }) => {
    const advertised = [...new Set(offered)];
    const access = Access.access(new Set(advertised), {
      operations: new Set(granted),
      values: new Map(),
      anyValue: true,
    });
    return ["host", "project", "notebook"].every((kind) => {
      const listed = access.narrow(kind, advertised);
      // A project's operations concern the project, so it lists no capability operations.
      const capabilities = kind === "project" ? [] : [...Access.emulated(advertised)];
      const reached = OPERATIONS.filter(
        (operation) =>
          ((Access.STABLE.has(operation) && advertised.includes(operation)) ||
            capabilities.includes(operation)) &&
          access.check(operation) === undefined,
      );
      return (
        listed.length === reached.length && reached.every((operation) => listed.includes(operation))
      );
    });
  },
  { arbitrary: { runs: 300 } },
);

const value = (variable: string, accept: ReadonlyArray<string> = []): Access.Value => ({
  variable,
  pointer: "",
  transform: { language: "python", source: "lambda rows: len(rows)", filename: "<t>", call: null },
  accept,
  fixed_accept: false,
});

const grant = (values: Record<string, Access.Value>, anyValue = false): Access.Grant => ({
  operations: new Set(),
  values: new Map(Object.entries(values)),
  anyValue,
});

describe("a value name resolves as the gateway resolves it", () => {
  test("a declared name reads its declaration", () => {
    const counts = value("orders", ["application/json"]);

    expect(Access.resolve(grant({ "order-counts": counts }), "order-counts")).toBe(counts);
  });

  test("a host's name of a declared value reads it in the host's types", () => {
    const counts = value("orders");

    expect(Access.resolve(grant({ "order-counts": counts }), "order-counts@display")).toEqual({
      ...counts,
      accept: ["*/*"],
    });
  });

  test("a host's name of a value that fixes its types reads the types both allow, in the host's order", () => {
    const chart = {
      ...value("orders", ["image/png", "image/svg+xml", "text/plain"]),
      fixed_accept: true,
    };
    const values = grant({ chart });

    expect(Access.resolve(values, "chart@image/svg+xml,image/jpeg,image/png")?.accept).toEqual([
      "image/svg+xml",
      "image/png",
    ]);
    expect(Access.resolve(values, "chart@display")?.accept).toEqual(chart.accept);
  });

  test("a host's name of a value that shares no type with the host keeps the value's types", () => {
    const counts = { ...value("orders", ["text/csv"]), fixed_accept: true };

    expect(Access.resolve(grant({ "order-counts": counts }), "order-counts@image/png")).toBe(
      counts,
    );
  });

  test("a page that reads any selector reads its variable at its pointer", () => {
    expect(Access.resolve(grant({}, true), 'report.rows[0]["a/b"]@image/png')).toEqual({
      variable: "report",
      pointer: "/rows/0/a~1b",
      transform: null,
      accept: ["image/png"],
      fixed_accept: false,
    });
  });

  const names = Arbitrary.schema(
    Schema.Literals([
      "summary",
      "summary.total",
      "summary@display",
      "order-counts",
      "order-counts@display",
      "order-counts@image/png",
      "orders-rows",
      'rows["a@b"]@display',
      "other@display",
      "not a name",
    ]),
  );
  it.prop(
    "a name reads exactly when the grant declares or allows it",
    {
      declared: Arbitrary.array(names, { maxLength: 4 }),
      anyValue: Schema.Boolean,
      name: names,
    },
    ({ declared, anyValue, name }) => {
      const listed: ReadonlyArray<string> = declared;
      const held = grant(
        Object.fromEntries(declared.map((item) => [item, value("orders")])),
        anyValue,
      );
      const { target } = hostTarget(name);
      const allowed =
        listed.includes(name) ||
        listed.includes(target) ||
        (compile(target).kind === "compiled" && anyValue);
      return (Access.resolve(held, name) !== undefined) === allowed;
    },
    { arbitrary: { runs: 300 } },
  );
});

const INTERSECTIONS: {
  readonly cases: ReadonlyArray<{
    readonly name: string;
    readonly declared: ReadonlyArray<string>;
    readonly fixed: boolean;
    readonly host: ReadonlyArray<string>;
    readonly shared: ReadonlyArray<string>;
  }>;
} = JSON.parse(
  readFileSync(
    new URL(
      "../../../protocols/studio/values/conformance/cases/accept-intersections.json",
      import.meta.url,
    ),
    "utf8",
  ),
);

test.each(INTERSECTIONS.cases)(
  "$name reads in the types the values protocol lists",
  ({ declared, fixed, host, shared }) => {
    const read = { ...value("orders", declared), fixed_accept: fixed };

    expect(Access.sharedTypes(read, host)).toEqual(shared);
  },
);
