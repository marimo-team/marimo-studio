/** The host API's typed client. @module */
import type { Effect } from "effect";

import { Api } from "@marimo-studio/protocol/Client";
import * as Problems from "@marimo-team/host-protocol/Problems";

import * as Client from "../Client.ts";

/** The typed client over the `HttpClient` in context, which supplies the base URL. */
export const hostClient = Client.api(Api, Problems.Problem);

export type HostClient = Effect.Success<typeof hostClient>;
