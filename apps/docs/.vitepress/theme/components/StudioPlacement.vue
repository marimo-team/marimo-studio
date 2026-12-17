<script setup lang="ts">
import { withBase } from "vitepress";
import { computed, ref, shallowRef } from "vue";

import { markupTokens, pythonTokens } from "./studio-code.ts";

withDefaults(defineProps<{ markup?: boolean }>(), { markup: true });

const typstTokens = (code: string) =>
  code.split(/(#marimo_\w+|"[^"]+")/).map((text) => {
    if (text.startsWith("#")) {
      return { text, kind: "function" };
    }
    if (text.startsWith('"')) {
      return { text, kind: "string" };
    }
    return { text, kind: "plain" };
  });

const cells = [
  {
    name: "pull_direction",
    python: pythonTokens("mo.ui.slider(0, 330, step=30, value=210)"),
    html: markupTokens('<marimo-cell name="pull_direction"></marimo-cell>'),
    typst: typstTokens('With $q$ pointing at #marimo_value("pull_direction.value")°,'),
    region: { x: 167, y: 89, width: 27, height: 16 },
    detail: "The HTML page shows the slider. The PDF prints the selected angle.",
  },
  {
    name: "solution",
    python: pythonTokens("solve(q)"),
    html: markupTokens('Optimal value <strong mo-value="solution.value"></strong>'),
    typst: typstTokens('the optimal value is #marimo_value("solution.value").'),
    region: { x: 161, y: 105, width: 44, height: 16 },
    detail: "Both formats display the optimal value from solution.value.",
  },
  {
    name: "problem_figure",
    python: pythonTokens("draw_problem(region, bowl, solution)"),
    html: markupTokens('<marimo-output value="problem_figure"></marimo-output>'),
    typst: typstTokens('#marimo_output("problem_figure", width: 180pt)'),
    region: { x: 37, y: 129, width: 186, height: 184 },
    detail: "The HTML page and the PDF show the same plot of the solution.",
  },
] as const;
const selected = shallowRef<(typeof cells)[number]>(cells[0]);

const views = [
  {
    format: "html",
    title: "HTML page",
    file: "index.html",
    link: "/examples/quadratic-programs?view=explainer",
    action: "Try the HTML explainer",
  },
  {
    format: "typst",
    title: "Typst report",
    file: "main.typ",
    link: "/examples/quadratic-programs?view=report",
    action: "Read the Typst report",
  },
] as const;

// The 4 × 3 sheet holds 260 × 338 pt Typst pages at 2.5× resolution, one per
// recorded direction for the Tilted bowl. Both previews use the same plot.
const pages = withBase("/figures/placement-paper.webp");
const values = [
  -6.8082, -8.1912, -8.6318, -6.9497, -4.8638, -4.8643, -6.4297, -7.8318, -8.5788, -6.6439, -4.7915,
  -4.8643,
];
const direction = ref(210);
const index = computed(() => direction.value / 30);
const value = computed(() => values[index.value].toFixed(4).replace("-", "−"));
const x = computed(() => -(index.value % 4) * 260);
const y = computed(() => -Math.floor(index.value / 4) * 338);
</script>

<template>
  <figure class="placement">
    <div class="notebook" role="group" aria-label="Python variable">
      <header>quadratic_program.py</header>
      <button
        v-for="cell in cells"
        :key="cell.name"
        type="button"
        class="cell"
        :aria-pressed="selected === cell"
        @click="selected = cell"
      >
        <span class="toolbar" aria-hidden="true">
          <svg viewBox="0 0 24 24"><path d="M6 4q0-1 1-.5l14 8q1 .5 0 1l-14 8Q6 21 6 20Z" /></svg>
          <svg viewBox="0 0 24 24"><rect x="5" y="5" width="14" height="14" rx="2" /></svg>
        </span>
        <span class="gutter" aria-hidden="true">1</span>
        <code
          ><span class="variable">{{ cell.name }}</span> =
          <span v-for="(token, i) in cell.python" :key="i" :class="token.kind">{{
            token.text
          }}</span></code
        >
      </button>
    </div>

    <span class="visually-hidden" aria-live="polite">{{ selected.detail }}</span>
    <div class="views">
      <section v-for="view in views" :key="view.file" class="studio-card">
        <header class="studio-card__header">
          <span>{{ view.title }}</span>
          <span v-if="markup">{{ view.file }}</span>
        </header>
        <div v-if="markup" class="source" role="group" :aria-label="view.file">
          <button
            v-for="cell in cells"
            :key="cell.name"
            type="button"
            :aria-pressed="cell === selected"
            @click="selected = cell"
          >
            <code
              ><span v-for="(token, i) in cell[view.format]" :key="i" :class="token.kind">{{
                token.text
              }}</span></code
            >
          </button>
        </div>

        <div v-if="view.format === 'html'" class="browser">
          <div class="browser-bar" aria-hidden="true">
            <span class="lights"></span>
            <span class="address">localhost/index.html</span>
          </div>
          <div class="page">
            <div class="controls">
              <div class="title">Quadratic programs</div>
              <label :class="{ linked: selected.name === 'pull_direction' }">
                <span>Direction of <i>q</i></span>
                <span>{{ direction }}°</span>
                <input
                  v-model.number="direction"
                  type="range"
                  min="0"
                  max="330"
                  step="30"
                  aria-label="Direction of q in degrees"
                />
              </label>
              <div class="metric">
                Optimal value
                <strong :class="{ linked: selected.name === 'solution' }">{{ value }}</strong>
              </div>
            </div>
            <svg
              class="plot"
              :class="{ linked: selected.name === 'problem_figure' }"
              viewBox="40 132 180 178"
              role="img"
              :aria-label="`Level curves and optimum at ${direction} degrees`"
            >
              <image :href="pages" :x="x" :y="y" width="1040" height="1014" />
            </svg>
          </div>
        </div>

        <div v-else class="pdf">
          <div class="pdf-bar" aria-hidden="true">
            <svg viewBox="0 0 18 22" fill="none" stroke="currentColor" stroke-linejoin="round">
              <path d="M2 1h9l5 5v15H2zM11 1v5h5" />
              <path d="M5 11h8M5 14h8M5 17h5" />
            </svg>
            report.pdf
            <span>1 / 1</span>
          </div>
          <svg
            class="paper"
            viewBox="0 0 260 338"
            role="img"
            :aria-label="`Quadratic programs PDF. With q pointing at ${direction} degrees, the optimal value is ${value}.`"
          >
            <image :href="pages" :x="x" :y="y" width="1040" height="1014" />
            <rect v-bind="selected.region" rx="3" vector-effect="non-scaling-stroke" />
          </svg>
        </div>
        <a :href="withBase(view.link)">{{ view.action }} <span aria-hidden="true">→</span></a>
      </section>
    </div>
  </figure>
