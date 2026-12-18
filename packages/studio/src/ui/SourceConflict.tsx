import { useState } from "react";

import type * as Document from "../Document.ts";

/**
 * The conflict between the author's draft and the version on disk, with a
 * comparison of the two and the ways out: take the version on disk or write
 * the draft over it, and for a removed file, discard the draft.
 */
export const SourceConflict = ({
  current,
  draft,
  name,
  onTakeSaved,
  onOverwrite,
}: {
  current: Document.Version | null;
  draft: string;
  name: string;
  onTakeSaved: () => void;
  onOverwrite: Document.Interface["overwrite"] | undefined;
}) => {
  const [comparing, setComparing] = useState(false);
  const removed = current === null;
  return (
    <>
      <div className="studio-source-conflict" role="alert">
        <span>
          {removed
            ? `${name} was removed from disk while you were editing.`
            : `${name} changed on disk while you were editing.`}
        </span>
        <div>
          <button
            type="button"
            aria-controls="studio-source-comparison"
            aria-expanded={comparing}
            onClick={() => setComparing((open) => !open)}
          >
            Compare
          </button>
          {removed ? (
            <button type="button" onClick={onTakeSaved}>
              Discard my edits
            </button>
          ) : (
            <>
              <button type="button" onClick={onTakeSaved}>
                Use saved version
              </button>
              {onOverwrite ? (
                <button type="button" onClick={() => onOverwrite(current.revision)}>
                  Overwrite saved version with my edits
                </button>
              ) : null}
            </>
          )}
        </div>
      </div>
      {comparing ? (
        <div id="studio-source-comparison" className="studio-source-compare">
          <section>
            <strong>Your edits</strong>
            <pre>{draft}</pre>
          </section>
          <section>
            <strong>Saved version</strong>
            <pre>{current?.content ?? ""}</pre>
          </section>
        </div>
      ) : null}
    </>
  );
};
