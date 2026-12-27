import { startStudio } from "@marimo-studio/studio";

import darkMark from "../../docs/public/brand/marimo-studio-mark-dark.svg?url";
import lightMark from "../../docs/public/brand/marimo-studio-mark-light.svg?url";

startStudio({ brand: { marks: { dark: darkMark, light: lightMark } } });
