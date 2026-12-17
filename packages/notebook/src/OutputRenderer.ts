/**
 * Show notebook output media in page elements.
 *
 * An adapter mounts one `Media` into an element for the lifetime of a scope.
 * Closing the scope releases everything the mount created and leaves the
 * element empty.
 *
 * @module
 */
import type { MediaMetadata } from "@marimo-studio/protocol/experimental/Values";
import type * as S from "@marimo-team/host-protocol/Schemas";
import type { Effect, Scope } from "effect";

import { Context } from "effect";

/**
 * Media to show. `metadata` gives the size to display an image at, in CSS
 * pixels. Without it, an image shows at its natural size.
 */
export type Media = typeof S.Media.Type & {
  readonly metadata?: typeof MediaMetadata.Type | undefined;
};

/** Media shown in one element. */
export interface Mount {
  /** Show `media` in place of what the mount shows now. */
  readonly replace: (media: Media) => Effect.Effect<void>;
}

export interface Interface {
  /** Show `media` in `element` until the scope closes. */
  readonly mount: (element: HTMLElement, media: Media) => Effect.Effect<Mount, never, Scope.Scope>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/notebook/OutputRenderer/Service",
) {}
