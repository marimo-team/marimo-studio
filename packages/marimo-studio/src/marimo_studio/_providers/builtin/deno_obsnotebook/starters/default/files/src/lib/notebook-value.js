import { library } from "@observablehq/notebook-kit/runtime";
import { connect } from "marimo-studio";

const notebook = connect();

/** Follow the notebook value `name` as an Observable reactive value. */
export function notebookValue(name) {
  return library.Generators().observe((notify) => {
    const controller = new AbortController();
    const { signal } = controller;
    let shown;
    const fail = (error) => {
      const rejected = Promise.reject(error);
      // Observable pulls on its next frame; handle the rejection until then.
      rejected.catch(() => {});
      notify(rejected);
      controller.abort();
    };
    const listener = ({ value, error }) => {
      if (error !== undefined) fail(error);
      else if (value !== undefined && value !== shown) notify(shown = value);
    };
    notebook.then((page) => page.follow(name, listener, { signal }), fail);
    return () => controller.abort();
  });
}
