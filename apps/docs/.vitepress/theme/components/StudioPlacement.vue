<script setup lang="ts">
import { withBase } from "vitepress";

// A line of source is plain text with the placed names marked, so the same
// name reads as one highlight across the notebook and both views.
type Line = ReadonlyArray<string | { readonly name: string }>;

withDefaults(defineProps<{ markup?: boolean }>(), { markup: true });

const notebook: ReadonlyArray<Line> = [
  [{ name: "pull_direction" }, ' = mo.ui.slider(0, 330, step=30, label="Direction of $q$")'],
  [{ name: "solution" }, " = solve(q)"],
  [{ name: "problem_figure" }, " = draw_problem(region, bowl, solution)"],
];

// The images are captures of these two views exported from
// quadratic_program.py, at twice their CSS size.
const views: ReadonlyArray<{
  readonly title: string;
  readonly file: string;
  readonly result: string;
  readonly image: string;
  readonly width: number;
  readonly height: number;
  readonly alt: string;
  readonly lines: ReadonlyArray<Line>;
}> = [
  {
    title: "HTML page",
    file: "index.html",
    result: "Live in the browser",
    image: "/figures/placement-page.webp",
    width: 488,
    height: 546,
    alt: "The exported HTML page: the direction slider at 210 degrees, the level curves with the optimum marked, and the sentence: The optimal value is -7.8318.",
    lines: [
      ['<marimo-cell name="', { name: "pull_direction" }, '"></marimo-cell>'],
      ['<marimo-output value="', { name: "problem_figure" }, '"></marimo-output>'],
      [
        '<p>The optimal value is <strong mo-value="',
        { name: "solution.value" },
        '"></strong>.</p>',
      ],
    ],
  },
  {
    title: "Typst paper",
    file: "main.typ",
    result: "Compiled to PDF",
    image: "/figures/placement-paper.webp",
    width: 464,
    height: 518,
    alt: "The compiled Typst PDF: the same level curves set as a vector figure, then the sentence: The optimal value is -7.8318, with q pointing at 210 degrees.",
    lines: [
      ['#marimo_output("', { name: "problem_figure" }, '", width: 100%)'],
      ['The optimal value is #marimo_value("', { name: "solution.value" }, '"),'],
      ['with $q$ pointing at #marimo_value("', { name: "pull_direction.value" }, '") degrees.'],
    ],
  },
];
</script>

<template>
  <figure class="placement">
    <section v-if="markup" class="placement-card placement-notebook">
      <header>
        <span>Notebook</span>
        <code>quadratic_program.py</code>
      </header>
      <pre><code><span v-for="(line, index) in notebook" :key="index" class="placement-line"><template v-for="(part, position) in line" :key="position"><mark v-if="typeof part !== 'string'">{{ part.name }}</mark><template v-else>{{ part }}</template></template></span></code></pre>
    </section>
    <div class="placement-views">
      <section v-for="view in views" :key="view.file" class="placement-card">
        <header>
          <span>{{ view.title }}</span>
          <code>{{ view.file }}</code>
        </header>
        <pre
          v-if="markup"
        ><code><span v-for="(line, index) in view.lines" :key="index" class="placement-line"><template v-for="(part, position) in line" :key="position"><mark v-if="typeof part !== 'string'">{{ part.name }}</mark><template v-else>{{ part }}</template></template></span></code></pre>
        <div class="placement-result">
          <img
            :src="withBase(view.image)"
            :alt="view.alt"
            :width="view.width"
            :height="view.height"
            decoding="async"
            loading="lazy"
          />
        </div>
        <footer>{{ view.result }}</footer>
      </section>
    </div>
  </figure>
</template>

<style scoped>
.placement {
  display: grid;
  gap: 16px;
  margin: 1.5rem 0;
}

.placement-views {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.placement-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--vp-c-divider);
  border-radius: var(--docs-radius);
  background: var(--vp-c-bg-soft);
}

.placement-card header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--vp-c-divider);
  font-size: 13px;
  font-weight: 600;
  line-height: 20px;
}

.placement-notebook header span {
  color: var(--vp-c-brand-1);
}

.placement-card header code {
  padding: 0;
  background: none;
  color: var(--vp-c-text-2);
  font-size: 12px;
  font-weight: 400;
}

.placement-card pre {
  margin: 0;
  padding: 10px 0;
  font-family: var(--vp-font-family-mono);
  font-size: 12px;
  line-height: 1.7;
}

/* A line too long for its card wraps under a hanging indent, so every placed
   name stays in view without scrolling the code sideways. */
.placement-card pre code {
  display: block;
  padding: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: none;
  color: var(--vp-c-text-1);
  font-size: inherit;
}

.placement-line {
  display: block;
  padding: 0 14px 0 30px;
  text-indent: -16px;
}

.placement-card mark {
  border-radius: 2px;
  background: var(--vp-c-brand-soft);
  box-shadow: 0 0 0 1px var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-weight: 600;
}

.placement-result {
  display: flex;
  flex: 1;
  align-items: flex-start;
  justify-content: center;
  padding: 20px 16px;
  border-top: 1px solid var(--vp-c-divider);
}

.placement-card header + .placement-result {
  border-top: 0;
}

/* Exported pages and PDFs are white documents in either docs theme. */
.placement-result img {
  display: block;
  width: 100%;
  max-width: 400px;
  height: auto;
  padding: 12px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 4px;
  background: #ffffff;
  box-sizing: border-box;
}

.placement-card footer {
  padding: 8px 14px;
  border-top: 1px solid var(--vp-c-divider);
  color: var(--vp-c-text-2);
  font-size: 12px;
  line-height: 20px;
}

@media (max-width: 640px) {
  .placement-views {
    grid-template-columns: minmax(0, 1fr);
  }

  .placement-result {
    padding: 12px;
  }

  .placement-result img {
    padding: 8px;
  }
}
</style>
