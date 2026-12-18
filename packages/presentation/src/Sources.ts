import type { Claims } from "./cells/Claims.ts";
import type { Connection } from "./Connection.ts";
import type { Problem } from "./problems.ts";
import type { Declared } from "./values/Target.ts";

export interface SourceRuntime {
  readonly name: string | null;
  readonly connection: Connection;
  readonly declared: Declared;
  readonly cellClaims: Claims;
  readonly outputClaims: Claims;
}

export type SourceSelection = { readonly source: SourceRuntime } | { readonly failure: Problem };

/** Select the explicit source, or the page's sole source when the name is absent. */
export type SelectSource = (name: string | null) => SourceSelection;
