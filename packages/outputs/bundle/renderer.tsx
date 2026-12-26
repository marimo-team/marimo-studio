/**
 * Studio's adapter for the output renderer and plugins of marimo's frontend
 * (Apache-2.0). `marimo.d.ts` declares what it uses from there.
 *
 * @module
 */
import type { ModelId } from "@marimo-studio/protocol/experimental/Widgets";
import type { ExtractAtomValue } from "jotai";
import type { ComponentProps } from "react";

import { Provider } from "jotai";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";

import * as Bundle from "../src/internal/bundle.ts";

import { OutputRenderer } from "@/components/editor/Output";
import { TooltipProvider } from "@/components/ui/tooltip";
import { userConfigAtom } from "@/core/config/config";
import { MarimoValueInputEvent } from "@/core/dom/events";
import { getUIElementObjectId } from "@/core/dom/ui-element";
import { UI_ELEMENT_REGISTRY } from "@/core/dom/uiregistry";
import { FUNCTIONS_REGISTRY } from "@/core/functions/FunctionRegistry";
import { RuntimeState } from "@/core/kernel/RuntimeState";
import { initialModeAtom, viewStateAtom } from "@/core/mode";
import { requestClientAtom } from "@/core/network/requests";
import { store } from "@/core/state/jotai";
import { handleWidgetMessage, WIDGET_REGISTRY } from "@/plugins/impl/anywidget/registry";
import { initializePlugins } from "@/plugins/plugins";
import { useTheme } from "@/theme/useTheme";
import { safeExtractSetUIElementMessageBuffers } from "@/utils/json/base64";
import "marimo.css";
import "@/css/katex-fonts.css";
import "./progress.css";

type Requests = NonNullable<ExtractAtomValue<typeof requestClientAtom>>;
type Mimetype = ComponentProps<typeof OutputRenderer>["message"]["mimetype"];
type ModelMessage = Parameters<typeof handleWidgetMessage>[1];
type ControlMessage = Parameters<typeof safeExtractSetUIElementMessageBuffers>[0];
type CallResult = Parameters<typeof FUNCTIONS_REGISTRY.resolve>[1];
type ControlId = Parameters<typeof UI_ELEMENT_REGISTRY.entries.get>[0];
type CallId = Parameters<typeof FUNCTIONS_REGISTRY.resolve>[0];

initializePlugins();
// A view page is a marimo app: outputs are not sanitized and mimebundles show
// their first member.
store.set(initialModeAtom, "read");
store.set(viewStateAtom, { mode: "read", cellAnchor: null });

const dark = matchMedia("(prefers-color-scheme: dark)");

/**
 * The page's theme, read as marimo reads an islands host: a `dark` or `light`
 * class or `data-theme` on `<body>` or `<html>`, then the root's computed
 * `color-scheme`, then the first opaque background's luminance. A dark system
 * preference alone leaves a light page light.
 */
const pageTheme = (page: Document): "light" | "dark" => {
  const elements = [page.body, page.documentElement];
  for (const element of elements) {
    for (const theme of ["dark", "light"] as const) {
      if (
        element.classList.contains(theme) ||
        element.classList.contains(`${theme}-mode`) ||
        element.classList.contains(`${theme}-theme`) ||
        element.dataset.theme === theme ||
        element.dataset.mode === theme
      ) {
        return theme;
      }
    }
  }
  const styles = elements.map((element) => page.defaultView?.getComputedStyle(element));
  const scheme = styles[0]?.colorScheme.split(/\s+/) ?? [];
  if (scheme.includes("dark")) return !scheme.includes("light") || dark.matches ? "dark" : "light";
  if (scheme.includes("light")) return "light";
  for (const style of styles) {
    const rgb = style?.backgroundColor.match(/[\d.]+/g)?.map(Number);
    if (rgb && (rgb.length === 3 || rgb[3] > 0)) {
      const [r, g, b] = rgb;
      return (r * 299 + g * 587 + b * 114) / 1000 < 128 ? "dark" : "light";
    }
  }
  return "light";
};

