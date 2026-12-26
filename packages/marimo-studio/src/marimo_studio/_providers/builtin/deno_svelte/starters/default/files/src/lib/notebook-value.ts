import { connect, type ValueState } from "marimo-studio";
import { readable } from "svelte/store";

const notebook = connect();

/** A store of the notebook value `name`, which a `mo-value` element or `view.toml` declares. */
export const notebookValue = <Value>(name: string) =>
  readable<ValueState<Value>>({ status: "connecting" }, (set) => {
    const controller = new AbortController();
    const { signal } = controller;
    notebook.then(
      (page) => page.follow(name, set, { signal }),
      (error) => set({ status: "error", error }),
    );
    return () => controller.abort();
  });
