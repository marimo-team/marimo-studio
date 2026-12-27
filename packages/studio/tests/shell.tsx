/**
 * Render the shell over the fake workspace server, as `startStudio` composes
 * it over the gateway.
 *
 * @module
 */
import { RegistryContext } from "@effect/atom-react";
import { render } from "@testing-library/react";
import { Effect, Exit, Layer, Scope } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClient } from "effect/http";
import { AtomRegistry } from "effect/reactivity";

import type { Snapshot } from "./fixtures.ts";

import * as Shell from "../src/Shell.ts";
import { App } from "../src/ui/App.tsx";
import { ShellContext } from "../src/ui/context.ts";
import * as Workspace from "../src/Workspace.ts";
import { snapshot } from "./fixtures.ts";
import * as Server from "./Server.ts";

export interface Mounted {
  readonly server: Server.Interface;
  /** Run a step of the server's script. */
  readonly run: <A>(effect: Effect.Effect<A>) => Promise<A>;
  readonly dispose: () => Promise<void>;
}

/** Render the shell and deliver the workspace snapshot of `records`. */
export async function mount(records: Snapshot = {}): Promise<Mounted> {
  const scope = Scope.makeUnsafe();
  const { server, client } = await Effect.runPromise(Server.make().pipe(Scope.provide(scope)));
  const shell = Shell.make(
    Workspace.layer.pipe(
      Layer.provide(Layer.succeed(HttpClient.HttpClient, client)),
      Layer.provide(SecureRandom.layerWebCrypto),
    ),
  );
  const registry = AtomRegistry.make();
  const view = render(
    <RegistryContext.Provider value={registry}>
      <ShellContext.Provider value={shell}>
        <App brand={{ marks: { dark: "dark.svg", light: "light.svg" } }} />
      </ShellContext.Provider>
    </RegistryContext.Provider>,
  );
  const run = <A,>(effect: Effect.Effect<A>) => Effect.runPromise(effect);
  await run(server.connected);
  await run(server.send(...snapshot(records)));
  return {
    server,
    run,
    dispose: async () => {
      view.unmount();
      registry.dispose();
      await Effect.runPromise(Scope.close(scope, Exit.void));
    },
  };
}
