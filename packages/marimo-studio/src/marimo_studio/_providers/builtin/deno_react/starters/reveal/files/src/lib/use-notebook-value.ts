/// <reference path="../page-api.d.ts" />
// @deno-types="npm:@types/react@19.3.0"
import { useEffect, useState } from "react";

import { connect, type ValueState } from "marimo-studio";

const notebook = connect();

/** Follow the notebook value `name`, which a `mo-value` element or `view.toml` declares. */
export const useNotebookValue = <Value>(name: string) => {
  const [state, setState] = useState<ValueState<Value>>({
    status: "connecting",
  });
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    notebook.then(
      (page) => page.follow(name, setState, { signal }),
      (error) => setState({ status: "error", error }),
    );
    return () => controller.abort();
  }, [name]);
  return state;
};
