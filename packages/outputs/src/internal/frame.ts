import { Effect } from "effect";

import { LoadError } from "./load.ts";

/** A browser document for marimo's custom elements, portals, and widget code. */
export const open = Effect.fnUntraced(function* (element: HTMLElement, assetBase: URL) {
  const page = element.ownerDocument;
  const frame = yield* Effect.acquireRelease(
    Effect.sync(() => {
      const frame = page.createElement("iframe");
      frame.title = "Notebook output";
      frame.style.cssText = "display:block; width:100%; min-width:0; height:0; border:0";
      element.append(frame);
      return frame;
    }),
    (frame) => Effect.sync(() => frame.remove()),
  );
  const document = frame.contentDocument;
  if (document === null || assetBase.origin !== page.location?.origin) {
    return yield* LoadError.make({
      url: assetBase.href,
      message: "The notebook output needs a connected frame and a same-origin asset directory.",
    });
  }
  const base = document.createElement("base");
  base.href = assetBase.href;
  base.target = "_blank";
  document.head.append(base);
  document.documentElement.style.cssText = "margin:0; overflow:hidden";
  document.body.style.cssText = "margin:0; display:flow-root";
  return { document, frame };
});

export const followLayout = (
  frame: HTMLIFrameElement,
  container: HTMLElement,
  element: HTMLElement,
) => {
  const page = frame.ownerDocument;
  const host = frame.contentDocument?.documentElement;
  const parent = page.defaultView;
  if (host === undefined || parent === null) {
    return;
  }

  let previous = new Set<string>();
  const theme = () => {
    const styles = parent.getComputedStyle(element);
    const properties = new Set([...styles].filter((name) => name.startsWith("--marimo-cell-")));
    for (const name of ["color", "color-scheme", "font-family", "direction"]) {
      properties.add(name);
    }
    for (const name of properties) {
      host.style.setProperty(name, styles.getPropertyValue(name));
    }
    for (const name of previous) {
      if (!properties.has(name)) {
        host.style.removeProperty(name);
      }
    }
    previous = properties;
    host.style.fontSize = parent.getComputedStyle(page.documentElement).fontSize;
  };

  const markers = new MutationObserver(theme);
  let ancestor: Node | null = element;
  while (ancestor !== null) {
    if (ancestor instanceof Element) {
      markers.observe(ancestor, {
        attributes: true,
        attributeFilter: ["class", "data-theme", "data-mode", "style", "dir"],
      });
    }
    ancestor = ancestor instanceof ShadowRoot ? ancestor.host : ancestor.parentNode;
  }

  const preferred = parent.matchMedia("(prefers-color-scheme: dark)");
  preferred.addEventListener("change", theme);
  const hostSize = new ResizeObserver(theme);
  hostSize.observe(element);
  theme();
  const body = frame.contentDocument?.body;
  const view = frame.contentWindow;
  // marimo's menus and tooltips portal into the frame's body, outside
  // `container`. While one is open the frame extends over the content after
  // it, so the page keeps its layout and the overlay is not clipped.
  const overlayBottom = (element: Element): number => {
    const rect = element.getBoundingClientRect();
    if (rect.width > 0 || rect.height > 0) {
      return rect.bottom + (view?.scrollY ?? 0);
    }
    return Math.max(0, ...Array.from(element.children, overlayBottom));
  };
  const measure = () => {
    // Measure the output itself. The iframe's document height is at least the
    // viewport height, even after its output shrinks.
    const height = Math.ceil(
      Math.max(container.getBoundingClientRect().height, container.scrollHeight),
    );
    const bottoms = Array.from(body?.children ?? [], (child) =>
      child === container ? 0 : overlayBottom(child),
    );
    const overhang = Math.max(0, Math.ceil(Math.max(0, ...bottoms)) - height);
    frame.style.height = `${height + overhang}px`;
    frame.style.marginBottom = overhang > 0 ? `${-overhang}px` : "";
    frame.style.position = overhang > 0 ? "relative" : "";
    frame.style.zIndex = overhang > 0 ? "1" : "";
  };
  const size = new ResizeObserver(measure);
  size.observe(container);
  const overlays = new MutationObserver(measure);
  if (body !== undefined) {
    overlays.observe(body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["style", "data-state"],
    });
    body.addEventListener("animationend", measure);
    body.addEventListener("transitionend", measure);
  }

  return () => {
    size.disconnect();
    overlays.disconnect();
    body?.removeEventListener("animationend", measure);
    body?.removeEventListener("transitionend", measure);
    hostSize.disconnect();
    preferred.removeEventListener("change", theme);
    markers.disconnect();
  };
};
