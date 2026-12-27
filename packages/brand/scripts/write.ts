/** Write the brand files a site publishes: `node scripts/write.ts DIRECTORY`. */
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";

import { siteFiles } from "../src/Site.ts";

const [directory] = process.argv.slice(2);
if (directory === undefined) {
  throw new Error("Name the directory to write the brand files to.");
}
const files = await siteFiles();
for (const [name, content] of files) {
  const path = join(directory, name);
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, content);
}
console.log(`Wrote ${files.size} brand files to ${directory}`);
