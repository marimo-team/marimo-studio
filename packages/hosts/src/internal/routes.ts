/**
 * The routes of Studio's client API, read from `Client.Api`, so the in-page
 * hosts dispatch on the operation each route names.
 *
 * @module
 */
import * as Client from "@marimo-studio/protocol/Client";
import * as Operations from "@marimo-studio/protocol/Operations";
import { Context } from "effect";
import { HttpApi, OpenApi } from "effect/http-api";

export interface Route {
  readonly method: string;
  readonly segments: ReadonlyArray<string>;
  /** The operation that authorizes the route. */
  readonly operation: string;
}

const table: Array<Route> = [];
HttpApi.reflect(Client.Api, {
  onGroup: () => undefined,
  onEndpoint: ({ endpoint }) => {
    // The media route has no operation of its own. A handle exists only for
    // a page allowed to read values, so that operation authorizes it.
    const operation =
      Context.getOrUndefined(endpoint.annotations, OpenApi.Identifier) ?? Operations.ValueRead;
    table.push({
      method: endpoint.method,
      segments: endpoint.path.split("/").filter((segment) => segment !== ""),
      operation,
    });
  },
});

export const routes: ReadonlyArray<Route> = table;

/** The route of a request, with its path parameters by name. */
export const match = (
  method: string,
  path: ReadonlyArray<string>,
): { readonly route: Route; readonly params: ReadonlyMap<string, string> } | undefined => {
  for (const route of routes) {
    if (route.method !== method || route.segments.length !== path.length) {
      continue;
    }
    const params = new Map<string, string>();
    const matched = route.segments.every((segment, index) => {
      const value = path[index] ?? "";
      if (segment.startsWith(":")) {
        params.set(segment.slice(1), value);
        return value !== "";
      }
      return segment === value;
    });
    if (matched) {
      return { route, params };
    }
  }
  return undefined;
};
