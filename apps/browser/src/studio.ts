import { markUrl } from "@marimo-studio/brand/Mark";
import { startStudio } from "@marimo-studio/studio";

startStudio({
  brand: { marks: { dark: markUrl("logo", "dark"), light: markUrl("logo", "light") } },
});
