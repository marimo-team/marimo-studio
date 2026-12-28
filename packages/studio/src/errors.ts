/**
 * Describe a failed workspace request for the author.
 *
 * @module
 */
import * as Client from "@marimo-studio/notebook/Client";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Cause, Option, Schema } from "effect";
import { HttpClientError } from "effect/http";

import type * as Workspace from "./Workspace.ts";

const isProblem = Schema.is(Problems.UnknownProblem);
const isClientError = Schema.is(Client.ClientError);

const UNREACHABLE = "Studio could not reach its server.";
const UNREADABLE = "Studio received an answer it could not read.";

/** How `error` reads to the author. Only a failed connection reads as an unreachable server. */
export function describe(error: Workspace.StreamError): string {
  if (isProblem(error)) {
    return error.detail ?? error.title;
  }
  if (isClientError(error)) {
    return error.message;
  }
  if (HttpClientError.isHttpClientError(error)) {
    const { reason } = error;
    if (reason._tag === "TransportError") {
      return UNREACHABLE;
    }
    return "response" in reason && reason.response !== undefined
      ? `Studio's server answered with HTTP ${reason.response.status}, which this page could not read.`
      : UNREADABLE;
  }
  return UNREADABLE;
}

/** Why a request failed, and whether the server refused it. */
export interface Failure {
  readonly message: string;
  /** A refused request fails again, while any other may succeed once the server answers. */
  readonly refused: boolean;
}

export const failure = (error: Workspace.StreamError): Failure => ({
  message: describe(error),
  refused: Client.isRejection(error),
});

/** How a failed request reads to the author. A defect reads as an unreadable answer. */
export const describeCause = (cause: Cause.Cause<Workspace.StreamError>): string =>
  Option.match(Cause.findErrorOption(cause), { onNone: () => UNREADABLE, onSome: describe });

/** Whether `cause` says the Studio session ended. */
export const isUnauthorized = (cause: Cause.Cause<Workspace.StreamError>): boolean =>
  Option.exists(
    Cause.findErrorOption(cause),
    (error) => isProblem(error) && error.type === "urn:marimo:problem:unauthorized",
  );
