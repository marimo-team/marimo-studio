/**
 * Each notebook tracks which <marimo-output> displays each output target.
 *
 * The first element that claims a name owns it. A later element for the same name
 * waits, and owns the name once every earlier claim is released.
 *
 * @module
 */
export class Claims {
  readonly #claims = new Map<string, Array<Element>>();
  readonly #listeners = new Set<() => void>();

  /** Claim `name` for `host`, and return the release of that claim. */
  claim(name: string, host: Element): () => void {
    const hosts = this.#claims.get(name) ?? [];
    hosts.push(host);
    this.#claims.set(name, hosts);
    let released = false;
    return () => {
      if (released) {
        return;
      }
      released = true;
      const current = this.#claims.get(name) ?? [];
      const remaining = current.filter((claimant) => claimant !== host);
      const owner = current[0];
      if (remaining.length === 0) {
        this.#claims.delete(name);
      } else {
        this.#claims.set(name, remaining);
      }
      if (owner === host && remaining.length > 0) {
        this.#notify();
      }
    };
  }

  /** The element that holds the first claim on `name`. */
  owner(name: string): Element | undefined {
    return this.#claims.get(name)?.[0];
  }

  /** Call `listener` when a name passes to another element. */
  subscribe(listener: () => void): () => void {
    this.#listeners.add(listener);
    return () => {
      this.#listeners.delete(listener);
    };
  }

  #notify(): void {
    for (const listener of this.#listeners) {
      listener();
    }
  }
}
