/** The colors of the mark, the wordmark, and the social image. @module */

export type Theme = "light" | "dark";

export interface Palette {
  /** marimo's green: the ring, the tracks, and the word "marimo". */
  readonly green: string;
  /** Studio's blue: the knobs and the word "studio". */
  readonly blue: string;
  readonly text: string;
  readonly muted: string;
  readonly background: string;
}

export const colors: Readonly<Record<Theme, Palette>> = {
  light: {
    green: "#1c7361",
    blue: "#0b74d4",
    text: "#24332e",
    muted: "#59645e",
    background: "#ffffff",
  },
  dark: {
    green: "#ccda97",
    blue: "#4ba3f7",
    text: "#e6ece5",
    muted: "#acb8ae",
    background: "#181c1a",
  },
};
