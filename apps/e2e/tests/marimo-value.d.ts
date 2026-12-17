import type { MarimoValue } from "@marimo-studio/presentation/api";

declare global {
  // A `mo-value` host's decoded value, as page code reads it.
  interface Element {
    readonly marimoValue?: MarimoValue;
  }
}
