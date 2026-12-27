declare module "svelte/elements" {
  interface HTMLAttributes<T> {
    "data-marimo-allow"?: string;
    "mo-value"?: string;
  }
}

export {};
