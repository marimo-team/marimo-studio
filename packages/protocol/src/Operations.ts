/**
 * The operations Studio adds to the host protocol.
 *
 * Each name appears in `operations`, authorizes its route, and is the route's
 * OpenAPI `operationId`.
 *
 * @module
 */

/** Read a value the client's view declares, by name. */
export const ValueRead = "studio.value.read";

/** Send control values, widget model messages, or function calls to the runtime. */
export const WidgetSend = "studio.widget.send";

/** Read the runtime's current control values and open widget models. */
export const WidgetRead = "studio.widget.read";

/** Read the display of the Lens the notebook's runtime holds. */
export const LensRead = "studio.lens.read";

export const all = [ValueRead, WidgetSend, WidgetRead, LensRead] as const;

export type Operation = (typeof all)[number];
