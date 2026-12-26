/**
 * What a value or output element's target looks like in the notebook's state.
 *
 * An element's target names a value: one the view's `view.toml` declares, or a
 * selector. The element follows the `variable` record of the variable that value
 * reads: the declared value's variable, or the selector's root. The record is
 * bound while it exists. A rerun removes it before the cell binds the name
 * again, so while a run is queued or running the target is pending, and
 * otherwise missing.
 *
 * @module
 */
import type { Freshness } from "@marimo-studio/notebook/Freshness";
import type * as Notebook from "@marimo-studio/notebook/Notebook";
import type { Code } from "@marimo-studio/protocol/experimental/ValueNames";
import type * as S from "@marimo-team/host-protocol/Schemas";

import { forState } from "@marimo-studio/notebook/Freshness";
import * as State from "@marimo-studio/notebook/State";
import { compile } from "@marimo-studio/protocol/experimental/ValueNames";
import * as Operations from "@marimo-studio/protocol/Operations";
import { Option } from "effect";
import { AsyncResult } from "effect/reactivity";

import type { Problem } from "../problems.ts";

import { describe } from "../problems.ts";

/** One value a variable record held: its item and its revision. */
export interface Key {
  readonly variableId: typeof S.ItemId.Type;
  readonly executionId: string;
  readonly update: number;
}

export type Target =
  /** The notebook has not reached its first `ready`. */
  | { readonly kind: "connecting" }
  /** The element cannot read its target. */
  | { readonly kind: "unavailable"; readonly failure: Problem }
  /**
   * No record binds the name, and nothing runs. `ran` tells whether any cell
   * of the notebook has a result.
   */
  | { readonly kind: "missing"; readonly ran: boolean }
  /** No record binds the name while a run is queued or running. */
  | { readonly kind: "pending" }
  /** The record that binds the name, with the cell and freshness of the execution that bound it. */
  | {
      readonly kind: "bound";
      readonly key: Key;
      readonly cellId: string | null;
      readonly freshness: Freshness | null;
    };

/** The variable each value the view's `view.toml` declares reads, by value name. */
export type Declared = ReadonlyMap<string, string>;

/**
 * The variable `target` reads: the declared value's, or the root of a
 * selector. Or why `target` names neither.
 */
export function rootOf(
  declared: Declared,
  target: string,
):
  | { readonly kind: "root"; readonly root: string }
  | { readonly kind: "invalid"; readonly code: Code; readonly message: string } {
  const variable = declared.get(target);
  if (variable !== undefined) {
    return { kind: "root", root: variable };
  }
  const compiled = compile(target);
  if (compiled.kind === "invalid") {
    return compiled.code === "projection-target-invalid"
      ? {
          ...compiled,
          message: `${target} names no value view.toml declares and is not a selector. ${compiled.message}`,
        }
      : compiled;
  }
  return { kind: "root", root: compiled.root };
}

export const sameKey = (a: Key, b: Key): boolean =>
  a.variableId === b.variableId && a.executionId === b.executionId && a.update === b.update;

/** Whether a run is queued or running. */
export const pending = (state: State.State): boolean =>
  Object.values(state.runs).some((run) => run.state.status !== "completed");

/** The target of an element whose value reads the variable `root`. */
export function observe(
  result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>,
  root: string,
): Target {
  const state = Option.getOrUndefined(AsyncResult.value(result));
  const readable = state?.notebook?.operations.includes(Operations.ValueRead);
  return state !== undefined && readable !== true && !failed(result)
    ? {
        kind: "unavailable",
        failure: {
          code: "value-unavailable",
          message: "Notebook value reads are unavailable for this source.",
        },
      }
    : bind(result, root);
}

const failed = (result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>) =>
  AsyncResult.isFailure(result) && !result.waiting;

/** Where the variable `root` stands, whether or not the page may read its value. */
export function bind(
  result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>,
  root: string,
): Target {
  if (AsyncResult.isFailure(result) && !result.waiting) {
    return { kind: "unavailable", failure: describe(result.cause) };
  }
  const value = AsyncResult.value(result);
  if (value._tag === "None") {
    return { kind: "connecting" };
  }
  const state = value.value;
  const variable = State.variable(state, root);
  if (variable === undefined) {
    return pending(state)
      ? { kind: "pending" }
      : { kind: "missing", ran: Object.keys(state.executions).length > 0 };
  }
  const binder = state.executions[variable.execution_id];
  return {
    kind: "bound",
    key: {
      variableId: variable.id,
      executionId: variable.revision.execution_id,
      update: variable.revision.update,
    },
    cellId: binder?.cell_id ?? null,
    freshness: binder === undefined ? null : forState(state)(binder),
  };
}
