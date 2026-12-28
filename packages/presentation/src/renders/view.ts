import type { RenderDiagnostic, RenderFileRecord, RenderRecord } from "../api.ts";
import type { RenderSurface } from "./regions.ts";

import { openPdf } from "./pdf.ts";
import { REGION_SLOT } from "./regions.ts";

interface Presented {
  readonly element: HTMLElement;
  readonly surfaces: ReadonlyArray<RenderSurface>;
  resize(width: number): void;
  destroy(): void;
}

const PAGE_WIDTH = 920;
const PAGE_GUTTER = 24;
// At or below this content width pages run edge to edge and the toolbar
// actions grow to thumb size.
const NARROW = 640;
const DESK = "color-mix(in srgb, CanvasText 7%, Canvas)";

// Toolbar links take a thumb in a narrow container and on any touch screen,
// such as a phone held sideways.
const THUMB_LINKS = `.toolbar a:not([hidden]) { display: inline-flex; align-items: center; min-height: 44px;
    padding: 0 16px; border: 1px solid color-mix(in srgb, CanvasText 18%, transparent);
    border-radius: 8px; background: Canvas; color: CanvasText; font-size: 15px; font-weight: 500;
    text-decoration: none; touch-action: manipulation; }`;

const STYLE = `
:host { display: block; container-type: inline-size; }
:host([hidden]) { display: none; }
.regions { position: relative; z-index: 1; height: 0; }
.toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: flex-end;
  min-height: 1.4em; padding: 10px ${PAGE_GUTTER}px; font: 12px/1.4 system-ui, sans-serif;
  color: color-mix(in srgb, CanvasText 68%, transparent); }
.toolbar [role="status"] { margin-right: auto; }
.toolbar a { color: inherit; text-underline-offset: 3px; }
.toolbar a:hover { color: CanvasText; }
.toolbar a[hidden] { display: none; }
.problems { display: flow-root; padding: 0 ${PAGE_GUTTER}px; font: 13px/1.5 system-ui, sans-serif; }
.problems article { margin-bottom: 10px; padding: 8px 12px; color: CanvasText;
  background: color-mix(in srgb, #b42318 10%, Canvas); }
.problems article.warning { background: color-mix(in srgb, #be791b 14%, Canvas); }
.problems p { margin: 0; }
.problems .hint, .problems .source { color: color-mix(in srgb, CanvasText 66%, transparent); }
.content > :is(img, video) { display: block; max-width: 100%; height: auto; margin: 0 auto; }
.content[hidden] { display: none; }
.content > audio { display: block; width: 100%; }
.content > iframe { display: block; width: 100%; min-height: 480px; border: 0; }
.content > .note { margin: 0; padding: 0 ${PAGE_GUTTER}px 12px; font: 13px/1.5 system-ui, sans-serif; }
.pages { display: grid; grid-template-columns: minmax(0, ${PAGE_WIDTH}px); justify-content: center;
  gap: ${PAGE_GUTTER}px; padding: ${PAGE_GUTTER}px; background: ${DESK}; }
/* Pages lie on one desk with the toolbar and problems above them, which line
   up with the page column. */
:is(.toolbar, .problems):has(~ .content .pages) { background: ${DESK};
  padding-inline: max(${PAGE_GUTTER}px, calc((100% - ${PAGE_WIDTH}px) / 2)); }
.page { position: relative; width: 100%; justify-self: center; background: white;
  box-shadow: 0 1px 3px rgb(0 0 0 / 0.16), 0 0 0 1px rgb(0 0 0 / 0.05); }
.page canvas { display: block; width: 100%; height: 100%; }
@container (max-width: ${NARROW}px) {
  .toolbar { gap: 8px; padding: 8px 12px; font-size: 13px; }
  :is(.toolbar, .problems):has(~ .content .pages) { padding-inline: 12px; }
  ${THUMB_LINKS}
  .problems { padding-inline: 12px; }
  .pages { gap: 12px; padding: 12px 0; }
}
@media (pointer: coarse) {
  ${THUMB_LINKS}
}
.textLayer { position: absolute; inset: 0; overflow: clip; line-height: 1; text-align: initial;
  transform-origin: 0 0; --min-font-size: 1; --scale-round-x: 1px; --scale-round-y: 1px;
  --text-scale-factor: calc(var(--total-scale-factor) * var(--min-font-size));
  --min-font-size-inv: calc(1 / var(--min-font-size)); }
.textLayer :is(span, br) { color: transparent; position: absolute; white-space: pre; cursor: text;
  transform-origin: 0% 0%; }
.textLayer > :not(.markedContent), .textLayer .markedContent span:not(.markedContent) {
  --font-height: 0; font-size: calc(var(--text-scale-factor) * var(--font-height));
  --scale-x: 1; --rotate: 0deg;
  transform: rotate(var(--rotate)) scaleX(var(--scale-x)) scale(var(--min-font-size-inv)); }
.textLayer .markedContent { display: contents; }
`;

const fileName = (path: string): string => path.split("/").at(-1) ?? path;

