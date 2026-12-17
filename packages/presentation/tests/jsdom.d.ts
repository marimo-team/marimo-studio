/** The part of jsdom's API the model tests use. jsdom ships no types. */
declare module "jsdom" {
  export class JSDOM {
    constructor(html?: string);
    readonly window: Window & typeof globalThis;
  }
}
