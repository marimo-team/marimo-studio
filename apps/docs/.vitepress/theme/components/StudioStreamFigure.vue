<script setup lang="ts">
import { computed, ref, useId } from "vue";

type StepKey = "snapshot" | "replace" | "drop" | "resume" | "reset";

interface StreamFrame {
  readonly id?: string;
  readonly event: string;
  readonly data: string;
  readonly action: "forwarded" | "dropped";
  readonly note?: string;
}

interface StreamStep {
  readonly key: StepKey;
  readonly label: string;
  readonly request: string;
  readonly frames: ReadonlyArray<StreamFrame>;
  readonly replica: {
    readonly state: string;
    readonly cursor: string;
    readonly cellCode: string;
    readonly cellEtag: string;
  };
  readonly summary: string;
}

const steps: ReadonlyArray<StreamStep> = [
  {
    key: "snapshot",
    label: "1. Snapshot and ready",
    request: "GET /dashboard/api/marimo/v1/notebooks/nb-1/events?kinds=cell",
    frames: [
      {
        event: "cell",
        data: '{"cell":{"id":"c3","code":"x = 21","etag":"e1"}}',
        action: "forwarded",
      },
      {
        id: "95",
        event: "ready",
        data: "{}",
        action: "forwarded",
      },
    ],
    replica: {
      state: "ready",
      cursor: "95",
      cellCode: "x = 21",
      cellEtag: "e1",
    },
    summary:
      "The host sends the current cell record, then ready with cursor 95. The view stores its local copy and keeps the stream open.",
  },
  {
    key: "replace",
    label: "2. Replacement record",
    request: "GET /dashboard/api/marimo/v1/notebooks/nb-1/events?kinds=cell",
    frames: [
      {
        id: "96",
        event: "cell",
        data: '{"cell":{"id":"c3","code":"x = 22","etag":"e2"}}',
        action: "forwarded",
      },
    ],
    replica: {
      state: "ready",
      cursor: "96",
      cellCode: "x = 22",
      cellEtag: "e2",
    },
    summary:
      "When c3 changes, the host publishes a complete replacement record with the same ID at cursor 96. The view replaces its local copy.",
  },
  {
    key: "drop",
    label: "3. Emulated run dropped",
    request: "Gateway internal read (private request key prefix)",
    frames: [
      {
        id: "97",
        event: "run",
        data: '{"run":{"id":"run-int-1","request_key":"studio-internal:..."}}',
        action: "dropped",
        note: "dropped by gateway relay",
      },
    ],
    replica: {
      state: "ready",
      cursor: "96",
      cellCode: "x = 22",
      cellEtag: "e2",
    },
    summary:
      "Studio emulates a value read using a private per-process request key. The gateway drops those run frames without inserting or reordering events, so the view never sees them and upstream cursors stay valid.",
  },
  {
    key: "resume",
    label: "4. Resume from cursor",
    request: "GET /dashboard/api/marimo/v1/notebooks/nb-1/events?kinds=cell\nLast-Event-ID: 96",
    frames: [
      {
        id: "98",
        event: "cell",
        data: '{"cell":{"id":"c3","code":"x = 25","etag":"e3"}}',
        action: "forwarded",
      },
    ],
    replica: {
      state: "ready",
      cursor: "98",
      cellCode: "x = 25",
      cellEtag: "e3",
    },
    summary:
      "After a disconnect, the view reopens the stream with Last-Event-ID: 96. The host sends only changes since cursor 96.",
  },
  {
    key: "reset",
    label: "5. Reset and fresh snapshot",
    request: "GET /dashboard/api/marimo/v1/notebooks/nb-1/events?kinds=cell\nLast-Event-ID: 12",
    frames: [
      {
        event: "reset",
        data: "{}",
        action: "forwarded",
      },
      {
        event: "cell",
        data: '{"cell":{"id":"c3","code":"x = 25","etag":"e3"}}',
        action: "forwarded",
      },
      {
        id: "98",
        event: "ready",
        data: "{}",
        action: "forwarded",
      },
    ],
    replica: {
      state: "ready (rebuilt)",
      cursor: "98",
      cellCode: "x = 25",
      cellEtag: "e3",
    },
    summary:
      "When the host cannot resume from an old cursor, it sends reset. The view discards its local records and cursor, reads a fresh snapshot until ready, and calls studio.widget.read to recover widget state.",
  },
];

const selectedKey = ref<StepKey>("snapshot");
const group = useId();
const active = computed(() => steps.find((step) => step.key === selectedKey.value) ?? steps[0]);
</script>

