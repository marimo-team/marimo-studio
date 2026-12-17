/**
 * The `static` output renderer: notebook output media as plain DOM, without
 * marimo's frontend.
 *
 * It shows `text/plain` and `application/json` as preformatted text,
 * `text/html` and `text/markdown` as HTML (the host sends HTML for both),
 * `image/*` as an image at the size its metadata gives, or its natural size,
 * and `application/vnd.marimo+mimebundle` through the
 * best member it can show. Controls and widgets in marimo's HTML, such as
 * `<marimo-slider>`, stay inert: the mount element gets `data-marimo-inert`.
 * Other media types show a note that names the type, with the same marker.
 *
 * @module
 */
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import { MediaMetadata } from "@marimo-studio/protocol/experimental/Values";
import { Effect, Layer, Option, Schema } from "effect";

/** Marks a mount whose output needs marimo's renderer to become interactive. */
export const INERT_ATTRIBUTE = "data-marimo-inert";

const MIMEBUNDLE = "application/vnd.marimo+mimebundle";
// A mimebundle's display sizes, by media type, as marimo writes them.
const METADATA = "__metadata__";
// The order a mimebundle member is chosen in, best first.
const PREFERENCE = [
  "text/html",
  "text/markdown",
  "image/svg+xml",
  "image/png",
  "image/jpeg",
  "image/gif",
  "image/webp",
  "application/json",
  "text/plain",
];
const MARIMO_ELEMENT = /<marimo-[a-z]/i;

type Media = OutputRenderer.Media;

const preformatted = (text: string) => {
  const pre = document.createElement("pre");
  pre.textContent = text;
  return pre;
};

const imageSource = ({ mimetype, data }: Media) => {
  if (data.startsWith("data:")) {
    return data;
  }
  if (mimetype === "image/svg+xml" && data.trimStart().startsWith("<")) {
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(data)}`;
  }
  return `data:${mimetype};base64,${data}`;
};

const prettyJson = (data: string) => {
  try {
    return JSON.stringify(JSON.parse(data), null, 2);
  } catch {
    return data;
  }
};

const decodeBundle = Schema.decodeUnknownOption(
  Schema.fromJsonString(Schema.Record(Schema.String, Schema.Json)),
);
const decodeSizes = Schema.decodeUnknownOption(Schema.Record(Schema.String, Schema.Unknown));
const decodeSize = Schema.decodeUnknownOption(MediaMetadata);
const isText = Schema.is(Schema.String);

/**
 * The member of a mimebundle to show, or null when it has none this renderer
 * shows. The member keeps the display size the bundle's `__metadata__` gives
 * its media type.
 */
const bundleMember = (data: string): Media | null => {
  const bundle = decodeBundle(data);
  if (bundle._tag === "None") {
    return null;
  }
  const sizes = Option.getOrUndefined(decodeSizes(bundle.value[METADATA]));
  for (const mimetype of PREFERENCE) {
    const member = bundle.value[mimetype];
    if (member === undefined || member === null) {
      continue;
    }
    return {
      mimetype,
      data: isText(member) ? member : JSON.stringify(member),
      metadata: Option.getOrUndefined(decodeSize(sizes?.[mimetype])),
    };
  }
  return null;
};

const show = (element: HTMLElement, media: Media): void => {
  element.removeAttribute(INERT_ATTRIBUTE);
  const { mimetype, data } = media;
  if (mimetype === MIMEBUNDLE) {
    const member = bundleMember(data);
    if (member !== null) {
      return show(element, member);
    }
  } else if (mimetype === "text/html" || mimetype === "text/markdown") {
    // Notebook output is the notebook author's own content, so it is
    // inserted as HTML, as marimo's editor does.
    element.innerHTML = data;
    if (MARIMO_ELEMENT.test(data)) {
      element.setAttribute(INERT_ATTRIBUTE, "");
    }
    return;
  } else if (mimetype.startsWith("image/")) {
    const image = document.createElement("img");
    image.alt = "";
    image.src = imageSource(media);
    if (media.metadata !== undefined) {
      image.width = media.metadata.width;
      image.height = media.metadata.height;
    }
    element.replaceChildren(image);
    return;
  } else if (mimetype === "application/json") {
    element.replaceChildren(preformatted(prettyJson(data)));
    return;
  } else if (mimetype === "text/plain") {
    element.replaceChildren(preformatted(data));
    return;
  }
  const note = document.createElement("p");
  note.textContent = `This output (${mimetype}) needs marimo's renderer.`;
  element.replaceChildren(note);
  element.setAttribute(INERT_ATTRIBUTE, "");
};

export const make = Effect.succeed(
  OutputRenderer.Service.of({
    mount: (element, media) =>
      Effect.acquireRelease(
        Effect.sync(() => {
          show(element, media);
          return { replace: (next: Media) => Effect.sync(() => show(element, next)) };
        }),
        () =>
          Effect.sync(() => {
            element.replaceChildren();
            element.removeAttribute(INERT_ATTRIBUTE);
          }),
      ),
  }),
);

export const layer: Layer.Layer<OutputRenderer.Service> = Layer.effect(
  OutputRenderer.Service,
  make,
);
