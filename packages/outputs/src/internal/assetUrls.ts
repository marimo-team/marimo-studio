import type { Schema } from "effect";

import type { Media, Notification } from "./bundle.ts";

const ROOT_ASSET = /^\s*\/(?=@file\/|public\/)/;
const relative = (value: string) => value.replace(ROOT_ASSET, "./");

const urlAttributes = new Set(["href", "src", "poster", "data", "xlink:href"]);
const cssUrls = (value: string) =>
  value.replaceAll(/(url\(\s*["']?)\/(?=@file\/|public\/)/gi, "$1./");

const html = (value: string, document: Document) => {
  if (!/\/(?:@file|public)\//.test(value)) {
    return value;
  }
  const template = document.createElement("template");
  template.innerHTML = value;
  let changed = false;
  for (const element of template.content.querySelectorAll("*")) {
    for (const { name, value } of element.attributes) {
      let scoped = value;
      if (urlAttributes.has(name)) {
        scoped = relative(value);
      } else if (name === "srcset") {
        scoped = value.replaceAll(/(^|[,\s])\/(?=@file\/|public\/)/g, "$1./");
      } else if (name === "style") {
        scoped = cssUrls(value);
      } else if (element.localName.startsWith("marimo-") && name.startsWith("data-")) {
        // marimo's plugin attributes include JSON-encoded URLs. Keep virtual
        // files relative so the plugins' URL checks still recognize them.
        scoped = relative(value).replaceAll(/"\/(?=@file\/|public\/)/g, '"./');
      }
      if (scoped !== value) {
        changed = true;
        element.setAttribute(name, scoped);
      }
    }
    if (element.localName === "style") {
      const value = element.textContent;
      const scoped = cssUrls(value);
      if (scoped !== value) {
        changed = true;
        element.textContent = scoped;
      }
    }
  }
  return changed ? template.innerHTML : value;
};

/** Rebase root-relative notebook assets. The frame's `<base>` handles relative ones. */
export const scopedMedia = (media: Media, document: Document): Media => {
  const { mimetype, data } = media;
  switch (mimetype) {
    case "text/html":
    case "text/markdown":
    case "text/latex":
    case "image/svg+xml":
      return { ...media, data: html(data, document) };
    case "application/vnd.marimo+mimebundle":
    case "application/vnd.vegalite.v5+json":
    case "application/vnd.vega.v5+json":
    case "application/vnd.vegalite.v6+json":
    case "application/vnd.vega.v6+json": {
      if (!/\/(?:@file|public)\//.test(data)) {
        return media;
      }
      try {
        return {
          ...media,
          data: JSON.stringify(
            JSON.parse(data, (key, value: unknown) => {
              if (typeof value !== "string") {
                return value;
              }
              if (key === "url" || key === "src" || key === "href") {
                return relative(value);
              }
              if (!key.includes("/") || key === "application/vnd.marimo+mimebundle") {
                return value;
              }
              return scopedMedia({ mimetype: key, data: value }, document).data;
            }),
          ),
        };
      } catch {
        // The native renderer owns format errors.
        return media;
      }
    }
    default:
      return mimetype.startsWith("image/") || mimetype.startsWith("video/")
        ? { ...media, data: relative(data) }
        : media;
  }
};

const record = (value: Schema.Json | undefined): value is Readonly<Record<string, Schema.Json>> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export const scopedNotification = (notification: Notification, assetBase: URL): Notification => {
  if (!record(notification) || notification.op !== "model-lifecycle") {
    return notification;
  }
  const message = notification.message;
  if (!record(message)) {
    return notification;
  }
  const spec = message.esm_spec;
  if (!record(spec) || typeof spec.url !== "string") {
    return notification;
  }
  const path = relative(spec.url);
  const url = /^(?:\.\/)?public\//.test(path) ? new URL(path, assetBase).href : path;
  return url === spec.url
    ? notification
    : Object.assign({}, notification, {
        message: Object.assign({}, message, { esm_spec: Object.assign({}, spec, { url }) }),
      });
};
