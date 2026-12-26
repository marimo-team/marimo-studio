# Documentation workflow

`docs/` is the public manual. `apps/docs` builds it into a
[VitePress](https://vitepress.dev/) site that
[GitHub Pages](https://docs.github.com/en/pages) serves at
`https://marimo-team.github.io/marimo-studio/`.

```console
pnpm docs:dev       # development server through Portless
pnpm docs:build     # tests, VitePress build, and build verification
pnpm docs:preview   # serve the last build
```

## Source ownership

| Source                                       | Owns                                                                                  |
| -------------------------------------------- | ------------------------------------------------------------------------------------- |
| `docs/`                                      | Concepts, guides, examples, and reference                                             |
| `apps/docs/.vitepress/routes.ts`             | Page routes, navigation, and the route inventory                                      |
| `apps/docs/.vitepress/config.mts`            | VitePress behavior, metadata, search, theme, and base path                            |
| `apps/docs/.vitepress/theme/`                | Site layout and the components pages embed                                            |
| `apps/docs/examples.ts`                      | Example families, their views, and the technologies they use                          |
| `packages/brand`                             | The logo, the tab icon, the social image, and the site's green                        |
| `apps/docs/public/`                          | Icons, screenshots, thumbnails, posters, the example wall, and figures                |
| `apps/docs/scripts/source-integrity.test.ts` | Page titles and descriptions, the route inventory, local links, and heading fragments |
| `apps/docs/scripts/verify-build.ts`          | Built routes, base-aware links, head assets, the documentation index, and the sitemap |

Every public page needs a title, a description, and one route in
`siteRoutes`. Add a new page to the matching list in `routes.ts` so
navigation, the sidebar, and route verification read one record.

## Page shape

Write one page for one reader task or one reference contract. Start with the
feature, command, or decision, put the smallest working example before
variants, explain what the example shows, keep caveats beside the command
they affect, and link to reference instead of repeating architecture. The
root README and the [Python package description](../packages/marimo-studio/README.md)
show what you can build, give the first command, and link to the guides.
Each TypeScript package README explains its role and links to its entry points.

## Annotate shell commands

In a `sh` block, put each argument you want to explain on its own line.
Start the block with a comment for each argument. Leave at least two spaces
between the first word of the argument line and its explanation, then a
blank line before the command.

```sh
# report    Name for the new view
# --target  Add the view to this notebook

uvx marimo-studio view create \
  report \
  --target analysis.py
```

[The docs renderer](../apps/docs/.vitepress/shell-notes.ts) displays the
comments beside the matching lines and excludes them from copied commands.
Keeping comments above the command in Markdown lets the shell interpret
each trailing backslash as a line continuation.

## Serve and build

`pnpm docs:dev` runs VitePress through [Portless](https://portless.sh/),
which assigns a free port and serves it at
`https://docs.marimo-studio.localhost/`, with a branch prefix in a linked Git
worktree. Use the URL it prints. From a terminal, Portless may ask for
administrator access the first time to bind port 443 and trust its local
certificate authority. Without a terminal, Portless exits instead of
asking, so start its proxy on an unprivileged port with
`PORTLESS_PORT=1355 pnpm docs:dev`. The URL then includes `:1355`, and later
runs reuse that proxy.
`pnpm docs:preview` serves the last build at
`https://preview.docs.marimo-studio.localhost/` the same way.

`pnpm docs:build` builds the browser assets, runs the source tests, exports
the example views, runs the examples of "Display outputs and variables" and
"Read and transform values" with `scripts/guide-examples.ts`, builds the site,
and runs `verify-build.ts`. The guide examples run on the notebook the first
page shows in full, one view per HTML example, under
`marimo-studio validate --level runtime`, so keep that notebook complete and
every example on those pages valid against it. The site also emits local search data, `llms.txt`, and
`llms-full.txt`. The Python package names the published `llms.txt` as its
`Documentation Index` project URL.

## Change the logo or the social image

`packages/brand` draws the logo files, the tab icon, and the image a shared
link shows. `pnpm docs:build` and `pnpm docs:dev` write them to
`apps/docs/public/`, where Git ignores them. The Studio shell imports the
mark, so run `pnpm build` after you change it.

| Change                               | Edit                                                |
| ------------------------------------ | --------------------------------------------------- |
| Sliders and their line weights       | `drawings` in `packages/brand/src/Mark.ts`          |
| Colors                               | `packages/brand/src/Colors.ts`                      |
| Letter size, spacing, and kerning    | `packages/brand/src/Lockup.ts`                      |
| Words and layout of the social image | `packages/brand/src/Social.ts`                      |
| Pictures in the social image         | `packages/brand/pictures/`, 1024 by 660 pixels each |

The ring is marimo's own, so take a new one in `packages/brand/src/Ring.ts`
from the files it names. The logo and the tab icon have separate drawings of
the sliders. Look at each one at the size it is for:

```sh
pnpm --filter @marimo-studio/brand write /tmp/brand
```

Git tracks the two pictures because they need a running notebook. To retake
them, open `packages/brand/pictures/revenue.py` with `marimo-studio open`,
adding `--with altair` to the `--marimo` command. `notebook.png` shows the cell
with the slider and the chart in marimo, in a window 470 pixels wide.
`page.png` shows the `page` view in a window 432 pixels wide. If the picture
changes, update `og:image:alt` in `apps/docs/.vitepress/config.mts`.

The social image, the README's first sentence, and the heading and tagline in
`docs/index.md` describe Studio in the same words. Change them together.

## Deployment

`.github/workflows/pages.yml` checks documentation formatting, lint, types,
and the documented Python contracts, builds the site, and on `main` deploys
the built artifact. `Documentation gate` is a required check.

## Change checklist

1. Verify each claim against current source, commands, and tests.
2. Edit the page that owns the reader's question.
3. Update `routes.ts` when pages are added, renamed, or removed.
4. Keep the root and Python package READMEs aligned with the getting-started guide.
5. Run `pnpm docs:build` and inspect changed pages at desktop and narrow
   widths, in light and dark themes.
