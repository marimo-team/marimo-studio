/**
 * The API Studio serves: marimo's host contract with Studio's experimental
 * features, each the shape marimo asks a feature proposal to take.
 *
 * @module
 */

import { makeHostContract } from "@marimo-team/host-protocol/experimental";
import { Context } from "effect";
import { HttpApi, OpenApi } from "effect/http-api";

import * as Lens from "./experimental/Lens.ts";
import * as Values from "./experimental/Values.ts";
import * as Widgets from "./experimental/Widgets.ts";

export const features = [Values.feature, Widgets.feature, Lens.feature] as const;

/** The notebook routes Studio's features add. */
export const endpoints = features.flatMap<(typeof features)[number]["notebookEndpoints"][number]>(
  (feature) => feature.notebookEndpoints,
);

const contract = makeHostContract(features);

export const Api = contract.Api.annotate(HttpApi.AdditionalSchemas, [
  ...Context.getOrElse(contract.Api.annotations, HttpApi.AdditionalSchemas, () => []),
  Widgets.WidgetMessage,
])
  .annotate(OpenApi.Title, "marimo Studio API")
  .annotate(
    OpenApi.Description,
    "The marimo host protocol, as a Studio gateway serves it, with the\nexperimental operations Studio adds. `studio.value.read` reads a\nvalue the client's view declares, by name, as rendered media or as a\nhandle to its bytes.\n`studio.widget.send` drives a runtime's controls and widgets, and\n`studio.widget.read` returns their current state.\n`studio.lens.read` returns the display of the runtime's Lens. Widget\nmessages arrive on the notebook stream as `custom` events of type\n`studio.widget-message`. Each operation is listed in\n`operations` on its own. Clients that use none of them work with\nthe stable protocol unchanged.\n",
  );
