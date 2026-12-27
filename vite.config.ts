import cloudflare from "@cloudflare/oxlint-config/vite-plus";
import { defineConfig } from "vite-plus";

const generated = [
  "**/__marimo__/**",
  "apps/docs/.vitepress/cache/**",
  "apps/docs/.vitepress/dist/**",
  "dist/**",
  "pixi.lock",
  "packages/marimo-studio/src/marimo_studio/_static/**",
];

const providerToolSources = [
  "packages/marimo-studio/src/marimo_studio/_providers/builtin/**/analyzer.ts",
  "packages/marimo-studio/src/marimo_studio/_providers/builtin/**/analyzers/**",
  "packages/marimo-studio/src/marimo_studio/_providers/builtin/**/starters/**",
  "packages/marimo-studio/src/marimo_studio/_providers/builtin/_deno/*.d.ts",
];

// Recording fixtures keep marimo-export's bytes, which their file names hash.
const recordings = ["tests/fixtures/recording/**"];

// Example view projects keep the formatting their starters wrote.
const viewProjects = ["examples/studio/**"];

// The renderer bundle imports marimo's frontend, which only its build resolves.
const rendererBundle = ["packages/outputs/bundle/**"];

const ignored = [
  ...generated,
  ...recordings,
  ...viewProjects,
  ...providerToolSources,
  ...rendererBundle,
];

// Effect 4 ships every module Studio uses, and adapters reach consumers only
// through a composition root.
const effectRestrictedImports = [
  "@effect/platform",
  "@effect/platform/*",
  "@effect/schema",
  "effect/unstable/*",
  "@effect-atom/*",
  "@effect-rx/*",
  "jotai",
  "zod",
];
const adapterImports = ["@marimo-studio/hosts/*", "@marimo-studio/outputs/*"];
const presentationRestrictedImports = [
  "@marimo-studio/studio",
  "@marimo-studio/studio/*",
  "../**/protocol/**",
  "../**/studio/**",
];

const studioPackageRestrictedImports = [
  "@marimo-studio/presentation",
  "@marimo-studio/presentation/*",
  "@marimo-studio/studio",
  "@marimo-studio/studio/*",
  "../**/presentation/**",
  "../**/protocol/**",
];

