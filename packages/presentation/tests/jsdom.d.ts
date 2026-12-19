/** The part of jsdom's API the tests use. jsdom ships no types. */
declare module "jsdom" {
  /** A console that drops what the page logs, such as jsdom's notes on navigation it skips. */
  export class VirtualConsole {}
  export class JSDOM {
    constructor(
      html?: string,
      options?: { readonly url?: string; readonly virtualConsole?: VirtualConsole },
    );
    readonly window: Window & typeof globalThis;
  }
}
