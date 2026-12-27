/**
 * Which host on a page shows each target. A page keeps one set of claims
 * for cells and one for output targets.
 *
 * The first host that claims a name owns it. A later host for the same name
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

  /** The host that holds the first claim on `name`. */
  owner(name: string): Element | undefined {
    return this.#claims.get(name)?.[0];
  }

  /** Whether `host` holds the first claim on `name`. */
  owns(name: string, host: Element): boolean {
    return this.owner(name) === host;
  }

  /** Call `listener` when a name passes to another host. */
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
