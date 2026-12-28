import { siteFiles } from "@marimo-studio/brand/Site";
import { readFile, stat } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { headIcon, normalizeBasePath, siteRoutes, withBasePath } from "../.vitepress/routes.ts";
import { documentationExampleFamilies } from "../examples.ts";

const packageRoot = dirname(fileURLToPath(new URL("../package.json", import.meta.url)));
const distDir = resolve(process.argv[2] ?? join(packageRoot, ".vitepress", "dist"));
const basePath = normalizeBasePath(process.env.BASE_PATH);
const failures: Array<string> = [];

const check = (condition: boolean, message: string): void => {
  if (!condition) {
    failures.push(message);
  }
};

const isFile = async (path: string): Promise<boolean> => {
  try {
    return (await stat(path)).isFile();
  } catch {
    return false;
  }
};

const outputPath = (route: string): string => {
  const path = route.replace(/^\//, "");
  if (!path) {
    return join(distDir, "index.html");
  }
  if (path.endsWith("/")) {
    return join(distDir, path, "index.html");
  }
  return join(distDir, `${path}.html`);
};

const builtDocuments: Array<string> = [];
check(new Set(siteRoutes).size === siteRoutes.length, "Route inventory contains duplicate paths.");

for (const route of siteRoutes) {
  const path = outputPath(route);
  if (await isFile(path)) {
    builtDocuments.push(await readFile(path, "utf8"));
  } else {
    failures.push(`Missing built route: ${route}`);
  }
}

const indexPath = outputPath("/");
if (await isFile(indexPath)) {
  const index = await readFile(indexPath, "utf8");
  const assetReferences = [
    ...index.matchAll(/\b(?:href|src)="([^"]*\/(?:assets|brand|icons)\/[^"#?]+)"/g),
  ].map((match) => match[1]);

  check(
    assetReferences.some((reference) => reference?.startsWith(withBasePath(basePath, "/assets/"))),
    `Missing generated asset reference under ${withBasePath(basePath, "/assets/")}`,
  );
  check(
    index.includes(`href="${withBasePath(basePath, "/assets/")}`),
    `Missing generated stylesheet under ${withBasePath(basePath, "/assets/")}`,
  );
  check(
    index.includes(`src="${withBasePath(basePath, "/assets/")}`),
    `Missing generated script under ${withBasePath(basePath, "/assets/")}`,
  );
  check(
    assetReferences.every((reference) => reference?.startsWith(`${basePath}/`)),
    `Built asset reference escapes the configured base path ${basePath || "/"}.`,
  );

  const iconHref = withBasePath(basePath, headIcon);
  check(index.includes(`href="${iconHref}"`), `Missing head icon reference: ${iconHref}`);

  const socialImage = "https://marimo-team.github.io/marimo-studio/og.png";
  const openGraphImageTag = index.match(/<meta\b[^>]*\bproperty="og:image"[^>]*>/)?.[0];
  check(
    openGraphImageTag?.includes(`content="${socialImage}"`) ?? false,
    `Missing Open Graph image: ${socialImage}`,
  );
}

for (const [name, content] of await siteFiles()) {
  const path = join(distDir, name);
  check(
    (await isFile(path)) && Buffer.from(content).equals(await readFile(path)),
    `Missing or outdated brand file: /${name}`,
  );
}

// GitHub and PyPI show these pictures from the published site.
const repository = resolve(packageRoot, "../..");
for (const readme of ["README.md", "packages/marimo-studio/README.md"]) {
  const markdown = await readFile(join(repository, readme), "utf8");
  for (const [url, name] of markdown.matchAll(
    /https:\/\/marimo-team\.github\.io\/marimo-studio\/([\w./@-]+\.(?:png|svg|webp))/g,
  )) {
    check(await isFile(join(distDir, name)), `${readme} shows a file the site lacks: ${url}`);
  }
}

const renderedSite = builtDocuments.join("\n");
for (const route of siteRoutes) {
  const href = withBasePath(basePath, route);
  check(renderedSite.includes(`href="${href}"`), `Missing base-aware navigation link: ${href}`);
}

// An embedded export loads when its entry document's local scripts and
// stylesheets exist and the recording it names holds every state it lists.
const localReferences = (document: string): Array<string> =>
  [...document.matchAll(/<(?:script|link)\b[^>]*\b(?:src|href)="(\.\/[^"#?]+)"/g)].map(
    (match) => match[1],
  );

const verifyExport = async (root: string, name: string): Promise<void> => {
  const entry = join(root, "index.html");
  if (!(await isFile(entry))) {
    failures.push(`Missing example export: ${name}`);
    return;
  }
  const document = await readFile(entry, "utf8");
  for (const reference of localReferences(document)) {
    check(await isFile(join(root, reference)), `${name} references a missing file: ${reference}`);
  }
  const sources = /\bdata-marimo-studio-sources="([^"]+)"/.exec(document)?.[1] ?? "{}";
  // SAFETY: the export writes this attribute as `Entry.SOURCES` describes.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const entries = JSON.parse(sources.replaceAll(/&#34;|&quot;/g, '"')) as {
    readonly [name: string]: { readonly snapshot?: string; readonly browser?: string };
  };
  const source = entries[""];
  const recordingPath = source?.snapshot;
  if (recordingPath === undefined) {
    check(source?.browser !== undefined, `${name} names neither a recording nor a browser host`);
    return;
  }
  const recordingFile = join(root, recordingPath, "recording.json");
  if (!(await isFile(recordingFile))) {
    failures.push(`${name} is missing its recording: ${recordingPath}recording.json`);
    return;
  }
  // SAFETY: the export writes this file as a marimo-export recording, version 1.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const recording = JSON.parse(await readFile(recordingFile, "utf8")) as {
    version: number;
    states: ReadonlyArray<{ names: ReadonlyArray<string>; state: { sha256: string } }>;
    default: string;
  };
  check(recording.version === 1, `${name} has recording version ${recording.version}`);
  check(
    recording.states.some(({ names }) => names.includes(recording.default)),
    `${name} has no recorded default state`,
  );
  for (const { state } of recording.states) {
    check(
      await isFile(join(dirname(recordingFile), "states", `${state.sha256}.json`)),
      `${name} is missing recorded state ${state.sha256}`,
    );
  }
};

