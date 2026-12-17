<script setup lang="ts">
import { withBase } from "vitepress";
import { computed, ref } from "vue";

import { documentationExampleFamilies } from "../../../examples.ts";

const props = defineProps<{
  family: string;
}>();

const example = documentationExampleFamilies.find(({ slug }) => slug === props.family);
if (!example) {
  throw new Error(`Unknown documentation example family: ${props.family}`);
}

const selectedIndex = ref(0);
const selected = computed(() => example.views[selectedIndex.value] ?? example.views[0]);
const pageHref = withBase(`/examples/${example.slug}`);
const viewHref = computed(() => `${pageHref}?view=${selected.value.key}`);
const thumbnail = (key: string): string => withBase(`/thumbnails/${example.slug}/${key}.webp`);
const tabId = (key: string): string => `studio-example-card-${example.slug}-${key}-tab`;
const panelId = `studio-example-card-${example.slug}-panel`;
const selectFromKeyboard = (event: KeyboardEvent, index: number): void => {
  const count = example.views.length;
  const next = {
    ArrowLeft: (index - 1 + count) % count,
    ArrowRight: (index + 1) % count,
    End: count - 1,
    Home: 0,
  }[event.key];
  if (next === undefined) {
    return;
  }
  event.preventDefault();
  selectedIndex.value = next;
  document.getElementById(tabId(example.views[next].key))?.focus();
};
</script>

<template>
  <article class="studio-example-card">
    <header>
      <h2>
        <a :href="viewHref">{{ example.title }}</a>
      </h2>
      <nav :aria-label="`${example.title} views`" role="tablist">
        <button
          v-for="(view, index) in example.views"
          :id="tabId(view.key)"
          :key="view.key"
          type="button"
          role="tab"
          :aria-controls="panelId"
          :aria-selected="index === selectedIndex"
          :tabindex="index === selectedIndex ? 0 : -1"
          @click="selectedIndex = index"
          @keydown="selectFromKeyboard($event, index)"
        >
          {{ view.label }}
        </button>
      </nav>
    </header>

    <div :id="panelId" role="tabpanel" :aria-labelledby="tabId(selected.key)">
      <a class="studio-example-card__frame" :href="viewHref">
        <img
          :src="thumbnail(selected.key)"
          :alt="`Open ${example.title}: ${selected.label}`"
          decoding="async"
          loading="lazy"
          width="1440"
          height="900"
        />
      </a>
    </div>

    <footer aria-live="polite">
      <p>{{ selected.prompt }}</p>
      <small>
        {{ selected.technologies.map(({ name }) => name).join(", ") }}
      </small>
    </footer>
  </article>
</template>

<style scoped>
.studio-example-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
}

header {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem 1.5rem;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 0.75rem;
}

.vp-doc h2 {
  margin: 0;
  padding: 0;
  border: 0;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 24px;
}

h2 a {
  color: var(--vp-c-text-1);
  text-decoration: none;
}

h2 a:hover {
  color: var(--vp-c-brand-1);
}

nav {
  display: flex;
  flex-wrap: wrap;
  gap: 0 1rem;
  align-items: baseline;
}

button {
  min-height: 40px;
  padding: 0.25rem 0;
  border: 0;
  background: transparent;
  color: var(--vp-c-text-2);
  cursor: pointer;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  line-height: 20px;
  white-space: nowrap;
  touch-action: manipulation;
}

button:hover,
button[aria-selected="true"] {
  color: var(--vp-c-text-1);
}

button[aria-selected="true"] {
  text-decoration: underline 2px var(--studio-link);
  text-underline-offset: 7px;
}

.studio-example-card__frame {
  display: block;
  overflow: hidden;
  aspect-ratio: 16 / 10;
  border: 1px solid var(--studio-card-border);
  border-radius: var(--studio-radius-card);
  background: var(--vp-c-bg-soft);
  transition: border-color 0.2s ease;
}

.studio-example-card__frame:hover {
  border-color: var(--studio-link);
}

.studio-example-card__frame img {
  width: 100%;
  height: 100%;
  margin: 0;
  object-fit: cover;
  object-position: top center;
}

footer {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding-top: 0.75rem;
}

.vp-doc footer p {
  margin: 0;
  color: var(--vp-c-text-2);
  font-size: 14px;
  line-height: 22px;
}

small {
  color: var(--vp-c-text-2);
  font-size: 12px;
  line-height: 18px;
}

button:focus-visible,
a:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 3px;
  border-radius: 2px;
}

@media (max-width: 420px) {
  nav {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
  }

  button {
    text-align: left;
  }
}
</style>
