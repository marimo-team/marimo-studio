# Edit a site's pages

Read when the project has a `studio.toml` site: several notebook sources
and named pages. A single notebook needs none of this.

## Inspect sources before editing a page

A site’s `studio.toml` maps source names to notebooks and page names to
`views/<page>/`. Each notebook can run on a separate host. Inspect the running
notebooks before choosing a variable or cell.

```sh
project=studio-coin-lab  # Site directory or notebook file

uvx marimo-studio site sources "$project" \
  --json  # Read the latest host previews and execution status
```

Match `sources[].alias` and `items[].kind` with `items[].name`. Check
`status` before relying on a `preview`. Previews are bounded text and can
be empty. Inspection leaves offline notebooks stopped. Treat previews as
private notebook data.

Use `available` or `marimo-studio site targets "$project" --json` to find a
running notebook. For a source selected at launch, pass the same
`--bind NAME HOST_ID NOTEBOOK_ID` to `site sources` and `open`. Keep
session IDs out of project files. A source with `host` and `notebook_id`
reads a notebook on a host that `[hosts.NAME]` names by URL. Its token
comes from `token_env` or `token_file`, so never write a token into the
project. Studio starts nothing on such a host. When a host asks a question before
a start, ask the user which option to pass with
`--decide NAME DECISION OPTION`.

Read the page's `view.toml` before editing. Each `[sources.NAME]` has
its own capabilities. Use `[]` for cell outputs or `["values"]` for
variable reads. Preserve existing grants. In The Coin Lab, the same name
refers to different values depending on the source.

```html
<span mo-source="theory" mo-value="expected_heads"></span>
<span mo-source="lab" mo-value="expected_heads"></span>
<marimo-cell source="lab" name="probability_chart"></marimo-cell>
```

Edit the page files under `views/<page>/`. Run `marimo-studio open "$project"`
and check the editor’s **Sources** sheet and live **Preview**. With `--json`,
`studio` opens the editor and `url` opens the default page. Verify that a
control changes the intended notebook and leaves the other results intact.

## Check a page

`status`, `view build`, `validate`, and `view inspect` take a notebook or a
`pyproject.toml`, not a `studio.toml`. Check a page with `open` and its
**Preview**, or export the site with `marimo-studio site export` into a
directory outside the site folder.
