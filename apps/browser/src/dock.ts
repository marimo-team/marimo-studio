import { startDock } from "@marimo-studio/studio/dock";

const script = document.querySelector<HTMLScriptElement>("script[data-marimo-studio-dock]");
if (script !== null) {
  startDock(script);
}
