/**
 * Schemas the host protocol package keeps internal, repeated with the same
 * definitions so Studio's schemas print the way stable ones do.
 *
 * @module
 */
import { Schema } from "effect";

// The protocol's integers are not restricted to JavaScript's safe-integer range.
export const Integer = Schema.Number.check(
  Schema.isFinite(),
  Schema.makeFilter(Number.isInteger, {
    expected: "an integer",
    toJsonSchema: () => ({ type: "integer" }),
  }),
);
