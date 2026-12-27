<script setup lang="ts">
import { computed, ref, useId } from "vue";

type Capability = "values" | "controls" | "run" | "edit" | "execute";
type Mode = "open" | "serve" | "attached";

const allCapabilities: ReadonlyArray<Capability> = ["values", "controls", "run", "edit", "execute"];

const modes: ReadonlyArray<{ key: Mode; label: string; detail: string }> = [
  {
    key: "open",
    label: "marimo-studio open",
    detail: "Studio starts marimo, holds editor credentials, and serves studio.lens.read.",
  },
  {
    key: "serve",
    label: "marimo-studio serve",
    detail: "Per-reader marimo hosts. serve strips edit from every reader grant and omits Lens.",
  },
  {
    key: "attached",
    label: "open (attached)",
    detail:
      "Attached to an existing marimo edit. Without editor credentials, widget and Lens operations are omitted.",
  },
];

// Mirrors `GRANTED_BY` in `marimo_studio/_host/grant.py` and `Access.check`
// in `marimo_studio/_gateway/protocol/grants.py`.
const grantedBy: Record<Capability, ReadonlyArray<string>> = {
  values: ["studio.value.read"],
  controls: ["studio.widget.read", "studio.widget.send"],
  run: ["runtime.start", "runtime.run", "runtime.interrupt", "runtime.cancel", "input.reply"],
  edit: ["notebook.edit", "notebook.save"],
  execute: ["runtime.execute"],
};

const upstreamStable: ReadonlyArray<string> = [
  "notebook.edit",
  "notebook.save",
  "runtime.start",
  "runtime.run",
  "runtime.execute",
  "runtime.interrupt",
  "runtime.cancel",
  "input.reply",
];

const mode = ref<Mode>("open");
const selected = ref<Array<Capability>>(["run", "controls", "values"]);
const group = useId();

const activeMode = computed(() => modes.find((entry) => entry.key === mode.value) ?? modes[0]);

const gatewayExtended = computed<ReadonlyArray<string>>(() => {
  if (mode.value === "open") {
    return ["studio.lens.read", "studio.value.read", "studio.widget.read", "studio.widget.send"];
  }
  if (mode.value === "serve") {
    return ["studio.value.read", "studio.widget.read", "studio.widget.send"];
  }
  return ["studio.value.read"];
});

const grantedOperations = computed<ReadonlySet<string>>(() => {
  const ops = new Set<string>();
  for (const capability of selected.value) {
    if (mode.value === "serve" && capability === "edit") {
      continue;
    }
    for (const op of grantedBy[capability]) {
      ops.add(op);
    }
  }
  if (ops.has("studio.widget.read") && ops.has("studio.widget.send")) {
    ops.add("studio.lens.read");
  }
  return ops;
});

interface OperationOutcome {
  readonly status: "allowed" | "403" | "501";
  readonly code: string;
  readonly reason: string;
}

const checkOperation = (operation: string): OperationOutcome => {
  const accepted =
    operation === "runtime.interrupt" || operation === "runtime.cancel"
      ? ["runtime.run", "runtime.execute"]
      : [operation];

  const isServed = (op: string): boolean =>
    upstreamStable.includes(op) || gatewayExtended.value.includes(op);

  if (!accepted.some(isServed)) {
    return {
      status: "501",
      code: "501 unsupported-operation",
      reason: "The gateway does not serve this operation in this mode.",
    };
  }
  if (!accepted.some((op) => grantedOperations.value.has(op))) {
    if (
      mode.value === "serve" &&
      (operation === "notebook.edit" || operation === "notebook.save")
    ) {
      return {
        status: "403",
        code: "403 forbidden",
        reason: "serve strips edit from every reader grant.",
      };
    }
    return {
      status: "403",
      code: "403 forbidden",
      reason: "Served by the gateway, but left out of this view's grant.",
    };
  }
  return {
    status: "allowed",
    code: operation === "studio.value.read" ? "200 OK" : "202 Accepted",
    reason: "Served by the gateway and allowed by the grant.",
  };
};

const advertisedOperations = computed<ReadonlyArray<string>>(() => {
  const candidates = [...upstreamStable, ...gatewayExtended.value];
  return candidates.filter((op) => checkOperation(op).status === "allowed");
});

const probes = computed(() =>
  [
    { operation: "studio.value.read", label: "Read a declared value" },
    { operation: "studio.widget.send", label: "Move a slider or widget" },
    { operation: "studio.lens.read", label: "Mount the Lens dock" },
    { operation: "runtime.run", label: "Run notebook cells" },
    { operation: "notebook.edit", label: "Edit a cell" },
    { operation: "runtime.execute", label: "Run arbitrary Python" },
  ].map((probe) => ({
    ...probe,
    outcome: checkOperation(probe.operation),
  })),
);
</script>

