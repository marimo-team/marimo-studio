export interface DocumentationTechnology {
  description: string;
  name: string;
  projectUrl: `https://github.com/${string}`;
}

export const documentationTechnologies = {
  d3: {
    description: "A JavaScript library for data-driven SVG and web visualization.",
    name: "D3",
    projectUrl: "https://github.com/d3/d3",
  },
  notebookKit: {
    description: "Reactive JavaScript, Markdown, and HTML cells in an open notebook format.",
    name: "Notebook Kit",
    projectUrl: "https://github.com/observablehq/notebook-kit",
  },
  mapLibre: {
    description: "An open-source TypeScript library for interactive vector maps.",
    name: "MapLibre",
    projectUrl: "https://github.com/maplibre/maplibre-gl-js",
  },
  latex: {
    description: "A document preparation system for typeset papers and journal articles.",
    name: "LaTeX",
    projectUrl: "https://github.com/latex3/latex2e",
  },
  katex: {
    description: "A fast typesetting library for TeX math in web pages.",
    name: "KaTeX",
    projectUrl: "https://github.com/KaTeX/KaTeX",
  },
  marimo: {
    description: "Reactive Python notebooks for data, computation, controls, and reusable results.",
    name: "marimo",
    projectUrl: "https://github.com/marimo-team/marimo",
  },
  mosaic: {
    description: "A framework for linked, scalable visualization over data systems.",
    name: "Mosaic",
    projectUrl: "https://github.com/uwdata/mosaic",
  },
  quarto: {
    description:
      "A publishing system that renders Markdown with front matter into styled documents.",
    name: "Quarto",
    projectUrl: "https://github.com/quarto-dev/quarto-cli",
  },
  observablePlot: {
    description: "A concise JavaScript API for exploratory data visualization.",
    name: "Observable Plot",
    projectUrl: "https://github.com/observablehq/plot",
  },
  react: {
    description: "A component library for building interactive web interfaces.",
    name: "React",
    projectUrl: "https://github.com/facebook/react",
  },
  recharts: {
    description: "A composable charting library built with React.",
    name: "Recharts",
    projectUrl: "https://github.com/recharts/recharts",
  },
  revealJs: {
    description: "An HTML presentation framework for navigable slide decks.",
    name: "Reveal.js",
    projectUrl: "https://github.com/hakimel/reveal.js",
  },
  shower: {
    description: "An HTML presentation engine for keyboard, touch, and overview navigation.",
    name: "Shower",
    projectUrl: "https://github.com/shower/shower",
  },
  svelte: {
    description: "A compiler-based framework for concise reactive web interfaces.",
    name: "Svelte",
    projectUrl: "https://github.com/sveltejs/svelte",
  },
  pdfcn: {
    description: "Customizable shadcn-style PDF components for React, rendered with Takumi.",
    name: "pdfcn",
    projectUrl: "https://github.com/shadcn-labs/pdfcn",
  },
  typst: {
    description: "A markup-based typesetting system for papers, reports, and PDF documents.",
    name: "Typst",
    projectUrl: "https://github.com/typst/typst",
  },
  tectonic: {
    description: "A self-contained TeX engine that fetches the packages a document uses.",
    name: "Tectonic",
    projectUrl: "https://github.com/tectonic-typesetting/tectonic",
  },
  threeJs: {
    description: "A JavaScript 3D rendering library for the web.",
    name: "Three.js",
    projectUrl: "https://github.com/mrdoob/three.js",
  },
  vanillaHtml: {
    description: "Browser-native HTML, CSS, and JavaScript with no framework runtime.",
    name: "Plain HTML",
    projectUrl: "https://github.com/whatwg/html",
  },
} as const satisfies Record<string, DocumentationTechnology>;

export const documentationExampleSource = {
  repository: "https://github.com/marimo-team/marimo-studio",
  revision: "main",
  viewProjectsRoot: "examples/studio",
} as const;

/**
 * Poster shape on the landing page. Scrolling pages use `tall`, and
 * single-screen apps and decks use `wide`.
 */
export type DocumentationPosterShape = "tall" | "wide";

/** Viewport, in CSS pixels, that captures each poster shape. */
export const documentationPosterViewports = {
  tall: { height: 1600, width: 1280 },
  wide: { height: 800, width: 1280 },
} as const satisfies Record<DocumentationPosterShape, { height: number; width: number }>;

export interface DocumentationExampleView {
  key: string;
  label: string;
  prompt: string;
  poster: DocumentationPosterShape;
  technologies: ReadonlyArray<DocumentationTechnology>;
}

export interface DocumentationExampleFamily {
  notebook: string;
  slug: string;
  title: string;
  views: ReadonlyArray<DocumentationExampleView>;
}

