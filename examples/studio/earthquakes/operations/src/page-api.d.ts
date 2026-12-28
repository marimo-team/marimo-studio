/**
 * The page API this project uses. Declare more of it as you need it:
 * https://marimo-team.github.io/marimo-studio/reference/page-api
 */
declare module "marimo-studio" {
  /** A table whose rows have the fields of `Row`. */
  export interface MarimoTable<Row extends object> extends Iterable<Row> {
    readonly numRows: number;
    getChild<Name extends keyof Row & string>(
      name: Name,
    ): { toArray(): ArrayLike<Row[Name] | null> } | undefined;
    toArray(): Array<Row>;
  }

  /** A followed value. `value` is set while `status` is ready or updating. */
  export interface ValueState<Value = unknown> {
    readonly status:
      | "connecting"
      | "loading"
      | "updating"
      | "ready"
      | "missing"
      | "error";
    readonly value?: Value;
    readonly freshness?: {
      readonly kind: "current" | "outdated";
      readonly reason?: "replaced" | "updated" | "edited";
    } | null;
    readonly error?: Error & { readonly code: string; readonly hint?: string };
  }

  export interface Notebook {
    /** Set the controls that notebook variables hold. */
    set(controls: Readonly<Record<string, number | string>>): Promise<void>;
    /** Call `listener` with a value's state now and after each change. */
    follow<Value>(
      name: string,
      listener: (state: ValueState<Value>) => void,
      options?: { readonly signal?: AbortSignal },
    ): () => void;
  }

  export function connect(): Promise<Notebook>;
}
