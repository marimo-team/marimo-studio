declare global {
  // The global the page runtime defines, as page code reads its diagnostics.
  var marimoStudio: {
    readonly diagnostics: () => ReadonlyArray<{
      readonly code: string;
      readonly severity: "error" | "warning";
      readonly scope: string;
      readonly source?: string;
    }>;
  };
}

export {};
