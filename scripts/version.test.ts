import { execFileSync, spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vite-plus/test";

const root = new URL("..", import.meta.url);
const script = fileURLToPath(new URL("version.ts", import.meta.url));

const projectVersion = (): string | undefined =>
  /^version = "([^"]+)"$/m.exec(
    readFileSync(new URL("packages/marimo-studio/pyproject.toml", root), "utf8"),
  )?.[1];

// The org release contract runs these commands in a checkout without
// node_modules, so they run here as plain Node processes too.
describe("node scripts/version.ts", () => {
  it("prints the release manifest with the package version", () => {
    const output = execFileSync("node", [script], { cwd: root, encoding: "utf8" });
    expect(JSON.parse(output)).toEqual({ version: projectVersion() });
  });

  it("rejects a version that is not a stable X.Y.Z before changing anything", () => {
    const result = spawnSync("node", [script, "set", "1.0.0-rc.1"], {
      cwd: root,
      encoding: "utf8",
    });
    expect(result.status).toBe(2);
    expect(result.stderr).toContain("Usage: node scripts/version.ts");
  });
});
