import type { Ref } from "react";

import { useId } from "react";

import type { SettingValue, Starter } from "../State.ts";
import type { ViewDraftModel } from "./useViewDraft.ts";

import { HelpTip } from "./HelpTip.tsx";
import { settingValue, VIEW_NAME_MAX_BYTES, VIEW_NAME_PATTERN, viewTitle } from "./useViewDraft.ts";

const SEGMENTED_CHOICES = 3;

/** One row in the settings panel, whether Studio or the starter declares it. */
interface SettingField {
  key: string;
  label: string;
  help: string;
  kind: "boolean" | "choice" | "text";
  value: SettingValue;
  choices: ReadonlyArray<{ value: string; label: string }>;
  placeholder?: string;
  maxLength?: number;
  disabled?: boolean;
  onChange: (value: SettingValue) => void;
}

const studioFields = (draft: ViewDraftModel, firstView: boolean): Array<SettingField> => [
  {
    key: "studio:title",
    label: "Title",
    help: "Leave this blank to use the view name as the title.",
    kind: "text",
    value: draft.value.title,
    choices: [],
    placeholder: viewTitle(draft.value.name) || "Use the view name",
    maxLength: 200,
    onChange: (title) => draft.update({ title: String(title) }),
  },
  {
    key: "studio:make_default",
    label: "Default view",
    help: firstView
      ? "The notebook's first view always becomes its default view."
      : "Serve this view at the notebook's main route and open it first in Studio.",
    kind: "boolean",
    value: firstView || draft.value.makeDefault,
    choices: [],
    disabled: firstView,
    onChange: (makeDefault) => draft.update({ makeDefault: makeDefault === true }),
  },
];

const starterFields = (draft: ViewDraftModel, starter: Starter): Array<SettingField> =>
  starter.settings.map((setting) => ({
    key: `${starter.id}:${setting.key}`,
    label: setting.label,
    help: setting.help,
    kind: setting.kind,
    value: settingValue(draft.value, starter, setting),
    choices: setting.kind === "choice" ? setting.choices : [],
    maxLength: 4096,
    onChange: (value) => draft.setSetting(setting.key, value),
  }));

const isSegmented = (field: SettingField): boolean =>
  field.kind === "choice" && field.choices.length <= SEGMENTED_CHOICES;

const SettingControl = ({
  field,
  id,
  describedBy,
  disabled,
}: {
  field: SettingField;
  id: string;
  describedBy: string;
  disabled: boolean;
}) => {
  if (field.kind === "boolean") {
    return (
      <button
        id={id}
        type="button"
        role="switch"
        className="studio-switch"
        aria-checked={field.value === true}
        aria-describedby={describedBy}
        disabled={disabled}
        onClick={() => field.onChange(field.value !== true)}
      >
        <span aria-hidden="true" />
      </button>
    );
  }
  if (isSegmented(field)) {
    return (
      <div
        id={id}
        role="radiogroup"
        className="studio-segmented"
        aria-labelledby={`${id}-label`}
        aria-describedby={describedBy}
      >
        {field.choices.map((choice) => (
          <label key={choice.value} data-selected={choice.value === field.value || undefined}>
            <input
              type="radio"
              className="studio-visually-hidden"
              name={id}
              value={choice.value}
              checked={choice.value === field.value}
              disabled={disabled}
              onChange={() => field.onChange(choice.value)}
            />
            {choice.label}
          </label>
        ))}
      </div>
    );
  }
  if (field.kind === "choice") {
    return (
      <select
        id={id}
        className="studio-setting-select"
        aria-labelledby={`${id}-label`}
        aria-describedby={describedBy}
        value={String(field.value)}
        disabled={disabled}
        onChange={(event) => field.onChange(event.target.value)}
      >
        {field.choices.map((choice) => (
          <option key={choice.value} value={choice.value}>
            {choice.label}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      id={id}
      type="text"
      className="studio-setting-text"
      maxLength={field.maxLength}
      aria-describedby={describedBy}
      autoComplete="off"
      placeholder={field.placeholder}
      value={String(field.value)}
      disabled={disabled}
      onChange={(event) => field.onChange(event.target.value)}
    />
  );
};

const SettingRow = ({ field, busy }: { field: SettingField; busy: boolean }) => {
  const id = useId();
  const helpId = `${id}-help`;
  return (
    <div className="studio-setting" data-kind={field.kind}>
      <div className="studio-setting-label">
        <label id={`${id}-label`} htmlFor={isSegmented(field) ? undefined : id}>
          {field.label}
        </label>
        <HelpTip id={helpId} label={field.label} text={field.help} />
      </div>
      <SettingControl
        field={field}
        id={id}
        describedBy={helpId}
        disabled={busy || field.disabled === true}
      />
    </div>
  );
};

export const ViewSettings = ({
  draft,
  nameInput,
  firstView,
  busy,
}: {
  draft: ViewDraftModel;
  nameInput: Ref<HTMLInputElement>;
  firstView: boolean;
  busy: boolean;
}) => {
  const fields = [
    ...studioFields(draft, firstView),
    ...(draft.selected ? starterFields(draft, draft.selected) : []),
  ];
  return (
    <section className="studio-view-settings" aria-label="Settings">
      <div className="studio-setting">
        <div className="studio-setting-label">
          <label htmlFor="studio-view-name">Name</label>
          <HelpTip
            id="studio-view-name-hint"
            label="Name"
            text="The view name is also its folder name. Start with a lowercase letter and use lowercase letters, digits, or hyphens."
          />
        </div>
        <input
          ref={nameInput}
          className="studio-setting-text"
          id="studio-view-name"
          name="name"
          type="text"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          aria-describedby="studio-view-name-hint"
          pattern={VIEW_NAME_PATTERN}
          placeholder="executive-report"
          maxLength={VIEW_NAME_MAX_BYTES}
          required
          disabled={busy}
          value={draft.value.name}
          onChange={(event) => draft.update({ name: event.target.value })}
        />
      </div>
      {fields.map((field) => (
        <SettingRow key={field.key} field={field} busy={busy} />
      ))}
    </section>
  );
};
