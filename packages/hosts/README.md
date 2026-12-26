# @marimo-studio/hosts

Views use the same notebook API whether they connect to a server, run
Python in the browser, or replay recorded results. Each host handles those
requests differently.

- [Session](src/Session.ts) sends requests to the Studio gateway.
- [Browser](src/Browser.ts) runs the notebook in a browser worker using
  [Pyodide](https://pyodide.org/), a Python runtime for the browser.
- [Snapshot](src/Snapshot.ts) answers requests from a recording. Changing
  a control selects the results recorded for that setting.