export default defineConfig({
  fmt: {
    ignorePatterns: ignored,
    sortImports: {
      groups: [
        "type-import",
        ["value-builtin", "value-external"],
        "type-internal",
        "value-internal",
        ["type-parent", "type-sibling", "type-index"],
        ["value-parent", "value-sibling", "value-index"],
        "unknown",
      ],
    },
  },
  lint: {
    extends: [cloudflare],
    categories: {
      correctness: "error",
    },
    env: cloudflare.env,
    ignorePatterns: [...cloudflare.ignorePatterns, ...ignored],
    jsPlugins: [{ name: "vite-plus", specifier: "vite-plus/oxlint-plugin" }],
    options: {
      denyWarnings: true,
      reportUnusedDisableDirectives: "error",
      typeAware: true,
      typeCheck: true,
    },
    rules: {
      "eslint/no-nested-ternary": "error",
      "import/no-cycle": "error",
      "import/no-duplicates": "error",
      // Effect names the error underneath another one `cause`.
      "unicorn/catch-error-name": ["error", { name: "cause" }],
      "vite-plus/prefer-vite-plus-imports": "error",
      // @effect/vitest registers tests through `it.effect` and its variants.
      "vitest/no-standalone-expect": [
        "error",
        {
          additionalTestBlockFunctions: [
            "it.effect",
            "it.effect.each",
            "it.effect.prop",
            "it.live",
            "it.prop",
          ],
        },
      ],
      // Effect and the workspace's own modules are written for namespace
      // imports, as in `import * as Process from "./lib/Process.ts"`.
      "import/no-namespace": "off",
      // DOM code narrows elements and events with `instanceof`, and Effect
      // errors are classes.
      "@nkzw/no-instanceof": "off",
      // Effect's `Data.TaggedEnum` spells a variant without fields as `{}`.
      "typescript/no-empty-object-type": "off",
      // Helpers stay beside the one function that calls them.
      "unicorn/consistent-function-scoping": "off",
      // The shell's status messages, groups, and separators carry valid ARIA
      // roles, and the suggested tags bring form and layout behavior.
      "jsx-a11y/prefer-tag-over-role": "off",
      // The shell's `<details>` menus and `<dialog>` handle their own keys.
      "jsx-a11y/click-events-have-key-events": "off",
      "jsx-a11y/no-noninteractive-element-interactions": "off",
      // Scrollable diagnostics take focus so keyboards can scroll them.
      "jsx-a11y/no-noninteractive-tabindex": "off",
      // Field controls get their label from a `<label htmlFor>` in the parent.
      "jsx-a11y/control-has-associated-label": "off",
    },
    overrides: [
      {
        files: ["apps/browser/**"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: [
                "@marimo-studio/protocol",
                "@marimo-studio/protocol/*",
                "../**/presentation/src/**",
                "../**/protocol/**",
                "../**/studio/src/**",
              ],
            },
          ],
        },
      },
      {
        files: ["packages/presentation/**"],
        rules: {
          "eslint/no-restricted-imports": ["error", { patterns: presentationRestrictedImports }],
        },
      },
      {
        files: ["packages/presentation/src/**"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            { patterns: [...presentationRestrictedImports, ...adapterImports] },
          ],
        },
      },
      {
        files: ["packages/presentation/src/cells/**", "packages/presentation/src/*.ts"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: [
                ...presentationRestrictedImports,
                ...effectRestrictedImports,
                ...adapterImports,
              ],
            },
          ],
        },
      },
      {
        files: ["packages/presentation/src/composition.ts"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            { patterns: [...presentationRestrictedImports, ...effectRestrictedImports] },
          ],
        },
      },
      {
        files: ["packages/notebook/src/**", "packages/hosts/src/**", "packages/outputs/src/**"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: [
                ...effectRestrictedImports,
                ...adapterImports,
                "@marimo-studio/presentation",
                "@marimo-studio/presentation/*",
                "@marimo-studio/studio",
                "@marimo-studio/studio/*",
              ],
            },
          ],
        },
      },
      {
        files: ["packages/studio/**"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: studioPackageRestrictedImports,
            },
          ],
        },
      },
      {
        files: ["packages/studio/src/**"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: [
                ...studioPackageRestrictedImports,
                ...effectRestrictedImports,
                ...adapterImports,
              ],
            },
          ],
        },
      },
      {
        files: ["packages/studio/src/main.tsx"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            { patterns: [...studioPackageRestrictedImports, ...effectRestrictedImports] },
          ],
        },
      },
      {
        files: ["packages/protocol/src/**"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: [
                "@marimo-studio/*",
                "@marimo-team/marimo-export",
                "@marimo-team/marimo-export/*",
                "jotai",
                "node:*",
                "react",
                "react-dom",
                "react-dom/*",
                "../**/presentation/**",
                "../**/studio/**",
              ],
            },
          ],
          "eslint/no-restricted-globals": [
            "error",
            "document",
            "EventSource",
            "fetch",
            "WebSocket",
            "window",
            "XMLHttpRequest",
          ],
        },
      },
      {
        files: [".github/actions/pr-validation/select.ts"],
        rules: {
          "eslint/no-restricted-imports": [
            "error",
            {
              patterns: [
                {
                  group: ["*", "!node:*", "!node:*/*"],
                  message: "The selector runs before the workspace installs dependencies.",
                },
              ],
            },
          ],
        },
      },
      {
        // Playwright fixtures hand each test to a callback named `use`, which
        // this rule reads as React's `use`.
        files: ["apps/e2e/tests/**"],
        rules: {
          "react-hooks/rules-of-hooks": "off",
        },
      },
      {
        // Vue compiles these macros out of `<script setup>`.
        files: ["**/*.vue"],
        globals: {
          defineEmits: "readonly",
          defineExpose: "readonly",
          defineModel: "readonly",
          defineOptions: "readonly",
          defineProps: "readonly",
          defineSlots: "readonly",
          withDefaults: "readonly",
        },
      },
      {
        // Build and verification scripts report their progress on the terminal.
        files: ["**/scripts/**"],
        rules: {
          "eslint/no-console": "off",
        },
      },
      {
        files: ["**/*.test.ts", "**/*.test.tsx", "**/tests/**"],
        rules: {
          "typescript/unbound-method": "off",
        },
      },
      {
        // oxlint 1.79 added React Compiler rules to correctness. These files
        // predate them and use ref, portal host, and effect patterns the rules
        // report. New files keep the rules.
        files: [
          "packages/studio/src/ui/BuildDetails.tsx",
          "packages/studio/src/ui/PaneMenu.tsx",
          "packages/studio/src/ui/Panes.tsx",
          "packages/studio/src/ui/SourceEditor.tsx",
          "packages/studio/src/ui/ViewMenu.tsx",
          "packages/studio/src/ui/WorkspaceMenu.tsx",
          "packages/studio/src/ui/useDisclosureMenu.ts",
        ],
        rules: {
          "react/immutability": "off",
          "react/preserve-manual-memoization": "off",
          "react/refs": "off",
          "react/set-state-in-effect": "off",
        },
      },
    ],
  },
});
