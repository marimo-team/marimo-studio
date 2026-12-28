/**
 * Decode what a value read answered: a `json-v1` value, an `arrow-ipc-v1`
 * table, or media for an output element, within the page's byte budgets.
 *
 * A `mo-value` element reads in `DATA_ACCEPT`: Arrow, then JSON. The element
 * answers a table, such as a pandas or Polars DataFrame or a PyArrow table,
 * as Arrow IPC, and any other value as JSON. Flechette decodes the table and
 * loads with the first one.
 *
 * @module
 */
import type * as Notebook from "@marimo-studio/notebook/Notebook";
import type * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";

import { isTextMediaType } from "@marimo-team/marimo-export";

import type { JsonValue, MarimoTable, MarimoValue } from "../api.ts";
import type { Problem } from "../problems.ts";
import type * as Arrow from "./arrow-table.ts";

export const ARROW = "application/vnd.apache.arrow.stream";
export const JSON_TYPE = "application/json";

/** UTF-8 bytes of one projected JSON value. */
export const JSON_LIMIT = 1_000_000;
/** Values and keys in one projected JSON value. */
export const JSON_VALUE_LIMIT = 100_000;
/** Bytes of one projected Arrow value. */
export const ARROW_LIMIT = 64 * 1024 * 1024;
/** Bytes of one rendered output. */
export const OUTPUT_LIMIT = 5_000_000;

export type Decoded =
  | { readonly codec: "json-v1"; readonly value: JsonValue; readonly text: string }
  | { readonly codec: "arrow-ipc-v1"; readonly value: MarimoTable };

export type Result<A> =
  | { readonly ok: true; readonly value: A }
  | { readonly ok: false; readonly failure: Problem };

type Content = Notebook.Value["content"];
type Media = OutputRenderer.Media;

const decoder = new TextDecoder("utf-8", { fatal: true });
const encoder = new TextEncoder();

let arrow: Promise<typeof Arrow> | undefined;

/** Flechette, loaded once. A load that fails, such as a chunk a redeploy removed, loads again for the next table. */
const loadArrow = (): Promise<typeof Arrow> => {
  if (arrow !== undefined) {
    return arrow;
  }
  const loading = import("./arrow-table.ts");
  arrow = loading;
  void loading.catch(() => {
    if (arrow === loading) {
      arrow = undefined;
    }
  });
  return loading;
};

const tooLarge = (message: string): Result<never> => ({
  ok: false,
  failure: {
    code: "value-too-large",
    message,
    hint: "Select a smaller part of the value, or filter the table in the notebook.",
  },
});

const undecodable = (message: string): Result<never> => ({
  ok: false,
  failure: { code: "value-decode-failed", message },
});

const fromBase64 = (data: string): Uint8Array<ArrayBuffer> =>
  Uint8Array.from(atob(data), (character) => character.charCodeAt(0));

const toBase64 = (bytes: Uint8Array): string => {
  let binary = "";
  for (let index = 0; index < bytes.length; index += 0x80_00) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 0x80_00));
  }
  return btoa(binary);
};

// `Array.isArray` narrows a `ReadonlyArray` to `any[]`.
const isList = (value: JsonValue | undefined): value is ReadonlyArray<JsonValue> =>
  Array.isArray(value);

/** The number of values and keys in `value`, counting up to `limit` and one past it. */
const count = (value: JsonValue, limit: number): number => {
  let total = 0;
  const pending: Array<JsonValue> = [value];
  while (pending.length > 0 && total <= limit) {
    const next = pending.pop();
    total += 1;
    if (isList(next)) {
      pending.push(...next);
    } else if (next instanceof Object) {
      const entries = Object.values(next);
      total += entries.length;
      pending.push(...entries);
    }
  }
  return total;
};

