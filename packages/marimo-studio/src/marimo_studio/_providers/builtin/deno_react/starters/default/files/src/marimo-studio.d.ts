// @deno-types="npm:@types/react@19.3.0"
import type {
  DetailedHTMLProps as _DetailedHTMLProps,
  HTMLAttributes as _HTMLAttributes,
} from "react";

type _MarimoHostAttributes = _DetailedHTMLProps<
  _HTMLAttributes<HTMLElement>,
  HTMLElement
>;

declare module "react" {
  interface HTMLAttributes<T> {
    "data-marimo-allow"?: "*";
    "mo-value"?: string;
    "mo-source"?: string;
  }

  namespace JSX {
    interface IntrinsicElements {
      "marimo-cell": _MarimoHostAttributes & { name: string; source?: string };
      "marimo-output": _MarimoHostAttributes & {
        value: string;
        source?: string;
        accept?: string;
      };
    }
  }
}
