<script setup lang="ts">
import { Icon } from "@iconify/vue/offline";
import { withBase } from "vitepress";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import { documentationExampleFamilies, documentationExampleSource } from "../../../examples.ts";
import { closeIcon, expandIcon, externalLinkIcon } from "./studio-icons.ts";

const props = defineProps<{
  family: string;
  initial?: string;
}>();

const example = documentationExampleFamilies.find(({ slug }) => slug === props.family);
if (!example) {
  throw new Error(`Unknown documentation example family: ${props.family}`);
}

const selectedKey = ref<string>(props.initial ?? example.views[0].key);
const loaded = ref(false);
const frame = ref<HTMLIFrameElement>();
// Only a tab choice changes the frame source. Navigation inside the frame
// updates the tab without reloading the document or resetting its URL state.
const frameSrc = ref<string>();
const tabs = example.views;

const selected = computed(
  () => example.views.find(({ key }) => key === selectedKey.value) ?? example.views[0],
);
const documentHref = (key: string): string =>
  withBase(`/examples/${example.slug}/${key}/index.html`);
const href = computed(() => documentHref(selected.value.key));
// Studio stores view projects under a directory named after the notebook file.
const viewProjects = example.notebook.replace(/^.*\//, "").replace(/\.py$/, "");
const { repository, revision, viewProjectsRoot } = documentationExampleSource;
const notebookHref = `${repository}/blob/${revision}/${example.notebook}`;
const notebookFile = example.notebook.replace(/^.*\//, "");
const sourceHref = computed(
  () => `${repository}/tree/${revision}/${viewProjectsRoot}/${viewProjects}/${selected.value.key}`,
);
const tabId = (key: string): string => `studio-example-${example.slug}-${key}-tab`;
const panelId = `studio-example-${example.slug}-panel`;

const select = (key: string): void => {
  if (selectedKey.value === key) {
    return;
  }
  selectedKey.value = key;
  loaded.value = false;
  frameSrc.value = documentHref(key);
};

watch(selectedKey, (key) => {
  const url = new URL(window.location.href);
  url.searchParams.set("view", key);
  window.history.replaceState(window.history.state, "", url);
});

const selectFromKeyboard = (event: KeyboardEvent, key: string): void => {
  const currentIndex = tabs.findIndex((tab) => tab.key === key);
  let nextIndex: number | undefined;
  if (event.key === "ArrowLeft") {
    nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
  } else if (event.key === "ArrowRight") {
    nextIndex = (currentIndex + 1) % tabs.length;
  } else if (event.key === "Home") {
    nextIndex = 0;
  } else if (event.key === "End") {
    nextIndex = tabs.length - 1;
  }
  if (nextIndex === undefined) {
    return;
  }
  event.preventDefault();
  const next = tabs[nextIndex];
  select(next.key);
  requestAnimationFrame(() => document.getElementById(tabId(next.key))?.focus());
};

// On a phone the frame fills the screen and every swipe scrolls the view's
// own document, so the docs page cannot scroll past it. There the frame shows
// a preview that ignores touches, and a tap opens the view over the whole
// screen until the reader closes it.
const preview = ref(false);
const expanded = ref(false);
const expandButton = ref<HTMLButtonElement>();
const closeButton = ref<HTMLButtonElement>();
let phone: MediaQueryList | undefined;
const followPhone = (): void => {
  preview.value = phone?.matches ?? false;
  if (!preview.value) {
    expanded.value = false;
  }
};

const expand = async (): Promise<void> => {
  expanded.value = true;
  await nextTick();
  closeButton.value?.focus({ preventScroll: true });
};

const collapse = async (): Promise<void> => {
  expanded.value = false;
  await nextTick();
  expandButton.value?.focus({ preventScroll: true });
};

const collapseOnEscape = (event: KeyboardEvent): void => {
  if (expanded.value && event.key === "Escape") {
    void collapse();
  }
};

// The page behind an expanded view stays still.
watch(expanded, (open) => {
  document.documentElement.classList.toggle("studio-example-open", open);
});

// Gallery cards and the landing page wall link to the tab they show through
// `?view=KEY`. The frame loads after mount so a requested tab is the first
// document fetched.
onMounted(() => {
  const requested = new URLSearchParams(window.location.search).get("view");
  if (requested && tabs.some(({ key }) => key === requested)) {
    selectedKey.value = requested;
  }
  frameSrc.value = documentHref(selectedKey.value);
  phone = window.matchMedia("(max-width: 720px) and (pointer: coarse)");
  followPhone();
  phone.addEventListener("change", followPhone);
  window.addEventListener("keydown", collapseOnEscape);
});

onBeforeUnmount(() => {
  phone?.removeEventListener("change", followPhone);
  window.removeEventListener("keydown", collapseOnEscape);
  document.documentElement.classList.remove("studio-example-open");
});

const markLoaded = (): void => {
  loaded.value = true;
  let pathname: string | undefined;
  try {
    pathname = frame.value?.contentWindow?.location.pathname;
  } catch {
    return;
  }
  if (!pathname) {
    return;
  }
  const active = tabs.find(({ key }) => pathname.endsWith(`/${example.slug}/${key}/index.html`));
  if (active) {
    selectedKey.value = active.key;
  }
};
</script>

<template>
  <figure
    class="studio-example"
    :class="{
      'studio-example--preview': preview && !expanded,
      'studio-example--expanded': expanded,
    }"
    :aria-label="example.title"
    :role="expanded ? 'dialog' : undefined"
    :aria-modal="expanded ? 'true' : undefined"
  >
    <div class="studio-example__rail">
      <nav aria-label="Switch between the notebook's views" role="tablist">
        <template v-for="tab in tabs" :key="tab.key">
          <button
            :id="tabId(tab.key)"
            type="button"
            role="tab"
            :aria-controls="panelId"
            :aria-selected="tab.key === selected.key"
            :tabindex="tab.key === selected.key ? 0 : -1"
            @click="select(tab.key)"
            @keydown="selectFromKeyboard($event, tab.key)"
          >
            {{ tab.label }}
          </button>
        </template>
      </nav>
      <span class="studio-example__prompt" aria-live="polite">{{ selected.prompt }}</span>
      <a
        class="studio-example__open"
        :href="href"
        target="_blank"
        rel="noopener noreferrer"
        :aria-label="`Open ${selected.label} in a new tab`"
        title="Open in a new tab"
      >
        <Icon :icon="externalLinkIcon" :aria-hidden="true" />
      </a>
      <button
        v-if="expanded"
        ref="closeButton"
        type="button"
        class="studio-example__close"
        :aria-label="`Close ${selected.label}`"
        title="Close"
        @click="collapse"
      >
        <Icon :icon="closeIcon" :aria-hidden="true" />
      </button>
    </div>

    <div
      :id="panelId"
      class="studio-example__viewport"
      :aria-busy="!loaded"
      :aria-labelledby="tabId(selected.key)"
      role="tabpanel"
    >
      <div v-if="!loaded" class="studio-example__loading" role="status">Loading…</div>
      <iframe
        v-if="frameSrc"
        ref="frame"
        :src="frameSrc"
        :title="`${example.title}: ${selected.label}`"
        :tabindex="preview && !expanded ? -1 : undefined"
        allow="clipboard-write; fullscreen"
        allowfullscreen
        loading="lazy"
        referrerpolicy="strict-origin-when-cross-origin"
        @load="markLoaded"
      />
      <button
        v-if="preview && !expanded"
        ref="expandButton"
        type="button"
        class="studio-example__expand"
        @click="expand"
      >
        <span>
          <Icon :icon="expandIcon" :aria-hidden="true" />
          Open {{ selected.label }}
        </span>
      </button>
    </div>

    <figcaption>
      <span class="studio-example__technologies" role="group" aria-label="Technologies used">
        <template v-for="(technology, index) in selected.technologies" :key="technology.name">
          <span v-if="index > 0" aria-hidden="true">, </span>
          <a
            :href="technology.projectUrl"
            target="_blank"
            rel="noopener noreferrer"
            :title="technology.description"
          >
            {{ technology.name }}
          </a>
        </template>
      </span>
      <span class="studio-example__sources">
        <a
          :href="notebookHref"
          target="_blank"
          rel="noopener noreferrer"
          :aria-label="`${notebookFile} on GitHub`"
        >
          {{ notebookFile }}
        </a>
        <a
          :href="sourceHref"
          target="_blank"
          rel="noopener noreferrer"
          :aria-label="`${selected.label} source on GitHub`"
        >
          View source
        </a>
      </span>
    </figcaption>
  </figure>
</template>

<style scoped>
.studio-example {
  display: grid;
  height: calc(100vh - var(--vp-nav-height) - 2rem);
  height: calc(100dvh - var(--vp-nav-height) - 2rem);
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr) auto;
  margin: 1.5rem 0 2rem;
  scroll-margin-top: calc(var(--vp-nav-height) + 1rem);
}

