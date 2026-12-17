/**
 * A problem a provider or Studio found in a view's source, build, or render,
 * and where in the view's source it is.
 *
 * @module
 */

import { Schema } from "effect";

import { Integer } from "./internal/schema.ts";

export const SourceLocation = Schema.Struct({
  path: Schema.String.annotateKey({
    description: "The file, relative to the view's directory.",
  }),
  line: Integer.check(Schema.isGreaterThanOrEqualTo(1)),
  column: Integer.check(Schema.isGreaterThanOrEqualTo(1)),
}).annotate({ identifier: "SourceLocation" });

export const Diagnostic = Schema.Struct({
  code: Schema.String.annotateKey({
    description: "What kind of problem this is, such as `view-project-error`.",
  }),
  severity: Schema.Literals(["warning", "error"]),
  message: Schema.String,
  hint: Schema.String.annotateKey({
    description: "What the author can do about it. Empty when there is no advice.",
  }),
  source: Schema.NullOr(SourceLocation).annotateKey({
    description: "Where in the view's source the problem is, when the provider knows.",
  }),
}).annotate({
  description: "A problem a provider or Studio found in a view's source or build.",
  identifier: "Diagnostic",
});
export type Diagnostic = typeof Diagnostic.Type;
