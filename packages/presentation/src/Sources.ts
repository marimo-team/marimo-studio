/**
 * The notebooks a page reads, and which of them a reference names.
 *
 * @module
 */
import * as Reference from "@marimo-studio/protocol/Reference";

import type { Claims } from "./cells/Claims.ts";
import type { Connection } from "./Connection.ts";
import type { Problem } from "./problems.ts";
import type { Declared } from "./values/Target.ts";

/** One notebook of the page. `name` is null for the one the view sits beside. */
export interface Source {
  readonly name: string | null;
  readonly connection: Connection;
  readonly declared: Declared;
  readonly cellClaims: Claims;
  readonly outputClaims: Claims;
}

export type Sources = ReadonlyMap<string | null, Source>;

/** A reference's notebook, and its target as that notebook names it. */
export type Resolved =
  | { readonly source: Source; readonly target: string }
  | { readonly failure: Problem };

/** Find the notebook a reference names, such as `total` or `lab:total`. */
export type Resolve = (reference: string) => Resolved;

export const resolver =
  (sources: Sources): Resolve =>
  (reference) => {
    // The build trims a host's reference when it inspects the page.
    const bound = Reference.bind(reference.trim(), new Set(sources.keys()));
    if ("unbound" in bound) {
      return { failure: bound.unbound };
    }
    const source = sources.get(bound.source);
    return source === undefined
      ? { failure: { code: "invalid-source", message: "The page declares no notebook." } }
      : { source, target: bound.target };
  };

/** The source of the page's own notebook: the one the view sits beside, or its only one. */
export const ownSource = (sources: Sources): Source | undefined => {
  const [only] = sources.values();
  return sources.get(null) ?? (sources.size === 1 ? only : undefined);
};
