import type { ComponentProps, Ref } from "react";

import { useCallback, useLayoutEffect, useRef } from "react";

import { isViewName, VIEW_NAME_MAX_BYTES } from "./useViewDraft.ts";

/** The rule a view name follows, as the hint beside the field states it. */
export const VIEW_NAME_RULE =
  "Lowercase letters, digits, and hyphens, starting with a letter. For example: sales-summary.";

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
 * holds the form and says why in Studio's words.
 */
export const ViewNameInput = ({
  ref,
  value,
  ...props
}: Omit<ComponentProps<"input">, "value" | "type" | "pattern" | "required" | "ref"> & {
  readonly ref?: Ref<HTMLInputElement> | undefined;
  readonly value: string;
}) => {
  const own = useRef<HTMLInputElement | null>(null);
  useLayoutEffect(() => {
    own.current?.setCustomValidity(viewNameProblem(value));
  }, [value]);
  const attach = useCallback(
    (input: HTMLInputElement | null) => {
      own.current = input;
      input?.setCustomValidity(viewNameProblem(input.value));
      if (typeof ref === "function") {
        ref(input);
      } else if (ref) {
        ref.current = input;
      }
    },
    [ref],
  );
  return (
    <input
      {...props}
      ref={attach}
      type="text"
      autoComplete="off"
      autoCapitalize="none"
      spellCheck={false}
      maxLength={VIEW_NAME_MAX_BYTES}
      value={value}
    />
  );
};