const decodeJson = (text: string): Result<Decoded> => {
  const size = encoder.encode(text).length;
  if (size > JSON_LIMIT) {
    return tooLarge(
      `The value has ${size.toLocaleString("en")} bytes of JSON, above the ${JSON_LIMIT.toLocaleString("en")}-byte limit.`,
    );
  }
  let value: JsonValue;
  try {
    // SAFETY: `JSON.parse` returns a JSON value.
    // oxlint-disable-next-line typescript/no-unsafe-type-assertion
    value = JSON.parse(text) as JsonValue;
  } catch (cause) {
    return undecodable(`The value is not JSON: ${String(cause)}`);
  }
  if (count(value, JSON_VALUE_LIMIT) > JSON_VALUE_LIMIT) {
    return tooLarge(
      `The value holds more than ${JSON_VALUE_LIMIT.toLocaleString("en")} values and keys.`,
    );
  }
  return { ok: true, value: { codec: "json-v1", value, text } };
};

const decodeArrow = async (
  bytes: Uint8Array<ArrayBuffer>,
  fingerprint: string,
): Promise<Result<Decoded>> => {
  if (bytes.byteLength > ARROW_LIMIT) {
    return tooLarge(
      `The table has ${bytes.byteLength.toLocaleString("en")} bytes of Arrow, above the ${ARROW_LIMIT.toLocaleString("en")}-byte limit.`,
    );
  }
  const { attach, tableFromIPC } = await loadArrow();
  try {
    const table = tableFromIPC(bytes);
    return {
      ok: true,
      value: {
        codec: "arrow-ipc-v1",
        value: attach(table, { codec: "arrow-ipc-v1", fingerprint, bytes }),
      },
    };
  } catch (cause) {
    return undecodable(`The table is not Arrow IPC: ${String(cause)}`);
  }
};

/** Decode a value element's read. `fingerprint` names the value read. */
export async function decodeValue(content: Content, fingerprint: string): Promise<Result<Decoded>> {
  const mimetype = content.kind === "media" ? content.media.mimetype : content.mimetype;
  try {
    if (mimetype === JSON_TYPE) {
      return decodeJson(
        content.kind === "media" ? content.media.data : decoder.decode(content.bytes),
      );
    }
    if (mimetype === ARROW) {
      return await decodeArrow(
        content.kind === "media" ? fromBase64(content.media.data) : content.bytes,
        fingerprint,
      );
    }
  } catch (cause) {
    return undecodable(`The value could not be decoded: ${String(cause)}`);
  }
  return undecodable(`marimo answered with ${mimetype}, which mo-value does not read.`);
}

/** The media an output element renders, within the output budget. */
export function toMedia(content: Content): Result<Media> {
  const size =
    content.kind === "media" ? encoder.encode(content.media.data).length : content.bytes.length;
  if (size > OUTPUT_LIMIT) {
    return {
      ok: false,
      failure: {
        code: "output-too-large",
        message: `The output has ${size.toLocaleString("en")} bytes, above the ${OUTPUT_LIMIT.toLocaleString("en")}-byte limit.`,
      },
    };
  }
  const { metadata } = content;
  if (content.kind === "media") {
    return { ok: true, value: { ...content.media, metadata } };
  }
  const { mimetype, bytes } = content;
  try {
    return {
      ok: true,
      value: {
        mimetype,
        data: isTextMediaType(mimetype) ? decoder.decode(bytes) : toBase64(bytes),
        metadata,
      },
    };
  } catch (cause) {
    return undecodable(`The output is not UTF-8 text: ${String(cause)}`);
  }
}

/** A JSON value in a copy of its own, and a table, which is immutable, as it is. */
export const copy = (decoded: Decoded): MarimoValue =>
  decoded.codec === "json-v1" ? structuredClone(decoded.value) : decoded.value;

/** The text a `mo-value` element shows for `value`. */
export function text(decoded: Decoded): string {
  if (decoded.codec === "arrow-ipc-v1") {
    return `${decoded.value.numRows} rows × ${decoded.value.numCols} columns`;
  }
  const { value } = decoded;
  if (value === null) {
    return "";
  }
  if (value instanceof Object) {
    return JSON.stringify(value);
  }
  return String(value);
}
