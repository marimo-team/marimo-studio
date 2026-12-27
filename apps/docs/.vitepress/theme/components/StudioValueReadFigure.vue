<script setup lang="ts">
import { computed, ref, useId } from "vue";

type TargetKey =
  | "summary.orders"
  | "order-counts"
  | "orders_df"
  | "quarterly_chart"
  | "secret_token";
type AcceptKey = "default-value" | "json" | "display" | "svg";

interface ReadOutcome {
  readonly status: "200 OK" | "403 Forbidden" | "406 Not Acceptable";
  readonly kind: "ok" | "error";
  readonly body: string;
  readonly followup?: string;
  readonly note: string;
}

interface ReadTarget {
  readonly key: TargetKey;
  readonly label: string;
  readonly declarationLabel: string;
  readonly declaration: string;
  readonly encodedName: string;
  readonly outcomes: Record<AcceptKey, ReadOutcome>;
}

const acceptChoices: ReadonlyArray<{ key: AcceptKey; label: string; query: string }> = [
  {
    key: "default-value",
    label: "Arrow, then JSON (mo-value default)",
    query: "application/vnd.apache.arrow.stream,application/json",
  },
  {
    key: "json",
    label: "application/json",
    query: "application/json",
  },
  {
    key: "display",
    label: "*/* (marimo-output default)",
    query: "*/*",
  },
  {
    key: "svg",
    label: "image/svg+xml",
    query: "image/svg+xml",
  },
];

