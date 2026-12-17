declare module "svelte/elements" {
  interface HTMLAttributes<T> {
    "data-marimo-allow"?: "*";
    "mo-value"?: string;
    "mo-source"?: string;
  }
}

export {};
