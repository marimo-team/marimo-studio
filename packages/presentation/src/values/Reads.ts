/**
 * Value reads that the elements and page code of one connection share.
 *
 * Holders of the same read receive one answer from one request. The answer
 * stays while any holder keeps its scope open, so an element that connects later
 * shows it without reading again. When the last holder lets go of a read
 * still on its way, the read is interrupted.
 *
 * @module
 */
import type * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import type { Scope } from "effect";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import { DATA_ACCEPT } from "@marimo-studio/protocol/experimental/ValueNames";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Cause, Context, Effect, Layer, Option, RcMap, Schema } from "effect";

import type { Problem } from "../problems.ts";
import type { Decoded } from "./Decode.ts";
import type { Answer } from "./Lifecycle.ts";
import type { Key } from "./Target.ts";

import { describe } from "../problems.ts";
import { decodeValue, toMedia } from "./Decode.ts";
import { sameKey } from "./Target.ts";

type Media = OutputRenderer.Media;

/** A read of value `name` in `accept`, of at most `limit` bytes, for the record `key`. */
export interface Read {
  readonly key: Key;
  readonly name: string;
  readonly accept: ReadonlyArray<string>;
  readonly limit: number;
}

export interface Interface {
  /** Hold the answer to `read`, decoded as a value, until the scope closes. */
  readonly value: (read: Read) => Effect.Effect<Answer<Decoded>, never, Scope.Scope>;
  /** Hold the answer to `read`, as media to render, until the scope closes. */
  readonly output: (read: Read) => Effect.Effect<Answer<Media>, never, Scope.Scope>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/presentation/values/Reads/Service",
) {}

const isProblem = Schema.is(Problems.UnknownProblem);
const isNotebookError = Schema.is(Notebook.NotebookError);

/** The problem a failed read reports, for an element of `kind`. */
export function failureOf(
  cause: Cause.Cause<Notebook.CommandError>,
  kind: "value" | "output",
): Problem {
  const error = Option.getOrUndefined(Cause.findErrorOption(cause));
  if (isNotebookError(error)) {
    if (error.reason === "forbidden") {
      return { code: "value-unavailable", message: error.message };
    }
    if (error.reason === "too-large") {
      return {
        code: kind === "value" ? "value-too-large" : "output-too-large",
        message: error.message,
      };
    }
    if (error.reason === "invalid-response") {
      return { code: "value-size-mismatch", message: error.message };
    }
    if (error.reason === "revision-mismatch") {
      return { code: "value-changed", message: error.message };
    }
  }
  if (isProblem(error)) {
    const detail = error.detail ?? error.title;
    if (error.type === "urn:marimo:problem:forbidden") {
      return {
        code: "projection-target-not-allowed",
        message: detail,
        hint: "Check whether the notebook allows value reads and the view declares this value.",
      };
    }
    if (error.type === "urn:marimo:problem:not-found") {
      return { code: "value-not-found", message: detail };
    }
    if (error.type === "urn:marimo-studio:problem:too-large") {
      return { code: kind === "value" ? "value-too-large" : "output-too-large", message: detail };
    }
    if (error.type === "urn:marimo:problem:conflict") {
      return { code: "value-changed", message: detail };
    }
    // A recording keeps a 406 without its `path`, so every 406 reads alike
    // live and after export.
    const unrepresented =
      error.type === "urn:marimo-studio:problem:not-acceptable" ||
      error.type === "urn:marimo-studio:problem:nondeterministic";
    if (unrepresented) {
      return {
        code: kind === "value" ? "value-unavailable" : "output-media-unavailable",
        message: detail,
      };
    }
  }
  return describe(cause);
}

/** A table's fingerprint: equal for reads of the same value. */
export const fingerprintOf = (key: Key, name: string): string =>
  JSON.stringify([key.variableId, key.executionId, key.update, name, DATA_ACCEPT]);

const keyOf = (value: Notebook.Value): Key => ({
  variableId: value.variableId,
  executionId: value.revision.execution_id,
  update: value.revision.update,
});

/** Decode a value read, naming a table by the value it was read from. */
const valueAnswer = (value: Notebook.Value, read: Read): Effect.Effect<Answer<Decoded>> =>
  Effect.map(
    Effect.promise(() => decodeValue(value.content, fingerprintOf(read.key, read.name))),
    (decoded): Answer<Decoded> =>
      decoded.ok
        ? {
            ok: true,
            fingerprint:
              decoded.value.codec === "json-v1"
                ? decoded.value.text
                : fingerprintOf(read.key, read.name),
            mimetype: null,
            payload: decoded.value,
          }
        : decoded,
  );

/** Turn a read into the media an output element renders. */
const outputAnswer = (value: Notebook.Value): Effect.Effect<Answer<Media>> =>
  Effect.sync((): Answer<Media> => {
    const media = toMedia(value.content);
    if (!media.ok) {
      return media;
    }
    const { mimetype, metadata, data } = media.value;
    return {
      ok: true,
      fingerprint: `${mimetype}\n${metadata?.width ?? ""}x${metadata?.height ?? ""}\n${data}`,
      mimetype,
      payload: media.value,
    };
  });

/** The reads of the connection's `Notebook`. */
export const layer: Layer.Layer<Service, never, Notebook.Service> = Layer.effect(
  Service,
  Effect.gen(function* () {
    const notebook = yield* Notebook.Service;
    // An answer outlives its last holder by no time, so releasing it closes
    // the read's scope and interrupts a request still on its way.
    const shared = <P>(
      kind: "value" | "output",
      answer: (value: Notebook.Value, read: Read) => Effect.Effect<Answer<P>>,
    ) =>
      RcMap.make({
        lookup: (read: Read) =>
          notebook
            .readValue({
              name: read.name,
              accept: read.accept,
              limit: read.limit,
              expected: {
                variableId: read.key.variableId,
                revision: { execution_id: read.key.executionId, update: read.key.update },
              },
            })
            .pipe(
              Effect.flatMap((value) =>
                sameKey(keyOf(value), read.key)
                  ? answer(value, read)
                  : Effect.succeed<Answer<P>>({
                      ok: false,
                      failure: {
                        code: "value-changed",
                        message:
                          "The host answered with a different variable or revision than Studio requested.",
                      },
                    }),
              ),
              Effect.catchCause((cause) =>
                Cause.hasInterruptsOnly(cause)
                  ? Effect.interrupt
                  : Effect.succeed<Answer<P>>({ ok: false, failure: failureOf(cause, kind) }),
              ),
            ),
      });
    const values = yield* shared("value", valueAnswer);
    const outputs = yield* shared("output", outputAnswer);
    return Service.of({
      value: (read) => RcMap.get(values, read),
      output: (read) => RcMap.get(outputs, read),
    });
  }),
);