const targets: ReadonlyArray<ReadTarget> = [
  {
    key: "summary.orders",
    label: "summary.orders",
    declarationLabel: "Page host in index.html",
    declaration: '<strong mo-value="summary.orders"></strong>',
    encodedName: "summary.orders",
    outcomes: {
      "default-value": {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-summary",
            revision: { execution_id: "exec-14", update: 0 },
            accepted: "application/json",
            value: {
              kind: "media",
              media: { mimetype: "application/json", data: "430" },
            },
          },
          null,
          2,
        ),
        note: "An integer is not a table, so the gateway skips Arrow IPC and returns inline JSON. The host writes 430 into the element.",
      },
      json: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-summary",
            revision: { execution_id: "exec-14", update: 0 },
            accepted: "application/json",
            value: {
              kind: "media",
              media: { mimetype: "application/json", data: "430" },
            },
          },
          null,
          2,
        ),
        note: "Studio compiles summary.orders into variable summary at JSON Pointer /orders and returns 430 inline.",
      },
      display: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-summary",
            revision: { execution_id: "exec-14", update: 0 },
            accepted: "*/*",
            value: {
              kind: "media",
              media: { mimetype: "text/plain", data: "430" },
            },
          },
          null,
          2,
        ),
        note: "With */*, the runtime returns marimo's display form for the selected value.",
      },
      svg: {
        status: "406 Not Acceptable",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo-studio:problem:not-acceptable",
            title: "Not acceptable",
            status: 406,
            detail: "builtins:int has no representation as image/svg+xml.",
            value_type: "builtins:int",
            accept: ["image/svg+xml"],
            available: ["application/json", "*/*"],
          },
          null,
          2,
        ),
        note: "An integer has no SVG representation, so the gateway answers 406 not-acceptable and lists available types.",
      },
    },
  },
  {
    key: "order-counts",
    label: "order-counts",
    declarationLabel: "Declared value in view.toml",
    declaration: [
      "[values.order-counts]",
      'variable = "orders"',
      'pointer = "/rows"',
      'transform = "transforms.py:count_by_region"',
      'accept = ["application/json"]',
    ].join("\n"),
    encodedName: "order-counts",
    outcomes: {
      "default-value": {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-orders",
            revision: { execution_id: "exec-12", update: 0 },
            accepted: "application/json",
            value: {
              kind: "media",
              media: {
                mimetype: "application/json",
                data: '{"North": 534, "South": 430}',
              },
            },
          },
          null,
          2,
        ),
        note: "The intersection of the request and view.toml leaves application/json. The browser sends only the name order-counts, never Python code or pointers.",
      },
      json: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-orders",
            revision: { execution_id: "exec-12", update: 0 },
            accepted: "application/json",
            value: {
              kind: "media",
              media: {
                mimetype: "application/json",
                data: '{"North": 534, "South": 430}',
              },
            },
          },
          null,
          2,
        ),
        note: "Studio runs count_by_region inside the notebook runtime and returns the JSON object.",
      },
      display: {
        status: "406 Not Acceptable",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo-studio:problem:not-acceptable",
            title: "Not acceptable",
            status: 406,
            detail: "Declared value order-counts accepts only application/json.",
            accept: ["*/*"],
            available: ["application/json"],
          },
          null,
          2,
        ),
        note: "Accept lists match by exact equality, so */* does not match application/json.",
      },
      svg: {
        status: "406 Not Acceptable",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo-studio:problem:not-acceptable",
            title: "Not acceptable",
            status: 406,
            detail: "Declared value order-counts accepts only application/json.",
            accept: ["image/svg+xml"],
            available: ["application/json"],
          },
          null,
          2,
        ),
        note: "view.toml restricts order-counts to application/json, so image/svg+xml is rejected before reading.",
      },
    },
  },
  {
    key: "orders_df",
    label: "orders_df (Polars DataFrame)",
    declarationLabel: "Page host in index.html",
    declaration: '<span id="orders" hidden mo-value="orders_df"></span>',
    encodedName: "orders_df",
    outcomes: {
      "default-value": {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-orders-df",
            revision: { execution_id: "exec-11", update: 0 },
            accepted: "application/vnd.apache.arrow.stream",
            value: {
              kind: "handle",
              media_id: "m-8f2a1c",
              mimetype: "application/vnd.apache.arrow.stream",
              size: 48_240,
            },
          },
          null,
          2,
        ),
        followup: "GET /dashboard/api/marimo/v1/notebooks/nb-1/studio/media/m-8f2a1c",
        note: "A Polars DataFrame matches Arrow IPC first and returns a media handle. The page runtime fetches the Arrow bytes and decodes a Flechette Table.",
      },
      json: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-orders-df",
            revision: { execution_id: "exec-11", update: 0 },
            accepted: "application/json",
            value: {
              kind: "media",
              media: {
                mimetype: "application/json",
                data: '[{"region":"North","quarter":"Q1","orders":118}, ...]',
              },
            },
          },
          null,
          2,
        ),
        note: "Asking explicitly for application/json converts the dataframe into a JSON array of row objects.",
      },
      display: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-orders-df",
            revision: { execution_id: "exec-11", update: 0 },
            accepted: "*/*",
            value: {
              kind: "media",
              media: {
                mimetype: "text/html",
                data: "<marimo-table data-total-rows='964' ...></marimo-table>",
              },
            },
          },
          null,
          2,
        ),
        note: "Asking for */* returns marimo's rendered table markup for <marimo-output>.",
      },
      svg: {
        status: "406 Not Acceptable",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo-studio:problem:not-acceptable",
            title: "Not acceptable",
            status: 406,
            detail: "polars.dataframe.frame:DataFrame has no representation as image/svg+xml.",
            value_type: "polars.dataframe.frame:DataFrame",
            accept: ["image/svg+xml"],
            available: ["application/vnd.apache.arrow.stream", "application/json", "*/*"],
          },
          null,
          2,
        ),
        note: "A dataframe has no SVG representation, so the gateway answers 406.",
      },
    },
  },
  {
    key: "quarterly_chart",
    label: "quarterly_chart (matplotlib)",
    declarationLabel: "Page host in index.html",
    declaration: '<marimo-output value="quarterly_chart"></marimo-output>',
    encodedName: "quarterly_chart",
    outcomes: {
      "default-value": {
        status: "406 Not Acceptable",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo-studio:problem:not-acceptable",
            title: "Not acceptable",
            status: 406,
            detail: "matplotlib.figure:Figure has no representation as application/json.",
            value_type: "matplotlib.figure:Figure",
            accept: ["application/vnd.apache.arrow.stream", "application/json"],
            available: ["image/svg+xml", "image/png", "*/*"],
          },
          null,
          2,
        ),
        note: "A matplotlib Figure is a graphic, not JSON or Arrow data. Use <marimo-output> or request image/svg+xml.",
      },
      json: {
        status: "406 Not Acceptable",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo-studio:problem:not-acceptable",
            title: "Not acceptable",
            status: 406,
            detail: "matplotlib.figure:Figure has no representation as application/json.",
            value_type: "matplotlib.figure:Figure",
            accept: ["application/json"],
            available: ["image/svg+xml", "image/png", "*/*"],
          },
          null,
          2,
        ),
        note: "Figures do not serialize as JSON unless you add a transform or data rule in view.toml.",
      },
      display: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-chart",
            revision: { execution_id: "exec-13", update: 0 },
            accepted: "*/*",
            value: {
              kind: "handle",
              media_id: "m-31c9a0",
              mimetype: "image/png",
              size: 29_412,
              metadata: { width: 640, height: 360 },
            },
          },
          null,
          2,
        ),
        followup: "GET /dashboard/api/marimo/v1/notebooks/nb-1/studio/media/m-31c9a0",
        note: "With */*, Studio returns marimo's display form as a handle with display dimensions for high-density screens.",
      },
      svg: {
        status: "200 OK",
        kind: "ok",
        body: JSON.stringify(
          {
            variable_id: "v-chart",
            revision: { execution_id: "exec-13", update: 0 },
            accepted: "image/svg+xml",
            value: {
              kind: "handle",
              media_id: "m-94d0e2",
              mimetype: "image/svg+xml",
              size: 14_820,
            },
          },
          null,
          2,
        ),
        followup: "GET /dashboard/api/marimo/v1/notebooks/nb-1/studio/media/m-94d0e2",
        note: "Requesting image/svg+xml exports the matplotlib figure as vector SVG, ready for <marimo-output accept> or Typst and LaTeX renders.",
      },
    },
  },
  {
    key: "secret_token",
    label: "secret_token (undeclared)",
    declarationLabel: "Not declared in view.toml or page hosts",
    declaration: "# Not listed in [values.*] and absent from index.html",
    encodedName: "secret_token",
    outcomes: {
      "default-value": {
        status: "403 Forbidden",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo:problem:forbidden",
            title: "Forbidden",
            status: 403,
            detail: "This view does not declare the value secret_token.",
          },
          null,
          2,
        ),
        note: "Even when the view holds the values capability, undeclared variables are blocked at the gateway with 403 forbidden.",
      },
      json: {
        status: "403 Forbidden",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo:problem:forbidden",
            title: "Forbidden",
            status: 403,
            detail: "This view does not declare the value secret_token.",
          },
          null,
          2,
        ),
        note: "The grant narrows studio.value.read to declared names and host selectors only.",
      },
      display: {
        status: "403 Forbidden",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo:problem:forbidden",
            title: "Forbidden",
            status: 403,
            detail: "This view does not declare the value secret_token.",
          },
          null,
          2,
        ),
        note: "The gateway rejects undeclared names before contacting the notebook runtime.",
      },
      svg: {
        status: "403 Forbidden",
        kind: "error",
        body: JSON.stringify(
          {
            type: "urn:marimo:problem:forbidden",
            title: "Forbidden",
            status: 403,
            detail: "This view does not declare the value secret_token.",
          },
          null,
          2,
        ),
        note: "The gateway rejects undeclared names before contacting the notebook runtime.",
      },
    },
  },
];