await verifyExport(join(distDir, "examples", "demo", "dashboard"), "demo/dashboard");

for (const family of documentationExampleFamilies) {
  check(
    await isFile(join(distDir, "thumbnails", family.slug, "notebook.webp")),
    `Missing notebook thumbnail: ${family.slug}`,
  );
  for (const view of family.views) {
    await verifyExport(
      join(distDir, "examples", family.slug, view.key),
      `${family.slug}/${view.key}`,
    );
    check(
      await isFile(join(distDir, "thumbnails", family.slug, `${view.key}.webp`)),
      `Missing example thumbnail: ${family.slug}/${view.key}`,
    );
    check(
      await isFile(join(distDir, "posters", family.slug, `${view.key}.webp`)),
      `Missing example poster: ${family.slug}/${view.key}`,
    );
  }
}

for (const generated of ["llms.txt", "llms-full.txt", "robots.txt", "sitemap.xml"]) {
  check(
    await isFile(join(distDir, generated)),
    `Missing generated documentation file: ${generated}`,
  );
}

const llmsPath = join(distDir, "llms.txt");
if (await isFile(llmsPath)) {
  const index = await readFile(llmsPath, "utf8");
  const home = (await isFile(indexPath)) ? await readFile(indexPath, "utf8") : "";
  const heading = /<h1 class="heading"[^>]*>(.*?)<\/h1>/s.exec(home)?.[1] ?? "";
  const headingText = heading
    .replaceAll(/<br\s*\/?>/g, " ")
    .replaceAll(/<[^>]+>/g, "")
    .trim();
  check(
    index.includes(`\n> ${headingText}\n`),
    `Documentation index summary differs from the home heading: ${headingText}`,
  );
  const links = [...index.matchAll(/\]\((https:\/\/marimo-team\.github\.io\/[^)]+\.md)\)/g)];
  check(links.length > 0, "Documentation index contains no Markdown page links.");
  for (const match of links) {
    const url = new URL(match[1]);
    const prefix = `${basePath}/`;
    check(url.pathname.startsWith(prefix), `Index link escapes the deployment base: ${url.href}`);
    const target = url.pathname.slice(prefix.length);
    check(await isFile(join(distDir, target)), `Missing documentation index target: ${url.href}`);
  }
}

const sitemapPath = join(distDir, "sitemap.xml");
if (await isFile(sitemapPath)) {
  const sitemap = await readFile(sitemapPath, "utf8");
  for (const route of siteRoutes) {
    const cleanRoute = route === "/" ? "" : route.replace(/^\//, "");
    const canonical = new URL(cleanRoute, "https://marimo-team.github.io/marimo-studio/").href;
    check(sitemap.includes(`<loc>${canonical}</loc>`), `Sitemap is missing route: ${canonical}`);
  }
}

if (failures.length > 0) {
  console.error(
    `Documentation build verification failed:\n${failures.map((failure) => `- ${failure}`).join("\n")}`,
  );
  process.exitCode = 1;
} else {
  console.log(`Verified ${siteRoutes.length} documentation routes.`);
}
