import type { LucideIcon } from "lucide-react";

import { useAtomValue } from "@effect/atom-react";
import {
  CircleAlertIcon,
  CircleCheckIcon,
  CircleDashedIcon,
  CircleXIcon,
  LoaderCircleIcon,
} from "lucide-react";

import * as State from "../State.ts";
import { useShell } from "./context.ts";
import { MenuChevron } from "./icons.tsx";
import { useDisclosureMenu } from "./useDisclosureMenu.ts";

const DISPLAY = {
  unbuilt: { phase: "unbuilt", label: "Not built", icon: CircleDashedIcon },
  running: { phase: "building", label: "Building", icon: LoaderCircleIcon },
  downloading: { phase: "building", label: "Downloading dependencies", icon: LoaderCircleIcon },
  failed: { phase: "failed", label: "Build failed", icon: CircleXIcon },
  removed: { phase: "failed", label: "Removed from disk", icon: CircleXIcon },
  succeeded: { phase: "published", label: "Up to date", icon: CircleCheckIcon },
  problems: { phase: "warning", label: "Published with problems", icon: CircleAlertIcon },
} as const satisfies Record<
  State.BuildStatus["kind"] | "downloading" | "problems",
  { readonly phase: string; readonly label: string; readonly icon: LucideIcon }
>;

/** What Preview shows next to the view's latest build. */
export const relationship = (
  status: State.BuildStatus,
  published: boolean,
  problems = 0,
): string => {
  switch (status.kind) {
    case "failed":
      return published
        ? "The latest build failed. Preview still shows the last successful version."
        : "The build failed, so the view has no preview yet.";
    case "removed":
      return published
        ? "The view's folder was removed. Preview still shows its last successful version."
        : "The view's folder was removed.";
    case "running":
      if (status.activity === "downloading") {
        return published
          ? "Preview stays available while the provider downloads dependencies. Studio keeps them for later builds."
          : "The provider is downloading dependencies for the first preview. Studio keeps them for later builds.";
      }
      return published
        ? "Preview stays available while the update builds."
        : "Studio is building the view's first preview.";
    case "succeeded":
      return shownKind(status, published, problems) === "problems"
        ? "Preview matches the saved source, and the build or the page reports problems."
        : "Preview matches the saved source.";
    case "unbuilt":
      return published
        ? "Preview shows the last successful build."
        : "Save the view's source to build its first preview.";
  }
};

/**
 * The build's label, for a view that has a published revision when
 * `published` and whose page in Preview reports `problems`. A published view
 * reads "Up to date" only when neither its build nor its page reports one.
 */
export const buildLabel = (status: State.BuildStatus, published: boolean, problems = 0): string =>
  DISPLAY[shownKind(status, published, problems)].label;

// A view published before this Studio started has a revision and no build yet.
const shownKind = (status: State.BuildStatus, published: boolean, problems: number) => {
  if (status.kind === "running" && status.activity === "downloading") {
    return "downloading";
  }
  const kind = status.kind === "unbuilt" && published ? "succeeded" : status.kind;
  return kind === "succeeded" && (problems > 0 || State.diagnostics(status).length > 0)
    ? "problems"
    : kind;
};

/** How many diagnostics the page of view `view` in Preview reports. */
export const usePageProblems = (view: string): number => {
  const shell = useShell();
  return useAtomValue(shell.page(view)).length;
};

/** The view's build state in the Source header, with how Preview relates to it. */
export const BuildDetails = ({ view, status }: { view: State.View; status: State.BuildStatus }) => {
  const menu = useDisclosureMenu();
  const problems = usePageProblems(view.name);
  const { phase, label, icon: Icon } = DISPLAY[shownKind(status, view.revision !== null, problems)];
  const [diagnostic] = State.diagnostics(status);
  return (
    <>
      <details
        ref={menu.detailsRef}
        className="studio-menu studio-source-details"
        data-studio-disclosure-menu
        data-phase={phase}
        onKeyDown={menu.onKeyDown}
        onToggle={menu.onToggle}
      >
        <summary
          ref={menu.triggerRef}
          className="studio-control studio-menu-trigger studio-source-details-trigger"
          aria-label={`View build details, ${label}`}
          title={label}
        >
          <Icon className="studio-source-build-icon" aria-hidden="true" focusable="false" />
          <span>{label}</span>
          <MenuChevron />
        </summary>
        <div
          className="studio-menu-popover studio-source-details-popover"
          aria-label="View build status"
          role="region"
        >
          <strong className="studio-menu-heading">Build status</strong>
          <p className="studio-source-build-relationship">
            {relationship(status, view.revision !== null, problems)}
          </p>
          {diagnostic ? (
            <p className="studio-source-project-diagnostic" data-severity={diagnostic.severity}>
              <span>{diagnostic.message}</span>
              {diagnostic.hint ? <small>{diagnostic.hint}</small> : null}
            </p>
          ) : null}
        </div>
      </details>
      <span className="studio-visually-hidden" role="status" aria-label="View build status">
        {label}
      </span>
    </>
  );
};
