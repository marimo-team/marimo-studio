/**
 * The problem a failed read of marimo-export's read program answers, as the
 * gateway answers it.
 *
 * @module
 */
import * as Values from "@marimo-studio/protocol/experimental/Values";
import * as Problems from "@marimo-team/host-protocol/Problems";

/** The members a failed read names beside its detail, as the read program reports them. */
export interface ReadFailure {
  readonly code: string;
  readonly message: string;
  readonly path?: string | undefined;
  readonly value_type?: string | null | undefined;
  readonly available?: ReadonlyArray<string> | undefined;
  readonly fix?: string | null | undefined;
}

/** Where a failed read's item sits, and what represents it. */
interface Located {
  path?: string;
  value_type?: string;
  accept?: ReadonlyArray<string>;
  available?: ReadonlyArray<string>;
  fix?: string;
}

/**
 * The members a failure that names a path keeps: `path`, `value_type`,
 * `accept`, `available`, and `fix`.
 */
const located = (failure: ReadFailure, accept: ReadonlyArray<string>): Located => {
  const members: Located = {};
  if (failure.path === undefined) {
    return members;
  }
  members.path = failure.path;
  if (failure.value_type !== undefined && failure.value_type !== null) {
    members.value_type = failure.value_type;
  }
  members.accept = accept;
  members.available = failure.available ?? [];
  if (failure.fix !== undefined && failure.fix !== null) {
    members.fix = failure.fix;
  }
  return members;
};

/**
 * The problem the read program's failure code selects, with the program's
 * message as its detail. A code outside the values protocol answers
 * `internal`, as a malformed program answer does.
 */
export const readFailure = (failure: ReadFailure, accept: ReadonlyArray<string>) => {
  const detail = failure.message;
  switch (failure.code) {
    case "invalid-request":
      return Problems.InvalidRequestProblem.make({ detail });
    case "not-found":
      return Problems.NotFoundProblem.make({ detail });
    case "not-acceptable":
      return Values.NotAcceptableProblem.make({
        detail,
        available: failure.available ?? [],
        ...located(failure, accept),
      });
    case "too-large":
      return Values.TooLargeProblem.make({ detail, ...located(failure, accept) });
    case "nondeterministic":
      return Values.NondeterministicProblem.make({ detail });
    case "read-failed":
      return Values.ReadFailedProblem.make({ detail });
    default:
      return Problems.InternalProblem.make({
        detail: "The read program returned an invalid error.",
      });
  }
};
