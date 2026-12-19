export const routes = {
  home: "/",
  whatIsStudio: "/what-is-studio",
  howStudioWorks: "/how-studio-works",
  conceptsRoot: "/concepts/",
  concepts: {
    hostProtocol: "/concepts/host-protocol",
    viewsAndProjects: "/concepts/views-and-projects",
    grantsAndCapabilities: "/concepts/grants-and-capabilities",
    deliveryModes: "/concepts/delivery-modes",
  },
  examplesRoot: "/examples/",
  examples: {
    index: "/examples/",
    quadraticPrograms: "/examples/quadratic-programs",
    athletes: "/examples/athletes",
    earthquakes: "/examples/earthquakes",
    occupancy: "/examples/occupancy",
  },
  guideRoot: "/guide/",
  guide: {
    index: "/guide/",
    gettingStarted: "/guide/getting-started",
    workInStudio: "/guide/work-in-studio",
    hostedEditors: "/guide/hosted-editors",
    marimohub: "/guide/marimohub",
    viewPages: "/guide/view-pages",
    values: "/guide/values",
    sites: "/guide/sites",
    otherHosts: "/guide/other-hosts",
    formats: "/guide/formats",
    styling: "/guide/styling",
    codingAgents: "/guide/coding-agents",
    lens: "/guide/lens",
    viewProviders: "/guide/view-providers",
    export: "/guide/export",
    recordedStates: "/guide/recorded-states",
    serve: "/guide/serve",
    troubleshooting: "/guide/troubleshooting",
    upgrade: "/guide/upgrade",
  },
  referenceRoot: "/reference/",
  reference: {
    index: "/reference/",
    glossary: "/reference/glossary",
    cli: "/reference/cli",
    configuration: "/reference/configuration",
    projections: "/reference/projections",
    pageApi: "/reference/page-api",
    pythonApi: "/reference/python-api",
    providerApi: "/reference/provider-api",
    builtInProviders: "/reference/built-in-providers",
    errorsAndJson: "/reference/errors-and-json",
    limits: "/reference/limits",
    studioApi: "/reference/studio-api",
    compatibility: "/reference/compatibility",
  },
} as const;

export const exampleItems = [
  { text: "Examples", link: routes.examples.index },
  { text: "Quadratic programs", link: routes.examples.quadraticPrograms },
  { text: "Rio 2016 athletes", link: routes.examples.athletes },
  { text: "Earthquake watch", link: routes.examples.earthquakes },
  { text: "Building occupancy", link: routes.examples.occupancy },
];

export const startItems = [
  { text: "What is Studio?", link: routes.whatIsStudio },
  { text: "Get started", link: routes.guide.gettingStarted },
  { text: "How Studio works", link: routes.howStudioWorks },
];

export const conceptItems = [
  { text: "The host protocol and Studio", link: routes.concepts.hostProtocol },
  { text: "Views, projects, and results", link: routes.concepts.viewsAndProjects },
  { text: "Grants and capabilities", link: routes.concepts.grantsAndCapabilities },
  { text: "Live, served, and exported", link: routes.concepts.deliveryModes },
];

export const authoringItems = [
  { text: "Guide overview", link: routes.guide.index },
  { text: "Work in the Studio shell", link: routes.guide.workInStudio },
  { text: "Use Studio behind a proxy", link: routes.guide.hostedEditors },
  { text: "Use Studio in marimohub", link: routes.guide.marimohub },
  { text: "Choose a format", link: routes.guide.formats },
  { text: "Display outputs and variables", link: routes.guide.viewPages },
  { text: "Combine notebooks in a site", link: routes.guide.sites },
  { text: "Build views over another host", link: routes.guide.otherHosts },
  { text: "Read and transform values", link: routes.guide.values },
  { text: "Style a view", link: routes.guide.styling },
  { text: "Work with coding agents", link: routes.guide.codingAgents },
  { text: "Select results with Lens", link: routes.guide.lens },
  { text: "Add a view provider", link: routes.guide.viewProviders },
];

export const deliveryItems = [
  { text: "Export a view", link: routes.guide.export },
  { text: "Record states for an export", link: routes.guide.recordedStates },
  { text: "Serve views to readers", link: routes.guide.serve },
  { text: "Troubleshoot Studio", link: routes.guide.troubleshooting },
  { text: "Upgrade from Studio 0.4.2", link: routes.guide.upgrade },
];

export const guideItems = [...authoringItems, ...deliveryItems];

export const referenceItems = [
  { text: "Overview", link: routes.reference.index },
  { text: "CLI", link: routes.reference.cli },
  { text: "Configuration", link: routes.reference.configuration },
  { text: "Hosts, states, and events", link: routes.reference.projections },
  { text: "Page API", link: routes.reference.pageApi },
  { text: "Python API", link: routes.reference.pythonApi },
  { text: "View provider API", link: routes.reference.providerApi },
  { text: "Built-in view providers", link: routes.reference.builtInProviders },
  { text: "Errors and JSON", link: routes.reference.errorsAndJson },
  { text: "Limits", link: routes.reference.limits },
  { text: "Studio API", link: routes.reference.studioApi },
  { text: "Compatibility and support", link: routes.reference.compatibility },
  { text: "Glossary", link: routes.reference.glossary },
];

export const projectItems = [
  {
    text: "Issues and support",
    link: "https://github.com/marimo-team/marimo-studio/issues",
  },
  {
    text: "Security policy",
    link: "https://github.com/marimo-team/marimo-studio/blob/main/SECURITY.md",
  },
  {
    text: "Contributing",
    link: "https://github.com/marimo-team/marimo-studio/blob/main/CONTRIBUTING.md",
  },
];

export const siteRoutes = [
  routes.home,
  ...startItems.map(({ link }) => link),
  ...conceptItems.map(({ link }) => link),
  ...exampleItems.map(({ link }) => link),
  ...guideItems.map(({ link }) => link),
  ...referenceItems.map(({ link }) => link),
];

export const headIcons = {
  light: "/brand/marimo-studio-mark-light.svg",
  dark: "/brand/marimo-studio-mark-dark.svg",
} as const;

export const normalizeBasePath = (value: string | undefined): string => {
  const baseName = value?.trim().replaceAll(/^\/+|\/+$/g, "");
  return baseName ? `/${baseName}` : "";
};

export const withBasePath = (basePath: string, path: string): string => `${basePath}${path}`;
