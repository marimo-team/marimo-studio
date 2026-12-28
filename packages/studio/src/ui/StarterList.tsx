import type { ReactNode } from "react";

import { DownloadIcon, SearchIcon } from "lucide-react";
import { useId, useState } from "react";

import type { Starter } from "../State.ts";

import { StarterMark } from "./StarterPreview.tsx";
import {
  groupStartersByDistribution,
  homepageHost,
  matchesStarterQuery,
  setupLabel,
} from "./starters.ts";

const StarterOption = ({
  starter,
  selected,
  previewUrl,
  onSelect,
}: {
  starter: Starter;
  selected: boolean;
  previewUrl: string | null;
  onSelect: (starter: string) => void;
}) => (
  <label className="studio-starter-option" data-selected={selected || undefined}>
    <input
      type="radio"
      name="starter"
      className="studio-visually-hidden"
      value={starter.id}
      checked={selected}
      onChange={() => onSelect(starter.id)}
      onFocus={(event) =>
        event.currentTarget.closest("label")?.scrollIntoView({ block: "nearest" })
      }
    />
    <StarterMark starter={starter} url={previewUrl} />
    <span className="studio-starter-option-text">
      <strong>{starter.title}</strong>
      <small>
        {starter.format ?? (starter.homepage ? homepageHost(starter.homepage) : starter.provider)}
      </small>
    </span>
    {!starter.availability.available ? (
      <span className="studio-starter-option-setup" title={setupLabel(starter)}>
        <DownloadIcon aria-hidden="true" />
        <span className="studio-visually-hidden">{setupLabel(starter)}</span>
      </span>
    ) : null}
  </label>
);

export const StarterList = ({
  starters,
  selected,
  previewUrl,
  notice,
  onSelect,
}: {
  starters: ReadonlyArray<Starter>;
  selected: string;
  previewUrl: (starter: Starter) => string | null;
  /** Catalog loading or recovery state, shown above the starters. */
  notice: ReactNode;
  onSelect: (starter: string) => void;
}) => {
  const searchId = useId();
  const [query, setQuery] = useState("");

  const groups = groupStartersByDistribution(
    starters.filter((starter) => matchesStarterQuery(starter, query)),
  );
  return (
    <div className="studio-starter-browser">
      {notice}
      {starters.length > 0 ? (
        <label className="studio-starter-picker">
          Starter
          <select
            className="studio-setting-select"
            value={selected}
            onChange={(event) => onSelect(event.target.value)}
          >
            {starters.map((starter) => (
              <option key={starter.id} value={starter.id}>
                {starter.title}
                {starter.availability.available ? "" : " (setup required)"}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      <label className="studio-starter-search" htmlFor={searchId}>
        <SearchIcon aria-hidden="true" />
        <input
          id={searchId}
          type="search"
          placeholder="Search starters"
          aria-label="Search starters"
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
            }
          }}
        />
      </label>
      <fieldset className="studio-starter-groups">
        <legend className="studio-visually-hidden">Starter</legend>
        {groups.map((group) => (
          <fieldset key={group.distribution} className="studio-starter-group">
            {groups.length > 1 ? <legend>{group.distribution}</legend> : null}
            {group.starters.map((starter) => (
              <StarterOption
                key={starter.id}
                starter={starter}
                selected={starter.id === selected}
                previewUrl={previewUrl(starter)}
                onSelect={onSelect}
              />
            ))}
          </fieldset>
        ))}
        {groups.length === 0 && query.trim() ? (
          <p className="studio-starter-empty" role="status">
            No starter matches “{query.trim()}”.
          </p>
        ) : null}
      </fieldset>
    </div>
  );
};
