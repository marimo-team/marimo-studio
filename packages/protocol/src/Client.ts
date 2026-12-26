/**
 * The Studio API as a client reads it: Studio's routes, with stream unions
 * that also accept event names a later host adds.
 *
 * A client ignores events it does not recognize and keeps their cursor, so
 * each stream union ends in `UnknownEvent`, which decodes any other event
 * name with `_tag: "UnknownEvent"`. A strict union would fail the stream.
 *
 * @module
 */

import { Notebook as ExperimentalNotebook } from "@marimo-team/host-protocol/experimental";
import * as Host from "@marimo-team/host-protocol/Host";
import * as Notebook from "@marimo-team/host-protocol/Notebook";
import * as Objects from "@marimo-team/host-protocol/Objects";
import { Schema } from "effect";
import { HttpApi } from "effect/http-api";

import { unknownEvent, withUnknownEvents } from "./internal/events.ts";
import * as Studio from "./Studio.ts";

const known = new Set<string>([
  "ready",
  "reset",
  "custom",
  ...Objects.objects.flatMap((object) =>
    object.removable ? [object.kind, `${object.kind}.removed`] : [object.kind],
  ),
]);

/** An event whose name this client does not know. */
export const UnknownEvent = unknownEvent(known);

/** Any event of the catalog stream. */
export const CatalogEvent = Schema.Union([Host.StreamEvent, UnknownEvent]);
export type CatalogEvent = typeof CatalogEvent.Type;

/** Any event of a notebook stream. */
export const NotebookEvent = withUnknownEvents(ExperimentalNotebook.StreamEvent);
export type NotebookEvent = typeof NotebookEvent.Type;

/** The API a client derives its typed client from. */
export const Api = HttpApi.make("StudioClient")
  .add(Host.group(CatalogEvent), Notebook.group(NotebookEvent, ...Studio.endpoints))
  .middleware(Host.RequestValidation)
  .middleware(Host.HostToken);
