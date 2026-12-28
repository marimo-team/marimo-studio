/**
 * The names a page reads values by: selectors, and the names page elements
 * give the values they show.
 *
 * A selector such as `report.rows[0]["total"]` names a variable and an
 * RFC 6901 pointer into it:
 *
 * ```ts
 * compile('report.rows[0]["total"]');
 * // { kind: "compiled", root: "report", pointer: "/rows/0/total" }
 * ```
 *
 * The grammar is marimo-export's `ValueSelector`: an ASCII identifier, then
 * up to 64 steps of `.name` (an ASCII identifier that does not start with
 * `_`), `[index]` (a non-negative safe integer without leading zeros), or
 * `["key"]` (a JSON string), in at most 4,096 UTF-8 bytes.
 *
 * A page element reads its target, a declared value or a selector, under
 * `hostName(target, accept)`: a `mo-value` element reads `summary` in
 * `DATA_ACCEPT`, an `<marimo-output>` element `summary@display` in
 * `DISPLAY_ACCEPT`, and one with an `accept` list such as
 * `chart@image/svg+xml,image/png`. `hostTarget` inverts it. The gateway's
 * `host_name` and `host_target` in `marimo_studio._host.values` follow the
 * same rule, which `protocols/studio/values/conformance/cases/` pins.
 *
 * @module
 */
export const MAX_BYTES = 4096;
export const MAX_STEPS = 64;
/** The most media types one accept list holds. */
export const MAX_ACCEPTED = 32;

/** What a `mo-value` element reads a value in, in order: Arrow for a table, JSON otherwise. */
export const DATA_ACCEPT: ReadonlyArray<string> = [
  "application/vnd.apache.arrow.stream",
  "application/json",
];

/** What an `<marimo-output>` element without `accept` reads: the runtime's own rendering. */
export const DISPLAY_ACCEPT: ReadonlyArray<string> = ["*/*"];

/** The image types an `<marimo-output>` element's `accept` attribute may list. */
export const IMAGE_TYPES: ReadonlyArray<string> = [
  "image/svg+xml",
  "image/png",
  "image/jpeg",
  "image/gif",
];

export type Code =
  | "projection-target-empty"
  | "projection-target-too-large"
  | "projection-target-invalid"
  | "projection-unpaired-surrogate";

const UNPAIRED = "projection-unpaired-surrogate";

export type Compiled =
  | { readonly kind: "compiled"; readonly root: string; readonly pointer: string }
  | { readonly kind: "invalid"; readonly code: Code; readonly message: string };

const IDENTIFIER = /[A-Za-z_][A-Za-z0-9_]*/y;
const INDEX = /0|[1-9][0-9]*/y;
const MEDIA_TYPE = /^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}\/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$/;
const DISPLAY = "display";
const encoder = new TextEncoder();

const invalid = (code: Code, message: string): Compiled => ({ kind: "invalid", code, message });

const token = (key: string) => `/${key.replaceAll("~", "~0").replaceAll("/", "~1")}`;

const match = (pattern: RegExp, source: string, position: number) => {
  pattern.lastIndex = position;
  return pattern.exec(source)?.[0];
};

/** The end of the JSON string that starts at `position`, past its closing quote. */
const stringEnd = (source: string, position: number): number | undefined => {
  for (let index = position + 1; index < source.length; index += 1) {
    if (source[index] === "\\") {
      index += 1;
    } else if (source[index] === '"') {
      return index + 1;
    }
  }
  return undefined;
};

