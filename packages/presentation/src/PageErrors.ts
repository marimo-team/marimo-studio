/**
 * Count the errors a page's own scripts raise and do not catch, so the
 * author sees them in `marimoStudio.diagnostics()` and in Studio's Preview.
 *
 * @module
 */
import type { Readiness } from "./Readiness.ts";

declare global {
  interface Window {
    /**
     * Stop keeping the page's errors and return the ones raised so far, at
     * most 20. A script Studio puts first in a view's entry document defines
     * it, since the page's classic scripts run before this module.
     */
    marimoStudioErrors?: () => ReadonlyArray<ErrorEvent | PromiseRejectionEvent>;
  }
}

const HINT = "Fix the page script at this line, then save again.";

const text = (error: unknown, fallback: string): string =>
  error instanceof Error ? `${error.name}: ${error.message}` : fallback;

/**
 * Report each uncaught error and unhandled rejection of `window`'s page
 * scripts to `readiness`, starting with the ones raised before the runtime
 * loaded. Errors from the runtime's own modules, which live
 * beside this one, from scripts of other origins, which the browser reports
 * without details, and the browser's own notices that carry no thrown value,
 * such as "ResizeObserver loop completed with undelivered notifications",
 * stay out.
 */
export function followPageErrors(
  window: Window,
  readiness: Readiness,
  runtime: string = new URL(".", import.meta.url).href,
): void {
  const ours = (url: string) => url.startsWith(runtime);
  const raised = (event: ErrorEvent) => {
    if (
      !(event instanceof ErrorEvent) ||
      event.filename === "" ||
      ours(event.filename) ||
      event.error === null ||
      event.error === undefined
    ) {
      return;
    }
    readiness.pageError({
      code: "page-script-error",
      message: text(event.error, event.message),
      hint: HINT,
      severity: "error",
      scope: "page",
      location: { url: event.filename, line: event.lineno, column: event.colno },
    });
  };
  const rejected = (event: PromiseRejectionEvent) => {
    const reason: unknown = event.reason;
    // A rejection whose every frame is in the runtime is the runtime's own.
    const frames =
      reason instanceof Error ? (reason.stack?.match(/https?:\/\/[^\s)]+/g) ?? []) : [];
    if (frames.length > 0 && frames.every(ours)) {
      return;
    }
    readiness.pageError({
      code: "page-script-error",
      message: text(reason, String(reason)),
      hint: "Handle the rejected promise in the page script, then save again.",
      severity: "error",
      scope: "page",
    });
  };
  for (const event of window.marimoStudioErrors?.() ?? []) {
    if ("reason" in event) {
      rejected(event);
    } else {
      raised(event);
    }
  }
  window.addEventListener("error", raised);
  window.addEventListener("unhandledrejection", rejected);
}
