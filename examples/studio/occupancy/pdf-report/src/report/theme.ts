import { defaultPrimitives } from "../pdf/themes/primitives.ts";
import type { PdfcnTheme } from "../pdf/types/pdf-themes.ts";

export const fieldReportTheme: PdfcnTheme = {
  colors: {
    accent: "#206d60",
    background: "#ffffff",
    border: "#d6ddd8",
    destructive: "#943e32",
    foreground: "#1d2e29",
    info: "#42554e",
    muted: "#f1f4ef",
    mutedForeground: "#505e59",
    primary: "#1d2e29",
    primaryForeground: "#ffffff",
    success: "#2f6f63",
    warning: "#c2410c",
  },
  name: "field-report",
  page: {
    orientation: "portrait",
    size: "A4",
  },
  primitives: {
    ...defaultPrimitives,
    typography: { ...defaultPrimitives.typography, xs: 9 },
    spacing: { ...defaultPrimitives.spacing, 0.5: 4, 2: 3 },
  },
  spacing: {
    componentGap: 12,
    page: {
      marginBottom: 46,
      marginLeft: 46,
      marginRight: 46,
      marginTop: 42,
    },
    paragraphGap: 8,
    sectionGap: 20,
  },
  typography: {
    body: {
      fontFamily: "Inter",
      fontSize: 10.5,
      lineHeight: 1.55,
    },
    heading: {
      fontFamily: "Newsreader",
      fontSize: {
        h1: 28,
        h2: 20,
        h3: 15,
        h4: 12.5,
        h5: 11,
        h6: 9.5,
      },
      fontWeight: 400,
      lineHeight: 1.2,
    },
  },
};

export const chartColors = {
  accuracy: fieldReportTheme.colors.foreground,
  precision: "#9b673d",
  recall: fieldReportTheme.colors.accent,
} as const;
