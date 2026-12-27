/**
 * Everything Studio uses from the source of marimo's frontend, which
 * `renderer.tsx` imports below `@/`. marimo publishes these modules as
 * unstable, so look here first when a newer release breaks the renderer.
 */

/** marimo's compiled stylesheet, from `@marimo-team/islands`. */
declare module "marimo.css";
/** The fonts of KaTeX, which that stylesheet leaves out. */
declare module "@/css/katex-fonts.css";

declare module "@/plugins/plugins" {
  /** Define marimo's custom elements. */
  export const initializePlugins: () => void;
}

declare module "@/components/editor/Output" {
  export const OutputRenderer: (props: {
    readonly message: {
      readonly channel: "output";
      readonly mimetype: string;
      readonly data: unknown;
    };
    readonly metadata?: unknown;
    readonly renderFallback?: () => import("react").ReactNode;
  }) => import("react").ReactNode;
}

declare module "@/components/ui/tooltip" {
  export const TooltipProvider: (props: {
    readonly children: import("react").ReactNode;
  }) => import("react").ReactNode;
}

declare module "@/theme/useTheme" {
  export const useTheme: () => { readonly theme: "light" | "dark" };
}

declare module "@/core/state/jotai" {
  export const store: ReturnType<typeof import("jotai").createStore>;
}

declare module "@/core/config/config" {
  export const userConfigAtom: import("jotai").PrimitiveAtom<{
    readonly display: { readonly theme: string };
  }>;
}

declare module "@/core/mode" {
  export const initialModeAtom: import("jotai").PrimitiveAtom<string>;
  export const viewStateAtom: import("jotai").PrimitiveAtom<{
    readonly mode: string;
    readonly cellAnchor: null;
  }>;
}

declare module "@/core/network/requests" {
  /** The requests of marimo's plugins that outputs make. */
  export interface Requests {
    readonly sendComponentValues: (request: {
      readonly objectIds: ReadonlyArray<string>;
      readonly values: ReadonlyArray<unknown>;
    }) => Promise<null>;
    readonly sendModelValue: (request: {
      readonly modelId: string;
      readonly message:
        | {
            readonly method: "update";
            readonly state: Readonly<Record<string, import("effect/Schema").Json>>;
            readonly bufferPaths: ReadonlyArray<ReadonlyArray<string | number>>;
          }
        | { readonly method: "custom"; readonly content: unknown };
      readonly buffers: ReadonlyArray<string>;
    }) => Promise<null>;
    readonly sendFunctionRequest: (request: {
      readonly functionCallId: string;
      readonly namespace: string;
      readonly functionName: string;
      readonly args: import("effect/Schema").Json;
    }) => Promise<null>;
  }
  export const requestClientAtom: import("jotai").PrimitiveAtom<Requests | null>;
}

declare module "@/core/kernel/RuntimeState" {
  export const RuntimeState: {
    readonly INSTANCE: {
      readonly start: (
        send: import("@/core/network/requests").Requests["sendComponentValues"],
      ) => void;
      readonly stop: () => void;
    };
  };
}

declare module "@/core/dom/events" {
  export const MarimoValueInputEvent: {
    readonly TYPE: "marimo-value-input";
    readonly create: () => CustomEvent<{ readonly element: HTMLElement }>;
  };
}

declare module "@/core/dom/ui-element" {
  export const getUIElementObjectId: (element: HTMLElement) => string | null;
}

declare module "@/core/dom/uiregistry" {
  export const UI_ELEMENT_REGISTRY: {
    readonly entries: Map<string, { readonly elements: Set<HTMLElement> }>;
    readonly has: (id: string) => boolean;
    readonly set: (id: string, value: unknown) => void;
    readonly lookupValue: (id: string) => unknown;
    readonly removeElementsByCell: (cell: string) => void;
    readonly broadcastMessage: (
      id: string,
      message: unknown,
      buffers: ReadonlyArray<DataView>,
    ) => void;
  };
}

declare module "@/core/functions/FunctionRegistry" {
  export const FUNCTIONS_REGISTRY: {
    readonly requests: ReadonlyMap<string, unknown>;
    readonly resolve: (id: string, result: unknown) => void;
    readonly reject: (id: string, reason: Error) => void;
  };
}

declare module "@/plugins/impl/anywidget/registry" {
  export const WIDGET_REGISTRY: { readonly delete: (id: string) => void };
  export const handleWidgetMessage: (
    registry: typeof WIDGET_REGISTRY,
    message: unknown,
  ) => Promise<void>;
}

declare module "@/utils/json/base64" {
  /** Read the buffers of a message to a control. */
  export const safeExtractSetUIElementMessageBuffers: (message: {
    readonly ui_element: string;
    readonly message: unknown;
    readonly buffers?: ReadonlyArray<string> | null;
  }) => ReadonlyArray<DataView>;
}

interface DocumentEventMap {
  /** A person changed a control. */
  "marimo-value-input": CustomEvent<{ readonly element: HTMLElement }>;
}
