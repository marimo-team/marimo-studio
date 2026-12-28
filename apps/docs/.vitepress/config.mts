import type { HeadConfig, Plugin, UserConfig } from "vitepress";

import { colors } from "@marimo-studio/brand/Colors";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitepress";
import llmstxt from "vitepress-plugin-llms";

import { glossaryLinks } from "./glossary.ts";
import {
  authoringItems,
  conceptItems,
  connectionItems,
  exampleItems,
  headIcon,
  normalizeBasePath,
  projectItems,
  referenceItems,
  routes,
  startItems,
  withBasePath,
} from "./routes.ts";
import { shellNotes } from "./shell-notes.ts";
import { sidebarCollapsedClass, sidebarStorageKey } from "./sidebar-state.ts";

const repository = "https://github.com/marimo-team/marimo-studio";
const siteUrl = new URL("https://marimo-team.github.io/marimo-studio/");
const socialImage = new URL("og.png", siteUrl).href;
const socialDescription =
  "Build pages, slides, and reports from your marimo notebook’s outputs and variables. Share them live or export static files.";
const basePath = normalizeBasePath(process.env.BASE_PATH);
const publicDir = fileURLToPath(new URL("../public", import.meta.url));
const publicPath = (path: string): string => withBasePath(basePath, path);
const canonicalUrl = (page: string): string => {
  const route = page
    .replace(/^\/+/, "")
    .replace(/(^|\/)index\.md$/, "$1")
    .replace(/\.md$/, "");
  return new URL(route, siteUrl).href;
};
// SAFETY: vitepress-plugin-llms returns two Vite plugins whose standard hooks
// are loaded and executed by this VitePress version during every docs build.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const llmsPlugins = llmstxt({
  // The plugin appends the VitePress base, so the domain is the site origin.
  domain: siteUrl.origin,
  excludeIndexPage: false,
}) as [Plugin, Plugin];
const viteConfig: UserConfig["vite"] = {
  plugins: llmsPlugins,
  publicDir,
};
export default defineConfig({
  base: basePath ? `${basePath}/` : "/",
  cleanUrls: true,
  description: socialDescription,
  head: [
    [
      "script",
      { id: "check-sidebar" },
      // Restores a hidden sidebar before the first paint, as the default theme's
      // check-dark-mode script does for the appearance.
      `try{localStorage.getItem("${sidebarStorageKey}")==="collapsed"&&document.documentElement.classList.add("${sidebarCollapsedClass}")}catch{}`,
    ],
    ["link", { href: publicPath(headIcon), rel: "icon", type: "image/svg+xml" }],
    [
      "style",
      {},
      `:root{--studio-green:${colors.light.green}}.dark{--studio-green:${colors.dark.green}}`,
    ],
  ],
  lang: "en-US",
  lastUpdated: true,
  markdown: {
    codeTransformers: [shellNotes],
    config: (md) => {
      md.use(glossaryLinks);
    },
  },
  sitemap: { hostname: siteUrl.href },
  srcDir: "../../docs",
  title: "marimo-studio",
  transformHead({ assets, description, page, title }): Array<HeadConfig> {
    const canonical = canonicalUrl(page);
    const pageDescription = description || socialDescription;
    const fonts = assets.filter((asset) =>
      /\/(?:rubik-latin-500|fira-mono-latin-400)-normal\.[\w-]+\.woff2$/.test(asset),
    );

    return [
      ...fonts.map((href): HeadConfig => [
        "link",
        { as: "font", crossorigin: "", href, rel: "preload", type: "font/woff2" },
      ]),
      ["link", { href: canonical, rel: "canonical" }],
      ["meta", { property: "og:type", content: "website" }],
      ["meta", { property: "og:site_name", content: "marimo-studio" }],
      ["meta", { property: "og:locale", content: "en_US" }],
      ["meta", { property: "og:title", content: title }],
      ["meta", { property: "og:description", content: pageDescription }],
      ["meta", { property: "og:url", content: canonical }],
      ["meta", { property: "og:image", content: socialImage }],
      ["meta", { property: "og:image:width", content: "2400" }],
      ["meta", { property: "og:image:height", content: "1260" }],
      [
        "meta",
        {
          property: "og:image:alt",
          content:
            "A slider and a bar chart of monthly revenue in a marimo notebook, beside a web page that shows the same slider and chart",
        },
      ],
      ["meta", { name: "twitter:title", content: title }],
      ["meta", { name: "twitter:description", content: pageDescription }],
      ["meta", { name: "twitter:image", content: socialImage }],
    ];
  },
  themeConfig: {
    editLink: {
      pattern: `${repository}/edit/main/docs/:path`,
      text: "Edit this page on GitHub",
    },
    footer: {
      message:
        'marimo-studio is a collaboration of <a class="studio-footer-link" href="https://marimo.io/">marimo team</a>, <a class="studio-footer-link" href="https://ivia.ethz.ch/">ETH Zurich IVIA Lab</a>, and <a class="studio-footer-link" href="https://dig.cmu.edu/team">CMU Data Interaction Group</a>',
    },
    logo: {
      alt: "marimo-studio",
      dark: "/brand/marimo-studio-lockup-horizontal-dark.svg",
      light: "/brand/marimo-studio-lockup-horizontal-light.svg",
    },
    nav: [
      {
        text: "Overview",
        link: routes.whatIsStudio,
        activeMatch: "^/(?:what-is-studio|how-studio-works)$",
      },
      { text: "Guides", link: routes.guide.index, activeMatch: "^/guide/" },
      {
        text: "Concepts",
        link: routes.concepts.viewsAndProjects,
        activeMatch: "^/concepts/",
      },
      { text: "Examples", link: routes.examples.index, activeMatch: "^/examples/" },
      { text: "Reference", link: routes.reference.index, activeMatch: "^/reference/" },
      { text: "Project", items: projectItems },
    ],
    outline: [2, 3],
    search: { provider: "local" },
    sidebar: {
      [routes.home]: [
        {
          text: "Start",
          collapsed: false,
          items: startItems,
        },
        {
          text: "Build further",
          collapsed: false,
          items: authoringItems,
        },
        {
          text: "Other notebooks and servers",
          collapsed: true,
          items: connectionItems,
        },
        {
          text: "Concepts",
          collapsed: true,
          items: conceptItems,
        },
        { text: "Examples", link: routes.examples.index },
        { text: "Reference", link: routes.reference.index },
      ],
      [routes.examplesRoot]: [
        {
          text: "Examples",
          collapsed: false,
          items: exampleItems,
        },
      ],
      [routes.referenceRoot]: [
        {
          text: "Reference",
          collapsed: false,
          items: referenceItems,
        },
      ],
    },
    siteTitle: false,
    socialLinks: [{ icon: "github", link: repository }],
  },
  vite: viteConfig,
});
