# References

A reference names one notebook result as `[source:]target`: `total`,
`lab:total`, `lab:metrics["a:b"]`, `lab:probability_chart`. The target is a
cell name, a declared value, or a selector.

**Default.** A target alone reads the view's default notebook: the one the view
sits beside, or the only source a page declares. Adding `[sources.lab]` to
`view.toml` leaves every existing name as it is, and only results of `lab`
carry a prefix. Naming a default that has a name, as in `theory:total` on a
page over `theory`, means the same result as `total`: one element claim, one read,
and one entry in a recording.

**Split.** The part before the first `:` is a source when it matches
`[a-z][a-z0-9-]*`. No cell name, value name, or selector starts that way,
because a colon inside a selector follows a `[` and a quote. The parsers are
`_host/references.py` and `packages/protocol/src/Reference.ts`, and
`protocols/studio/values/conformance/cases/references.json` holds both to the
same cases.

**Bind.** Binding takes a reference and the view's sources, with `None` for the
notebook the view sits beside. It fails with `source-required` on a page over
several sources without a default, whose hint gives the text to write, such as
`lab:total or theory:total`, and with `unknown-source` for a source the view
does not declare. Validation reports both at the line of the host or read, and
the page uses the same codes.

**Carry.** Page elements, the page API, template reads, Quarto shortcodes,
render inputs, `absent`, regions, events, and diagnostics hold the reference as
its author wrote it. A provider reports the references it finds and receives
render inputs under them. The scope of an element that picks its target at runtime
is a reference too: `data-marimo-allow="*"`, or `"lab:*"` for an added
notebook.

**Narrow.** `source_sites` gives code that works on one notebook the sites that
read it, with the targets as that notebook names them. Projections, grants,
captures, and recordings take those sites, and each notebook's host API sees
its own names alone. `view.toml` keeps the names in `[sources.lab]` plain.

| Concern                                           | Home                                               |
| ------------------------------------------------- | -------------------------------------------------- |
| Capabilities, values, and rules of each notebook  | `ViewManifest.sources` and `ViewArtifact.sources`  |
| Where each notebook answers for the page          | `data-marimo-studio-sources` on the entry document |
| Connection and host claims of each notebook       | `Source` in `packages/presentation/src/Sources.ts` |
| Operations, connection, and runtime for page code | `notebook.source(name)`                            |
| Renders over several notebooks                    | [Renders](renders.md)                              |
