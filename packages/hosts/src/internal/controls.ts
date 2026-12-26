/**
 * Resolve `set_controls` where no gateway does: the control a variable holds,
 * read from the HTML marimo renders for it, and whether a page shows it.
 *
 * @module
 */
import * as Problems from "@marimo-team/host-protocol/Problems";
import { valueKey } from "@marimo-team/marimo-export";
import { Option, Schema } from "effect";

type Json = Schema.Json;

/** A control a page can set. */
export interface Control {
  /** The id the runtime gave it, its `object-id`. */
  readonly id: string;
  /** The value its frontend sends for `value`, or undefined when it takes no such value. */
  readonly take: (value: Json) => Json | undefined;
}

/** A dropdown sends a list of the options it holds. A page names its option, or null for none. */
export const chosen = (option: Json): Json => (option === null ? [] : [option]);

const either =
  (choices: ReadonlyArray<Json>) =>
  (value: Json): Json | undefined => {
    const key = valueKey(value);
    return choices.some((choice) => valueKey(choice) === key) ? value : undefined;
  };

const between =
  (start: number, stop: number, step: number) =>
  (value: Json): Json | undefined => {
    if (typeof value !== "number" || value < start || value > stop) {
      return undefined;
    }
    const position = (value - start) / step;
    return Math.abs(position - Math.round(position)) <= 1e-6 ? value : undefined;
  };

const decode = Schema.decodeUnknownOption(Schema.fromJsonString(Schema.Json));

/** The JSON that marimo writes in a plugin's `data-*` attribute, or null without it. */
const parsed = (element: Element, name: string): Json =>
  Option.getOrNull(decode(element.getAttribute(`data-${name}`)));

const list = (value: Json): ReadonlyArray<Json> | undefined =>
  Array.isArray(value) ? value : undefined;

const taking = (plugin: Element): Control["take"] => {
  const any = (value: Json) => value;
  switch (plugin.localName) {
    case "marimo-checkbox":
    case "marimo-switch":
      return either([false, true]);
    case "marimo-dropdown": {
      const options = list(parsed(plugin, "options"));
      const none = parsed(plugin, "allow-select-none") === true ? [null] : [];
      const takes = options === undefined ? any : either([...options, ...none]);
      return (value) => {
        const option = takes(value);
        return option === undefined ? undefined : chosen(option);
      };
    }
    case "marimo-radio": {
      const options = list(parsed(plugin, "options"));
      const none = parsed(plugin, "initial-value") === null ? [null] : [];
      return options === undefined ? any : either([...options, ...none]);
    }
    case "marimo-slider":
    case "marimo-number": {
      const [start, stop, given] = ["start", "stop", "step"].map((name) => parsed(plugin, name));
      const step = given ?? (plugin.localName === "marimo-slider" ? 1 : null);
      return typeof start === "number" && typeof stop === "number" && typeof step === "number"
        ? between(start, stop, step)
        : any;
    }
    default:
      return any;
  }
};

/** The control `html` shows for the variable that holds it, or null when a page can set none there. */
export const controlIn = (html: string): Control | null => {
  const wrapper = new DOMParser().parseFromString(html, "text/html").body.firstElementChild;
  const plugin = wrapper?.firstElementChild;
  const id = wrapper?.localName === "marimo-ui-element" ? wrapper.getAttribute("object-id") : null;
  if (
    id === null ||
    plugin === null ||
    plugin === undefined ||
    plugin.localName === "marimo-file" ||
    parsed(plugin, "kind") === "password" ||
    parsed(plugin, "disabled") === true
  ) {
    return null;
  }
  return { id, take: taking(plugin) };
};

/** Whether `text`, an output a page shows, names the control `id`. */
export const mentions = (text: string, id: string): boolean =>
  /^[\w-]+$/.test(id) && new RegExp(`(?<![\\w-])${id}(?![\\w-])`).test(text);

/** The answer for a variable that holds no control the page shows. */
export const unshown = (controls: Readonly<Record<string, Json>>) =>
  Problems.ForbiddenProblem.make({
    detail: `This view shows no control named ${Object.keys(controls).join(" or ")}`,
  });
