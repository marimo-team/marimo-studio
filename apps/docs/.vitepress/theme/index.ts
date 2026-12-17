import type { Theme } from "vitepress";

import DefaultTheme from "vitepress/theme";

import GlossaryTerm from "./components/GlossaryTerm.vue";
import StudioExample from "./components/StudioExample.vue";
import StudioExampleCard from "./components/StudioExampleCard.vue";
import StudioFigure from "./components/StudioFigure.vue";
import StudioGrantFigure from "./components/StudioGrantFigure.vue";
import StudioPipeline from "./components/StudioPipeline.vue";
import StudioPlacement from "./components/StudioPlacement.vue";
import StudioPreparedStates from "./components/StudioPreparedStates.vue";
import StudioResultMap from "./components/StudioResultMap.vue";
import StudioStreamFigure from "./components/StudioStreamFigure.vue";
import StudioValueReadFigure from "./components/StudioValueReadFigure.vue";
import StudioViewMasonry from "./components/StudioViewMasonry.vue";
import StudioLayout from "./StudioLayout.vue";
// Load the box-drawing face before the latin faces so ordinary text matches
// the latin subsets first.
import "@fontsource/fira-mono/symbols2-400.css";
import "@fontsource/fira-mono/latin-400.css";
import "@fontsource/fira-mono/latin-500.css";
import "@fontsource/rubik/latin-500.css";

import "./custom.css";
import "./figure.css";

export default {
  extends: DefaultTheme,
  Layout: StudioLayout,
  enhanceApp({ app }) {
    app.component("GlossaryTerm", GlossaryTerm);
    app.component("StudioGrantFigure", StudioGrantFigure);
    app.component("StudioPipeline", StudioPipeline);
    app.component("StudioPlacement", StudioPlacement);
    app.component("StudioPreparedStates", StudioPreparedStates);
    app.component("StudioResultMap", StudioResultMap);
    app.component("StudioStreamFigure", StudioStreamFigure);
    app.component("StudioValueReadFigure", StudioValueReadFigure);
    app.component("StudioExample", StudioExample);
    app.component("StudioExampleCard", StudioExampleCard);
    app.component("StudioFigure", StudioFigure);
    app.component("StudioViewMasonry", StudioViewMasonry);
  },
} satisfies Theme;
