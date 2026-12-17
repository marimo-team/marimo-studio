import type { ReactNode } from "react";

import { createContext, useContext, useSyncExternalStore } from "react";

export type StudioTheme = "light" | "dark";

export interface StudioBrand {
  marks: Readonly<Record<StudioTheme, string>>;
}

const StudioThemeContext = createContext<StudioTheme>("light");

const systemTheme = (): StudioTheme =>
  globalThis.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";

const subscribeSystemTheme = (listener: () => void): (() => void) => {
  const media = globalThis.matchMedia("(prefers-color-scheme: dark)");
  media.addEventListener("change", listener);
  return () => media.removeEventListener("change", listener);
};

export const useSystemStudioTheme = (): StudioTheme =>
  useSyncExternalStore<StudioTheme>(subscribeSystemTheme, systemTheme, () => "light");

export const StudioThemeProvider = ({
  children,
  theme,
}: {
  children: ReactNode;
  theme: StudioTheme;
}) => <StudioThemeContext.Provider value={theme}>{children}</StudioThemeContext.Provider>;

export const useStudioTheme = (): StudioTheme => useContext(StudioThemeContext);
