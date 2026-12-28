/**
 * The notebook source a result host names for
 * [Lens](https://github.com/marimo-team/marimo-lens), the marimo widget that
 * hands a selected part of a page to a coding agent. Lens reads
 * `data-marimo-lens-cell-id` and `data-marimo-lens-selector` from a selected
 * element and records them as one of the selection's `sources`.
 *
 * An element names the source of what it shows and nothing while it shows
 * nothing. A `<marimo-cell>` element shows the cell's own output, so it also
 * names the cell in `data-marimo-lens-output-cell-id`, which marks the
 * element Lens captures as that cell's image. Other `data-marimo-lens-*`
 * attributes, such as an author's label, belong to the page.
 *
 * @module
 */

/** One notebook source, as Lens records it. */
export interface Source {
  /** The cell whose execution produced what the element shows. */
  readonly cellId: string;
  /** The value selector the element shows, or null for a whole cell. */
  readonly selector: string | null;
  /** Whether the element shows the cell's own output. */
  readonly output?: boolean | undefined;
}

type Attribute =
  | "data-marimo-lens-cell-id"
  | "data-marimo-lens-selector"
  | "data-marimo-lens-output-cell-id";

/** The Lens attributes of an element that shows `source`, null for each one it leaves out. */
export const attributes = (source: Source | null): Readonly<Record<Attribute, string | null>> => ({
  "data-marimo-lens-cell-id": source?.cellId ?? null,
  "data-marimo-lens-selector": source?.selector ?? null,
  "data-marimo-lens-output-cell-id": source?.output === true ? source.cellId : null,
});

const LABEL = "data-marimo-lens-label";

/** The label Studio last wrote on each element, so a label it did not write stays the author's. */
const labelled = new WeakMap<Element, string>();

/**
 * Write the Lens attributes of `source` on `element` and remove the ones it
 * leaves out. An attribute that already holds its value is left alone, so
 * Lens observes no change.
 *
 * `label`, when given, names the target in Lens's indicator while the
 * element shows `source`: a cell's name or a value's selector. A label the
 * page sets, before Studio's or after it, stays.
 */
export function mark(element: Element, source: Source | null, label?: string): void {
  for (const [name, value] of Object.entries(attributes(source))) {
    if (value === null) {
      element.removeAttribute(name);
    } else if (element.getAttribute(name) !== value) {
      element.setAttribute(name, value);
    }
  }
  if (label === undefined) {
    return;
  }
  const current = element.getAttribute(LABEL);
  if (current !== null && current !== labelled.get(element)) {
    labelled.delete(element);
    return;
  }
  if (source === null) {
    element.removeAttribute(LABEL);
    labelled.delete(element);
    return;
  }
  if (current !== label) {
    element.setAttribute(LABEL, label);
  }
  labelled.set(element, label);
}