const majorType = (mediaType: string): string => mediaType.split("/", 1)[0] ?? "";

const presentable = (file: RenderFileRecord): boolean =>
  file.mediaType === "application/pdf" ||
  file.mediaType === "text/html" ||
  ["image", "video", "audio"].includes(majorType(file.mediaType));

const presentPdf = async (
  file: RenderFileRecord,
  width: number,
  signal: AbortSignal,
): Promise<Presented> => {
  const response = await fetch(file.url, { signal });
  if (!response.ok) {
    throw new Error(`${fileName(file.path)} could not be loaded (${response.status}).`);
  }
  const pages = await openPdf(new Uint8Array(await response.arrayBuffer()), width, signal);
  const element = document.createElement("div");
  element.className = "pages";
  element.append(...pages.pages);
  return {
    element,
    surfaces: pages.pages.map((page, index) => ({
      element: page,
      file: file.path,
      page: index + 1,
    })),
    resize: (layout) => pages.resize(layout),
    destroy: () => pages.destroy(),
  };
};

const presentImage = async (file: RenderFileRecord, alt: string): Promise<Presented> => {
  const image = document.createElement("img");
  image.alt = alt;
  image.src = file.url;
  // Decoding first keeps the previous bundle on screen until this one paints.
  await image.decode();
  return {
    element: image,
    surfaces: [{ element: image, file: file.path, page: null }],
    resize: () => {},
    destroy: () => {},
  };
};

const presentMedia = (file: RenderFileRecord, poster: RenderFileRecord | undefined): Presented => {
  const media = document.createElement(majorType(file.mediaType) === "video" ? "video" : "audio");
  media.controls = true;
  media.preload = "metadata";
  // The file route serves byte ranges, so the browser seeks without loading
  // the whole file.
  media.src = file.url;
  if (media instanceof HTMLVideoElement && poster) {
    media.poster = poster.url;
  }
  return {
    element: media,
    surfaces:
      media instanceof HTMLVideoElement
        ? [{ element: media, file: file.path, page: null, poster: poster?.path }]
        : [],
    resize: () => {},
    destroy: () => {
      media.removeAttribute("src");
      media.load();
    },
  };
};

const presentHtml = (file: RenderFileRecord, title: string): Presented => {
  const frame = document.createElement("iframe");
  // An opaque origin keeps generated HTML away from the page and its
  // projection authority.
  frame.setAttribute("sandbox", "allow-scripts");
  frame.title = title;
  frame.src = file.url;
  return { element: frame, surfaces: [], resize: () => {}, destroy: () => {} };
};

const presentFile = (
  file: RenderFileRecord,
  record: RenderRecord,
  poster: RenderFileRecord | undefined,
  width: number,
  signal: AbortSignal,
): Promise<Presented> | Presented => {
  if (file.mediaType === "application/pdf") {
    return presentPdf(file, width, signal);
  }
  if (file.mediaType === "text/html") {
    return presentHtml(file, record.render);
  }
  if (majorType(file.mediaType) === "image") {
    return presentImage(file, record.render);
  }
  return presentMedia(file, poster);
};

const presentNote = (main: RenderFileRecord): Presented => {
  const note = document.createElement("p");
  note.className = "note";
  note.textContent = `${fileName(main.path)} is ready to download.`;
  return { element: note, surfaces: [], resize: () => {}, destroy: () => {} };
};

/**
 * Show a render's main file by its media type: PDF pages, an image, a video
 * with its preview as poster, audio, or HTML in a sandboxed frame. Another
 * main file shows its preview when it has a presentable one, and the toolbar
 * always links the main file for download.
 */
const present = async (
  record: RenderRecord,
  width: number,
  signal: AbortSignal,
): Promise<Presented> => {
  const file = (path: string | null) =>
    path === null ? undefined : record.files.find((item) => item.path === path);
  const main = file(record.main);
  if (!main) {
    throw new Error(`The bundle has no main file ${JSON.stringify(record.main)}.`);
  }
  const preview = file(record.preview);
  const poster = preview && majorType(preview.mediaType) === "image" ? preview : undefined;
  if (presentable(main)) {
    return presentFile(main, record, poster, width, signal);
  }
  if (preview && presentable(preview)) {
    return presentFile(preview, record, undefined, width, signal);
  }
  return presentNote(main);
};

/**
 * The toolbar, problems list, and content of one render element's shadow root.
 *
 * Markup a page places inside the element replaces the stock presentation, and
 * the page presents the files from the host's render record itself. The
 * stock content stays outside the slot, so a capture of the element draws it.
 * Region layers from the host's light DOM render above both through the
 * regions slot.
 */
export class RenderView {
  private readonly root: ShadowRoot;
  private readonly status = document.createElement("span");
  private readonly open = document.createElement("a");
  private readonly download = document.createElement("a");
  private readonly problems = document.createElement("div");
  private readonly slot = document.createElement("slot");
  private readonly content = document.createElement("div");
  private readonly regions = document.createElement("div");
  private shown?: Presented;
  private shownBundle?: string;
  private requested?: RenderRecord;
  // Advances with each show, so a slow presentation never replaces a newer one.
  private showing = 0;

