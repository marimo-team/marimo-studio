import type * as Api from "@marimo-studio/protocol/Workspace";

import * as View from "@marimo-studio/protocol/View";
import { useCallback, useMemo, useState } from "react";

import type { SettingValue, Starter } from "../State.ts";

import { preferredStarterId } from "./starters.ts";

/** What view names Studio accepts: a lowercase letter, then letters, digits, and hyphens. */
export const VIEW_NAME_PATTERN = String.raw`[a-z][a-z0-9\-]*`;
export const VIEW_NAME_MAX_BYTES = 238;
const viewName = new RegExp(`^${VIEW_NAME_PATTERN}$`);

/** Whether Studio accepts `name` as a view name, as far as the shell can tell. */
export const isViewName = (name: string): boolean =>
  viewName.test(name) && new TextEncoder().encode(name).byteLength <= VIEW_NAME_MAX_BYTES;

type Mutable<T> = { -readonly [Key in keyof T]: T[Key] };

/** Everything a person chooses in the New view dialog before Studio creates the view. */
export interface ViewDraft {
  name: string;
  starter: string;
  /** The title the starter writes into the view, or empty to make one from the name. */
  title: string;
  makeDefault: boolean;
  /** Setting values a person changed, kept per starter so switching back restores them. */
  settings: Readonly<Record<string, Readonly<Record<string, SettingValue>>>>;
}

export interface ViewDraftModel {
  value: ViewDraft;
  selected: Starter | undefined;
  update: (patch: Partial<Omit<ViewDraft, "settings">>) => void;
  setSetting: (key: string, value: SettingValue) => void;
  reset: () => void;
  /** The request that creates the view, or null while the draft names no valid view or starter. */
  request: (firstView: boolean) => typeof Api.CreateViewRequest.Type | null;
}

/** Return the title Studio derives from a view name, matching Python's `str.title()`. */
export const viewTitle = (name: string): string =>
  name
    .split("-")
    .filter(Boolean)
    .join(" ")
    .replaceAll(/[a-z]+/gi, (word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase());

export const settingValue = (
  draft: ViewDraft,
  starter: Starter,
  setting: Starter["settings"][number],
): SettingValue => draft.settings[starter.id]?.[setting.key] ?? setting.default;

export const useViewDraft = ({
  starters,
  defaultStarter,
  initialName = "",
}: {
  starters: ReadonlyArray<Starter>;
  defaultStarter: string;
  initialName?: string;
}): ViewDraftModel => {
  const initial = useMemo<ViewDraft>(
    () => ({ name: initialName, starter: "", title: "", makeDefault: false, settings: {} }),
    [initialName],
  );
  const [chosen, setValue] = useState<ViewDraft>(initial);
  // Until a person picks a starter that the catalog lists, the draft follows
  // the catalog's preferred starter, which can change as the catalog loads.
  const value = useMemo<ViewDraft>(
    () =>
      starters.some((candidate) => candidate.id === chosen.starter)
        ? chosen
        : { ...chosen, starter: preferredStarterId(starters, defaultStarter) },
    [chosen, defaultStarter, starters],
  );

  const update = useCallback(
    (patch: Partial<Omit<ViewDraft, "settings">>) =>
      setValue((current) => ({ ...current, ...patch })),
    [],
  );
  const setSetting = useCallback(
    (key: string, setting: SettingValue) =>
      setValue((current) => ({
        ...current,
        starter: value.starter,
        settings: {
          ...current.settings,
          [value.starter]: { ...current.settings[value.starter], [key]: setting },
        },
      })),
    [value.starter],
  );
  const reset = useCallback(
    () => setValue({ ...initial, starter: value.starter }),
    [initial, value.starter],
  );
  const selected = starters.find((candidate) => candidate.id === value.starter);
  const request = useCallback(
    (firstView: boolean): typeof Api.CreateViewRequest.Type | null => {
      if (selected === undefined || !isViewName(value.name)) {
        return null;
      }
      const request: Mutable<typeof Api.CreateViewRequest.Type> = {
        name: View.ViewName.make(value.name),
        starter: selected.id,
        settings: { ...value.settings[selected.id] },
        default: firstView || value.makeDefault,
      };
      // An empty title lets Studio make one from the name.
      const title = value.title.trim();
      if (title !== "") {
        request.title = title;
      }
      return request;
    },
    [selected, value],
  );
  return useMemo(
    () => ({ value, selected, update, setSetting, reset, request }),
    [value, selected, update, setSetting, reset, request],
  );
};