const targetKey = ref<TargetKey>("summary.orders");
const acceptKey = ref<AcceptKey>("default-value");
const group = useId();

const target = computed(() => targets.find((item) => item.key === targetKey.value) ?? targets[0]);
const accept = computed(
  () => acceptChoices.find((item) => item.key === acceptKey.value) ?? acceptChoices[0],
);
const outcome = computed(() => target.value.outcomes[accept.value.key]);
const requestLine = computed(
  () =>
    `GET /dashboard/api/marimo/v1/notebooks/nb-1/studio/values/${target.value.encodedName}?accept=${accept.value.query}`,
);
</script>

<template>
  <figure class="docs-figure value-figure">
    <div class="docs-figure__section value-figure__controls">
      <fieldset>
        <legend class="docs-figure__label">Requested value</legend>
        <label v-for="item in targets" :key="item.key">
          <input v-model="targetKey" type="radio" :name="`${group}-target`" :value="item.key" />
          <code>{{ item.label }}</code>
        </label>
      </fieldset>
      <fieldset>
        <legend class="docs-figure__label"><code>accept</code> preferences</legend>
        <label v-for="item in acceptChoices" :key="item.key">
          <input v-model="acceptKey" type="radio" :name="`${group}-accept`" :value="item.key" />
          <span>{{ item.label }}</span>
        </label>
      </fieldset>
    </div>

    <div class="docs-figure__section">
      <p class="docs-figure__label">{{ target.declarationLabel }}</p>
      <pre class="docs-figure__code">{{ target.declaration }}</pre>
    </div>

    <div class="docs-figure__section">
      <p class="docs-figure__label">Request from the page</p>
      <pre class="docs-figure__code">{{ requestLine }}</pre>
    </div>

    <div class="docs-figure__section" aria-live="polite">
      <p class="docs-figure__label">
        Gateway response
        <code class="value-figure__status" :data-kind="outcome.kind">{{ outcome.status }}</code>
      </p>
      <pre class="docs-figure__code">{{ outcome.body }}</pre>
      <div v-if="outcome.followup" class="value-figure__followup">
        <p class="docs-figure__label">Follow-up media fetch</p>
        <pre class="docs-figure__code">{{ outcome.followup }}</pre>
      </div>
      <p class="value-figure__note">{{ outcome.note }}</p>
    </div>

    <figcaption>
      Choose a value name and an <code>accept</code> list to trace how
      <code>studio.value.read</code>
      resolves declarations, negotiates media types, returns media handles, and rejects undeclared
      names.
    </figcaption>
  </figure>
