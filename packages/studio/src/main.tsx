/**
 * The Studio shell, which the gateway serves at `/` on its Studio origin to
 * the session the Studio link of `marimo-studio open` establishes, or below a
 * path token on the origin of marimo's editor.
 *
 * `startStudio` is the shell's composition root: it follows the workspace
 * API at `api/` beside the shell's document, and renders the screens into
 * the document's `#marimo-studio-root`.
 *
 * @module
 */
import { RegistryProvider } from "@effect/atom-react";
import * as Session from "@marimo-studio/hosts/Session";
import * as Entry from "@marimo-studio/protocol/Entry";
import { Layer } from "effect";
import { SecureRandom } from "effect/crypto";
import { createRoot } from "react-dom/client";

import type { StudioBrand } from "./ui/theme.tsx";

import * as Shell from "./Shell.ts";
import { App } from "./ui/App.tsx";
import { ShellContext } from "./ui/context.ts";
import * as Workspace from "./Workspace.ts";
import { API_PATH } from "./Workspace.ts";
import "./style.css";

export interface StudioOptions {
  /** URLs of the Studio mark for dark and light color schemes. */
  readonly brand: StudioBrand;
}

/** Render the shell into the document's `#marimo-studio-root`. */
export const startStudio = (options: StudioOptions): void => {
  const root = document.querySelector<HTMLElement>("#marimo-studio-root");
  if (root === null) {
    throw new Error("The Studio document has no #marimo-studio-root");
  }
  const shell = Shell.make(
    Workspace.layer.pipe(
      Layer.provide(
        Session.layer({
          baseUrl: new URL(API_PATH, document.baseURI),
          headers: Entry.headersOf(document.documentElement),
        }),
      ),
      Layer.provide(SecureRandom.layerWebCrypto),
    ),
  );
  createRoot(root).render(
    <RegistryProvider>
      <ShellContext.Provider value={shell}>
        <App brand={options.brand} />
      </ShellContext.Provider>
    </RegistryProvider>,
  );
};
