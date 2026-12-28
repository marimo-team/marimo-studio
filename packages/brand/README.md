# @marimo-studio/brand

Draws the Studio logo, the browser tab icon, and the social image. The
documentation build writes them to the site, and the Studio shell imports
the mark.

- [Colors](src/Colors.ts) lists the colors for light and dark pages.
- [Ring](src/Ring.ts) holds marimo's two rings, unchanged: the fine one of its
  logo and the bold one of its tab icon.
- [Mark](src/Mark.ts) puts the sliders in a ring, for the logo and the tab
  icon, and draws a one-color line icon.
- [Lockup](src/Lockup.ts) sets the mark with the name, side by side or
  stacked. Leave a quarter of the mark's height free on every side.
- [Site](src/Site.ts) returns every file the documentation site publishes.
- [pictures](pictures) holds the two pictures in the social image, and the
  notebook and view they show.

Write the files to a folder to look at them:

```sh
pnpm --filter @marimo-studio/brand write /tmp/brand
```

[Change the logo or the social image](../../development_docs/documentation.md#change-the-logo-or-the-social-image)
explains which numbers to edit.
