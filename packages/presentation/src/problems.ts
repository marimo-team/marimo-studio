/**
 * Describe a notebook failure for a page: a stable `code`, a message, and a
 * hint when the person can act on it.
 *
 * @module
 */
import * as Client from "@marimo-studio/notebook/Client";
import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Cause, Option, Schema } from "effect";

import type { StudioError } from "./api.ts";

export interface Problem {
  readonly code: string;
  readonly message: string;
  readonly hint?: string | undefined;
}

/** Make the error the page API reports `problem` with. */
export type Fail = (problem: Problem) => StudioError;

/** A problem the page finds itself, such as a name no cell binds. */
export class PageError extends Schema.TaggedError<PageError>()("PageError", {
  code: Schema.String,
  message: Schema.String,
  hint: Schema.optional(Schema.String),
}) {}

/** A failure a page describes: the notebook's, or one the page finds itself. */
export type Failure =
  | Notebook.StreamError
  | Notebook.CommandError
  | Widgets.RequestError
  | PageError;

/** What gives a page the controls of a notebook whose host offers none. */
export const CONTROLS_HINT =
  "Let `marimo-studio open` start marimo, or open Studio in marimo's editor.";

const PROBLEM_TYPE = /^urn:(?:marimo|marimo-studio):problem:/;

const hints = new Map([
  ["unauthorized", "Open a view link that `marimo-studio open` printed again."],
  ["forbidden", "Check the notebook’s operations and the source’s grant in `view.toml`."],
  [
    "host-unauthorized",
    "Update the host’s token in the site’s configuration, then open the site again.",
  ],
]);

const isPageError = Schema.is(PageError);
const isLocal = Schema.is(Schema.Union([Notebook.NotebookError, Client.ClientError]));
const isRefusal = Schema.is(Widgets.WidgetsError);
const isProblem = Schema.is(Problems.UnknownProblem);

const unreachable = (cause: unknown): Problem => ({
  code: "connection-failed",
  message: cause instanceof Error ? cause.message : "Studio could not reach the notebook.",
});

const describeError = (error: Failure): Problem => {
  if (isPageError(error)) {
    return { code: error.code, message: error.message, hint: error.hint };
  }
  if (isLocal(error)) {
    return { code: error.reason, message: error.message, hint: hints.get(error.reason) };
  }
  if (isRefusal(error)) {
    return { code: "connection-failed", message: error.message };
  }
  if (isProblem(error) && PROBLEM_TYPE.test(error.type)) {
    const code = error.type.replace(PROBLEM_TYPE, "");
    return { code, message: error.detail ?? error.title, hint: hints.get(code) };
  }
  return unreachable(error);
};

/**
 * The problem `cause` describes: its failure, a host problem, a local
 * refusal, or a transport failure, and for a defect a transport failure.
 */
export const describe = (cause: Cause.Cause<Failure>): Problem =>
  Option.match(Cause.findErrorOption(cause), {
    onNone: () => unreachable(Cause.squash(cause)),
    onSome: describeError,
  });
