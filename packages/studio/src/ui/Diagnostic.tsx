import { useState } from "react";

import type { Diagnostic as Record, SourceLocation } from "../State.ts";

/**
 * What opens a place in Code, or undefined for a place in a file the view
 * does not list, such as one its build wrote.
 */
export type Opener = (location: SourceLocation) => (() => void) | undefined;

/** Where a problem is, as a button that opens the document there when `opener` can. */
export const DiagnosticLocation = ({
  source,
  opener,
}: {
  source: SourceLocation;
  opener: Opener;
}) => {
  const text = `${source.path}:${source.line}:${source.column}`;
  const open = opener(source);
  return open === undefined ? (
    <code>{text}</code>
  ) : (
    <button
      type="button"
      className="studio-diagnostic-location"
      aria-label={`Open ${text} in Code`}
      onClick={open}
    >
      <code>{text}</code>
    </button>
  );
};

/**
 * One problem a build reported, with what the author can do about it. A
 * diagnostic with a source location names it as a button that opens the
 * document there.
 */
export const Diagnostic = ({ diagnostic, opener }: { diagnostic: Record; opener: Opener }) => {
  const [copyStatus, setCopyStatus] = useState<{ report: string; message: string } | null>(null);
  const report = JSON.stringify(diagnostic, null, 2);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(report);
      setCopyStatus({ report, message: "Copied" });
    } catch {
      setCopyStatus({ report, message: "Select the technical details to copy them." });
    }
  };
  const source = diagnostic.source;
  return (
    <div className="studio-diagnostic" data-severity={diagnostic.severity}>
      <p className="studio-diagnostic-message">{diagnostic.message}</p>
      {source === null ? null : <DiagnosticLocation source={source} opener={opener} />}
      <p className="studio-diagnostic-hint">
        <strong>What you can do</strong>
        {diagnostic.hint || "Review the technical details and the terminal running Studio."}
      </p>
      <details className="studio-diagnostic-details">
        <summary>Technical details</summary>
        <pre tabIndex={0} aria-label="Diagnostic details">
          {report}
        </pre>
        <button type="button" className="studio-control" onClick={() => void copy()}>
          Copy diagnostic
        </button>
        <span role="status" className="studio-diagnostic-copy-status">
          {copyStatus?.report === report ? copyStatus.message : null}
        </span>
      </details>
    </div>
  );
};