const followPage = (page: Document) => {
  const theme = pageTheme(page);
  if (store.get(userConfigAtom).display.theme === theme) return;
  store.set(userConfigAtom, (config) => ({ ...config, display: { ...config.display, theme } }));
};
let themeDocument = document;

const unavailable = () =>
  Promise.reject(new Error("This request needs marimo's editor."));

// Controls whose value a sent edit or the runtime set. Their registry entry
// outlives their elements, so a control that mounts again shows that value.
const followed = new Set<string>();

/** marimo's request client over `client`. Other requests reject. */
const requests = (client: Bundle.Client["send"], previous = new Map<string, unknown>()): Requests => {
  // marimo's plugins leave optional arguments `undefined`, which its own
  // transport drops when it serializes them. Requests here are JSON.
  const send: Bundle.Client["send"] = (request, key, previous) =>
    client(JSON.parse(JSON.stringify(request)) as Bundle.Request, key, previous);
  return new Proxy(
    {
      sendComponentValues: async ({ objectIds, values }) => {
        const sentAt = generation;
        const baseline = Object.fromEntries(
          objectIds.map((id) => {
            const value = previous.get(id);
            previous.delete(id);
            return [id, value];
          }),
        );
        await send(
          {
            kind: "set_values",
            values: Object.fromEntries(
              objectIds.map((id, index) => [id, values[index]]),
            ) as Bundle.ControlValues,
          },
          undefined,
          JSON.parse(JSON.stringify(baseline)) as Bundle.ControlValues,
        );
        if (sentAt === generation) {
          for (const id of objectIds) followed.add(id);
        }
        return null;
      },
      sendModelValue: async ({ modelId, message, buffers }) => {
        await send(
          {
            kind: "model",
            model_id: modelId as string as typeof ModelId.Type,
            message:
              message.method === "update"
                ? { kind: "update", state: message.state, buffer_paths: message.bufferPaths }
                : { kind: "custom", content: message.content as never },
            buffers,
          },
        );
        return null;
      },
      sendFunctionRequest: async ({ functionCallId, namespace, functionName, args }) => {
        await send({ kind: "invoke", namespace, name: functionName, args }, functionCallId);
        return null;
      },
    } satisfies Pick<
      Requests,
      "sendComponentValues" | "sendModelValue" | "sendFunctionRequest"
    > as Requests,
    {
      get: (target, key) =>
        typeof key === "string" ? (target[key as keyof Requests] ?? unavailable) : undefined,
    },
  );
};

const disconnected: Bundle.Client["send"] = () =>
  Promise.reject(new Error("The output renderer is not connected."));

// Views register their controls with the freshly hydrated registry after a reset.
let generation = 0;

function Rendered({ media }: { readonly media: Bundle.Media }) {
  const { theme } = useTheme();
  return (
    <Provider store={store}>
      <TooltipProvider>
        <div className={`marimo ${theme}`}>
          <OutputRenderer
            message={{ channel: "output", mimetype: media.mimetype as Mimetype, data: media.data }}
            metadata={media.metadata}
            renderFallback={() => <pre>{media.data}</pre>}
          />
        </div>
      </TooltipProvider>
    </Provider>
  );
}

const views = new Set<() => void>();

/** Apply one notification from the runtime's widgets to marimo's registries. */
const apply = async (notification: Bundle.Notification) => {
  const op = (notification as { readonly op?: unknown }).op;
  if (op === "send-ui-element-message") {
    const message = notification as ControlMessage;
    const id = message.ui_element as ControlId;
    const value = message.message as { readonly type?: unknown; readonly value?: unknown };
    if (value.type === "marimo-ui-value-update") {
      followed.add(id);
      if (!UI_ELEMENT_REGISTRY.has(id)) UI_ELEMENT_REGISTRY.set(id, value.value as never);
    }
    UI_ELEMENT_REGISTRY.broadcastMessage(
      id,
      message.message,
      safeExtractSetUIElementMessageBuffers(message),
    );
  } else if (op === "remove-ui-elements") {
    const cell = (notification as { readonly cell_id: string }).cell_id;
    for (const id of followed) if (id.startsWith(`${cell}-`)) followed.delete(id);
    UI_ELEMENT_REGISTRY.removeElementsByCell(cell as never);
  } else if (op === "model-lifecycle") {
    await handleWidgetMessage(WIDGET_REGISTRY, notification as ModelMessage);
  }
};