  /** `presented` runs after markup added to or removed from the host swaps the presentation. */
  constructor(root: ShadowRoot, presented: () => void) {
    this.root = root;
    const style = document.createElement("style");
    style.textContent = STYLE;
    const toolbar = document.createElement("div");
    toolbar.className = "toolbar";
    toolbar.setAttribute("part", "toolbar");
    this.status.setAttribute("role", "status");
    // A phone opens a PDF in its own viewer, which zooms and searches it.
    this.open.textContent = "Open";
    this.open.target = "_blank";
    this.open.rel = "noopener";
    this.open.hidden = true;
    this.open.setAttribute("part", "open");
    this.download.textContent = "Download";
    this.download.hidden = true;
    this.download.setAttribute("part", "download");
    toolbar.append(this.status, this.open, this.download);
    this.problems.className = "problems";
    this.problems.setAttribute("part", "problems");
    this.problems.setAttribute("role", "alert");
    this.content.className = "content";
    this.content.setAttribute("part", "content");
    this.regions.className = "regions";
    const regionSlot = document.createElement("slot");
    regionSlot.name = REGION_SLOT;
    this.regions.append(regionSlot);
    // Markup added to or removed from the host switches the presentation.
    this.slot.addEventListener("slotchange", () => {
      this.content.hidden = this.pagePresents();
      if (this.requested) {
        this.show(this.requested, new AbortController().signal).then(presented, () => undefined);
      }
    });
    root.replaceChildren(style, toolbar, this.problems, this.regions, this.content, this.slot);
  }

  setStatus(text: string): void {
    this.status.textContent = text;
  }

  /**
   * Swap in `record` once its content is ready. Keeps the painted bundle when
   * it is the same, and presents nothing while the page supplies markup.
   */
  async show(record: RenderRecord, signal: AbortSignal): Promise<void> {
    const showing = ++this.showing;
    this.requested = record;
    this.link(record);
    if (this.pagePresents()) {
      this.clear();
      return;
    }
    if (this.shown && this.shownBundle === record.bundle) {
      return;
    }
    const shown = await present(record, this.width(), signal);
    if (signal.aborted || showing !== this.showing) {
      shown.destroy();
      signal.throwIfAborted();
      return;
    }
    this.shown?.destroy();
    this.shown = shown;
    this.shownBundle = record.bundle;
    this.content.replaceChildren(shown.element);
  }

  /** Return whether the element holds markup that presents the files, which may be text. */
  private pagePresents(): boolean {
    return this.slot
      .assignedNodes()
      .some((node) => node.nodeType !== Node.TEXT_NODE || node.textContent?.trim());
  }

  private link(record: RenderRecord): void {
    const main = record.files.find((item) => item.path === record.main);
    this.download.hidden = main === undefined;
    this.open.hidden = main?.mediaType !== "application/pdf";
    if (main) {
      this.open.href = main.url;
      this.download.href = main.url;
      this.download.download = fileName(main.path);
    }
  }

  showProblems(diagnostics: ReadonlyArray<RenderDiagnostic>): void {
    this.problems.replaceChildren(
      ...diagnostics.map((diagnostic) => {
        const article = document.createElement("article");
        article.className = diagnostic.severity;
        const message = document.createElement("p");
        message.textContent = diagnostic.message;
        article.append(message);
        if (diagnostic.source) {
          const source = document.createElement("p");
          source.className = "source";
          source.textContent = `${diagnostic.source.path}:${diagnostic.source.line}`;
          article.append(source);
        }
        if (diagnostic.hint) {
          const hint = document.createElement("p");
          hint.className = "hint";
          hint.textContent = diagnostic.hint;
          article.append(hint);
        }
        return article;
      }),
    );
  }

  resize(): void {
    this.shown?.resize(this.width());
  }

  observedElement(): HTMLElement {
    return this.content;
  }

  /** The element region layers are placed against, at the top of the element. */
  regionAnchor(): HTMLElement {
    return this.regions;
  }

  /** The surfaces of the stock presentation, or none while the page presents. */
  surfaces(): ReadonlyArray<RenderSurface> {
    return this.shown?.surfaces ?? [];
  }

  /**
   * Remove the presentation and its controls and forget the record. The
   * shadow root keeps a bare slot, so an element that shows a value next shows
   * its own content alone.
   */
  destroy(): void {
    this.requested = undefined;
    this.showing += 1;
    this.clear();
    this.root.replaceChildren(document.createElement("slot"));
  }

  private clear(): void {
    this.shown?.destroy();
    this.shown = undefined;
    this.shownBundle = undefined;
    this.content.replaceChildren();
  }

  private width(): number {
    const available = this.content.clientWidth;
    if (available <= 0) {
      return PAGE_WIDTH;
    }
    return Math.min(PAGE_WIDTH, available - (available <= NARROW ? 0 : 2 * PAGE_GUTTER));
  }
}