.studio-example__rail {
  display: flex;
  gap: 1.5rem;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 0.75rem;
}

.studio-example__rail nav {
  display: flex;
  gap: 1.5rem;
  align-items: center;
  min-width: 0;
  /* Room for the tabs' focus ring, which the scrolling nav would clip. */
  padding: 5px;
  margin-inline: -5px;
  overflow-x: auto;
  scrollbar-width: none;
}

.studio-example__rail nav::-webkit-scrollbar {
  display: none;
}

.studio-example__rail button {
  flex: 0 0 auto;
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
  text-decoration: underline 2px transparent;
  text-underline-offset: 7px;
  touch-action: manipulation;
}

.studio-example__rail button:hover {
  color: var(--vp-c-text-1);
}

.studio-example__rail button[aria-selected="true"] {
  color: var(--vp-c-text-1);
  text-decoration-color: var(--studio-link);
}

.studio-example__prompt {
  flex: 1;
  color: var(--vp-c-text-2);
  font-size: 14px;
  line-height: 1.5;
}

.studio-example__open {
  display: inline-grid;
  flex: 0 0 auto;
  place-items: center;
  width: 2rem;
  height: 2rem;
  margin-right: -0.5rem;
  color: var(--vp-c-text-2);
  touch-action: manipulation;
}

