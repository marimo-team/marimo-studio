/**
 * The host protocol's OpenAPI transform, and the same shape for Studio's own
 * problems.
 *
 * The host protocol's `forGenerators` requires `status` and `title` on each
 * problem whose `type` starts with `urn:marimo:problem:`, as a host sends
 * both. Studio's problems use `urn:marimo-studio:problem:` and get the same
 * treatment here.
 *
 * @module
 */

import * as Host from "@marimo-team/host-protocol/Host";
import { Context, Option, Schema } from "effect";
import { OpenApi } from "effect/http-api";

type Transform = OpenApi.Transform["Service"];

/** The transform the host protocol gives its own OpenAPI document. */
export const hostTransform: Transform = Context.getOrElse(
  Host.Api.annotations,
  OpenApi.Transform,
  () => {
    throw new Error("The host protocol API has no OpenAPI transform");
  },
);

const one = <S extends Schema.Top>(schema: S) => Schema.Struct({ enum: Schema.Tuple([schema]) });
// The rest of a schema object passes through unchanged.
const rest = [Schema.Record(Schema.String, Schema.Json)] as const;

const StudioProblem = Schema.StructWithRest(
  Schema.Struct({
    properties: Schema.StructWithRest(
      Schema.Struct({
        type: one(Schema.String.check(Schema.isStartingWith("urn:marimo-studio:problem:"))),
        status: one(Schema.Number),
        title: one(Schema.String),
      }),
      rest,
    ),
    required: Schema.Array(Schema.String),
  }),
  rest,
);

const studioProblem = Schema.decodeUnknownOption(StudioProblem);

const componentsOf = Schema.decodeUnknownSync(
  Schema.StructWithRest(
    Schema.Struct({ schemas: Schema.optionalKey(Schema.Record(Schema.String, Schema.Json)) }),
    rest,
  ),
);

/** Apply `transform`, then require `status` and `title` on Studio's problems. */
export const withStudioProblems =
  (transform: Transform): Transform =>
  (spec) => {
    const transformed = transform(spec);
    const components = componentsOf(transformed.components ?? {});
    const schemas = Object.fromEntries(
      Object.entries(components.schemas ?? {}).map(([name, schema]) => [
        name,
        Option.match(studioProblem(schema), {
          onNone: () => schema,
          onSome: (problem) => ({
            ...problem,
            required: [...problem.required, "status", "title"],
            properties: {
              ...problem.properties,
              status: {
                type: "integer",
                enum: problem.properties.status.enum,
                default: problem.properties.status.enum[0],
              },
              title: { type: "string", default: problem.properties.title.enum[0] },
            },
          }),
        }),
      ]),
    );
    return { ...transformed, components: { ...components, schemas } };
  };
