/**
 * Turn a failed workspace command into the notice the author sees.
 *
 * A stale precondition is a `412` problem that carries the record as it now
 * is. The notice says what changed and offers to run the command again
 * against that record, which is how the author continues from the current
 * state.
 *
 * @module
 */
import * as Api from "@marimo-studio/protocol/Workspace";
import { Cause, Option, Schema } from "effect";

import type * as State from "../State.ts";
import type * as Workspace from "../Workspace.ts";
import type { Notice } from "./Notice.tsx";

import { describeCause } from "../errors.ts";

const isViewChanged = Schema.is(Api.ViewChangedProblem);
const isWorkspaceChanged = Schema.is(Api.WorkspaceChangedProblem);

/** The notice for a failed view command, offering `retry` against the view as it now is. */
export function viewFailure(
  cause: Cause.Cause<Workspace.CommandError>,
  retry: (view: State.View) => void,
): Notice {
  const error = Option.getOrUndefined(Cause.findErrorOption(cause));
  if (isViewChanged(error)) {
    const current = error.view;
    return current === null
      ? { state: "error", text: "This view no longer exists." }
      : {
          state: "warning",
          text: "This view changed since you opened it.",
          action: { label: "Continue from the current state", run: () => retry(current) },
        };
  }
  return { state: "error", text: describeCause(cause) };
}

/** The notice for a failed view creation, offering `retry` against the workspace as it now is. */
export function workspaceFailure(
  cause: Cause.Cause<Workspace.CommandError>,
  retry: (workspace: State.Workspace) => void,
): Notice {
  const error = Option.getOrUndefined(Cause.findErrorOption(cause));
  if (isWorkspaceChanged(error)) {
    const current = error.workspace;
    return {
      state: "warning",
      text: "The notebook's views changed since you opened this dialog.",
      action: { label: "Continue from the current state", run: () => retry(current) },
    };
  }
  return { state: "error", text: describeCause(cause) };
}
