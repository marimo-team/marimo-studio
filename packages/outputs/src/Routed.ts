/**
 * An output renderer that shows each media on the cheapest adapter that
 * renders it completely: plain text, images, and JSON on `static`, and
 * everything else on `marimo`. A page whose outputs are all simple never
 * loads marimo's renderer.
 *
 * @module
 */
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import { Effect, Exit, Scope } from "effect";

export type Adapter = "static" | "marimo";

/** The adapter that shows `media`. */
export const route = ({ mimetype }: OutputRenderer.Media): Adapter =>
  mimetype === "text/plain" || mimetype === "application/json" || mimetype.startsWith("image/")
    ? "static"
    : "marimo";

/** Show each media on the adapter `route` picks for it. */
export const make = (
  adapters: Readonly<Record<Adapter, OutputRenderer.Interface>>,
): OutputRenderer.Interface =>
  OutputRenderer.Service.of({
    mount: (element, media) =>
      Effect.gen(function* () {
        const owner = yield* Effect.scope;
        const open = Effect.fnUntraced(function* (next: OutputRenderer.Media) {
          const adapter = route(next);
          const scope = yield* Scope.fork(owner);
          const mount = yield* adapters[adapter].mount(element, next).pipe(Scope.provide(scope));
          return { adapter, scope, mount };
        });
        let current = yield* open(media);
        return {
          replace: (next) =>
            Effect.gen(function* () {
              if (route(next) === current.adapter) {
                return yield* current.mount.replace(next);
              }
              yield* Scope.close(current.scope, Exit.void);
              current = yield* open(next);
            }),
        };
      }),
  });