</template>

<style scoped>
.placement {
  margin: 1.5rem 0;
  container-type: inline-size;
}

.placement code {
  background: transparent;
  color: var(--studio-code-plain);
  font: 12px/1.6 var(--vp-font-family-mono);
  overflow-wrap: anywhere;
  padding: 0;
}

.function {
  color: var(--studio-code-function);
}
.string {
  color: var(--studio-code-string);
}
.number {
  color: var(--studio-code-number);
}
.tag {
  color: var(--studio-code-tag);
}
.attribute {
  color: var(--studio-code-attribute);
}

.notebook {
  max-width: 640px;
  margin-inline: auto;
  padding: 0 16px 16px;
  border-radius: 12px;
  border: 1px solid var(--studio-card-border);
  background: var(--vp-c-bg-soft);
}

.notebook header {
  padding: 8px;
  margin-inline: -16px;
  text-align: center;
  color: var(--vp-c-text-2);
  font: 12px/1.5 var(--vp-font-family-mono);
  border-bottom: 1px solid var(--vp-c-divider);
}

.cell {
  display: grid;
  grid-template-columns: 33px minmax(0, 1fr);
  align-items: start;
  gap: 12px;
  text-align: left;
  position: relative;
  width: 100%;
  margin-top: 20px;
  padding: 10px 12px 10px 0;
  border: 1px solid var(--studio-card-border);
  background: var(--studio-card-bg);
  box-shadow: 3px 3px 0 var(--vp-c-divider);
  border-radius: 10px;
}

.cell code,
.gutter {
  font: 13px/1.6 var(--vp-font-family-mono);
}

.gutter {
  border-right: 1px solid var(--vp-c-divider);
  color: var(--vp-c-text-3);
  text-align: center;
  user-select: none;
}

.toolbar {
  position: absolute;
  top: -12px;
  right: 10px;
  display: flex;
  gap: 4px;
  color: var(--vp-c-text-3);
}
.toolbar svg {
  width: 23px;
  height: 23px;
  padding: 4px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  background: var(--studio-card-bg);
  border: 1px solid var(--studio-card-border);
  border-radius: 50%;
  box-shadow: 1px 1px 0 var(--vp-c-border);
}

.cell code {
  min-width: 0;
}
.variable {
  color: var(--studio-link);
  font-weight: 500;
  text-decoration: underline dotted;
  text-underline-offset: 3px;
}
.cell:hover .variable {
  text-decoration-style: solid;
}
.cell[aria-pressed="true"] {
  border-color: var(--studio-link);
}
.cell[aria-pressed="true"] .variable {
  background: var(--studio-link-soft);
  box-shadow: 0 0 0 3px var(--studio-link-soft);
  border-radius: 2px;
  text-decoration: none;
}

.placement button:focus-visible {
  outline: 2px solid var(--studio-link);
  outline-offset: -2px;
}

.views {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
  position: relative;
  padding-top: 32px;
}
.views::before,
.views::after {
  content: "";
  position: absolute;
  top: 0;
  left: 50%;
  height: 16px;
  border-left: 1px solid var(--vp-c-border);
}
.views::after {
  top: 16px;
  left: calc(25% - 5px);
  width: calc(50% + 10px);
  border: 1px solid var(--vp-c-border);
  border-bottom: 0;
  border-radius: 8px 8px 0 0;
}

