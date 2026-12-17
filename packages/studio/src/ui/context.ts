import { createContext, useContext } from "react";

import type { Shell } from "../Shell.ts";

/** The shell's atoms, which `startStudio` builds over the workspace API. */
export const ShellContext = createContext<Shell | null>(null);

export const useShell = (): Shell => {
  const shell = useContext(ShellContext);
  if (shell === null) {
    throw new Error("Render Studio's screens inside ShellContext.");
  }
  return shell;
};
