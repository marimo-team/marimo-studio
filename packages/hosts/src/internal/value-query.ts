import { ReadQuery } from "@marimo-studio/protocol/experimental/Values";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Effect, Schema } from "effect";

const decode = Schema.decodeUnknownEffect(ReadQuery);

export const valueQuery = (params: URLSearchParams) => {
  const query = Object.fromEntries(
    ["accept", "execution_id", "update"].flatMap((key) => {
      const values = params.getAll(key);
      return values.length === 0 ? [] : [[key, values.length === 1 ? values[0] : values]];
    }),
  );
  return decode(query).pipe(
    Effect.mapBoth({
      onFailure: (error) => Problems.InvalidRequestProblem.make({ detail: error.message }),
      onSuccess: ({ accept, executionId, update }) => ({
        accept,
        revision:
          executionId !== undefined && update !== undefined
            ? { execution_id: executionId, update }
            : undefined,
      }),
    }),
  );
};
