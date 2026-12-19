/**
 * Download the TeX packages the repository's LaTeX documents use into
 * Tectonic's cache. Tectonic fetches each package on a document's first
 * compile, which can outlast a LaTeX view's download limit on a slow link and
 * the 60 second render deadline of the provider tests. This compiles the LaTeX starter's packages and every
 * example LaTeX view once, without a time limit, through `pixi run`, which
 * provides Tectonic. `TECTONIC_CACHE_DIR` selects the cache directory.
 *
 * @module
 */
import { Console, Effect, FileSystem, Path } from "effect";
import { Command } from "effect/cli";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { root } from "./lib/Repository.ts";

// The starter's preamble, the packages its instructions name, and the fonts
// that T1 text, math, and the provider tests select.
const packages = String.raw`\documentclass[11pt]{article}
\usepackage[a4paper, margin=2.5cm]{geometry}
\usepackage[T1,TU]{fontenc}
\usepackage{booktabs}
\usepackage{microtype}
\usepackage{siunitx}
\usepackage{xcolor}
\usepackage[en-GB, calc]{datetime2}
\usepackage{hyperref}
\usepackage{marimo}
\begin{document}
\section*{Packages}
Text \textbf{bold} \textit{italic} \texttt{mono} {\footnotesize small}
\num{0.333} \qty{21.2}{\percent} $\alpha \geq \frac{1}{2}$
\marimonum{share} \marimodate{day} \marimographics[width=4cm]{figure}
{\fontencoding{T1}\selectfont T1 \textdegree{} \textendash{} \guillemotleft{}}
\end{document}
`;

const starter =
  "packages/marimo-studio/src/marimo_studio/_providers/builtin/latex/starters/default/files/marimo.sty";

/** Compile the starter's packages and every example LaTeX view once. */
export const prefetch = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const work = yield* fs.makeTempDirectoryScoped({ prefix: "tex-packages-" });
  const compile = (directory: string, document: string) =>
    Process.read(
      "pixi",
      [
        "run",
        "--locked",
        "--manifest-path",
        path.join(root, "pixi.toml"),
        "tectonic",
        "-X",
        "compile",
        "--untrusted",
        "--outdir",
        work,
        "--",
        document,
      ],
      { cwd: directory },
    );

  yield* Console.error("tex-packages: compiling the LaTeX starter and example views.");
  yield* fs.copyFile(path.join(root, starter), path.join(work, "marimo.sty"));
  yield* fs.writeFileString(path.join(work, "packages.tex"), packages);
  yield* compile(work, "packages.tex");

  const manifests = yield* fs.glob("examples/studio/*/*/view.toml", { root });
  for (const manifest of manifests.toSorted()) {
    const source = yield* fs.readFileString(path.join(root, manifest));
    if (/^provider = "marimo-studio\/latex"$/m.test(source)) {
      yield* compile(path.join(root, path.dirname(manifest)), "main.tex");
    }
  }
}).pipe(Effect.scoped);

export const command = Command.make("tex-packages", {}, () => prefetch).pipe(
  Command.withDescription("Download the TeX packages the LaTeX starter and examples use."),
);

if (import.meta.main) {
  Node.main(command);
}
