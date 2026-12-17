import { startDock } from "@marimo-studio/studio/dock";

import darkMark from "../../docs/public/brand/marimo-studio-mark-dark.svg?inline";
import lightMark from "../../docs/public/brand/marimo-studio-mark-light.svg?inline";

const script = document.querySelector<HTMLScriptElement>("script[data-marimo-studio-dock]");
if (script !== null) {
  startDock({ marks: { dark: darkMark, light: lightMark } }, script);
}