/** Compile the selector `source`, or describe the first rule it breaks. */
export function compile(source: string): Compiled {
  if (source === "") {
    return invalid("projection-target-empty", "A value selector is empty.");
  }
  if (!source.isWellFormed()) {
    return invalid(UNPAIRED, "A value selector must be well-formed Unicode.");
  }
  if (encoder.encode(source).length > MAX_BYTES) {
    return invalid(
      "projection-target-too-large",
      `A value selector has at most ${MAX_BYTES.toLocaleString("en")} UTF-8 bytes.`,
    );
  }
  const root = match(IDENTIFIER, source, 0);
  if (root === undefined) {
    return invalid("projection-target-invalid", "A value selector starts with a variable name.");
  }
  let pointer = "";
  let steps = 0;
  let position = root.length;
  while (position < source.length) {
    if (steps === MAX_STEPS) {
      return invalid(
        "projection-target-invalid",
        `A value selector has at most ${MAX_STEPS} steps.`,
      );
    }
    steps += 1;
    if (source[position] === ".") {
      const name = match(IDENTIFIER, source, position + 1);
      if (name === undefined) {
        return invalid("projection-target-invalid", "Dot selection needs an ASCII identifier.");
      }
      if (name.startsWith("_")) {
        return invalid(
          "projection-target-invalid",
          "Dot selection cannot name a private attribute.",
        );
      }
      pointer += token(name);
      position += name.length + 1;
      continue;
    }
    if (source[position] !== "[") {
      return invalid(
        "projection-target-invalid",
        "A value selector holds a variable name, dot selection, and bracket indexing.",
      );
    }
    position += 1;
    const index = match(INDEX, source, position);
    if (index !== undefined) {
      if (!Number.isSafeInteger(Number(index))) {
        return invalid(
          "projection-target-invalid",
          "Bracket indexes must be JavaScript safe integers.",
        );
      }
      pointer += token(index);
      position += index.length;
    } else if (source[position] === '"') {
      const end = stringEnd(source, position);
      let key: string | undefined;
      try {
        // SAFETY: the slice runs from a quote to the first unescaped quote
        // after it, so it parses to a string or not at all.
        // oxlint-disable-next-line typescript/no-unsafe-type-assertion
        key = end === undefined ? undefined : (JSON.parse(source.slice(position, end)) as string);
      } catch {
        key = undefined;
      }
      if (key === undefined || end === undefined) {
        return invalid("projection-target-invalid", "Bracket keys must be JSON strings.");
      }
      if (!key.isWellFormed()) {
        return invalid(UNPAIRED, "Bracket keys must be well-formed Unicode.");
      }
      pointer += token(key);
      position = end;
    } else {
      return invalid(
        "projection-target-invalid",
        "Brackets need a non-negative integer or a JSON string.",
      );
    }
    if (source[position] !== "]") {
      return invalid("projection-target-invalid", "Bracket selection needs a closing ].");
    }
    position += 1;
  }
  return { kind: "compiled", root, pointer };
}

/** Whether `text` is a lowercase `type/subtype` media type without parameters. */
export const isMediaType = (text: string): boolean => MEDIA_TYPE.test(text);

/**
 * The media types of a read's `accept` parameter, such as
 * `application/json,image/png`, in order: lowercased, without parameters or
 * repeats. Or the reason it lists no media types: an entry that is not one,
 * or more than `MAX_ACCEPTED` of them.
 */
export function parseAccept(
  text: string,
): { readonly types: ReadonlyArray<string> } | { readonly invalid: string } {
  const types: Array<string> = [];
  for (const entry of text.split(",")) {
    const type = (entry.split(";")[0] ?? "").trim().toLowerCase();
    if (type === "" || types.includes(type)) {
      continue;
    }
    if (type !== "*/*" && !isMediaType(type)) {
      return { invalid: `accept lists ${JSON.stringify(type)}, which is not a media type.` };
    }
    types.push(type);
  }
  if (types.length > MAX_ACCEPTED) {
    return { invalid: `accept lists more than ${MAX_ACCEPTED} media types.` };
  }
  return { types };
}

const same = (a: ReadonlyArray<string>, b: ReadonlyArray<string>) =>
  a.length === b.length && a.every((item, index) => item === b[index]);

/** The name a page element that reads `target` in `accept` reads it under. */
export function hostName(target: string, accept: ReadonlyArray<string>): string {
  if (same(accept, DATA_ACCEPT)) {
    return target;
  }
  return `${target}@${same(accept, DISPLAY_ACCEPT) ? DISPLAY : accept.join(",")}`;
}

/** What an element reads: its target and the media types it reads it in. */
export interface HostTarget {
  readonly target: string;
  readonly accept: ReadonlyArray<string>;
}

/**
 * The target and accept list of a name `hostName` gave. A name without an
 * element suffix is a data element's, read in `DATA_ACCEPT`.
 */
export function hostTarget(name: string): HostTarget {
  const data: HostTarget = { target: name, accept: DATA_ACCEPT };
  const at = name.lastIndexOf("@");
  if (at <= 0) {
    return data;
  }
  const target = name.slice(0, at);
  const suffix = name.slice(at + 1);
  if (suffix.includes("]") || suffix.includes('"')) {
    return data;
  }
  if (suffix === DISPLAY) {
    return { target, accept: DISPLAY_ACCEPT };
  }
  const accept = suffix.split(",").map((item) => item.toLowerCase());
  if (
    accept.length > MAX_ACCEPTED ||
    new Set(accept).size !== accept.length ||
    !accept.every((item) => item === "*/*" || isMediaType(item)) ||
    same(accept, DISPLAY_ACCEPT) ||
    same(accept, DATA_ACCEPT)
  ) {
    return data;
  }
  return { target, accept };
}