const connect: Bundle.Bundle["connect"] = (client) => {
  const page = client.themeDocument ?? document;
  themeDocument = page;
  const followTheme = () => followPage(page);
  const markers = new MutationObserver(followTheme);
  for (const element of [page.body, page.documentElement]) {
    markers.observe(element, {
      attributes: true,
      attributeFilter: ["class", "data-theme", "data-mode", "style"],
    });
  }
  dark.addEventListener("change", followTheme);
  // The registry replaces its value when the input event bubbles. Capture the
  // pre-edit value first so even a control absent from a read can roll back.
  const previous = new Map<string, unknown>();
  const capture = (event: ReturnType<typeof MarimoValueInputEvent.create>) => {
    const id = getUIElementObjectId(event.detail.element);
    if (id !== null && UI_ELEMENT_REGISTRY.has(id)) {
      previous.set(id, UI_ELEMENT_REGISTRY.lookupValue(id));
    }
  };
  document.addEventListener(MarimoValueInputEvent.TYPE, capture, true);
  const connected = requests(client.send, previous);
  store.set(requestClientAtom, connected);
  RuntimeState.INSTANCE.start(connected.sendComponentValues);
  const opened = new Set<string>();
  const rejectCalls = () => {
    for (const id of [...FUNCTIONS_REGISTRY.requests.keys()]) {
      FUNCTIONS_REGISTRY.reject(id, new Error("The runtime's widget channel closed."));
    }
  };
  const clear = () => {
    for (const id of opened) WIDGET_REGISTRY.delete(id as never);
    opened.clear();
    followed.clear();
    previous.clear();
    UI_ELEMENT_REGISTRY.entries.clear();
    rejectCalls();
  };
  return {
    apply: (notification) => {
      const model = notification as { readonly op?: unknown; readonly model_id?: unknown };
      if (model.op === "model-lifecycle" && typeof model.model_id === "string") {
        opened.add(model.model_id);
      }
      return apply(notification);
    },
    resolve: (call, result) =>
      FUNCTIONS_REGISTRY.resolve(call as CallId, result as CallResult),
    rejectCalls,
    clear: () => {
      clear();
      generation += 1;
    },
    refresh: () =>
      flushSync(() => {
        for (const rerender of views) rerender();
      }),
    disconnect: () => {
      markers.disconnect();
      document.removeEventListener(MarimoValueInputEvent.TYPE, capture, true);
      dark.removeEventListener("change", followTheme);
      themeDocument = document;
      clear();
      RuntimeState.INSTANCE.stop();
      store.set(requestClientAtom, requests(disconnected));
    },
  };
};

const render: Bundle.Bundle["render"] = (root, media) => {
  // Page stylesheets may finish loading after this module runs.
  followPage(themeDocument);
  const react = createRoot(root);
  let shown = media;
  const rerender = () => react.render(<Rendered key={generation} media={shown} />);
  views.add(rerender);
  rerender();
  return {
    update: (next) => {
      shown = next;
      rerender();
    },
    unmount: () => {
      views.delete(rerender);
      const controls = [...root.querySelectorAll("marimo-ui-element[object-id]")];
      react.unmount();
      // Drop this view's elements, which their own disconnect may not have
      // done yet. An entry left without elements goes too, unless the
      // runtime holds its value.
      for (const control of controls) {
        const id = control.getAttribute("object-id") as ControlId;
        const entry = UI_ELEMENT_REGISTRY.entries.get(id);
        if (entry === undefined) continue;
        entry.elements.delete(control.firstElementChild as HTMLElement);
        if (entry.elements.size === 0 && !followed.has(id)) UI_ELEMENT_REGISTRY.entries.delete(id);
      }
    },
  };
};

export const bundle: Bundle.Bundle = { connect, render };

// A module script runs in its iframe's realm. Its load event carries no exports.
document.querySelector(`script[${Bundle.ENTRY_ATTRIBUTE}]`)?.dispatchEvent(
  new CustomEvent(Bundle.READY, { detail: bundle }),
);
