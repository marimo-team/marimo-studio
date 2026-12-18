import { describe, expect, test, vi } from "vite-plus/test";

import {
  ARROW,
  ARROW_LIMIT,
  decodeValue,
  JSON_LIMIT,
  JSON_TYPE,
  OUTPUT_LIMIT,
  text,
  toMedia,
} from "../src/values/Decode.ts";
import { arrowBytes } from "./arrow-fixture.ts";

const json = (data: string) => ({ kind: "media" as const, media: { mimetype: JSON_TYPE, data } });
const bytes = (mimetype: string, data: Uint8Array<ArrayBuffer>) => ({
  kind: "bytes" as const,
  mimetype,
  bytes: data,
});

describe("json-v1", () => {
  test("decodes the value a read embedded", async () => {
    expect(await decodeValue(json('{"total":42,"rows":[1,2]}'), "f")).toEqual({
      ok: true,
      value: {
        codec: "json-v1",
        value: { total: 42, rows: [1, 2] },
        text: '{"total":42,"rows":[1,2]}',
      },
    });
  });

  test("decodes JSON bytes behind a handle", async () => {
    const result = await decodeValue(bytes(JSON_TYPE, new TextEncoder().encode("[true]")), "f");

    expect(result).toMatchObject({ ok: true, value: { value: [true] } });
  });

  test("a value over the JSON budget is too large", async () => {
    const result = await decodeValue(json(JSON.stringify("x".repeat(JSON_LIMIT))), "f");

    expect(result).toMatchObject({ ok: false, failure: { code: "value-too-large" } });
  });

  test("a value with more than 100,000 values and keys is too large", async () => {
    const result = await decodeValue(json(JSON.stringify(Array(100_000).fill(0))), "f");

    expect(result).toMatchObject({ ok: false, failure: { code: "value-too-large" } });
  });

  test("text that is not JSON fails to decode", async () => {
    expect(await decodeValue(json("{"), "f")).toMatchObject({
      ok: false,
      failure: { code: "value-decode-failed" },
    });
  });

  test("a host shows scalars as text, null as empty, and containers as compact JSON", () => {
    const shown = ([42, "Ada", true, null, [1, 2], { a: 1 }] as const).map((value) =>
      text({ codec: "json-v1", value, text: "" }),
    );

    expect(shown).toEqual(["42", "Ada", "true", "", "[1,2]", '{"a":1}']);
  });
});

describe("arrow-ipc-v1", () => {
  test("decodes a table with its source bytes and fingerprint attached", async () => {
    const source = arrowBytes();
    const result = await decodeValue(bytes(ARROW, source), "frame@1");
    if (!result.ok || result.value.codec !== "arrow-ipc-v1") {
      throw new Error("Expected a table");
    }
    const table = result.value.value;

    expect(table.numRows).toBe(2);
    expect(table.getChild("city")?.toArray()).toEqual(["Budapest", "Paris"]);
    const property = Object.getOwnPropertyDescriptor(
      table,
      Symbol.for("marimo-studio.data-source"),
    );
    expect(property).toMatchObject({ enumerable: false, writable: false });
    expect(property?.value).toEqual({
      codec: "arrow-ipc-v1",
      fingerprint: "frame@1",
      bytes: source,
    });
    expect(text(result.value)).toBe("2 rows × 2 columns");
  });

  test("a table over the Arrow budget is too large", async () => {
    const result = await decodeValue(bytes(ARROW, new Uint8Array(ARROW_LIMIT + 1)), "f");

    expect(result).toMatchObject({ ok: false, failure: { code: "value-too-large" } });
  });

  test("bytes that are not Arrow IPC fail to decode", async () => {
    const result = await decodeValue(bytes(ARROW, new Uint8Array([1, 2, 3])), "f");

    expect(result).toMatchObject({ ok: false, failure: { code: "value-decode-failed" } });
  });
});

describe("output media", () => {
  test("embedded media renders as the host sent it", () => {
    const media = { mimetype: "text/html", data: "<b>42</b>" };

    expect(toMedia({ kind: "media", media })).toEqual({ ok: true, value: media });
  });

  test("image bytes behind a handle render as base64", () => {
    const result = toMedia(bytes("image/png", new Uint8Array([137, 80, 78, 71])));

    expect(result).toEqual({ ok: true, value: { mimetype: "image/png", data: "iVBORw==" } });
  });

  test("SVG bytes behind a handle render as text", () => {
    const svg = "<svg xmlns='http://www.w3.org/2000/svg'/>";
    const result = toMedia(bytes("image/svg+xml", new TextEncoder().encode(svg)));

    expect(result).toEqual({ ok: true, value: { mimetype: "image/svg+xml", data: svg } });
  });

  test("an output over the output budget is too large", () => {
    const result = toMedia(bytes("image/png", new Uint8Array(OUTPUT_LIMIT + 1)));

    expect(result).toMatchObject({ ok: false, failure: { code: "output-too-large" } });
  });
});

describe("the Arrow decoder", () => {
  test("loads again for the next table after a load failed", async () => {
    let failures = 1;
    vi.doMock("../src/values/arrow-table.ts", async (load) => {
      if (failures > 0) {
        failures -= 1;
        throw new Error("The decoder's chunk could not be loaded.");
      }
      return load();
    });
    vi.resetModules();
    const Decode = await import("../src/values/Decode.ts");
    const table = bytes(ARROW, arrowBytes());

    expect(await Decode.decodeValue(table, "f")).toMatchObject({
      ok: false,
      failure: { code: "value-decode-failed" },
    });
    expect(await Decode.decodeValue(table, "f")).toMatchObject({
      ok: true,
      value: { codec: "arrow-ipc-v1" },
    });
    vi.doUnmock("../src/values/arrow-table.ts");
  });
});
