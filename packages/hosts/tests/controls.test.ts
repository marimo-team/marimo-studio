// @vitest-environment jsdom
import type { Schema } from "effect";

import { describe, expect, test } from "vite-plus/test";

import { controlIn, mentions } from "../src/internal/controls.ts";

const control = (plugin: string, data: Readonly<Record<string, Schema.Json>>) => {
  const wrapper = document.createElement("marimo-ui-element");
  wrapper.setAttribute("object-id", "Hbol-0");
  const element = document.createElement(plugin);
  for (const [name, value] of Object.entries(data)) {
    element.setAttribute(`data-${name}`, JSON.stringify(value));
  }
  wrapper.append(element);
  return controlIn(wrapper.outerHTML);
};

describe("the control a variable holds", () => {
  test.each([
    ["marimo-slider", { start: 0, stop: 10, step: 2 }, 4, 4],
    ["marimo-slider", { start: 0, stop: 10, step: 2 }, 3, undefined],
    ["marimo-slider", { start: 0, stop: 10 }, 11, undefined],
    ["marimo-checkbox", {}, true, true],
    ["marimo-checkbox", {}, "yes", undefined],
    ["marimo-radio", { options: ["a", "b"], "initial-value": "a" }, "b", "b"],
    ["marimo-radio", { options: ["a", "b"], "initial-value": "a" }, null, undefined],
    ["marimo-dropdown", { options: ["North", "South"] }, "South", ["South"]],
    ["marimo-dropdown", { options: ["North"], "allow-select-none": true }, null, []],
    ["marimo-dropdown", { options: ["North"] }, "West", undefined],
    ["marimo-text", {}, "any text", "any text"],
  ])("%s with %o sends %o as %o", (plugin, data, value, sent) => {
    const found = control(plugin, data);
    expect(found?.id).toBe("Hbol-0");
    expect(found?.take(value)).toEqual(sent);
  });

  test("a page can set no password, disabled control, or file", () => {
    expect(control("marimo-text", { kind: "password" })).toBeNull();
    expect(control("marimo-slider", { disabled: true })).toBeNull();
    expect(control("marimo-file", {})).toBeNull();
    expect(controlIn("<p>42</p>")).toBeNull();
    expect(controlIn("42")).toBeNull();
  });

  test("an output names a control by its whole id", () => {
    expect(mentions("<x object-id='Hbol-1'>", "Hbol-1")).toBe(true);
    expect(mentions("<x object-id='Hbol-12'>", "Hbol-1")).toBe(false);
    expect(mentions("<x object-id='aHbol-1'>", "Hbol-1")).toBe(false);
  });
});
