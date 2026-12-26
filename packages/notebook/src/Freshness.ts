/* Copyright 2026 Marimo. All rights reserved. */

/**
 * Whether a cell's result still reflects the document and the values it
 * read, by the host protocol's freshness rule.
 *
 * A completed cell execution is current when its code fingerprint equals the
 * cell's, every variable it depends on still holds the recorded revision,
 * every name it depends on that was unbound is still unbound, and the
 * executions that bound those variables are current. Otherwise it is
 * outdated, for the first of `replaced`, `updated`, and `edited` that applies.
 * A result whose dependency was bound by an outdated execution is outdated
 * for that execution's reason.
 *
 * @module
 */

import type * as S from "@marimo-team/host-protocol/Schemas";

import type { State } from "./State.ts";

type Execution = typeof S.Execution.Type;

/** Why a result is outdated, in the order the protocol ranks them. */
export type Reason = "replaced" | "updated" | "edited";

export type Freshness =
  | { readonly kind: "current" }
  | { readonly kind: "outdated"; readonly reason: Reason };

const ranked: ReadonlyArray<Reason> = ["replaced", "updated", "edited"];
const current: Freshness = { kind: "current" };

type Lookup = (execution: Execution) => Freshness | null;

const lookups = new WeakMap<State, Lookup>();

/**
 * The freshness of each completed cell execution in `state`, computed once
 * for one state. Pending and scratch executions have none.
 */
export function forState(state: State): Lookup {
  let lookup = lookups.get(state);
  if (lookup === undefined) {
    lookup = compare(state);
    lookups.set(state, lookup);
  }
  return lookup;
}

function compare(state: State): Lookup {
  const cells = new Map(state.document?.cells.map((cell) => [cell.id, cell]));
  const byName = Map.groupBy(Object.values(state.variables), (variable) => variable.name);
  const memo = new Map<string, Reason | null>();

  function reason(execution: Execution, visiting: ReadonlySet<string>): Reason | null {
    const known = memo.get(execution.id);
    if (known !== undefined) {
      return known;
    }
    const found = new Set<Reason>();
    const path = new Set(visiting).add(execution.id);
    if (execution.state.status === "completed") {
      for (const [name, revision] of Object.entries(execution.state.depends_on)) {
        const bound = byName.get(name) ?? [];
        if (revision === null) {
          if (bound.length > 0) {
            found.add("replaced");
          }
          continue;
        }
        const variable = bound.find(
          (candidate) => candidate.revision.execution_id === revision.execution_id,
        );
        if (variable === undefined || variable.revision.update < revision.update) {
          found.add("replaced");
          continue;
        }
        if (variable.revision.update > revision.update) {
          found.add("updated");
        }
        const binder = state.executions[variable.execution_id];
        if (binder !== undefined && binder.cell_id !== null && !path.has(binder.id)) {
          const upstream = reason(binder, path);
          if (upstream !== null) {
            found.add(upstream);
          }
        }
      }
    }
    const cell = execution.cell_id === null ? undefined : cells.get(execution.cell_id);
    if (cell !== undefined && cell.code_fingerprint !== execution.code_fingerprint) {
      found.add("edited");
    }
    const first = ranked.find((candidate) => found.has(candidate)) ?? null;
    memo.set(execution.id, first);
    return first;
  }

  return (execution) => {
    if (execution.cell_id === null || execution.state.status !== "completed") {
      return null;
    }
    const outdated = reason(execution, new Set());
    return outdated === null ? current : { kind: "outdated", reason: outdated };
  };
}
