/**
 * References to notebook results: `[source:]target`.
 *
 * A target alone, such as `total`, names a result of the view's default
 * notebook: the one the view sits beside, or the only one it uses. A result
 * of another notebook carries the name of its source, as in `lab:total` or
 * `lab:rows["a:b"]`. No cell name, value name, or selector starts with a
 * source name and a colon, so the split is exact:
 *
 * ```ts
 * parse("lab:metrics.total"); // { source: "lab", target: "metrics.total" }
 * parse('rows["a:b"]'); // { source: null, target: 'rows["a:b"]' }
 * ```
 *
 * `bind` resolves a reference against the notebooks of a view. The gateway's
 * `marimo_studio._host.references` follows the same rules, which
 * `protocols/studio/values/conformance/cases/references.json` pins.
 *
 * @module
 */

/** A target and the source that holds it, or null for the default. */
export interface Reference {
  readonly source: string | null;
  readonly target: string;
}

/** Why a reference names no notebook of a view. */
export interface Unbound {
  readonly code: "source-required" | "unknown-source";
  readonly message: string;
  readonly hint: string;
}

const REFERENCE = /^(?:(?<source>[a-z][a-z0-9-]*):)?(?<target>[\s\S]*)$/;

export const parse = (text: string): Reference => {
  const groups = REFERENCE.exec(text)?.groups;
  return { source: groups?.["source"] ?? null, target: groups?.["target"] ?? "" };
};

export const format = ({ source, target }: Reference): string =>
  source === null ? target : `${source}:${target}`;

/**
 * Resolve `text` against a view's `sources`, which hold null for the notebook
 * the view sits beside and the name of every other. A target without a
 * source reads the default: that notebook, or the only source.
 */
export const bind = (
  text: string,
  sources: ReadonlySet<string | null>,
): Reference | { readonly unbound: Unbound } => {
  const reference = parse(text);
  if (sources.has(reference.source)) {
    return reference;
  }
  const [only] = sources;
  const hasDefault = sources.has(null) || sources.size === 1;
  if (reference.source === null && only !== undefined && hasDefault) {
    return { source: only, target: reference.target };
  }
  const named = Array.from(sources)
    .filter((name) => name !== null)
    .sort();
  const choices = [
    ...(hasDefault ? [reference.target] : []),
    ...(sources.size > 1
      ? named.map((source) => format({ source, target: reference.target }))
      : []),
  ].join(" or ");
  return {
    unbound:
      reference.source === null
        ? {
            code: "source-required",
            message: `${text} does not say which notebook it reads.`,
            hint: `Write ${choices}.`,
          }
        : {
            code: "unknown-source",
            message: `${text} names the notebook "${reference.source}", which this view does not declare.`,
            hint: `Declare [sources.${reference.source}] in view.toml, or write ${choices}.`,
          },
  };
};
