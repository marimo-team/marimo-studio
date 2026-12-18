import { readFileSync } from "node:fs";
import { describe, expect, test } from "vite-plus/test";

import {
  compile,
  DATA_ACCEPT,
  DISPLAY_ACCEPT,
  hostName,
  IMAGE_TYPES,
  hostTarget,
} from "../../src/experimental/ValueNames.ts";

const cases = new URL("../../../../protocols/studio/values/conformance/cases/", import.meta.url);

// The gateway's tests read the same files. Vite's JSON loader rejects the
// lone surrogates some selector cases hold, so the files are parsed here.
const load = <A>(name: string): A =>
  // SAFETY: the gateway's tests decode the same files into these shapes.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  JSON.parse(readFileSync(new URL(name, cases), "utf8")) as A;

type Selector =
  | { readonly selector: string; readonly root: string; readonly pointer: string }
  | { readonly selector: string; readonly error: string };

const selectors = load<{ readonly cases: ReadonlyArray<Selector> }>("selectors.json").cases;

interface HostCase {
  readonly target: string;
  readonly accept: ReadonlyArray<string>;
  readonly name: string;
}

const hosts: {
  readonly hosts: ReadonlyArray<{
    readonly host: string;
    readonly accept: ReadonlyArray<string>;
    readonly image_types?: ReadonlyArray<string>;
  }>;
  readonly cases: ReadonlyArray<HostCase>;
} = load("host-names.json");

describe("selectors", () => {
  test.each(selectors.map((item) => [JSON.stringify(item.selector).slice(0, 60), item] as const))(
    "compiles %s as the gateway does",
    (_name, item) => {
      const expected =
        "error" in item
          ? { kind: "invalid", code: item.error }
          : { kind: "compiled", root: item.root, pointer: item.pointer };
      expect(compile(item.selector)).toMatchObject(expected);
    },
  );
});

describe("host names", () => {
  test.each(hosts.cases.map((item) => [item.name, item] as const))(
    "a host reads its target under %s",
    (_name, item) => {
      expect(hostName(item.target, item.accept)).toBe(item.name);
      expect(hostTarget(item.name)).toEqual({ target: item.target, accept: item.accept });
    },
  );

  test("each page host reads in the gateway's accept list and image types", () => {
    expect(hosts.hosts).toEqual([
      { host: "mo-value", accept: DATA_ACCEPT },
      { host: "marimo-output", accept: DISPLAY_ACCEPT, image_types: IMAGE_TYPES },
    ]);
  });

  test.each([
    "order-counts",
    "rows@",
    "@display",
    'rows["a@b"]',
    "summary@*/*",
    "summary@application/vnd.apache.arrow.stream,application/json",
    "summary@image/png,image/png",
    "summary@not a type",
  ])("%s reads a data host's value under its own name", (name) => {
    expect(hostTarget(name)).toEqual({ target: name, accept: DATA_ACCEPT });
  });
});