.studio-example__open:hover {
  color: var(--vp-c-text-1);
}

.studio-example__open svg {
  width: 14px;
  height: 14px;
}

.studio-example__rail button:focus-visible,
.studio-example a:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 3px;
  border-radius: 2px;
}

.studio-example__viewport {
  position: relative;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  border: 1px solid var(--studio-card-border);
  border-radius: var(--studio-radius-card);
  background: var(--vp-c-bg);
}

.studio-example__viewport iframe {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: #fff;
}

.studio-example__loading {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: grid;
  place-content: center;
  background: var(--vp-c-bg);
  color: var(--vp-c-text-2);
  font-size: 13px;
}

figcaption {
  display: flex;
  gap: 1.5rem;
  align-items: baseline;
  justify-content: space-between;
  padding-top: 0.75rem;
  color: var(--vp-c-text-2);
  font-size: 12px;
  line-height: 18px;
}

.studio-example__technologies {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.studio-example__sources {
  display: flex;
  flex: 0 0 auto;
  gap: 1rem;
}

figcaption a {
  color: inherit;
  text-decoration: none;
}

figcaption a:hover {
  color: var(--vp-c-text-1);
}

@media (max-width: 720px) {
  .studio-example {
    height: calc(100svh - var(--vp-nav-height) - 1.5rem);
    height: calc(100dvh - var(--vp-nav-height) - 1.5rem);
    margin-block: 2rem 2.5rem;
  }

  .studio-example__rail {
    flex-wrap: wrap;
    gap: 0 0.5rem;
    padding-bottom: 0.5rem;
  }

  .studio-example__prompt {
    flex-basis: 100%;
    order: 1;
  }

  .studio-example--expanded .studio-example__prompt {
    display: none;
  }

  .studio-example__rail nav {
    flex: 1;
    flex-wrap: wrap;
    gap: 0 0.875rem;
  }

  figcaption {
    flex-wrap: wrap;
    gap: 0.375rem 1rem;
  }

  .studio-example__open {
    margin-right: -0.75rem;
  }
}

@media (max-width: 359px) {
  .studio-example__rail nav {
    display: grid;
    grid-template-columns: repeat(2, max-content);
  }

  .studio-example__rail nav button {
    text-align: left;
  }

  figcaption {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
  }

  .studio-example__sources {
    justify-content: space-between;
  }
}

@media (max-width: 720px), (pointer: coarse) {
  .studio-example__rail button {
    min-height: 2.75rem;
  }

  .studio-example__open {
    width: 2.75rem;
    height: 2.75rem;
  }
}

.studio-example--preview {
  height: min(70svh, 640px);
}

.studio-example--preview iframe {
  pointer-events: none;
}

.studio-example__expand {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: flex-end;
  justify-content: center;
  padding: 0 0 1rem;
  border: 0;
  background: transparent;
  cursor: pointer;
  font: inherit;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
}

.studio-example__expand span {
  display: inline-flex;
  gap: 0.5rem;
  align-items: center;
  min-height: 2.75rem;
  padding: 0 1rem;
  border: 1px solid var(--studio-card-border);
  border-radius: 6px;
  background: var(--vp-c-bg);
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
  color: var(--vp-c-text-1);
  font-size: 14px;
  font-weight: 500;
}

.studio-example__expand svg {
  width: 14px;
  height: 14px;
}

.studio-example__expand:focus-visible {
  outline: none;
}

.studio-example__expand:focus-visible span {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 2px;
}

.studio-example__close {
  display: inline-grid;
  flex: 0 0 auto;
  place-items: center;
  width: 2.75rem;
  height: 2.75rem;
  margin-right: -0.75rem;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--vp-c-text-1);
  cursor: pointer;
  touch-action: manipulation;
}

.studio-example__close svg {
  width: 20px;
  height: 20px;
}

.studio-example__close:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: -4px;
  border-radius: 2px;
}

.studio-example--expanded {
  position: fixed;
  inset: 0;
  z-index: 100;
  height: 100dvh;
  margin: 0;
  padding: max(env(safe-area-inset-top), 0.25rem) max(env(safe-area-inset-right), 1rem)
    max(env(safe-area-inset-bottom), 0.75rem) max(env(safe-area-inset-left), 1rem);
  background: var(--vp-c-bg);
}

.studio-example--expanded .studio-example__open {
  margin-right: 0;
}

:global(html.studio-example-open) {
  overflow: hidden;
}
</style>
