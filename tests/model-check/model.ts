import { readFile } from "node:fs/promises";
import { check } from "tla";
import { expect } from "vite-plus/test";

type Constant = string | number | boolean;
type Constants = Readonly<Record<string, Constant>>;

export async function model(name: string) {
  const [source, config] = await Promise.all([
    readFile(new URL(`./${name}.tla`, import.meta.url), "utf8"),
    readFile(new URL(`./${name}.cfg`, import.meta.url), "utf8"),
  ]);

  /** The configuration with `constants` in place of the values it declares. */
  const configure = (constants: Constants) => {
    let next = config;
    for (const [key, value] of Object.entries(constants)) {
      const pattern = new RegExp(`^(\\s*${key}\\s*=\\s*).*$`, "m");
      if (!pattern.test(next)) {
        throw new Error(`${name}.cfg declares no constant ${key}.`);
      }
      const literal =
        typeof value === "boolean" ? String(value).toUpperCase() : JSON.stringify(value);
      next = next.replace(pattern, (_, prefix: string) => prefix + literal);
    }
    return next;
  };

  const verify = (constants: Constants = {}) => check({ source, config: configure(constants) });

  /** The checker gives a path to the scenario when its negation fails. */
  const reach = async (scenario: string, constants: Constants = {}) => {
    const result = await check({
      source: source.replace(/^=+\s*$/m, `Witness == ~(${scenario})\n$&`),
      config: `${configure(constants)}\nINVARIANT Witness\n`,
    });
    expect(result).toMatchObject({ status: "invariant-violation", violation: { name: "Witness" } });
    return result.violation?.trace ?? [];
  };

  return { verify, reach };
}
