import * as Fake from "@marimo-studio/hosts/testing/Fake";
import { Effect, Layer } from "effect";

import * as Notebook from "../src/Notebook.ts";
import { contract, notebook, stream, Upstream } from "../src/testing/Contract.ts";
import * as Stream from "../src/testing/Stream.ts";

const host = Layer.effect(Upstream, Fake.Service).pipe(Layer.provideMerge(Fake.layer(notebook)));

contract("Notebook.layer over the fake host", Notebook.layer.pipe(Layer.provideMerge(host)));

Stream.contract("the notebook stream over the fake host", {
  layer: Notebook.layer.pipe(
    Layer.provideMerge(
      Layer.effect(Stream.Upstream, Fake.Service).pipe(Layer.provideMerge(Fake.layer(notebook))),
    ),
  ),
  state: Effect.map(Notebook.Service, (notebook) => notebook.state),
  fixture: stream,
});
