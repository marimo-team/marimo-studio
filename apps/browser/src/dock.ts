import { markUrl } from "@marimo-studio/brand/Mark";
import { startDock } from "@marimo-studio/studio/dock";

const script = document.querySelector<HTMLScriptElement>("script[data-marimo-studio-dock]");
if (script !== null) {
  startDock({ marks: { dark: markUrl("icon", "dark"), light: markUrl("icon", "light") } }, script);
}