export const documentationExampleFamilies = [
  {
    notebook: "examples/quadratic_program.py",
    slug: "quadratic-programs",
    title: "Quadratic programs",
    views: [
      {
        key: "lecture",
        label: "Lecture",
        prompt: "On slide 6, change the shape of the objective and watch the optimum move.",
        poster: "wide",
        technologies: [documentationTechnologies.react, documentationTechnologies.revealJs],
      },
      {
        key: "explainer",
        label: "Explainer",
        prompt: "Move the direction slider and compare the plot with the solution table.",
        poster: "tall",
        technologies: [documentationTechnologies.vanillaHtml],
      },
      {
        key: "lab",
        label: "Lab",
        prompt: "Turn the dial to see where the optimal solution meets a constraint.",
        poster: "wide",
        technologies: [documentationTechnologies.svelte, documentationTechnologies.d3],
      },
      {
        key: "report",
        label: "Report",
        prompt: "Compare the constraints in the plot with their slack in the table.",
        poster: "tall",
        technologies: [documentationTechnologies.typst],
      },
    ],
  },
  {
    notebook: "examples/athletes.py",
    slug: "athletes",
    title: "Rio 2016 athletes",
    views: [
      {
        key: "overview",
        label: "Overview",
        prompt: "Choose a sport to see its roster and medal counts.",
        poster: "tall",
        technologies: [documentationTechnologies.vanillaHtml],
      },
      {
        key: "explorer",
        label: "Explorer",
        prompt: "Select an age range to compare athletes across sports.",
        poster: "tall",
        technologies: [documentationTechnologies.svelte, documentationTechnologies.mosaic],
      },
      {
        key: "field",
        label: "Field",
        prompt: "Step through the presentation to regroup the athletes by sport and medal status.",
        poster: "wide",
        technologies: [
          documentationTechnologies.vanillaHtml,
          documentationTechnologies.shower,
          documentationTechnologies.threeJs,
        ],
      },
      {
        key: "paper",
        label: "Paper",
        prompt:
          "Choose a sport to see how the fitted relationship between height and mass changes.",
        poster: "tall",
        technologies: [documentationTechnologies.quarto, documentationTechnologies.katex],
      },
    ],
  },
  {
    notebook: "examples/earthquakes.py",
    slug: "earthquakes",
    title: "Earthquake watch",
    views: [
      {
        key: "story",
        label: "Story",
        prompt: "Scroll through a week of earthquakes and follow the epicenters on the map.",
        poster: "tall",
        technologies: [
          documentationTechnologies.vanillaHtml,
          documentationTechnologies.observablePlot,
        ],
      },
      {
        key: "operations",
        label: "Operations",
        prompt: "Raise the minimum magnitude to see which earthquakes stay on the map.",
        poster: "wide",
        technologies: [documentationTechnologies.react, documentationTechnologies.mapLibre],
      },
      {
        key: "briefing",
        label: "Briefing",
        prompt: "Move the comparison slider to see how magnitude affects energy release.",
        poster: "wide",
        technologies: [
          documentationTechnologies.react,
          documentationTechnologies.revealJs,
          documentationTechnologies.d3,
        ],
      },
      {
        key: "bulletin",
        label: "Bulletin",
        prompt:
          "Change the magnitude threshold and compare the event counts with the fitted curve.",
        poster: "tall",
        technologies: [documentationTechnologies.quarto, documentationTechnologies.observablePlot],
      },
    ],
  },
  {
    notebook: "examples/occupancy.py",
    slug: "occupancy",
    title: "Building occupancy",
    views: [
      {
        key: "monitor",
        label: "Monitor",
        prompt: "Change the sensor signal to compare readings over the same period.",
        poster: "tall",
        technologies: [
          documentationTechnologies.notebookKit,
          documentationTechnologies.observablePlot,
        ],
      },
      {
        key: "pdf-report",
        label: "Field report",
        prompt: "Choose a set of observations and inspect the room-use summary in the PDF.",
        poster: "tall",
        technologies: [documentationTechnologies.react, documentationTechnologies.pdfcn],
      },
      {
        key: "paper",
        label: "Journal paper",
        prompt: "Compare the sensor readings with the occupancy score in the typeset paper.",
        poster: "tall",
        technologies: [documentationTechnologies.latex, documentationTechnologies.tectonic],
      },
      {
        key: "model-review",
        label: "Model review",
        prompt: "Drag the threshold to compare false alarms with missed detections.",
        poster: "wide",
        technologies: [documentationTechnologies.react, documentationTechnologies.recharts],
      },
    ],
  },
] as const satisfies ReadonlyArray<DocumentationExampleFamily>;

/** One captured page of an example family: its notebook or one of its views. */
export interface DocumentationExamplePage {
  /** `notebook`, or the view key. */
  key: string;
  label: string;
  /** The notebook's file name, or the technologies the view is built with. */
  detail: string;
  notebook: boolean;
  /** `FAMILY/KEY`, the page's folder under the exported examples. */
  path: string;
}

/** The notebook page, then every view page in catalog order. */
export const documentationExamplePages = ({
  notebook,
  slug,
  views,
}: DocumentationExampleFamily): Array<DocumentationExamplePage> => [
  {
    detail: notebook.split("/").at(-1) ?? notebook,
    key: "notebook",
    label: "Notebook",
    notebook: true,
    path: `${slug}/notebook`,
  },
  ...views.map(({ key, label, technologies }) => ({
    detail: technologies.map(({ name }) => name).join(" · "),
    key,
    label,
    notebook: false,
    path: `${slug}/${key}`,
  })),
];

/**
 * The example wall heads a column with each notebook and stacks its views
 * beneath it, on a plane tilted away from the reader. The landing page hero
 * scrolls it. Lengths are in card widths, so it keeps the same proportions at
 * any size.
 */
export const documentationExampleWall = {
  /** A card shows a 16:10 page capture beneath its header. */
  aspect: 10 / 16,
  gap: 0.06875,
  perspective: 5,
  rotateX: 38,
  rotateZ: -11,
} as const;