</template>

<style scoped>
.value-figure__controls {
  display: grid;
  gap: 12px;
}

.value-figure fieldset {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  margin: 0;
  border: 0;
  padding: 0;
}

.value-figure legend {
  float: left;
  width: 100%;
  margin-bottom: 2px;
}

.value-figure fieldset label {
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
  overflow-wrap: anywhere;
}

.value-figure fieldset label:hover {
  color: var(--vp-c-text-1);
}

.value-figure fieldset label:has(input:checked) {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-text-1);
}

.value-figure fieldset input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  margin: 0;
  opacity: 0;
  cursor: pointer;
}

.vp-doc .value-figure fieldset code,
.vp-doc .value-figure .docs-figure__label code:not(.value-figure__status) {
  padding: 0;
  background: transparent;
  color: inherit;
  font-size: inherit;
}

.vp-doc .value-figure__status {
  margin-left: 8px;
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 11.5px;
}

.vp-doc .value-figure__status[data-kind="ok"] {
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
}

.vp-doc .value-figure__status[data-kind="error"] {
  background: var(--vp-c-danger-soft);
  color: var(--vp-c-danger-1);
}

.value-figure__followup {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--vp-c-divider);
}

.vp-doc .value-figure__note {
  margin: 12px 0 0;
  color: var(--vp-c-text-2);
  font-size: 13px;
  line-height: 1.55;
}

@media (max-width: 639px), (pointer: coarse) {
  .value-figure fieldset {
    gap: 8px;
  }

  .value-figure fieldset label {
    display: inline-flex;
    align-items: center;
    min-height: 40px;
    padding: 0 12px;
    font-size: 13px;
  }
}
</style>
