import type { ComponentProps, Ref } from "react";

import { useCallback, useLayoutEffect, useRef } from "react";

import { isViewName, VIEW_NAME_MAX_BYTES } from "./useViewDraft.ts";

/** What is wrong with `name` as a view name, or an empty string when nothing is. */
export const viewNameProblem = (name: string): string => {
  if (name === "") {
    return "Enter a name for the view.";
  }
  return isViewName(name)
    ? ""
    : "Use lowercase letters, digits, and hyphens, starting with a letter, such as sales-summary.";
};

/**
 * A text field for a view name. While the name breaks the rule, the browser
 * holds the form, and a line under the field says what to change.
 * `describedBy` names the elements that describe the field at all times.
 */
export const ViewNameInput = ({
  ref,
  id,
  value,
  describedBy,
  ...props
}: Omit<ComponentProps<"input">, "value" | "type" | "pattern" | "required" | "ref"> & {
  readonly ref?: Ref<HTMLInputElement> | undefined;
  readonly id: string;
  readonly value: string;
  readonly describedBy?: string | undefined;
}) => {
  const own = useRef<HTMLInputElement | null>(null);
  const problem = viewNameProblem(value);
  useLayoutEffect(() => {
    own.current?.setCustomValidity(problem);
  }, [problem]);
  const attach = useCallback(
    (input: HTMLInputElement | null) => {
      own.current = input;
      if (typeof ref === "function") {
        ref(input);
      } else if (ref) {
        ref.current = input;
      }
    },
    [ref],
  );
  const shown = value === "" ? "" : problem;
  const problemId = `${id}-problem`;
  const description = [describedBy, shown === "" ? undefined : problemId].filter(Boolean).join(" ");
  return (
    <>
      <input
        {...props}
        id={id}
        ref={attach}
        type="text"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        maxLength={VIEW_NAME_MAX_BYTES}
        aria-describedby={description || undefined}
        aria-invalid={shown !== "" || undefined}
        value={value}
      />
      {shown === "" ? null : (
        <p id={problemId} className="studio-view-name-problem" role="alert">
          {shown}
        </p>
      )}
    </>
  );
};