<template>
  <figure class="docs-figure grant-figure">
    <div class="docs-figure__section">
      <fieldset class="grant-figure__modes">
        <legend class="docs-figure__label">How Studio is running</legend>
        <label v-for="entry in modes" :key="entry.key">
          <input v-model="mode" type="radio" :name="`${group}-mode`" :value="entry.key" />
          <code>{{ entry.label }}</code>
        </label>
      </fieldset>
      <p class="grant-figure__mode-note">{{ activeMode.detail }}</p>
    </div>

    <div class="grant-figure__panes">
      <div class="docs-figure__section">
        <p class="docs-figure__label">View manifest (<code>view.toml</code>)</p>
        <div
          class="docs-figure__code grant-figure__toml"
          role="group"
          aria-label="view.toml capabilities"
        >
          <div>schema = 2</div>
          <div>provider = "marimo-studio/vanilla"</div>
          <div>capabilities = [</div>
          <label
            v-for="capability in allCapabilities"
            :key="capability"
            class="grant-figure__toggle"
            :class="{
              'is-off': !selected.includes(capability),
              'is-stripped':
                mode === 'serve' && capability === 'edit' && selected.includes(capability),
            }"
          >
            <input v-model="selected" type="checkbox" :value="capability" />
            <span>"{{ capability }}",</span>
            <small
              v-if="mode === 'serve' && capability === 'edit' && selected.includes(capability)"
            >
              stripped by serve
            </small>
          </label>
          <div>]</div>
        </div>
        <p class="grant-figure__streams-note">
          Event streams (<code>events</code> and <code>notebook.events</code>) stay open even with
          <code>capabilities = []</code>.
        </p>
      </div>

      <div class="docs-figure__section" aria-live="polite">
        <p class="docs-figure__label">
          Advertised <code>notebook.operations</code> ({{ advertisedOperations.length }})
        </p>
        <pre class="docs-figure__code">{{ JSON.stringify(advertisedOperations, null, 2) }}</pre>
      </div>
    </div>

    <div class="docs-figure__section grant-figure__probes" aria-live="polite">
      <p class="docs-figure__label">Gateway response for each request (501 checked before 403)</p>
      <table>
        <thead>
          <tr>
            <th scope="col">Operation</th>
            <th scope="col">Action</th>
            <th scope="col">Response</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="probe in probes" :key="probe.operation">
            <td><code>{{ probe.operation }}</code></td>
            <td>{{ probe.label }}</td>
            <td>
              <code class="grant-figure__status" :data-status="probe.outcome.status">
                {{ probe.outcome.code }}
              </code>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <figcaption>
      Toggle capabilities in <code>view.toml</code> or switch how Studio runs to see how the gateway
      rewrites <code>notebook.operations</code> and answers requests with 501 before 403.
    </figcaption>
  </figure>
</template>

<style scoped>
.grant-figure__modes {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  margin: 0;
  border: 0;
  padding: 0;
}

.grant-figure__modes legend {
  float: left;
  width: 100%;
  margin-bottom: 2px;
}

.grant-figure__modes label {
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

.grant-figure__modes label:hover {
  color: var(--vp-c-text-1);
}

.grant-figure__modes label:has(input:checked) {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-text-1);
}

.grant-figure__modes input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  margin: 0;
  opacity: 0;
  cursor: pointer;
}

.vp-doc .grant-figure__modes code,
.vp-doc .grant-figure .docs-figure__label code {
  padding: 0;
  background: transparent;
  color: inherit;
  font-size: inherit;
}

.vp-doc .grant-figure__mode-note {
  margin: 10px 0 0;
  color: var(--vp-c-text-2);
  font-size: 13px;
  line-height: 1.5;
}

.grant-figure__panes {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  border-top: 1px solid var(--vp-c-divider);
}

.grant-figure__panes > .docs-figure__section + .docs-figure__section {
  border-top: 0;
  border-left: 1px solid var(--vp-c-divider);
}

.grant-figure__toml {
  white-space: normal;
}

.grant-figure__toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-left: 2ch;
  cursor: pointer;
  touch-action: manipulation;
}

.grant-figure__toggle input {
  flex: none;
  width: 13px;
  height: 13px;
  margin: 0;
  accent-color: var(--vp-c-brand-1);
}

.grant-figure__toggle.is-off span {
  color: var(--vp-c-text-3);
  text-decoration: line-through;
}

.grant-figure__toggle.is-stripped span {
  color: var(--vp-c-warning-1);
  text-decoration: line-through;
}

.grant-figure__toggle small {
  color: var(--vp-c-text-2);
  font-family: var(--vp-font-family-base);
  font-size: 11.5px;
}

.vp-doc .grant-figure__streams-note {
  margin: 12px 0 0;
  color: var(--vp-c-text-2);
  font-size: 12.5px;
  line-height: 1.5;
}

.grant-figure__probes table {
  display: table;
  width: 100%;
  margin: 0;
  background: transparent;
}

.grant-figure__probes td {
  font-size: 13px;
  line-height: 1.55;
}

.grant-figure__probes tr:last-child td {
  border-bottom: 0;
}

.vp-doc .grant-figure__status {
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 12px;
  white-space: nowrap;
}

.vp-doc .grant-figure__status[data-status="allowed"] {
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
}

.vp-doc .grant-figure__status[data-status="403"] {
  background: var(--vp-c-danger-soft);
  color: var(--vp-c-danger-1);
}

.vp-doc .grant-figure__status[data-status="501"] {
  background: var(--vp-c-warning-soft);
  color: var(--vp-c-warning-1);
}

@media (max-width: 639px), (pointer: coarse) {
  .grant-figure__modes {
    gap: 8px;
  }

  .grant-figure__modes label {
    display: inline-flex;
    align-items: center;
    min-height: 40px;
    padding: 0 12px;
    font-size: 13px;
  }

  .grant-figure__toggle {
    min-height: 40px;
  }

  .grant-figure__toggle input {
    width: 16px;
    height: 16px;
  }
}

@media (max-width: 639px) {
  .grant-figure__panes {
    grid-template-columns: minmax(0, 1fr);
  }

  .grant-figure__panes > .docs-figure__section + .docs-figure__section {
    border-top: 1px solid var(--vp-c-divider);
    border-left: 0;
  }

  .grant-figure__probes table {
    display: block;
    overflow-x: auto;
  }
}
</style>
