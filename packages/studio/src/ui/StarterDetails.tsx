import { ArrowUpRightIcon, ChevronRightIcon, DownloadIcon } from "lucide-react";
import { Fragment } from "react";

import type { Starter } from "../State.ts";

import { StarterPreview } from "./StarterPreview.tsx";
import { homepageHost, setupLabel } from "./starters.ts";

const INLINE_MARKUP = /(`[^`]+`|https:\/\/[^\s`]+[^\s`.,;:!?)])/g;

/** Render provider guidance with its `commands` as code and its https URLs as links. */
const GuidanceText = ({ text }: { text: string }) => (
  <>
    {text.split(INLINE_MARKUP).map((part, index) => {
      if (index % 2 === 0) {
        return <Fragment key={index}>{part}</Fragment>;
      }
      if (part.startsWith("`")) {
        return <code key={index}>{part.slice(1, -1)}</code>;
      }
      return (
        <a key={index} href={part} target="_blank" rel="noreferrer">
          {part.replace(/^https:\/\//, "")}
        </a>
      );
    })}
  </>
);

export const StarterFiles = ({ starter }: { starter: Starter }) => (
  <details
    className="studio-starter-files"
    onToggle={(event) => {
      if (event.currentTarget.open) {
        event.currentTarget.scrollIntoView({ block: "nearest" });
      }
    }}
  >
    <summary>
      <ChevronRightIcon aria-hidden="true" />
      Starter files ({starter.documents.length})
    </summary>
    <ul>
      {starter.documents.map((file) => (
        <li key={file}>
          <code>{file}</code>
        </li>
      ))}
    </ul>
    <p>
      Provider <code>{starter.provider}</code> {starter.availability.version}
    </p>
  </details>
);

export const StarterDetails = ({
  starter,
  previewUrl,
  folder,
}: {
  starter: Starter;
  previewUrl: string | null;
  folder: string;
}) => {
  return (
    <section className="studio-starter-details" aria-labelledby="studio-starter-title">
      <StarterPreview starter={starter} url={previewUrl} folder={folder} />
      <header className="studio-starter-heading">
        <h3 id="studio-starter-title">{starter.title}</h3>
        <p>{starter.summary}</p>
        {starter.homepage ? (
          <a href={starter.homepage} target="_blank" rel="noreferrer">
            {homepageHost(starter.homepage)}
            <ArrowUpRightIcon aria-hidden="true" />
          </a>
        ) : null}
      </header>
    </section>
  );
};

export const StarterSetup = ({ starter }: { starter: Starter }) => {
  const { availability } = starter;
  return (
    <div className="studio-starter-setup" role="note" title={availability.reason ?? undefined}>
      <DownloadIcon aria-hidden="true" />
      <p>
        <GuidanceText text={availability.action || availability.reason || setupLabel(starter)} />
      </p>
    </div>
  );
};
