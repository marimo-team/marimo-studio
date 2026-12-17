import type { ProjectionKind } from "./static-values.ts";

type ProjectionCopy = {
  readonly message: string;
  readonly hint: string;
};

const PROJECTION_USAGE_HINT =
  'Use <marimo-cell name="..."> for a complete cell display, ' +
  '<marimo-output value="..."> for one Python object, ' +
  'or mo-value="..." when browser code needs JSON-compatible data.';

const projection = {
  cell: { subject: "<marimo-cell>", attribute: "name" },
  output: { subject: "<marimo-output>", attribute: "value" },
  value: { subject: "mo-value", attribute: "selector" },
} satisfies Record<
  ProjectionKind,
  { readonly subject: string; readonly attribute: string }
>;

export const projectionUsageHint = (): string => PROJECTION_USAGE_HINT;

export const projectionAttributeMissing = (
  kind: ProjectionKind,
): ProjectionCopy => {
  const { subject, attribute } = projection[kind];
  return {
    message: `${subject} requires a non-empty ${attribute}.`,
    hint: PROJECTION_USAGE_HINT,
  };
};

export const projectionAttributeDuplicate = (
  kind: ProjectionKind,
): ProjectionCopy => {
  const { subject, attribute } = projection[kind];
  return {
    message: `${subject} declares ${attribute} more than once.`,
    hint: `Keep one ${attribute} on this projection. ${PROJECTION_USAGE_HINT}`,
  };
};

export const projectionTargetUnbounded = (
  kind: ProjectionKind,
): ProjectionCopy => {
  const { subject, attribute } = projection[kind];
  return {
    message: `Studio cannot determine every possible ${subject} ${attribute}.`,
    hint:
      `Use a literal or const-backed ${attribute}. Add data-marimo-allow="*" when runtime selection is intentional.`,
  };
};

export const projectionAcceptDynamic = (): ProjectionCopy => ({
  message: "<marimo-output> accept must be a literal list of image types.",
  hint: 'List image types, such as accept="image/svg+xml image/png".',
});

export const projectionSourceAttribute = (kind: ProjectionKind): string =>
  kind === "value" ? "mo-source" : "source";

export const validProjectionSource = (
  source: string | null | undefined,
): source is string | undefined =>
  source === undefined || (source !== null && /^[a-z][a-z0-9-]*$/.test(source));

export const projectionSourceInvalid = (
  kind: ProjectionKind,
): ProjectionCopy & { readonly code: "projection-source-invalid" } => {
  const attribute = projectionSourceAttribute(kind);
  return {
    code: "projection-source-invalid",
    message: `${
      projection[kind].subject
    } requires a literal notebook alias in ${attribute}.`,
    hint: `Name the notebook with ${attribute}="lab".`,
  };
};

export const projectionWildcardInvalid = (): ProjectionCopy => ({
  message: 'data-marimo-allow must be the literal "*".',
  hint:
    "Use this attribute when a projection selector is selected dynamically at runtime.",
});

export const projectionKindConflict = (
  tag: "marimo-cell" | "marimo-output",
): ProjectionCopy => ({
  message: `<${tag}> cannot also declare mo-value.`,
  hint: PROJECTION_USAGE_HINT,
});

/**
 * A `<marimo-output render>` host shows a file the view provider renders. This
 * provider renders none, so the host would never show anything.
 */
export const RENDER_HOST_UNAVAILABLE = {
  code: "projection-render-unavailable",
  message:
    "<marimo-output render> shows a rendered file, and this view renders none.",
  hint:
    'Show a notebook value with <marimo-output value="chart">, or create a ' +
    "view with a provider that renders files, such as Typst.",
} as const;
