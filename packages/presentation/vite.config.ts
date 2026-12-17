import { defineConfig } from "vite-plus";

const contracts = [
  "tests/cell-lifecycle.test.ts",
  "tests/cell-lifecycle-properties.test.ts",
  "tests/dock-lifecycle.test.ts",
  "tests/render-lifecycle.test.ts",
  "tests/revisions-properties.test.ts",
  "tests/value-lifecycle.test.ts",
];

export default defineConfig({
  test: {
    pool: "threads",
    projects: [
      {
        extends: true,
        test: { name: "presentation-contracts", environment: "node", include: contracts },
      },
      {
        extends: true,
        test: {
          name: "presentation-dom",
          environment: "jsdom",
          include: ["tests/**/*.test.ts"],
          exclude: contracts,
        },
      },
    ],
  },
});