<template>
  <figure class="docs-figure stream-figure">
    <div class="docs-figure__section">
      <fieldset class="stream-figure__steps">
        <legend class="docs-figure__label">Stream moment</legend>
        <label v-for="step in steps" :key="step.key">
          <input v-model="selectedKey" type="radio" :name="`${group}-step`" :value="step.key" />
          <span>{{ step.label }}</span>
        </label>
      </fieldset>
    </div>

    <div class="docs-figure__section">
      <p class="docs-figure__label">Request</p>
      <pre class="docs-figure__code">{{ active.request }}</pre>
    </div>

    <div class="stream-figure__panes">
      <div class="docs-figure__section">
        <p class="docs-figure__label">Event stream through the gateway</p>
        <div class="stream-figure__frames">
          <div
            v-for="(frame, index) in active.frames"
            :key="`${active.key}-${index}`"
            class="stream-figure__frame"
            :class="{ 'is-dropped': frame.action === 'dropped' }"
          >
            <div class="stream-figure__frame-meta">
              <span class="stream-figure__badge" :data-action="frame.action">
                {{ frame.note ?? frame.action }}
              </span>
            </div>
            <pre class="docs-figure__code"><template v-if="frame.id">id: {{ frame.id }}
</template>event: {{ frame.event }}
data: {{ frame.data }}</pre>
          </div>
        </div>
      </div>

      <div class="docs-figure__section" aria-live="polite">
        <p class="docs-figure__label">View client copy</p>
        <dl class="stream-figure__replica">
          <dt>Stream</dt>
          <dd><code>{{ active.replica.state }}</code></dd>
          <dt>Cursor</dt>
          <dd><code>{{ active.replica.cursor }}</code></dd>
          <dt>Cell <code>c3</code></dt>
          <dd>
            <code>{{ active.replica.cellCode }}</code>
            <span class="stream-figure__etag">etag {{ active.replica.cellEtag }}</span>
          </dd>
        </dl>
        <p class="stream-figure__summary">{{ active.summary }}</p>
      </div>
    </div>

    <figcaption>
      Step through how a view follows a notebook event stream, how replacement records update its
      local copy, and how the gateway drops internal emulated runs without breaking cursors.
    </figcaption>
  </figure>
</template>

<style scoped>
.stream-figure__steps {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  margin: 0;
  border: 0;
  padding: 0;
}

.stream-figure__steps legend {
  float: left;
  width: 100%;
  margin-bottom: 2px;
}

.stream-figure__steps label {
  position: relative;
  border: 1px solid var(--vp-c-divider);
  border-radius: var(--docs-radius-control);
  padding: 4px 10px;
  color: var(--vp-c-text-2);
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  cursor: pointer;
  touch-action: manipulation;
}

.stream-figure__steps label:hover {
  color: var(--vp-c-text-1);
}

.stream-figure__steps label:has(input:checked) {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-text-1);
}

.stream-figure__steps input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  margin: 0;
  opacity: 0;
  cursor: pointer;
}

.stream-figure__panes {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  border-top: 1px solid var(--vp-c-divider);
}

.stream-figure__panes > .docs-figure__section + .docs-figure__section {
  border-top: 0;
  border-left: 1px solid var(--vp-c-divider);
}

.stream-figure__frames {
  display: grid;
  gap: 10px;
}

.stream-figure__frame {
  padding: 10px 12px;
  border: 1px solid var(--vp-c-divider);
  border-radius: var(--docs-radius-control);
  background: var(--vp-c-bg-soft);
}

.stream-figure__frame.is-dropped {
  border-style: dashed;
  opacity: 0.78;
}

.stream-figure__frame-meta {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 4px;
}

.stream-figure__badge {
  font-family: var(--vp-font-family-mono);
  font-size: 11px;
  line-height: 16px;
  color: var(--vp-c-brand-1);
}

.stream-figure__badge[data-action="dropped"] {
  color: var(--vp-c-text-2);
}

.vp-doc .stream-figure__replica {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 6px 14px;
  margin: 0;
  font-size: 13px;
}

.vp-doc .stream-figure__replica dt {
  margin: 0;
  color: var(--vp-c-text-2);
  font-weight: 400;
}

.vp-doc .stream-figure__replica dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.stream-figure__etag {
  margin-left: 8px;
  color: var(--vp-c-text-2);
  font-family: var(--vp-font-family-mono);
  font-size: 11.5px;
}

.vp-doc .stream-figure__summary {
  margin: 14px 0 0;
  padding-top: 12px;
  border-top: 1px solid var(--vp-c-divider);
  color: var(--vp-c-text-2);
  font-size: 13px;
  line-height: 1.55;
}

@media (max-width: 639px), (pointer: coarse) {
  .stream-figure__steps {
    gap: 8px;
  }

  .stream-figure__steps label {
    display: inline-flex;
    align-items: center;
    min-height: 40px;
    padding: 0 12px;
    font-size: 13px;
  }
}

@media (max-width: 639px) {
  .stream-figure__panes {
    grid-template-columns: minmax(0, 1fr);
  }

  .stream-figure__panes > .docs-figure__section + .docs-figure__section {
    border-top: 1px solid var(--vp-c-divider);
    border-left: 0;
  }
}
</style>