.source {
  padding-block: 8px;
  flex: 1;
}
.source button {
  display: block;
  width: 100%;
  padding: 3px 14px;
  text-align: left;
  line-height: 19px;
}
.source :is(.attribute, .tag, .string, .function) {
  display: inline-block;
  white-space: nowrap;
}
.source button[aria-pressed="false"]:hover {
  background: var(--vp-c-bg-soft);
}
.source [aria-pressed="true"] {
  background: var(--studio-link-soft);
  box-shadow: inset 2px 0 var(--studio-link);
}

.browser,
.pdf {
  container-type: inline-size;
  border-top: 1px solid var(--studio-card-border);
  display: grid;
  grid-template-rows: 36px minmax(0, 1fr);
  height: clamp(352px, 34cqw, 398px);
}
.browser-bar,
.pdf-bar {
  font-size: 12px;
  line-height: 20px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding-inline: 14px;
}
.browser-bar {
  position: relative;
  background: #edf0f3;
  border-bottom: 1px solid #dae0e5;
}
.lights {
  position: absolute;
  width: 9px;
  height: 9px;
  background: #eb756d;
  border-radius: 50%;
  box-shadow:
    15px 0 #e6b556,
    30px 0 #78bb84;
}
.address {
  margin: auto;
  width: 58%;
  border: 1px solid #e0e4e9;
  border-radius: 6px;
  text-align: center;
  font-size: 11px;
  background: #fff;
  color: #50565d;
}
.page {
  display: grid;
  grid-template-columns: minmax(0, 40%) minmax(0, 1fr);
  gap: 5%;
  align-items: center;
  padding: 4%;
  background: white;
  color: #17242c;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.title {
  font-size: clamp(22px, 5.5cqw, 34px);
  font-weight: 650;
  line-height: 1.06;
  letter-spacing: -0.045em;
}
.page label {
  display: grid;
  grid-template-columns: auto auto;
  justify-content: space-between;
  align-items: center;
  margin-block: 28px;
  border-radius: 3px;
}
.page label span:last-of-type {
  color: #1957b6;
  font-weight: 600;
}
.page input {
  grid-column: 1/-1;
  width: 100%;
  height: 22px;
  cursor: pointer;
  accent-color: #2768dc;
}
.page input:focus-visible {
  outline: 2px solid #2768dc;
  outline-offset: 2px;
  border-radius: 3px;
}
.metric {
  color: #56616b;
}
.metric strong {
  display: block;
  width: fit-content;
  color: #17242c;
  font-size: clamp(22px, 5cqw, 30px);
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1.15;
  margin-top: 9px;
  border-radius: 3px;
}

.plot {
  overflow: hidden;
  width: min(100%, 284px);
  margin: auto;
  border-radius: 4px;
}
.linked {
  outline: 1.5px solid #26826f;
  outline-offset: 5px;
  box-shadow: 0 0 0 5px rgb(29 115 99 / 6%);
  background: rgb(29 115 99 / 6%);
}
.pdf {
  background: var(--studio-viewer);
}
.pdf-bar {
  background: #383d43;
  color: white;
  font-weight: 500;
}
.pdf-bar svg {
  width: 15px;
  height: 18px;
}
.pdf-bar span {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.paper {
  display: block;
  overflow: hidden;
  background: white;
  margin: auto;
  height: calc(100% - 24px);
  max-height: 120cqw;
  aspect-ratio: 260 / 338;
  box-shadow: 0 1px 4px #0003;
}
.paper rect {
  stroke: #26826f;
  stroke-width: 1.5px;
  fill: #1d7363;
  fill-opacity: 0.07;
}

.views a {
  text-align: center;
  font-size: 14px;
  padding: 10px;
  border-top: 1px solid var(--studio-card-border);
}

@container (max-width: 780px) {
  .views {
    grid-template-columns: minmax(0, 1fr);
    padding-top: 16px;
  }
  .views::after {
    display: none;
  }
  .studio-card {
    width: 100%;
    max-width: 620px;
    margin-inline: auto;
  }
}

@container (max-width: 480px) {
  .page {
    grid-template-columns: 1fr;
    gap: 10px;
    padding: 14px 18px;
  }
  .controls {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    column-gap: 22px;
    align-items: center;
  }
  .title {
    grid-column: 1/-1;
    font-size: 20px;
    margin-bottom: 10px;
  }
  .page label {
    margin: 0;
    font-size: 12px;
    min-width: 0;
  }
  .page input {
    min-width: 0;
  }
  .metric {
    font-size: 12px;
  }
  .metric strong {
    font-size: 18px;
    margin-top: 5px;
  }
  .plot {
    width: min(100%, 190px);
    margin-inline: auto;
  }
  .cell code,
  .gutter {
    font-size: 12px;
  }
  .cell {
    grid-template-columns: 24px minmax(0, 1fr);
    gap: 8px;
    padding-top: 14px;
  }
  .notebook {
    padding-inline: 10px;
  }
  .notebook header {
    margin-inline: -10px;
  }
}
</style>
